"""Fit a camera's hardware clock to a Blackrock NSP clock using the shared sync serials.

The sync box sends an increasing serial number to the NSP, where the NEV file
records it as digital events, and to every camera, where the recorder JSON
stores it next to each frame. A serial seen on both sides pairs one camera
hardware timestamp (ns) with one Blackrock tick. A straight line through those
pairs converts any camera timestamp to a tick, and the NSP recording's clock
anchor converts ticks to UTC.

Only observed values are used. Missing serials and frames are never filled in,
and a fit is never extrapolated beyond its first and last matched frame.
"""

from __future__ import annotations

import json
import math
import struct
from collections.abc import Hashable, Iterable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

INT64_MAX = np.iinfo(np.int64).max


@dataclass(frozen=True)
class ClockFitSettings:
    """Limits used when matching and fitting a camera clock."""

    min_matches: int = 10              # fewest serial matches a fit may use
    max_error_ticks: float = 1.0       # largest allowed distance of any match from the line
    max_gap_seconds: float = 60.0      # start a separate fit after a gap longer than this
    host_time_margin_seconds: float = 60.0  # allowed disagreement between host time and NSP time

    def __post_init__(self):
        if self.min_matches < 10:
            raise ValueError('min_matches must be at least 10')
        for name in ('max_error_ticks', 'max_gap_seconds', 'host_time_margin_seconds'):
            value = getattr(self, name)
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f'{name} must be positive and finite')


def as_int64(values, name) -> np.ndarray:
    """Return integer values as an int64 array; reject floats and values beyond int64."""
    array = np.asarray(values)
    if array.dtype.kind not in 'iu':
        raise ValueError(f'{name} must be integers')
    if array.size and array.max() > INT64_MAX:
        raise ValueError(f'{name} exceeds the int64 range')
    return array.astype('int64')


# --- Camera frames from the recorder JSON -------------------------------------------------

def load_recorder_metadata(json_path) -> dict:
    """Read a recorder JSON file, which holds per-frame metadata for every camera of one segment."""
    with Path(json_path).open() as stream:
        return json.load(stream)


def _camera_column(metadata, field_name, camera_index) -> np.ndarray:
    """Return one camera's values from a frame-by-camera array in the recorder JSON."""
    values = as_int64(metadata[field_name], field_name)
    expected_shape = (len(metadata['real_times']), len(metadata['serials']))
    if values.shape != expected_shape:
        raise ValueError(f'{field_name} must have one value per frame and camera')
    return values[:, camera_index]


def select_camera_frames(metadata, camera_serial) -> pd.DataFrame:
    """Return one row per usable frame of one camera.

    Columns: frame_index (position in the JSON arrays and the MP4), frame_id
    (the camera's own counter), camera_ns (hardware timestamp), serial (sync
    serial) and host_time (recorder host clock, UTC). Frames with a zero
    hardware timestamp are empty rows and are dropped. Frames that share a
    hardware timestamp cannot be told apart and are dropped. A hardware
    timestamp that goes backwards raises ValueError.
    """
    camera_serials = [str(serial) for serial in metadata['serials']]
    if camera_serials.count(str(camera_serial)) != 1:
        raise ValueError(f'Camera {camera_serial} is missing or listed twice in the metadata')
    camera_index = camera_serials.index(str(camera_serial))
    frames = pd.DataFrame({
        'frame_index': np.arange(len(metadata['real_times']), dtype='int64'),
        'frame_id': _camera_column(metadata, 'frame_id', camera_index),
        'camera_ns': _camera_column(metadata, 'timestamps', camera_index),
        'serial': _camera_column(metadata, 'chunk_serial_data', camera_index),
        'host_time': pd.to_datetime(metadata['real_times'], utc=True, format='mixed'),
    })
    frames = frames.loc[frames.camera_ns > 0]
    if np.any(np.diff(frames.camera_ns.to_numpy()) < 0):
        raise ValueError(f'Camera {camera_serial} hardware timestamps go backwards')
    frames = frames.loc[~frames.camera_ns.duplicated(keep=False)]
    if frames.empty or frames.host_time.isna().any():
        raise ValueError(f'Camera {camera_serial} has no usable frames')
    return frames


# --- Sync serials from a NEV file ---------------------------------------------------------

SERIAL_BYTE_REASON = 129   # digital-event insertion reason of one serial byte
SERIAL_BYTE_COUNT = 5      # a serial is five 7-bit bytes, least significant first
DIGITAL_PACKET_ID = 0
PACKETS_PER_READ = 16384


@dataclass(frozen=True)
class NevHeader:
    """The NEV basic-header fields needed to walk its data packets."""

    file_spec: tuple[int, int]
    header_bytes: int
    packet_bytes: int
    tick_hz: int


def read_nev_header(nev_path) -> NevHeader:
    """Read and check the NEV basic header."""
    with Path(nev_path).open('rb') as stream:
        header = stream.read(336)
    if len(header) < 336 or header[:8] != b'BREVENTS':
        raise ValueError(f'Not a NEV file: {nev_path}')
    header_bytes, packet_bytes, tick_hz = struct.unpack_from('<III', header, 12)
    if header_bytes < 336 or tick_hz <= 0 or not 16 <= packet_bytes <= 256 or packet_bytes % 4:
        raise ValueError(f'Unsupported NEV header or packet layout: {nev_path}')
    return NevHeader((header[8], header[9]), header_bytes, packet_bytes, tick_hz)


def _iter_digital_packets(nev_path, header):
    """Yield the digital-event packets of a NEV file in bounded blocks, checking tick order."""
    packet_dtype = np.dtype({'names': ['tick', 'packet_id', 'reason', 'value'],
                             'formats': ['<u8', '<u2', 'u1', '<u2'],
                             'offsets': [0, 8, 10, 12], 'itemsize': header.packet_bytes})
    payload_bytes = Path(nev_path).stat().st_size - header.header_bytes
    if payload_bytes <= 0 or payload_bytes % header.packet_bytes:
        raise ValueError('NEV packet data is empty or truncated')
    previous_tick = None
    with Path(nev_path).open('rb') as stream:
        stream.seek(header.header_bytes)
        while payload_bytes:
            block_bytes = min(payload_bytes, header.packet_bytes * PACKETS_PER_READ)
            block = stream.read(block_bytes)
            if len(block) != block_bytes:
                raise ValueError('NEV packet data changed or was truncated while reading')
            packets = np.frombuffer(block, dtype=packet_dtype)
            ticks = packets['tick']
            if ticks.max() > INT64_MAX:
                raise ValueError('NEV timestamps exceed the int64 range')
            first_tick = int(ticks[0])
            if (previous_tick is not None and first_tick < previous_tick) or np.any(np.diff(ticks.astype('int64')) < 0):
                raise ValueError('NEV timestamps reset or are out of order')
            previous_tick = int(ticks[-1])
            yield packets[packets['packet_id'] == DIGITAL_PACKET_ID]
            payload_bytes -= block_bytes


def _decode_serial(byte_values) -> int:
    """Combine five 7-bit serial bytes, least significant first."""
    if any(not 0 <= value < 128 for value in byte_values):
        raise ValueError('NEV serial packet contains a non-7-bit value')
    return sum(value << (7 * position) for position, value in enumerate(byte_values))


def read_nev_serial_events(nev_path, expected_tick_hz) -> pd.DataFrame:
    """Return one row per complete sync serial in a NEV 3.0 file: its value and the tick of its first byte.

    A complete serial is exactly five serial bytes between other digital
    events. Incomplete or overlong runs are skipped.
    """
    header = read_nev_header(nev_path)
    if header.file_spec != (3, 0):
        raise ValueError('Camera clock fitting requires NEV FileSpec 3.0')
    if header.tick_hz != expected_tick_hz:
        raise ValueError(f'NEV tick rate {header.tick_hz} Hz differs from the expected {expected_tick_hz} Hz')

    events, run_ticks, run_values = [], [], []

    def close_run():
        if len(run_values) == SERIAL_BYTE_COUNT:
            events.append((_decode_serial(run_values), run_ticks[0]))
        run_ticks.clear()
        run_values.clear()

    for packets in _iter_digital_packets(nev_path, header):
        for tick, reason, value in zip(packets['tick'].tolist(), packets['reason'].tolist(), packets['value'].tolist()):
            if reason != SERIAL_BYTE_REASON:
                close_run()
                continue
            run_ticks.append(tick)
            run_values.append(value)
    close_run()
    return pd.DataFrame(events, columns=['serial', 'br_tick'])


# --- Clock conversions --------------------------------------------------------------------

@dataclass(frozen=True)
class NspClockAnchor:
    """One NSP recording's link between Blackrock ticks and UTC: tick `br_tick` happened at `utc`."""

    utc: datetime
    br_tick: int
    tick_hz: int

    def __post_init__(self):
        if self.utc.tzinfo is None:
            raise ValueError('Anchor UTC must be timezone-aware')
        if self.tick_hz <= 0:
            raise ValueError('tick_hz must be positive')

    def ticks_to_utc(self, br_ticks) -> np.ndarray:
        """Convert Blackrock ticks to timezone-naive UTC as datetime64[ns]."""
        ticks = as_int64(br_ticks, 'br_ticks')
        anchor_utc = np.datetime64(self.utc.astimezone(timezone.utc).replace(tzinfo=None), 'ns')
        elapsed_ns = np.rint((ticks - self.br_tick) * (1e9 / self.tick_hz)).astype('int64')
        return anchor_utc + elapsed_ns.astype('timedelta64[ns]')


@dataclass(frozen=True)
class CameraClockFit:
    """A straight line from camera hardware ns to Blackrock ticks, valid from start_ns to end_ns inclusive.

    tick = br_tick_origin + tick_offset + ticks_per_camera_ns * (camera_ns - camera_origin_ns)
    Origins are integers so large counters are never converted to float before subtraction.
    """

    camera_origin_ns: int
    br_tick_origin: int
    ticks_per_camera_ns: float
    tick_offset: float
    start_ns: int
    end_ns: int

    def __post_init__(self):
        if not self.start_ns <= self.camera_origin_ns <= self.end_ns:
            raise ValueError('camera_origin_ns must lie inside the valid range')
        if not math.isfinite(self.ticks_per_camera_ns) or self.ticks_per_camera_ns <= 0:
            raise ValueError('ticks_per_camera_ns must be positive and finite')
        if not math.isfinite(self.tick_offset):
            raise ValueError('tick_offset must be finite')

    def camera_ns_to_ticks(self, camera_ns) -> np.ndarray:
        """Convert camera hardware ns inside the valid range to rounded Blackrock ticks."""
        camera_ns = as_int64(camera_ns, 'camera_ns')
        if np.any((camera_ns < self.start_ns) | (camera_ns > self.end_ns)):
            raise ValueError('camera timestamps lie outside the fitted range')
        relative_ticks = (camera_ns - self.camera_origin_ns) * self.ticks_per_camera_ns + self.tick_offset
        return self.br_tick_origin + np.rint(relative_ticks).astype('int64')


@dataclass(frozen=True)
class CameraClockMapping:
    """A camera clock fit plus the anchor of the NSP recording it was fitted against."""

    fit: CameraClockFit
    anchor: NspClockAnchor

    def camera_ns_to_utc(self, camera_ns) -> np.ndarray:
        """Convert camera hardware ns to timezone-naive UTC as datetime64[ns]."""
        return self.anchor.ticks_to_utc(self.fit.camera_ns_to_ticks(camera_ns))

    def to_dict(self) -> dict:
        """Return plain JSON-serializable values that from_dict can rebuild."""
        return {**asdict(self.fit), 'anchor_utc': self.anchor.utc.isoformat(),
                'anchor_br_tick': self.anchor.br_tick, 'tick_hz': self.anchor.tick_hz}

    @classmethod
    def from_dict(cls, values) -> CameraClockMapping:
        values = dict(values)
        anchor = NspClockAnchor(datetime.fromisoformat(values.pop('anchor_utc')),
                                int(values.pop('anchor_br_tick')), int(values.pop('tick_hz')))
        return cls(CameraClockFit(**values), anchor)


def ticks_to_nsx_sample_indices(br_ticks, nsx_packets: Iterable[tuple[int, int]], ticks_per_sample) -> np.ndarray:
    """Return the NSx sample index at or before each tick, or -1 for ticks outside the packets.

    nsx_packets are (first_tick, sample_count) pairs of one NSP recording, in
    file order. Samples are counted across packets; gaps between packets are
    not filled.
    """
    if not isinstance(ticks_per_sample, (int, np.integer)) or ticks_per_sample <= 0:
        raise ValueError('ticks_per_sample must be a positive integer')
    ticks = as_int64(br_ticks, 'br_ticks')
    sample_indices = np.full(ticks.shape, -1, dtype='int64')
    samples_before_packet, previous_end_tick = 0, None
    for first_tick, sample_count in nsx_packets:
        if sample_count <= 0:
            raise ValueError('NSx packets must contain samples')
        if previous_end_tick is not None and first_tick < previous_end_tick:
            raise ValueError('NSx packets overlap or reset')
        end_tick = first_tick + sample_count * ticks_per_sample
        in_packet = (ticks >= first_tick) & (ticks < end_tick)
        sample_indices[in_packet] = samples_before_packet + (ticks[in_packet] - first_tick) // ticks_per_sample
        samples_before_packet += sample_count
        previous_end_tick = end_tick
    return sample_indices


# --- Matching and fitting -----------------------------------------------------------------

def match_frames_to_serial_events(camera_frames, serial_events) -> pd.DataFrame:
    """Join camera frames to NEV ticks on serials that are unique on both sides.

    Exact duplicate NEV events are collapsed first. A serial that appears twice
    on either side is ambiguous and left out. Serials below 128 (one byte) are
    left out. Rows are in frame order.
    """
    frames = camera_frames.loc[(camera_frames.serial >= 128) & ~camera_frames.serial.duplicated(keep=False)]
    events = serial_events.drop_duplicates(['serial', 'br_tick'])
    events = events.loc[~events.serial.duplicated(keep=False)]
    return frames.merge(events, on='serial', validate='one_to_one').sort_values('frame_index')


def split_at_clock_gaps(rows, max_gap_seconds, *, tick_hz=None) -> list[pd.DataFrame]:
    """Split consecutive rows wherever camera_ns, host_time or (with tick_hz) br_tick jumps by more than the gap."""
    if rows.empty:
        return []
    camera_jumps = np.diff(rows.camera_ns.to_numpy()) > max_gap_seconds * 1e9
    host_jumps = rows.host_time.diff().dt.total_seconds().abs().to_numpy()[1:] > max_gap_seconds
    breaks = camera_jumps | host_jumps
    if tick_hz is not None:
        breaks |= np.diff(rows.br_tick.to_numpy()) > max_gap_seconds * tick_hz
    starts = [0, *(np.flatnonzero(breaks) + 1), len(rows)]
    return [rows.iloc[start:stop] for start, stop in zip(starts, starts[1:])]


def _least_squares_line(x, y) -> tuple[float, float]:
    """Slope and intercept of the least-squares line, summed with fsum for precision."""
    mean_x, mean_y = math.fsum(x) / len(x), math.fsum(y) / len(y)
    spread_x = math.fsum((value - mean_x) ** 2 for value in x)
    if spread_x <= 0:
        raise ValueError('Camera timestamps have no usable span')
    slope = math.fsum((xi - mean_x) * (yi - mean_y) for xi, yi in zip(x, y)) / spread_x
    return slope, mean_y - slope * mean_x


def fit_camera_clock(matched_frames, settings: ClockFitSettings) -> tuple[CameraClockFit, dict]:
    """Fit a line through serial-matched frames and check it; return the fit and its diagnostics.

    Every fifth match is held out of the fit and reported separately. Every
    match, held out or not, must lie within settings.max_error_ticks of the
    line, otherwise ValueError is raised.
    """
    matched_frames = matched_frames.sort_values('frame_index')
    if len(matched_frames) < settings.min_matches:
        raise ValueError(f'Only {len(matched_frames)} serial matches; at least {settings.min_matches} are needed')
    camera_ns = as_int64(matched_frames.camera_ns, 'camera_ns')
    br_ticks = as_int64(matched_frames.br_tick, 'br_tick')
    if np.any(np.diff(camera_ns) <= 0) or np.any(np.diff(br_ticks) <= 0):
        raise ValueError('Matched camera or NSP counters repeat or reset')

    elapsed_ns = (camera_ns - camera_ns[0]).astype(float)
    elapsed_ticks = (br_ticks - br_ticks[0]).astype(float)
    used_for_fit = np.arange(len(camera_ns)) % 5 != 0
    slope, offset = _least_squares_line(elapsed_ns[used_for_fit], elapsed_ticks[used_for_fit])
    errors = np.abs(elapsed_ticks - (slope * elapsed_ns + offset))
    largest_error = float(errors.max())
    if not math.isfinite(slope) or slope <= 0 or largest_error > settings.max_error_ticks:
        raise ValueError(f'Camera clock prediction error {largest_error:g} ticks exceeds the configured limit')

    fit = CameraClockFit(camera_origin_ns=int(camera_ns[0]), br_tick_origin=int(br_ticks[0]),
                         ticks_per_camera_ns=slope, tick_offset=offset,
                         start_ns=int(camera_ns[0]), end_ns=int(camera_ns[-1]))
    diagnostics = {
        'method': 'least_squares_every_fifth_match_held_out',
        'reference_event': 'NEV_first_serial_byte',
        'matches': len(camera_ns),
        'fit_matches': int(used_for_fit.sum()),
        'held_out_matches': int((~used_for_fit).sum()),
        'held_out_max_error_ticks': float(errors[~used_for_fit].max()),
        'max_error_ticks': largest_error,
        'allowed_error_ticks': settings.max_error_ticks,
        'physical_alignment_verified': False,
    }
    return fit, diagnostics


@dataclass(frozen=True)
class NspRecording:
    """The serial events of one NSP recording, with its anchor and a caller-chosen identifier."""

    key: Hashable
    anchor: NspClockAnchor
    serial_events: pd.DataFrame


@dataclass(frozen=True)
class RecordingFit:
    """One fitted run of a camera against one NSP recording."""

    recording_key: Hashable
    mapping: CameraClockMapping
    matched_frames: pd.DataFrame
    diagnostics: dict = field(default_factory=dict)


def _matches_near_host_time(matches, anchor, margin_seconds) -> pd.DataFrame:
    """Keep matches whose NSP time agrees with the recorder host time.

    Serial counters repeat across days, so a shared serial alone does not
    prove that the camera and this NSP recording ran at the same time.
    """
    host_seconds = (matches.host_time - pd.Timestamp(anchor.utc)).dt.total_seconds()
    nsp_seconds = (matches.br_tick - anchor.br_tick) / anchor.tick_hz
    agrees = (matches.br_tick >= anchor.br_tick) & ((host_seconds - nsp_seconds).abs() <= margin_seconds)
    return matches.loc[agrees]


def _fit_against_recording(camera_frames, recording, settings) -> tuple[list[RecordingFit], list[str]]:
    """Fit every long-enough run of matches against one recording; return the fits and the failures."""
    matches = match_frames_to_serial_events(camera_frames, recording.serial_events)
    matches = _matches_near_host_time(matches, recording.anchor, settings.host_time_margin_seconds)
    if np.any(np.diff(matches.br_tick.to_numpy()) <= 0):
        return [], [f'{recording.key}: Blackrock ticks repeat or reset']
    fits, failures = [], []
    for run in split_at_clock_gaps(matches, settings.max_gap_seconds, tick_hz=recording.anchor.tick_hz):
        if len(run) < settings.min_matches:
            continue
        try:
            fit, diagnostics = fit_camera_clock(run, settings)
        except ValueError as error:
            failures.append(f'{recording.key}: {error}')
            continue
        frames_in_range = int(camera_frames.camera_ns.between(fit.start_ns, fit.end_ns).sum())
        diagnostics.update(frames_in_range=frames_in_range, unmatched_frames=frames_in_range - len(run))
        fits.append(RecordingFit(recording.key, CameraClockMapping(fit, recording.anchor), run, diagnostics))
    return fits, failures


def fit_camera_to_recordings(camera_frames, recordings: Iterable[NspRecording],
                             settings: ClockFitSettings) -> list[RecordingFit]:
    """Fit one camera's frames against candidate NSP recordings; return the fits in time order.

    Each recording is matched and fitted separately, split at long gaps.
    Raise ValueError if nothing fits, or if two fits cover overlapping frames
    (the recording cannot be chosen from the serials alone).
    """
    fits, failures = [], []
    for recording in recordings:
        recording_fits, recording_failures = _fit_against_recording(camera_frames, recording, settings)
        fits.extend(recording_fits)
        failures.extend(recording_failures)
    if not fits:
        detail = f" ({'; '.join(failures)})" if failures else ''
        raise ValueError(f'No NSP recording has enough usable serial matches for a clock fit{detail}')
    fits.sort(key=lambda recording_fit: recording_fit.mapping.fit.start_ns)
    for earlier, later in zip(fits, fits[1:]):
        if earlier.mapping.fit.end_ns >= later.mapping.fit.start_ns:
            raise ValueError('Two NSP recordings match overlapping video frames')
    return fits


__all__ = [
    'CameraClockFit', 'CameraClockMapping', 'ClockFitSettings', 'NevHeader', 'NspClockAnchor',
    'NspRecording', 'RecordingFit', 'as_int64', 'fit_camera_clock', 'fit_camera_to_recordings',
    'load_recorder_metadata', 'match_frames_to_serial_events', 'read_nev_header',
    'read_nev_serial_events', 'select_camera_frames', 'split_at_clock_gaps',
    'ticks_to_nsx_sample_indices',
]
