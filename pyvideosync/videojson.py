import json
import pandas as pd
import numpy as np
from datetime import datetime
from pyvideosync.fixanomaly import restore_truncated_serials
from typing import List

from pyvideosync.clock_fit.models import FRAME_COLUMNS
from pyvideosync.utils import as_int64

# Observed-frame column -> recorder JSON field.
OBSERVED_FRAME_FIELDS = {"frame_id": "frame_id", "camera_ns": "timestamps", "serial": "chunk_serial_data"}


def load_videojson(json_path) -> "Videojson":
    """Read a recorder JSON; raise ValueError if it is empty or not valid JSON.

    Videojson itself only prints a warning in that case.
    """
    videojson = Videojson(json_path)
    if not videojson.is_valid():
        raise ValueError(f"Recorder JSON is empty or invalid: {json_path}")
    return videojson


class Videojson:
    """
    Wrapper of video json file
    """

    def __init__(self, json_path) -> None:
        self.json_path = json_path
        self.dic = None

        try:
            with open(json_path, "r", encoding="utf-8") as f:
                content = f.read().strip()
                if not content:
                    print(
                        f"Warning: JSON file '{json_path}' is empty. Initializing empty dictionary."
                    )
                    return
                self.dic = json.loads(content)
        except json.JSONDecodeError:
            print(
                f"Warning: JSON file '{json_path}' is invalid. Initializing empty dictionary."
            )
            return

        self.init_vars()

    def is_valid(self) -> bool:
        """Checks if the JSON was loaded successfully."""
        return self.dic is not None

    def init_vars(self):
        self.num_cameras = self.get_num_cameras()
        self.length_of_recording = self.get_length_of_recording()
        self.timeOrigin = self.dic["real_times"][0] if self.dic["real_times"] else None
        self.duration_readable = (
            self.calculate_duration(self.dic["real_times"])
            if self.dic["real_times"]
            else None
        )

    def calculate_duration(self, real_times) -> str:
        start_time = datetime.fromisoformat(real_times[0])
        end_time = datetime.fromisoformat(real_times[-1])
        return str(end_time - start_time)

    def get_duration_readable(self):
        return self.duration_readable

    def get_time_origin(self):
        return self.timeOrigin

    def get_realtime_bounds(self):
        """Return the first and last camera real times as datetimes."""
        real_times = self.dic.get("real_times") if self.dic else None
        if not real_times:
            return None, None
        return (
            datetime.fromisoformat(real_times[0]),
            datetime.fromisoformat(real_times[-1]),
        )

    def get_num_cameras(self):
        return len(self.dic["serials"])

    def get_length_of_recording(self):
        return len(self.dic["timestamps"])

    def get_camera_serials(self) -> list:
        return list(self.dic["serials"])

    def get_camera_df(self, cam_serial: int):
        """Returns a DataFrame containing corrected data for a specified camera.

        The recorder stores each chunk serial cut at its lowest zero 7-bit byte (0 every
        128 frames, 1..127 for 128 frames every 16,384, and two bytes only for 16,384
        frames every 2,097,152). These values are restored with
        `restore_truncated_serials`, which counts frames by `frame_id` to place each one
        exactly; values that cannot be restored, and serials that
        were never read (-1), are left out. Missing serials between the first and last
        serial are then added with `mp4_frame_idx` -1 (see `interpolate_stream`).

        The resulting DataFrame contains the following columns:

            - `chunk_serial_data`: Every chunk serial from the first to the last one.
            - `mp4_frame_idx`: The MP4 frame holding that serial, or -1 if none does.

        Args:
            cam_serial (int): Serial number identifying the camera whose data is requested.

        Returns:
            pd.DataFrame: A DataFrame with corrected camera data, ensuring incremental
                continuity in the `chunk_serial_data` column.

        Raises:
            AssertionError: If the provided camera serial number does not exist in the data.

        Examples:
            >>> videojson.get_camera_df(123456)
            # Returns DataFrame with chunk_serial_data and mp4_frame_idx columns for camera 123456

        """
        if cam_serial not in self.get_camera_serials():
            raise AssertionError(
                "Camera serial not found in JSON. Please check the serial number."
            )
        chunk_serial = self.get_chunk_serial_list(cam_serial)
        frame_ids = self.get_frame_ids_list(cam_serial)

        # now create another array for mp4 relative frame ids
        # we don't really need to fix the overflow in frame ids
        # because they are just counter from cam buffer
        mp4_frame_idx = np.arange(len(frame_ids))

        # Undo the recorder's truncation of serials at their first zero byte. What is
        # left are frames the camera really dropped (jumps) and unread serials (-1).
        chunk_serial_fixed = restore_truncated_serials(chunk_serial, frame_ids)

        df = pd.DataFrame(
            {
                "chunk_serial_data": chunk_serial_fixed,
                "mp4_frame_idx": mp4_frame_idx,
            }
        )

        if max(chunk_serial_fixed) < 128:
            return df

        # Drop unread serials and list every serial in the range, with -1 for frames
        # the camera dropped.
        df = self.interpolate_stream(df)
        return df

    def interpolate_stream(
        self, df: pd.DataFrame, threshold: int = 128, method: str = "fill"
    ) -> pd.DataFrame:
        """
        Filters out chunk_serial_data < threshold, then fills in every missing
        chunk_serial_data between the new min and max with -1

        Parameters
        ----------
        df : pd.DataFrame
            Must contain columns 'chunk_serial_data', 'frame_ids_reconstructed', 'mp4_frame_idx'.
        threshold : int, optional
            Drop any chunk_serial_data below this value (default=128).

        Returns
        -------
        pd.DataFrame
            With columns:
            - chunk_serial_data : every integer from new min→max
            - mp4_frame_idx : interpolated & rounded
        """
        # 1. keep only chunk_serial_data ≥ threshold
        df2 = df[df["chunk_serial_data"] >= threshold].copy()
        if df2.empty:
            return pd.DataFrame(
                columns=[
                    "chunk_serial_data",
                    "mp4_frame_idx",
                ]
            )

        x_orig = df2["chunk_serial_data"].to_numpy()
        y_mp4 = df2["mp4_frame_idx"].to_numpy()

        x_full = np.arange(x_orig.min(), x_orig.max() + 1)

        if method == "fill":
            # Create a mapping from chunk_serial_data to mp4_frame_idx
            idx_map = dict(zip(x_orig, y_mp4))
            y_mp4_full = np.array([idx_map.get(x, -1) for x in x_full])

        elif method == "linear":
            # Interpolate the missing values linearly
            y_mp4_full = np.interp(x_full, x_orig, y_mp4)
            y_mp4_full = np.round(y_mp4_full).astype(int)

        # 5. build result
        return pd.DataFrame(
            {
                "chunk_serial_data": x_full,
                "mp4_frame_idx": y_mp4_full,
            }
        )

    def get_camera_column(self, field: str, cam_serial) -> list:
        """Return one camera's values of a per-frame field (e.g. "timestamps"), one per frame.

        The camera serial may be given as an int or a str.
        """
        serials = [str(serial) for serial in self.get_camera_serials()]
        if str(cam_serial) not in serials:
            raise ValueError(f"Camera serial {cam_serial} not found in JSON")
        cam_idx = serials.index(str(cam_serial))
        return [frame_values[cam_idx] for frame_values in self.dic[field]]

    def get_observed_frames(self, cam_serial) -> pd.DataFrame:
        """Return one row per usable frame of one camera (FRAME_COLUMNS), using only recorded values.

        Unlike get_camera_df, no frames are filled in, so the rows can be
        matched to NEV serials for clock fitting. Columns: frame_index
        (position in the JSON arrays and the MP4), frame_id (the camera's own
        counter), camera_ns (hardware timestamp), serial (sync serial) and
        host_time (recorder host clock, UTC). Frames with a zero hardware
        timestamp are empty rows and are dropped. Frames that share a hardware
        timestamp cannot be told apart and are dropped. A hardware timestamp
        that goes backwards raises ValueError.

        The one repair is to serial: the recorder cuts each serial at its
        lowest zero byte, so about 1 frame in 128 has a short value that no
        NEV serial matches. Those are restored with restore_truncated_serials,
        counting frames by frame_id; a value that cannot be restored becomes -1.
        """
        if [str(serial) for serial in self.get_camera_serials()].count(str(cam_serial)) > 1:
            raise ValueError(f"Camera {cam_serial} is listed twice in the JSON")
        columns = {name: as_int64(self.get_camera_column(field, cam_serial), field)
                   for name, field in OBSERVED_FRAME_FIELDS.items()}
        frames = pd.DataFrame({
            "frame_index": np.arange(len(columns["camera_ns"]), dtype="int64"),
            **columns,
            "host_time": pd.to_datetime(self.dic["real_times"], utc=True, format="mixed"),
        })
        frames = frames.loc[frames.camera_ns > 0]
        if np.any(np.diff(frames.camera_ns.to_numpy()) < 0):
            raise ValueError(f"Camera {cam_serial} hardware timestamps go backwards")
        frames = frames.loc[~frames.camera_ns.duplicated(keep=False)]
        if frames.empty or frames.host_time.isna().any():
            raise ValueError(f"Camera {cam_serial} has no usable frames")
        frames = frames.assign(serial=np.asarray(
            restore_truncated_serials(frames.serial.tolist(), frames.frame_id.tolist()), dtype="int64"))
        return frames.loc[:, list(FRAME_COLUMNS)]

    def get_chunk_serial_list(self, cam_serial):
        """Return the list of chunk serial"""
        return self.get_camera_column("chunk_serial_data", cam_serial)

    def get_timestamps_list(self, cam_serial):
        return self.get_camera_column("timestamps", cam_serial)

    def get_frame_ids_list(self, cam_serial):
        return self.get_camera_column("frame_id", cam_serial)

    def fix_frame_id_overflow(self, frame_ids: List[int]) -> np.ndarray:
        """
        Reconstructs a list of frame IDs by correcting for rollover at 65535.

        When frame IDs reach 65535, they roll over to 0. This function detects
        such rollovers and reconstructs a monotonically increasing sequence by
        adding 65535 * rollover_count to each value after a rollover.

        Args:
            frame_ids (List[int]): A list of frame IDs with potential rollovers.

        Returns:
            np.ndarray: A corrected list of frame IDs as a NumPy array.

        Algorithm:
        - Initialize a rollover counter.
        - Iterate through the list; whenever a frame ID is less than the previous one,
        increment the counter.
        - Add 65535 * counter to each frame ID to correct for rollovers.
        """
        counter = 0
        counters = [0]
        for i in range(1, len(frame_ids)):
            if frame_ids[i - 1] > frame_ids[i]:
                counter += 1
            counters.append(counter)

        frame_ids = np.array(frame_ids)
        corrected_ids = frame_ids + 65535 * np.array(counters)
        return corrected_ids

    def get_min_max_chunk_serial(self):
        """
        Get the minimum and maximum chunk serial data fast.

        Assumption:
            - the serial data does not vary a lot among cameras

        Important:
            when we get the min and max, we can't use functions to interporlate data,
            which can potentially lead to matching with wrong jsons. Truncated serials
            are restored first (`restore_truncated_serials`): that only rebuilds the
            bytes the recorder cut off and never adds serials, and without it a stretch
            where the third serial byte is 0 would report a far too low minimum.

        Returns:
            tuple: (min_serial, max_serial), or (None, None) if no valid data is found.
        """
        if not self.dic or "chunk_serial_data" not in self.dic:
            return None, None

        min_chunk_serial = None
        max_chunk_serial = None

        for camera_serial in self.get_camera_serials():
            chunk_serial = self.get_chunk_serial_list(camera_serial)
            if not chunk_serial:
                continue
            frame_ids = (
                self.get_frame_ids_list(camera_serial) if "frame_id" in self.dic else None
            )
            chunk_serial_filtered = [
                i for i in restore_truncated_serials(chunk_serial, frame_ids) if i >= 128
            ]
            if not chunk_serial_filtered:
                continue
            min_chunk_serial = min(chunk_serial_filtered)
            max_chunk_serial = max(chunk_serial_filtered)
            if min_chunk_serial != 0 and max_chunk_serial != 0:
                break

        if not min_chunk_serial or not max_chunk_serial:
            return None, None

        return min_chunk_serial, max_chunk_serial
