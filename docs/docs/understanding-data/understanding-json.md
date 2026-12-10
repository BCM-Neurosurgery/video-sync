# Understanding JSON

The FLIR recorder ([MultiCameraTracking](https://github.com/BCM-Neurosurgery/MultiCameraTracking)) writes one `.json` file per video segment, covering every camera in the recording. This page describes files from MultiCameraTracking `main` (commit `d341df2`), checked against clinic and NBU recordings from late 2026. Older recordings may lack some fields. [Anomalies in Camera JSON](../understanding-anomalies/discontinuity-in-json.md) covers what goes wrong inside these files and how often.

## Files

The recorder starts a new segment every `video_segment_len` frames (set in the camera config; 18,000 frames, about 10 minutes, in current recordings). Each segment produces one `.mp4` per camera and one `.json` for all cameras:

```
<prefix>_<YYYYMMDD_HHMMSS>.<camera serial>.mp4    one per camera
<prefix>_<YYYYMMDD_HHMMSS>.json                   all cameras
```

The time in the name is the recording computer's local time when the segment started.

## What a file looks like

The first two frames of a clinic segment with 3 cameras. The real file has 18,000 frames; the date and room name are replaced here.

```json
{
  "real_times": ["YYYY-MM-DD 19:18:31.286", "YYYY-MM-DD 19:18:31.294"],
  "timestamps": [[9687520157315728, 9687520157315648, 9687520157320224],
                 [9687520191283760, 9687520191283704, 9687520191279648]],
  "frame_id": [[1, 1, 1], [2, 2, 2]],
  "frame_id_abs": [[1683598, 1683920, 1684227], [1683599, 1683921, 1684228]],
  "chunk_serial_data": [[363405442, -1, -1], [363405443, 363405443, 363405443]],
  "serial_msg": [["\u0002A$-\u0001", [], []],
                 ["\u0003A$-\u0001", "\u0003A$-\u0001", "\u0003A$-\u0001"]],
  "serials": ["25160135", "25160144", "25290591"],
  "exposure_times": [15002.0, 15002.0, 15002.0],
  "frame_rates_requested": [29.995231957927967, 29.995231957927967, 29.995231957927967],
  "frame_rates_binning": [30, 30, 30],
  "camera_info": {"25160135": {"lens_info": "F1.4/6mm"},
                  "25160144": {"lens_info": "F1.4/6mm"},
                  "25290591": {"lens_info": "F1.4/6mm"}},
  "meta_info": {"system": "Mobile", "location": "<room>"},
  "camera_config_hash": "9a9476a9e1",
  "software_version": "0.0.0",
  "git_commit": "2bbb57e008",
  "git_describe": "2bbb57e-dirty"
}
```

Each per-frame field is a list with one row per frame. Each row has one value per camera, in the order of `serials`: column 0 is camera `25160135` in every per-frame field.

## Fields

| Field | One value per | What it holds |
|---|---|---|
| `real_times` | frame | UTC time on the recording computer when it handled the frame, `"YYYY-MM-DD HH:MM:SS.mmm"`. The steps are uneven (8 ms between the two frames above, which the cameras took 34 ms apart), so use it for coarse alignment only. |
| `timestamps` | frame and camera | The camera's clock when it took the frame, in nanoseconds. Each camera has its own clock. |
| `frame_id` | frame and camera | Frame number from the camera's image stream, counted from the start of the recording. It continues across segments and wraps from 65,535 back to 1 (about every 36 minutes). |
| `frame_id_abs` | frame and camera | The camera's own frame counter from the image chunk data. It counts from when the camera powered on, so every camera has a different value, and it does not wrap. |
| `chunk_serial_data` | frame and camera | The sync box's frame counter, decoded from the 5-byte serial message. `-1` if the camera got no serial message for that frame. |
| `serial_msg` | frame and camera | The raw serial message as a string, or `[]` if there was none. |
| `serials` | camera | Camera serial numbers. Sets the camera order of every per-camera list. |
| `exposure_times` | camera | Exposure time in microseconds. |
| `frame_rates_requested` | camera | Frame rate set on the camera. |
| `frame_rates_binning` | camera | Frame rate after binning. |
| `camera_info` | camera serial | Per-camera notes from the camera config, such as `lens_info`. |
| `meta_info` | file | `system` and `location` of the recording setup. |
| `camera_config_hash` | file | Hash of the camera config. |
| `software_version`, `git_commit`, `git_describe` | file | Version of the recorder that wrote the file. |

## Reading a file

```python
import json
import numpy as np

with open("<prefix>_<YYYYMMDD_HHMMSS>.json") as f:
    d = json.load(f)

serials = d["serials"]

# Every row should have one value per camera.
short = [i for i, row in enumerate(d["frame_id"]) if len(row) != len(serials)]
print("short rows:", len(short))

# With no short rows, each per-frame field becomes a (frames, cameras) array.
counter = np.array(d["chunk_serial_data"])

# Frames where a camera got no serial message.
for cam, col in zip(serials, counter.T):
    print(cam, "frames with -1:", int((col == -1).sum()))

# The sync counter should go up by 1 per frame.
col = counter[:, 0]
col = col[col != -1]
print("steps that are not +1:", int((np.diff(col) != 1).sum()))
```

On one NBU lounge segment with 8 cameras this prints 0 short rows, no `-1`, and 281 steps that are not +1. All 281 come from 268 rows whose serial was truncated (see "Things to watch for"): each of those values is the true counter cut off at its first zero byte.

## Frame IDs and the serial

To match frames across cameras, use the row: all values in one row come from the same pass of the capture loop. To match video to audio or to the NSP, use `chunk_serial_data`. The sync box sends that same counter to the audio and the NSP. `frame_id` and `frame_id_abs` stay inside the video.

The recorder fills all three in `multi_camera/acquisition/flir/capture_runner.py` ([lines 124–140](https://github.com/BCM-Neurosurgery/MultiCameraTracking/blob/d341df2/multi_camera/acquisition/flir/capture_runner.py#L124-L140)):

```python
chunk_data = im_ref.GetChunkData()
frame_id = im_ref.GetFrameID()            # -> frame_id
frame_id_abs = chunk_data.GetFrameID()    # -> frame_id_abs

serial_msg = []
frame_count = -1                          # stays -1 if no 5-byte message arrived
if recorder.gpio_settings["line3"] == "SerialOn":
    # We expect only 5 bytes to be sent.
    if camera.ChunkSerialDataLength == 5:
        chunk_serial_data = camera.ChunkSerialData
        serial_msg = chunk_serial_data
        split_chunk = [ord(ch) for ch in chunk_serial_data]

        # Reconstruct counter from chunk serial bytes.
        frame_count = 0
        for i, b in enumerate(split_chunk):
            frame_count |= (b & 0x7F) << (7 * i)
```

Each serial byte carries 7 bits of the counter, first byte lowest. The first frame's message above is the bytes 2, 65, 36, 45, 1:

```python
>>> msg = "\x02A$-\x01"
>>> sum((ord(ch) & 0x7F) << (7 * i) for i, ch in enumerate(msg))
363405442
```

## Things to watch for

**Truncated serials.** `ChunkSerialData` is a string, and it ends at the first zero byte, so every byte from that one on is lost. Whenever the counter's lowest byte is 0, which happens every 128 frames, the message is empty and `chunk_serial_data` is 0. In one NBU lounge segment, 268 of 18,000 rows were affected, on all 8 cameras at once. When only a later byte is 0, the message is shorter than 5 characters and the value comes out too small; when only the last byte is 0, the message looks shorter but the value is still right. video-sync restores these values with `restore_truncated_serials`; see [category 1](../understanding-anomalies/discontinuity-in-json.md#1-serial-truncated-at-its-first-zero-byte).

**`-1` in `chunk_serial_data`.** `ChunkSerialDataLength` was not 5 for that frame. It happens mostly on the first few frames of a segment, as in the example. The frame itself is fine, and its serial is its neighbour's ±1. A camera that is `-1` for a whole file was not receiving the serial.

**Rows shorter than `serials`.** When a camera times out or sends an incomplete image, the capture loop skips it for that frame:

```python
if im_ref.IsIncomplete():
    im_stat = im_ref.GetImageStatus()
    log.warning("%s: Image incomplete | %s", serial, PySpin.Image.GetImageStatusDescription(im_stat))
    continue
```

That row then has fewer values than there are cameras, and the `.json` does not say which camera is missing. This is rare ([category 9](../understanding-anomalies/discontinuity-in-json.md#9-rows-with-missing-camera-entries)), but check row lengths before reading columns by camera.

**Per-camera fields come from the last frame.** `serials`, `exposure_times` and the two frame-rate fields are copied from the segment's last frame when the `.json` is built ([`metadata_workers.py` lines 77–80](https://github.com/BCM-Neurosurgery/MultiCameraTracking/blob/d341df2/multi_camera/acquisition/flir/workers/metadata_workers.py#L77-L80)):

```python
json_data["serials"] = last_row["camera_serials"]
json_data["exposure_times"] = last_row["exposure_times"]
json_data["frame_rates_requested"] = last_row["frame_rates_requested"]
json_data["frame_rates_binning"] = last_row["frame_rates_binning"]
```

## How the recorder writes it

1. `capture_runner.py` reads one image from each camera per loop pass and builds one record per frame.
2. `write_metadata_queue` in `workers/metadata_workers.py` appends each record as one line of `<prefix>_<YYYYMMDD_HHMMSS>.metadata.jsonl`. Each line keeps that frame's camera serials.
3. When the segment ends, `finalize_legacy_json` reads the `.metadata.jsonl`, writes `<prefix>_<YYYYMMDD_HHMMSS>.json.tmp`, and renames it to `.json`, so a half-written `.json` never appears.

In the datalake folders we checked, only the `.json` was uploaded; the `.metadata.jsonl` files stayed on the recording computer.
