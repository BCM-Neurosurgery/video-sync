"""Read one camera's frames from a recorder JSON.

A recorder segment writes one JSON for all its cameras. For every frame and
camera it stores the camera's hardware timestamp (ns), its frame counter, and
the sync serial it received, plus one recorder host time per frame. Reading
and per-camera column access come from pyvideosync.videojson.Videojson.
"""

import numpy as np
import pandas as pd

from pyvideosync.camera_clock._arrays import as_int64
from pyvideosync.videojson import Videojson

# Frame table column -> recorder JSON field.
FRAME_FIELDS = {'frame_id': 'frame_id', 'camera_ns': 'timestamps', 'serial': 'chunk_serial_data'}


def load_recorder_json(json_path) -> Videojson:
    """Read a recorder JSON; raise ValueError if it is empty or not valid JSON."""
    recording = Videojson(json_path)
    if not recording.is_valid():
        raise ValueError(f'Recorder JSON is empty or invalid: {json_path}')
    return recording


def select_camera_frames(recording: Videojson, camera_serial) -> pd.DataFrame:
    """Return one row per usable frame of one camera.

    Columns: frame_index (position in the JSON arrays and the MP4), frame_id
    (the camera's own counter), camera_ns (hardware timestamp), serial (sync
    serial) and host_time (recorder host clock, UTC). Frames with a zero
    hardware timestamp are empty rows and are dropped. Frames that share a
    hardware timestamp cannot be told apart and are dropped. A hardware
    timestamp that goes backwards raises ValueError.
    """
    if [str(serial) for serial in recording.get_camera_serials()].count(str(camera_serial)) > 1:
        raise ValueError(f'Camera {camera_serial} is listed twice in the metadata')
    columns = {name: as_int64(recording.get_camera_column(field, camera_serial), field)
               for name, field in FRAME_FIELDS.items()}
    frames = pd.DataFrame({
        'frame_index': np.arange(len(columns['camera_ns']), dtype='int64'),
        **columns,
        'host_time': pd.to_datetime(recording.dic['real_times'], utc=True, format='mixed'),
    })
    frames = frames.loc[frames.camera_ns > 0]
    if np.any(np.diff(frames.camera_ns.to_numpy()) < 0):
        raise ValueError(f'Camera {camera_serial} hardware timestamps go backwards')
    frames = frames.loc[~frames.camera_ns.duplicated(keep=False)]
    if frames.empty or frames.host_time.isna().any():
        raise ValueError(f'Camera {camera_serial} has no usable frames')
    return frames
