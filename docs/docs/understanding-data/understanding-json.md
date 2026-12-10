# Understanding JSON

The FLIR recorder (MultiCameraTracking) writes one `.json` file per video segment. It covers every camera in that recording. This page describes the files written by MultiCameraTracking `main` (v1.1.x), checked against clinic and NBU recordings from late 2026. Older recordings may differ.

## Files

A recording is split into segments of `video_segment_len` frames (from the camera config; 18000 frames, or 10 minutes at 30 fps, in current recordings). Each segment produces one `.mp4` per camera and one `.json` for all cameras:

```
<prefix>_<YYYYMMDD_HHMMSS>.<camera serial>.mp4    one per camera
<prefix>_<YYYYMMDD_HHMMSS>.json                   all cameras
```

The time in the name is local time on the recording computer when the segment started.

## Fields

Per-frame fields are lists with one entry per frame. Each entry is a list with one value per camera, in the same order as `serials`.

| Field | Shape | What it holds |
|---|---|---|
| `real_times` | per frame | UTC wall-clock time of the recording computer when the frame was grabbed, as `"YYYY-MM-DD HH:MM:SS.mmm"`. One value per frame, shared by all cameras. |
| `timestamps` | per frame, per camera | Camera clock time of the frame, in nanoseconds. Each camera has its own clock. |
| `frame_id` | per frame, per camera | Frame count since the recording started. Starts at 1 and keeps counting across segments (1–18000 in the first file, 18001–36000 in the next). |
| `frame_id_abs` | per frame, per camera | The camera's own frame counter, from the image chunk data. It runs from when the camera was powered on, so every camera has a different value. |
| `chunk_serial_data` | per frame, per camera | Frame ID from the sync box, decoded from the 5-byte serial message (see below). `-1` if that camera got no serial message for that frame. |
| `serial_msg` | per frame, per camera | The raw serial message as a string, or `[]` if there was none. |
| `serials` | per camera | Camera serial numbers. This sets the camera order of every per-camera list. |
| `exposure_times` | per camera | Exposure time in microseconds. |
| `frame_rates_requested` | per camera | Frame rate set on the camera. |
| `frame_rates_binning` | per camera | Frame rate after binning (30 in current recordings). |
| `camera_info` | dict by camera serial | Per-camera notes from the config, for example `lens_info`. |
| `meta_info` | dict | `system` and `location` of the recording setup. |
| `camera_config_hash` | string | Hash of the camera config used. |
| `software_version`, `git_commit`, `git_describe` | string | Recorder version that wrote the file. |

`serials`, `exposure_times` and the two frame-rate fields are stored once per file, taken from the segment's last frame.

## Frame IDs and the serial

`frame_id` comes from the recorder and `frame_id_abs` from each camera, so neither is shared with anything outside the video. To match frames across cameras, use the row index: all cameras in a row were read in the same pass of the capture loop. To match video to audio or to the NSP, use `chunk_serial_data`, the same counter the sync box sends to the audio and the NSP.

`chunk_serial_data` is rebuilt from the 5 serial bytes. Each byte carries 7 bits, first byte lowest:

```python
frame_count = 0
for i, b in enumerate(split_chunk):
    frame_count |= (b & 0x7F) << (7 * i)
```

## Things to watch for

- `-1` in `chunk_serial_data` means the camera did not receive a 5-byte serial message for that frame. In the late-2026 files we checked, this happened only on the first frame after recording started. A camera that is `-1` for a whole file was not receiving the serial.
- `serial_msg` can look shorter than 5 characters. When the last byte is 0, it does not show in the string.
- If a camera times out or returns an incomplete image, the recorder leaves it out of that frame. That row's lists are then shorter than `serials`, and the `.json` does not say which camera is missing. Check row lengths before indexing by camera.

## How the recorder writes it

Code is in MultiCameraTracking under `multi_camera/acquisition/flir/`.

1. `capture_runner.py` reads one image from each camera per loop pass and collects the fields above into one record per frame.
2. `workers/metadata_workers.py` (`write_metadata_queue`) appends each record as one line to `<prefix>_<YYYYMMDD_HHMMSS>.metadata.jsonl`. Each line also keeps that frame's camera serials.
3. When a segment ends, `finalize_legacy_json` reads the `.metadata.jsonl` and writes the `.json`. It writes to a temporary file first, then renames it, so a half-written `.json` never appears.

In the datalake folders we checked, only the `.json` was uploaded; the `.metadata.jsonl` files stayed on the recording computer.
