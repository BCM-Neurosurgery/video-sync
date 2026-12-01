"""Tests for pyvideosync.camera_clock.fitting."""

import numpy as np
import pandas as pd
import pytest

from pyvideosync.camera_clock import (
    ClockFitSettings, NspRecording, fit_camera_clock, fit_camera_to_recordings, match_frames_to_serial_events,
)

SETTINGS = ClockFitSettings()


def with_host_time(frames, ticks, anchor):
    """Give frames the host time that agrees with their NSP ticks under the anchor."""
    seconds = (ticks - anchor.br_tick) / anchor.tick_hz
    return frames.assign(host_time=pd.Timestamp(anchor.utc) + pd.to_timedelta(seconds, unit='s'))


def fit_one_recording(frames_with_ticks, camera_frames, serial_events, anchor):
    camera_frames = with_host_time(camera_frames, frames_with_ticks.loc[camera_frames.index, 'br_tick'], anchor)
    recording = NspRecording(key=('toc 2', 'nsp 1'), anchor=anchor, serial_events=serial_events)
    return fit_camera_to_recordings(camera_frames, [recording], SETTINGS)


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


def test_frame_and_serial_drops_keep_the_remaining_matches(matched_frames, anchor):
    camera = matched_frames.drop(index=4).drop(columns='br_tick')    # frame 104 never reached the video
    camera = camera.assign(frame_index=np.arange(len(camera)))
    events = matched_frames.drop(index=9)[['serial', 'br_tick']]     # one NEV serial was lost
    recording_fit, = fit_one_recording(matched_frames, camera, events, anchor)
    matched = recording_fit.matched_frames
    assert recording_fit.recording_key == ('toc 2', 'nsp 1')
    assert len(matched) == 28 and not {104, 109} & set(matched.frame_id)
    assert matched.loc[matched.frame_id == 105, 'frame_index'].item() == 4


@pytest.mark.parametrize('camera_kept_recording', [False, True])
def test_two_hours_without_matches_give_two_separate_fits(matched_frames, anchor, camera_kept_recording):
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
    fits = fit_one_recording(frames, frames.drop(columns='br_tick'), events, anchor)
    assert [(f.mapping.fit.start_ns, f.mapping.fit.end_ns) for f in fits] == [
        (int(matched_frames.camera_ns.iloc[0]), int(matched_frames.camera_ns.iloc[14])),
        (int(matched_frames.camera_ns.iloc[15]), int(matched_frames.camera_ns.iloc[29]))]


def test_two_recordings_matching_the_same_frames_are_rejected(matched_frames, anchor):
    camera = with_host_time(matched_frames.drop(columns='br_tick'), matched_frames.br_tick, anchor)
    events = matched_frames[['serial', 'br_tick']]
    recordings = [NspRecording(nsp, anchor, events) for nsp in ('nsp 1', 'nsp 2')]
    with pytest.raises(ValueError, match='overlapping'):
        fit_camera_to_recordings(camera, recordings, SETTINGS)


def test_matches_far_from_host_time_are_ignored(matched_frames, anchor):
    camera = with_host_time(matched_frames.drop(columns='br_tick'), matched_frames.br_tick + 3600 * 30000, anchor)
    recording = NspRecording('nsp 1', anchor, matched_frames[['serial', 'br_tick']])
    with pytest.raises(ValueError, match='No NSP recording'):
        fit_camera_to_recordings(camera, [recording], SETTINGS)
