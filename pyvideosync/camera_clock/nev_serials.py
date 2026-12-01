"""Decode the sync serials that a NEV file records as digital events.

Every serial is five 7-bit bytes, least significant first, each stored as a
digital event with insertion reason 129. This reads the NEV packets directly,
in bounded blocks, without brpylib.
"""

import struct
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from pyvideosync.camera_clock._arrays import INT64_MAX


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
