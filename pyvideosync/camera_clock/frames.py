"""Read camera frames from a recorder JSON.

A recorder segment writes one JSON for all its cameras. For every frame and
camera it stores the camera's hardware timestamp (ns), its frame counter, the
sync serial it received, and the recorder host time.
"""

import json
from pathlib import Path

import numpy as np
import pandas as pd

from pyvideosync.camera_clock._arrays import as_int64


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
