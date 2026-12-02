"""Match camera frames to NSP serials and fit camera time to NSP time.

Only observed matches are used, and a fit is never extrapolated beyond its
first and last matched frame.
"""

import math
from collections.abc import Iterable
from dataclasses import replace

import numpy as np
import pandas as pd

from pyvideosync.clock_fit.models import (
    FRAME_COLUMNS,
    MATCH_COLUMNS,
    CameraToNsp,
    FitDiagnostics,
    FitResult,
    FitSettings,
    NspClockAnchor,
    NspSerials,
    require_columns,
)
from pyvideosync.utils import as_int64


def match_frames_to_serial_events(frames, serial_events) -> pd.DataFrame:
    """Join frames to serial events on serials that are unique on both sides; return MATCH_COLUMNS in frame order.

    Exact duplicate serial events are collapsed first. A serial that appears
    twice on either side is ambiguous and left out, and so are serials below
    128 (a single byte).
    """
    frames = frames.loc[(frames.serial >= 128) & ~frames.serial.duplicated(keep=False)]
    events = serial_events.drop_duplicates(["serial", "tick"])
    events = events.loc[~events.serial.duplicated(keep=False)]
    matches = frames.merge(events, on="serial", validate="one_to_one").sort_values(
        "frame_index"
    )
    return matches.loc[:, list(MATCH_COLUMNS)]


def split_at_clock_gaps(rows, max_gap_seconds, *, tick_hz=None) -> list[pd.DataFrame]:
    """Split consecutive rows wherever camera_ns, host_time or (with tick_hz) tick jumps by more than the gap."""
    if rows.empty:
        return []
    camera_jumps = np.diff(rows.camera_ns.to_numpy()) > max_gap_seconds * 1e9
    host_jumps = (
        rows.host_time.diff().dt.total_seconds().abs().to_numpy()[1:] > max_gap_seconds
    )
    breaks = camera_jumps | host_jumps
    if tick_hz is not None:
        breaks |= np.diff(rows.tick.to_numpy()) > max_gap_seconds * tick_hz
    starts = [0, *(np.flatnonzero(breaks) + 1), len(rows)]
    return [rows.iloc[start:stop] for start, stop in zip(starts, starts[1:])]


def _least_squares_line(x, y) -> tuple[float, float]:
    """Slope and intercept of the least-squares line, summed with fsum for precision."""
    mean_x, mean_y = math.fsum(x) / len(x), math.fsum(y) / len(y)
    spread_x = math.fsum((value - mean_x) ** 2 for value in x)
    if spread_x <= 0:
        raise ValueError("Camera timestamps have no usable span")
    slope = math.fsum((xi - mean_x) * (yi - mean_y) for xi, yi in zip(x, y)) / spread_x
    return slope, mean_y - slope * mean_x


def fit_line(
    matches, anchor: NspClockAnchor, settings: FitSettings
) -> tuple[CameraToNsp, FitDiagnostics]:
    """Fit camera_ns -> tick through one run of matches and check it.

    Every fifth match is held out of the fit and reported separately. Every
    match, held out or not, must lie within settings.max_error_ticks of the
    line, otherwise ValueError is raised.
    """
    matches = matches.sort_values("frame_index")
    if len(matches) < settings.min_matches:
        raise ValueError(
            f"Only {len(matches)} serial matches; at least {settings.min_matches} are needed"
        )
    camera_ns = as_int64(matches.camera_ns, "camera_ns")
    ticks = as_int64(matches.tick, "tick")
    if np.any(np.diff(camera_ns) <= 0) or np.any(np.diff(ticks) <= 0):
        raise ValueError("Matched camera or NSP counters repeat or reset")

    elapsed_ns = (camera_ns - camera_ns[0]).astype(float)
    elapsed_ticks = (ticks - ticks[0]).astype(float)
    used_for_fit = np.arange(len(camera_ns)) % 5 != 0
    slope, offset = _least_squares_line(
        elapsed_ns[used_for_fit], elapsed_ticks[used_for_fit]
    )
    errors = np.abs(elapsed_ticks - (slope * elapsed_ns + offset))
    largest_error = float(errors.max())
    if (
        not math.isfinite(slope)
        or slope <= 0
        or largest_error > settings.max_error_ticks
    ):
        raise ValueError(
            f"Camera clock prediction error {largest_error:g} ticks exceeds the configured limit"
        )

    camera_to_nsp = CameraToNsp(
        camera_origin_ns=int(camera_ns[0]),
        tick_origin=int(ticks[0]),
        ticks_per_camera_ns=slope,
        tick_offset=offset,
        start_camera_ns=int(camera_ns[0]),
        end_camera_ns=int(camera_ns[-1]),
        anchor=anchor,
    )
    diagnostics = FitDiagnostics(
        matches=len(camera_ns),
        fit_matches=int(used_for_fit.sum()),
        held_out_matches=int((~used_for_fit).sum()),
        max_error_ticks=largest_error,
        held_out_max_error_ticks=float(errors[~used_for_fit].max()),
        allowed_error_ticks=settings.max_error_ticks,
    )
    return camera_to_nsp, diagnostics


def _matches_near_host_time(
    matches, anchor: NspClockAnchor, margin_seconds
) -> pd.DataFrame:
    """Keep matches whose NSP time agrees with the recorder host time.

    Serial counters repeat across days, so a shared serial alone does not
    prove that the camera and this NSP recording ran at the same time.
    """
    host_seconds = (matches.host_time - pd.Timestamp(anchor.utc)).dt.total_seconds()
    nsp_seconds = (matches.tick - anchor.tick) / anchor.tick_hz
    agrees = (matches.tick >= anchor.tick) & (
        (host_seconds - nsp_seconds).abs() <= margin_seconds
    )
    return matches.loc[agrees]


def _fit_against_serials(
    frames, nsp_serials: NspSerials, settings
) -> tuple[list[FitResult], list[str]]:
    """Fit every long-enough run of matches against one NSP recording; return the results and the failures."""
    anchor = nsp_serials.anchor
    matches = match_frames_to_serial_events(frames, nsp_serials.serial_events)
    matches = _matches_near_host_time(
        matches, anchor, settings.host_time_margin_seconds
    )
    if np.any(np.diff(matches.tick.to_numpy()) <= 0):
        return [], [f"{nsp_serials.recording_id}: NSP ticks repeat or reset"]
    results, failures = [], []
    for run in split_at_clock_gaps(
        matches, settings.max_gap_seconds, tick_hz=anchor.tick_hz
    ):
        if len(run) < settings.min_matches:
            continue
        try:
            camera_to_nsp, diagnostics = fit_line(run, anchor, settings)
        except ValueError as error:
            failures.append(f"{nsp_serials.recording_id}: {error}")
            continue
        frames_in_range = int(
            frames.camera_ns.between(
                camera_to_nsp.start_camera_ns, camera_to_nsp.end_camera_ns
            ).sum()
        )
        diagnostics = replace(
            diagnostics,
            frames_in_range=frames_in_range,
            unmatched_frames=frames_in_range - len(run),
        )
        results.append(
            FitResult(nsp_serials.recording_id, camera_to_nsp, run, diagnostics)
        )
    return results, failures


def fit_camera_to_nsp(
    frames, candidates: Iterable[NspSerials], settings: FitSettings
) -> list[FitResult]:
    """Fit one camera's frames (FRAME_COLUMNS) against candidate NSP recordings; return the results in time order.

    Each candidate is matched and fitted separately, split at long gaps.
    Raise ValueError if nothing fits, or if two results cover overlapping
    frames (the recording cannot be chosen from the serials alone).
    """
    require_columns(frames, FRAME_COLUMNS, "frames")
    results, failures = [], []
    for nsp_serials in candidates:
        candidate_results, candidate_failures = _fit_against_serials(
            frames, nsp_serials, settings
        )
        results.extend(candidate_results)
        failures.extend(candidate_failures)
    if not results:
        detail = f" ({'; '.join(failures)})" if failures else ""
        raise ValueError(
            f"No NSP recording has enough usable serial matches for a clock fit{detail}"
        )
    results.sort(key=lambda result: result.camera_to_nsp.start_camera_ns)
    for earlier, later in zip(results, results[1:]):
        if earlier.camera_to_nsp.end_camera_ns >= later.camera_to_nsp.start_camera_ns:
            raise ValueError("Two NSP recordings match overlapping video frames")
    return results
