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

Code references are to MultiCameraTracking at commit `d341df2`. Measurements come from clinic and NBU files recorded in late 2026.

### Per frame, shared by all cameras

**`real_times`**: the recording computer's system clock in UTC, read with `datetime.utcnow()` once per pass of the capture loop, just before the recorder asks the cameras for that pass's images (`capture_runner.py` line 60). The format is `"YYYY-MM-DD HH:MM:SS.mmm"`, cut (not rounded) to the millisecond. This is not when the cameras exposed the frame. If the pass's images are already waiting in the computer's receive buffer, they were taken before this time; if not, the recorder waits for them, so they are taken after it. Consecutive values were 31 to 37 ms apart (1st to 99th percentile, median 34 ms), except at the start of a recording: the first two values in the example are 8 ms apart. The file does not record how the computer's clock was set (for example by NTP).

### Per frame, one value per camera

**`timestamps`**: the time the camera stamped on the image, from the camera's own clock, in nanoseconds (`im_ref.GetTimeStamp()`).

- Before a recording, the recorder turns on IEEE 1588 (PTP) on every camera (`c.GevIEEE1588 = True` in `flir_recording_api.py`). The cameras then keep their clocks in step with one camera that acts as master. Within one row, the cameras' values were a median 5 to 8 µs apart and at most 18 µs apart.
- The clock is not reset when a recording starts and does not show a calendar date. Its values were 4.1 × 10^15 to 9.7 × 10^15 ns, which is 47 to 112 days.
- Which moment of the 15 ms exposure the stamp marks (start or end) has not been checked.
- Measured with this clock, frames were 33.85 to 33.98 ms apart, depending on the site.

**`frame_id`**: the number the camera gives each image it sends to the computer (`im_ref.GetFrameID()`, the GigE Vision block ID).

- It is 1 for the first image after the recorder starts acquisition, and goes up by 1 for each image. It continues across segment files.
- It is a 16-bit counter: after 65,535 it goes back to 1, about every 37 minutes at the current frame period ([category 4](../understanding-anomalies/discontinuity-in-json.md#4-frame_id-wraps-at-65535)).
- When a camera drops a frame, its `frame_id` skips that number ([category 3](../understanding-anomalies/discontinuity-in-json.md#3-dropped-frames)).
- All cameras start at 1 together and capture each frame together, so their `frame_id` values are equal unless one camera drops a frame.

**`frame_id_abs`**: the camera's own frame counter, sent with each image as chunk data (`chunk_data.GetFrameID()`; the camera config turns it on with `chunk_data: ['FrameID', 'SerialData']`).

- It goes up by 1 for each frame the camera captures, and does not count while the camera is not capturing. It is not reset when a recording starts. In one NBU stay, a camera's value went from 13,432,502 at the end of one recording to 13,432,504 at the start of the next, although 462 s had passed on its clock.
- Each camera has its own value, millions apart from the others'. It does not wrap.
- What resets it, for example a power cycle, has not been checked.

**`chunk_serial_data`**: the sync box's frame counter, as received by the camera.

- The sync box ([multimodal-sync-firmware](https://github.com/BCM-Neurosurgery/multimodal-sync-firmware), `arduino_EMU_camera_trigger_sync.ino`) repeats one step every 33,333 µs by its own timer. Each step raises its trigger output, sends the counter as 5 bytes on its serial ports, waits until the bytes are out, lowers the trigger, and adds 1 to the counter.
- The same counter goes out on the box's other serial ports: to the audio at 9600 baud, and in the EMU to the NSP.
- In the clinic camera config (`line0: 'ArduinoTrigger'`), each frame starts on that trigger's rising edge at the camera's Line 0. The camera receives the bytes on Line 3 at 115200 baud, 8N1 (`camera_control.py` lines 242–248) and sends them with the image as chunk data.
- The recorder rebuilds the counter from the 5 bytes, 7 bits each, first byte lowest (code below). In the data, the counter goes up by 1 per frame.
- `-1` means the camera's `ChunkSerialDataLength` was not 5 for that frame, or the camera's serial input was off (`line3` not `'SerialOn'`). Some values are too small because the bytes were cut off (see "Things to watch for").

**`serial_msg`**: the camera's `ChunkSerialData` exactly as PySpin returns it, a string, or `[]` when the length was not 5. The string ends at the first zero byte.

### Per camera, once per file

The recorder reads these from each camera once, when capture starts (`capture_runner.py` lines 36–42). It copies them into every frame record, and the `.json` takes them from the segment's last record.

**`serials`**: each camera's `DeviceSerialNumber`. The order of this list is the column order of every per-frame field.

**`exposure_times`**: the camera's `ExposureTime` in microseconds. The config asks for 15000; the camera sets 15002.0, its nearest supported value.

**`frame_rates_requested`**: the camera's `AcquisitionFrameRate` setting (29.995... where the config says 30). It is the camera's setting, not a measured rate; see `timestamps` for the measured frame period.

**`frame_rates_binning`**: `BinningHorizontal × 30`, computed by the recorder. It is not measured, and it is 30 whenever binning is 1.

### Once per file

**`camera_info`**: the `camera-info` section of the camera config, keyed by camera serial (for example `lens_info`).

**`meta_info`**: the `meta-info` section of the camera config: `system` and `location`.

**`camera_config_hash`**: the first 10 hex digits of the SHA-256 of the camera config, serialized as JSON with sorted keys (`get_config_hash` in `flir_recording_api.py`). Two files with the same hash were recorded with the same config.

**`software_version`, `git_commit`, `git_describe`**: the recorder version that wrote the file. A `git_describe` ending in `-dirty` means the recording computer's copy had uncommitted changes.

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

To match frames across cameras, use the row: all values in one row come from the same pass of the capture loop. To match video to the audio, or in the EMU to the NSP, use `chunk_serial_data`, the counter they all record. `frame_id` and `frame_id_abs` exist only in the video.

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

## How the recorder writes it

1. `capture_runner.py` reads one image from each camera per loop pass and builds one record per frame.
2. `write_metadata_queue` in `workers/metadata_workers.py` appends each record as one line of `<prefix>_<YYYYMMDD_HHMMSS>.metadata.jsonl`. Each line keeps that frame's camera serials.
3. When the segment ends, `finalize_legacy_json` reads the `.metadata.jsonl`, writes `<prefix>_<YYYYMMDD_HHMMSS>.json.tmp`, and renames it to `.json`, so a half-written `.json` never appears.

In the datalake folders we checked, only the `.json` was uploaded; the `.metadata.jsonl` files stayed on the recording computer.
