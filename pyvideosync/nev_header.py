"""Read the basic header of a Blackrock NEV file, without brpylib."""

import struct
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

BASIC_HEADER_BYTES = 336


@dataclass(frozen=True)
class NevHeader:
    """The NEV basic-header fields needed to read its data packets."""

    file_spec: tuple[int, int]
    header_bytes: int
    packet_bytes: int
    tick_hz: int
    time_origin_fields: tuple  # the header's SYSTEMTIME: year, month, weekday, day, hour, minute, second, ms
    extended_header_count: int

    @property
    def time_origin(self) -> datetime:
        """The header's time origin (UTC, without tzinfo). Parsed on use, since serial decoding does not need it."""
        year, month, _, day, hour, minute, second, millisecond = self.time_origin_fields
        return datetime(year, month, day, hour, minute, second, millisecond * 1000)

    def require_file_spec_3(self, purpose, nev_path):
        """Raise ValueError unless the file is NEV FileSpec 3.0."""
        if self.file_spec != (3, 0):
            raise ValueError(f"{purpose} requires NEV 3.0: {nev_path}")


def read_nev_header(nev_path) -> NevHeader:
    """Read and check the NEV basic header."""
    with Path(nev_path).open("rb") as stream:
        header = stream.read(BASIC_HEADER_BYTES)
    if len(header) != BASIC_HEADER_BYTES or header[:8] != b"BREVENTS":
        raise ValueError(f"invalid or truncated NEV header: {nev_path}")
    header_bytes, packet_bytes, tick_hz = struct.unpack_from("<III", header, 12)
    extended_header_count = struct.unpack_from("<I", header, 332)[0]
    if (
        header_bytes < BASIC_HEADER_BYTES + 32 * extended_header_count
        or tick_hz == 0
        or not 12 <= packet_bytes <= 256
        or packet_bytes % 4
    ):
        raise ValueError(f"invalid NEV timing/packet metadata: {nev_path}")
    time_origin_fields = struct.unpack_from("<8H", header, 28)
    return NevHeader((header[8], header[9]), header_bytes, packet_bytes, tick_hz, time_origin_fields, extended_header_count)
