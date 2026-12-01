"""Tests for pyvideosync.camera_clock using synthetic recorder metadata and NEV files."""

import struct
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

from pyvideosync.camera_clock import (
    CameraClockFit, CameraClockMapping, ClockFitSettings, NspClockAnchor, NspRecording,
    fit_camera_clock, fit_camera_to_recordings, match_frames_to_serial_events,
    read_nev_serial_events, select_camera_frames, ticks_to_nsx_sample_indices,
)

SETTINGS = ClockFitSettings()
ANCHOR = NspClockAnchor(datetime(2025, 1, 1, tzinfo=timezone.utc), br_tick=1000, tick_hz=30000)


@pytest.fixture
def write_nev(tmp_path):
    """Write a NEV file from (tick, reason, value) digital packets."""
    def write(packets, *, file_spec=(3, 0)):
        header = bytearray(336)
        header[:8] = b'BREVENTS'
        header[8:10] = bytes(file_spec)
        struct.pack_into('<III', header, 12, 336, 16, 30000)
        path = tmp_path / 'synthetic.nev'
        with path.open('wb') as stream:
            stream.write(header)
            for tick, reason, value in packets:
                stream.write(struct.pack('<QHBBHH', tick, 0, reason, 0, value, 0))
        return path
    return write


def serial_packets(serial, first_tick):
    return [(first_tick + 3 * i, 129, (serial >> (7 * i)) & 127) for i in range(5)]


@pytest.fixture
def matched_frames():
    """30 frames, one serial each, on a camera clock 1 ms per frame and an NSP clock 30 ticks per frame."""
    count = 30
    return pd.DataFrame({
        'frame_index': np.arange(count),
        'frame_id': np.arange(count) + 100,
        'camera_ns': 2**53 + 100 + np.arange(count) * 1_000_000,
        'serial': np.arange(count) + 200,
        'br_tick': 31000 + np.arange(count) * 30,
    })


def with_host_time(frames, ticks):
    """Give frames the host time that agrees with their NSP ticks under ANCHOR."""
    return frames.assign(host_time=pd.Timestamp(ANCHOR.utc) + pd.to_timedelta((ticks - ANCHOR.br_tick) / ANCHOR.tick_hz, unit='s'))


@pytest.fixture
def mapping():
    fit = CameraClockFit(camera_origin_ns=2**53 + 100, br_tick_origin=31000, ticks_per_camera_ns=0.00003,
                         tick_offset=0, start_ns=2**53 + 100, end_ns=2**53 + 100 + 2_000_000_000)
    return CameraClockMapping(fit, ANCHOR)


# --- Camera frames ---

def test_camera_frames_keep_original_indices():
    metadata = dict(serials=[11, 22], real_times=['2025-01-01T00:00:00', '2025-01-01T00:00:01', '2025-01-01T00:00:02'],
                    timestamps=[[100, 0], [101, 201], [102, 202]], frame_id=[[10, 20], [11, 21], [12, 22]],
                    chunk_serial_data=[[500, 600], [501, 601], [502, 602]])
    frames = select_camera_frames(metadata, '22')
    assert frames.frame_index.tolist() == [1, 2]
    assert frames.frame_id.tolist() == [21, 22]
    assert frames.serial.tolist() == [601, 602]
    assert str(frames.host_time.iloc[0]) == '2025-01-01 00:00:01+00:00'


def test_camera_frames_reject_backward_time_and_unknown_cameras():
    metadata = dict(serials=[22], real_times=['2025-01-01'] * 2, timestamps=[[201], [200]],
                    frame_id=[[1], [2]], chunk_serial_data=[[600], [601]])
    with pytest.raises(ValueError, match='backwards'):
        select_camera_frames(metadata, '22')
    with pytest.raises(ValueError, match='missing'):
        select_camera_frames(metadata, '33')


def test_camera_frames_drop_a_frozen_counter_but_keep_the_frames_around_it():
    timestamps = [100, 200, 300, 300, 300, 600, 700, 0, 0]
    metadata = dict(serials=[123], real_times=['2025-01-01'] * len(timestamps),
                    timestamps=[[value] for value in timestamps],
                    frame_id=[[100 + i] for i in range(len(timestamps))],
                    chunk_serial_data=[[200 + i] for i in range(len(timestamps))])
    assert select_camera_frames(metadata, '123').frame_index.tolist() == [0, 1, 5, 6]


# --- NEV serials ---

def test_decoder_keeps_complete_serials_and_their_first_byte_tick(write_nev):
    packets = serial_packets(78107955, 1000) + [(1013, 1, 65535)]
    packets += serial_packets(78107956, 2000)[:3] + [(2013, 1, 65535)]                   # incomplete
    packets += serial_packets(78107957, 3000) + [(3013, 129, 0), (3014, 1, 65535)]     # six bytes
    packets += serial_packets(78107958, 4000)
    events = read_nev_serial_events(write_nev(packets), 30000)
    assert events.to_dict('records') == [dict(serial=78107955, br_tick=1000), dict(serial=78107958, br_tick=4000)]


def test_decoder_carries_a_serial_across_read_blocks(write_nev):
    packets = [(i, 1, 65535) for i in range(16382)] + serial_packets(500, 20000)
    assert read_nev_serial_events(write_nev(packets), 30000).br_tick.tolist() == [20000]


def test_decoder_rejects_resets_invalid_bytes_and_truncation(write_nev):
    with pytest.raises(ValueError, match='reset'):
        read_nev_serial_events(write_nev([(100, 1, 0), (99, 1, 0)]), 30000)
    with pytest.raises(ValueError, match='7-bit'):
        read_nev_serial_events(write_nev([(100 + i, 129, 128) for i in range(5)]), 30000)
    path = write_nev(serial_packets(500, 100))
    path.write_bytes(path.read_bytes()[:-1])
    with pytest.raises(ValueError, match='truncated'):
        read_nev_serial_events(path, 30000)


def test_decoder_rejects_other_file_specs_and_tick_rates(write_nev):
    with pytest.raises(ValueError, match='FileSpec'):
        read_nev_serial_events(write_nev(serial_packets(500, 100), file_spec=(2, 3)), 30000)
    with pytest.raises(ValueError, match='tick rate'):
        read_nev_serial_events(write_nev(serial_packets(500, 100)), 2000)


# --- Matching and fitting ---

def test_matching_leaves_out_ambiguous_serials(matched_frames):
    camera = matched_frames.drop(columns='br_tick')
    camera.loc[1, 'serial'] = camera.loc[0, 'serial']
    events = pd.concat([matched_frames[['serial', 'br_tick']], pd.DataFrame([dict(serial=202, br_tick=99999)])])
    assert match_frames_to_serial_events(camera, events).frame_index.tolist() == list(range(3, 30))


def test_fit_uses_integer_origins_and_checks_held_out_matches(matched_frames):
    fit, diagnostics = fit_camera_clock(matched_frames, SETTINGS)
    assert (fit.camera_origin_ns, fit.start_ns, fit.end_ns) == (2**53 + 100, 2**53 + 100, 2**53 + 100 + 29_000_000)
    assert fit.ticks_per_camera_ns == pytest.approx(0.00003)
    assert (diagnostics['fit_matches'], diagnostics['held_out_matches']) == (24, 6)
    assert diagnostics['held_out_max_error_ticks'] < 1e-10
    matched_frames.loc[10, 'br_tick'] += 10
    with pytest.raises(ValueError, match='prediction error'):
        fit_camera_clock(matched_frames, SETTINGS)


def test_fit_needs_enough_matches(matched_frames):
    with pytest.raises(ValueError, match='at least 10'):
        fit_camera_clock(matched_frames.iloc[:9], SETTINGS)


def fit_one_recording(frames_with_ticks, camera_frames, serial_events):
    camera_frames = with_host_time(camera_frames, frames_with_ticks.loc[camera_frames.index, 'br_tick'])
    recording = NspRecording(key=('toc 2', 'nsp 1'), anchor=ANCHOR, serial_events=serial_events)
    return fit_camera_to_recordings(camera_frames, [recording], SETTINGS)


def test_frame_and_serial_drops_keep_the_remaining_matches(matched_frames):
    camera = matched_frames.drop(index=4).drop(columns='br_tick')    # frame 104 never reached the video
    camera = camera.assign(frame_index=np.arange(len(camera)))
    events = matched_frames.drop(index=9)[['serial', 'br_tick']]     # one NEV serial was lost
    recording_fit, = fit_one_recording(matched_frames, camera, events)
    matched = recording_fit.matched_frames
    assert recording_fit.recording_key == ('toc 2', 'nsp 1')
    assert len(matched) == 28 and not {104, 109} & set(matched.frame_id)
    assert matched.loc[matched.frame_id == 105, 'frame_index'].item() == 4


@pytest.mark.parametrize('camera_kept_recording', [False, True])
def test_two_hours_without_matches_give_two_separate_fits(matched_frames, camera_kept_recording):
    matched_frames.loc[15:, 'camera_ns'] += 7200 * 10**9
    matched_frames.loc[15:, 'br_tick'] += 7200 * 30000
    events = matched_frames[['serial', 'br_tick']]
    frames = matched_frames
    if camera_kept_recording:   # frames kept coming, but none of their serials reached the NEV
        seconds = np.arange(1, 7200, dtype='int64')
        gap = pd.DataFrame({'frame_id': 1000 + seconds, 'serial': 1000 + seconds,
                            'camera_ns': int(matched_frames.camera_ns.iloc[14]) + seconds * 10**9,
                            'br_tick': int(matched_frames.br_tick.iloc[14]) + seconds * 30000})
        frames = pd.concat([matched_frames.iloc[:15], gap, matched_frames.iloc[15:]], ignore_index=True)
        frames['frame_index'] = np.arange(len(frames))
    fits = fit_one_recording(frames, frames.drop(columns='br_tick'), events)
    assert [(f.mapping.fit.start_ns, f.mapping.fit.end_ns) for f in fits] == [
        (int(matched_frames.camera_ns.iloc[0]), int(matched_frames.camera_ns.iloc[14])),
        (int(matched_frames.camera_ns.iloc[15]), int(matched_frames.camera_ns.iloc[29]))]


def test_two_recordings_matching_the_same_frames_are_rejected(matched_frames):
    camera = with_host_time(matched_frames.drop(columns='br_tick'), matched_frames.br_tick)
    events = matched_frames[['serial', 'br_tick']]
    recordings = [NspRecording(nsp, ANCHOR, events) for nsp in ('nsp 1', 'nsp 2')]
    with pytest.raises(ValueError, match='overlapping'):
        fit_camera_to_recordings(camera, recordings, SETTINGS)


def test_matches_far_from_host_time_are_ignored(matched_frames):
    camera = with_host_time(matched_frames.drop(columns='br_tick'), matched_frames.br_tick + 3600 * 30000)
    recording = NspRecording('nsp 1', ANCHOR, matched_frames[['serial', 'br_tick']])
    with pytest.raises(ValueError, match='No NSP recording'):
        fit_camera_to_recordings(camera, [recording], SETTINGS)


# --- Clock conversions ---

def test_large_camera_counters_use_integer_arithmetic(mapping):
    camera_ns = np.array([mapping.fit.camera_origin_ns, mapping.fit.camera_origin_ns + 1_000_000_000])
    np.testing.assert_array_equal(mapping.fit.camera_ns_to_ticks(camera_ns), [31000, 61000])
    np.testing.assert_array_equal(mapping.camera_ns_to_utc(camera_ns),
                                  np.array(['2025-01-01T00:00:01', '2025-01-01T00:00:02'], dtype='datetime64[ns]'))
    one_tick_per_ns = CameraClockFit(mapping.fit.camera_origin_ns, 31000, 1, 0, mapping.fit.start_ns, mapping.fit.end_ns)
    np.testing.assert_array_equal(one_tick_per_ns.camera_ns_to_ticks(camera_ns[:1] + 1), [31001])


def test_conversion_rejects_extrapolation_and_float_counters(mapping):
    with pytest.raises(ValueError, match='outside'):
        mapping.fit.camera_ns_to_ticks([mapping.fit.end_ns + 1])
    with pytest.raises(ValueError, match='integers'):
        mapping.fit.camera_ns_to_ticks([float(mapping.fit.camera_origin_ns)])
    with pytest.raises(ValueError, match='positive'):
        CameraClockFit(0, 31000, -1, 0, 0, 100)


def test_mapping_round_trips_through_a_dict(mapping):
    assert CameraClockMapping.from_dict(mapping.to_dict()) == mapping


def test_nsx_sample_indices_use_the_period_and_leave_gaps_unfilled():
    packets = [(100, 3), (200, 2)]
    np.testing.assert_array_equal(
        ticks_to_nsx_sample_indices([99, 100, 115, 144, 145, 199, 200, 215, 230], packets, 15),
        [-1, 0, 1, 2, -1, -1, 3, 4, -1])
    with pytest.raises(ValueError, match='overlap'):
        ticks_to_nsx_sample_indices([100], [(100, 3), (110, 2)], 15)
