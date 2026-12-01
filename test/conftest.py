"""Fixtures shared by the camera_clock tests."""

import struct
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

from pyvideosync.camera_clock import CameraClockFit, CameraClockMapping, NspClockAnchor


@pytest.fixture
def anchor():
    return NspClockAnchor(datetime(2025, 1, 1, tzinfo=timezone.utc), br_tick=1000, tick_hz=30000)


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


@pytest.fixture
def mapping(anchor):
    fit = CameraClockFit(camera_origin_ns=2**53 + 100, br_tick_origin=31000, ticks_per_camera_ns=0.00003,
                         tick_offset=0, start_ns=2**53 + 100, end_ns=2**53 + 100 + 2_000_000_000)
    return CameraClockMapping(fit, anchor)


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
