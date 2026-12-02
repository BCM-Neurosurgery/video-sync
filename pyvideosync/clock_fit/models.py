"""Data classes and table columns used when fitting a camera clock to an NSP clock.

Vocabulary used throughout clock_fit:
    camera_ns     a camera's hardware timestamp, in nanoseconds
    tick          a Blackrock NSP clock value; tick_hz ticks per second
    host_time     the recorder computer's clock (UTC), stored per frame in the JSON
    serial        the sync number sent to both the NSP and every camera
    recording_id  identifies one NSP recording; chosen by the caller
    matches       frames whose serial was also found in the NSP's serials
"""

from __future__ import annotations

import math
from collections.abc import Hashable
from dataclasses import asdict, dataclass
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from pyvideosync.utils import as_int64

# Columns of the three tables passed between the readers and the fitting code.
FRAME_COLUMNS = (
    "frame_index",
    "frame_id",
    "camera_ns",
    "serial",
    "host_time",
)  # Videojson.get_observed_frames
SERIAL_EVENT_COLUMNS = ("serial", "tick")  # nev.read_observed_serial_events
MATCH_COLUMNS = FRAME_COLUMNS + ("tick",)  # frames joined to serial events


def require_columns(table: pd.DataFrame, columns, table_name) -> None:
    """Raise ValueError naming any of the columns the table lacks."""
    missing = [column for column in columns if column not in table.columns]
    if missing:
        raise ValueError(f"{table_name} is missing columns: {', '.join(missing)}")


@dataclass(frozen=True)
class FitSettings:
    """Limits used when matching and fitting a camera clock."""

    min_matches: int = 10  # fewest matches a fit may use
    max_error_ticks: float = (
        2.0  # largest allowed distance of any match from the fitted line
    )
    max_gap_seconds: float = 60.0  # start a separate fit after a gap longer than this
    host_time_margin_seconds: float = (
        60.0  # allowed disagreement between host time and NSP time
    )

    def __post_init__(self):
        if self.min_matches < 10:
            raise ValueError("min_matches must be at least 10")
        for name in ("max_error_ticks", "max_gap_seconds", "host_time_margin_seconds"):
            value = getattr(self, name)
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be positive and finite")


@dataclass(frozen=True)
class NspClockAnchor:
    """One NSP recording's link between ticks and UTC: `tick` happened at `utc`."""

    utc: datetime
    tick: int
    tick_hz: int

    def __post_init__(self):
        if self.utc.tzinfo is None:
            raise ValueError("Anchor UTC must be timezone-aware")
        if self.tick_hz <= 0:
            raise ValueError("tick_hz must be positive")

    def ticks_to_utc(self, ticks) -> np.ndarray:
        """Convert ticks to timezone-naive UTC as datetime64[ns]."""
        ticks = as_int64(ticks, "ticks")
        anchor_utc = np.datetime64(
            self.utc.astimezone(timezone.utc).replace(tzinfo=None), "ns"
        )
        elapsed_ns = np.rint((ticks - self.tick) * (1e9 / self.tick_hz)).astype("int64")
        return anchor_utc + elapsed_ns.astype("timedelta64[ns]")


@dataclass(frozen=True)
class NspSerials:
    """The sync serials one NSP recording received (columns SERIAL_EVENT_COLUMNS), with its clock anchor.

    A recording is usually split over several NEV files; serial_events holds
    all of them in time order.
    """

    recording_id: Hashable
    anchor: NspClockAnchor
    serial_events: pd.DataFrame

    def __post_init__(self):
        require_columns(self.serial_events, SERIAL_EVENT_COLUMNS, "serial_events")


@dataclass(frozen=True)
class CameraToNsp:
    """Converts one camera's hardware ns to NSP ticks and UTC, valid from start_camera_ns to end_camera_ns.

    tick = tick_origin + tick_offset + ticks_per_camera_ns * (camera_ns - camera_origin_ns)
    Origins are integers, so large counters are never converted to float before subtraction.
    """

    camera_origin_ns: int
    tick_origin: int
    ticks_per_camera_ns: float
    tick_offset: float
    start_camera_ns: int
    end_camera_ns: int
    anchor: NspClockAnchor

    def __post_init__(self):
        if not self.start_camera_ns <= self.camera_origin_ns <= self.end_camera_ns:
            raise ValueError("camera_origin_ns must lie inside the valid range")
        if not math.isfinite(self.ticks_per_camera_ns) or self.ticks_per_camera_ns <= 0:
            raise ValueError("ticks_per_camera_ns must be positive and finite")
        if not math.isfinite(self.tick_offset):
            raise ValueError("tick_offset must be finite")

    def camera_ns_to_ticks(self, camera_ns) -> np.ndarray:
        """Convert camera hardware ns inside the valid range to rounded ticks."""
        camera_ns = as_int64(camera_ns, "camera_ns")
        if np.any(
            (camera_ns < self.start_camera_ns) | (camera_ns > self.end_camera_ns)
        ):
            raise ValueError("camera timestamps lie outside the fitted range")
        relative_ticks = (
            camera_ns - self.camera_origin_ns
        ) * self.ticks_per_camera_ns + self.tick_offset
        return self.tick_origin + np.rint(relative_ticks).astype("int64")

    def camera_ns_to_utc(self, camera_ns) -> np.ndarray:
        """Convert camera hardware ns to timezone-naive UTC as datetime64[ns]."""
        return self.anchor.ticks_to_utc(self.camera_ns_to_ticks(camera_ns))

    def to_dict(self) -> dict:
        """Return plain JSON-serializable values that from_dict can rebuild."""
        values = {
            name: value for name, value in asdict(self).items() if name != "anchor"
        }
        return {
            **values,
            "anchor_utc": self.anchor.utc.isoformat(),
            "anchor_tick": self.anchor.tick,
            "tick_hz": self.anchor.tick_hz,
        }

    @classmethod
    def from_dict(cls, values) -> CameraToNsp:
        values = dict(values)
        anchor = NspClockAnchor(
            datetime.fromisoformat(values.pop("anchor_utc")),
            int(values.pop("anchor_tick")),
            int(values.pop("tick_hz")),
        )
        return cls(**values, anchor=anchor)


@dataclass(frozen=True)
class FitDiagnostics:
    """How well one fit agrees with its matches."""

    matches: int  # matches used, including held-out ones
    fit_matches: int  # matches the line was fitted to (four of every five)
    held_out_matches: int  # matches kept out of the fit (every fifth)
    max_error_ticks: float  # largest distance of any match from the line
    held_out_max_error_ticks: (
        float  # largest distance of a held-out match from the line
    )
    allowed_error_ticks: float  # FitSettings.max_error_ticks at fit time
    frames_in_range: int = 0  # camera frames between the first and last match
    unmatched_frames: int = 0  # of those, frames without a match
    method: str = "least_squares_every_fifth_match_held_out"
    reference_event: str = "NEV_first_serial_byte"
    physical_alignment_verified: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class FitResult:
    """One fitted stretch of a camera's recording against one NSP recording."""

    recording_id: Hashable
    camera_to_nsp: CameraToNsp
    matches: pd.DataFrame  # columns MATCH_COLUMNS
    diagnostics: FitDiagnostics
