"""Convert camera hardware ns to Blackrock ticks, UTC, and NSx sample indices."""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import datetime, timezone

import numpy as np

from pyvideosync.camera_clock._arrays import as_int64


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
