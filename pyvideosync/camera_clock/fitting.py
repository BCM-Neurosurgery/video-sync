"""Match camera frames to NEV serials and fit a camera clock to an NSP clock.

Only observed matches are used, and a fit is never extrapolated beyond its
first and last matched frame.
"""

import math
from collections.abc import Hashable, Iterable
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from pyvideosync.camera_clock._arrays import as_int64
from pyvideosync.camera_clock.conversion import CameraClockFit, CameraClockMapping, NspClockAnchor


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
