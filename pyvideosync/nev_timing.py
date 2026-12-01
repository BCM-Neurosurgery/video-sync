"""UTC references from Blackrock NEV 3.0 recording-start packets.

LB-0110 rev. 7, sections 4.1 and 4.10 associate the NEV header UTC with
packet 65529, reason 0. Digital/serial events are not recording-start events.
"""

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from pyvideosync.nev import iter_nev_packets
from pyvideosync.nev_header import read_nev_header
from pyvideosync.utils import ts2unix


@dataclass(frozen=True)
class NevRecordingAnchor:
    time_origin: datetime
    timestamp_resolution: int
    start_timestamp: int

    def validate_clock(self, timestamp_resolution: int, first_timestamp: int):
        if timestamp_resolution != self.timestamp_resolution:
            raise ValueError(
                "timestamp resolution differs from the recording-start reference"
            )
        if first_timestamp < self.start_timestamp:
            raise ValueError(
                "timestamps precede recording start; check for a clock reset or wrong reference"
            )

    def to_utc(self, timestamp: int) -> datetime:
        return ts2unix(
            self.time_origin,
            self.timestamp_resolution,
            int(timestamp) - self.start_timestamp,
        )


@dataclass(frozen=True)
class _NevTiming:
    time_origin: datetime
    timestamp_resolution: int
    first_timestamp: int
    recording_starts: tuple[int, ...]


RECORDING_EVENT_PACKET_ID = 65529
RECORDING_START_REASON = 0


def _read_nev_timing(path: Path) -> _NevTiming:
    """Read the header and find recording-start packets, without decoding waveforms."""
    header = read_nev_header(path)
    header.require_file_spec_3("recording-start anchoring", path)
    starts, first_timestamp = [], None
    for packets in iter_nev_packets(path, header, {"reason": ("<u2", 10)}):
        if first_timestamp is None:
            first_timestamp = int(packets["tick"][0])
        is_start = (packets["packet_id"] == RECORDING_EVENT_PACKET_ID) & (packets["reason"] == RECORDING_START_REASON)
        starts.extend(int(tick) for tick in packets["tick"][is_start])
    return _NevTiming(header.time_origin, header.tick_hz, first_timestamp, tuple(starts))


def read_nev_recording_anchor(reference_path, target_path) -> NevRecordingAnchor:
    """Use an explicit first raw NEV from the target's recording and NSP.

    The caller must select files with a shared, unre-based tick clock. Reject
    missing/ambiguous starts and detectable resets; filenames alone cannot
    establish that two files belong to the same recording.
    """
    reference_path = Path(reference_path)
    target_path = Path(target_path)
    reference = _read_nev_timing(reference_path)
    if len(reference.recording_starts) != 1:
        raise ValueError(
            "reference NEV must contain exactly one recording-start event "
            f"(packet 65529, reason 0): {reference_path}"
        )
    anchor = NevRecordingAnchor(
        reference.time_origin,
        reference.timestamp_resolution,
        reference.recording_starts[0],
    )
    anchor.validate_clock(reference.timestamp_resolution, reference.first_timestamp)
    target = (
        reference
        if target_path.resolve() == reference_path.resolve()
        else _read_nev_timing(target_path)
    )
    anchor.validate_clock(target.timestamp_resolution, target.first_timestamp)
    if target.recording_starts and (
        target.recording_starts != (anchor.start_timestamp,)
        or target.time_origin != anchor.time_origin
    ):
        raise ValueError(
            f"target NEV contains a different recording start: {target_path}"
        )
    return anchor
