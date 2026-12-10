# Understanding JSON

The FLIR recorder ([MultiCameraTracking](https://github.com/BCM-Neurosurgery/MultiCameraTracking)) writes one `.json` per video segment, covering every camera. This page describes MultiCameraTracking `main` at commit `d341df2`; the measurements come from clinic and NBU files recorded in late 2026. [Anomalies in Camera JSON](../understanding-anomalies/discontinuity-in-json.md) lists what goes wrong inside these files and how often.

## Files

The recorder starts a new segment every `video_segment_len` frames (18,000 in current configs, about 10 minutes). Each segment has one `.mp4` per camera and one `.json` for all cameras:

```
<prefix>_<YYYYMMDD_HHMMSS>.<camera serial>.mp4    one per camera
<prefix>_<YYYYMMDD_HHMMSS>.json                   all cameras
```

The time in the name is the recording computer's local time when the segment started.

## What a file looks like

The first two frames of a clinic segment with 3 cameras (date and room replaced):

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

Per-frame fields have one row per frame and one column per camera, in the order of `serials`.

## Fields

| Field | Shape | Definition |
|---|---|---|
| `real_times` | frame | Recording computer's UTC clock, read once per capture-loop pass before that pass's images are fetched. Milliseconds, truncated. Not the exposure time. |
| `timestamps` | frame × camera | Camera clock in ns when the camera stamped the image. The cameras' clocks are PTP-synced to each other; the clock does not reset at recording start and is not a calendar time. |
| `frame_id` | frame × camera | Image number the camera sends with each image (GigE Vision block ID). 1 at acquisition start, +1 per image, continues across segments, wraps 65,535 → 1. |
| `frame_id_abs` | frame × camera | The camera's internal count of frames captured (chunk `FrameID`). Not reset at recording start, different on every camera, does not wrap. |
| `chunk_serial_data` | frame × camera | Sync box counter received on the camera's serial input, decoded from 5 bytes. The audio (and the NSP in the EMU) gets the same counter. `-1` if no 5-byte message arrived. |
| `serial_msg` | frame × camera | The received bytes as a string (`ChunkSerialData`), cut at the first zero byte. `[]` if none arrived. |
| `serials` | camera | Camera serial numbers. Their order is the column order of every per-frame field. |
| `exposure_times` | camera | `ExposureTime` in µs, read once at capture start. |
| `frame_rates_requested` | camera | `AcquisitionFrameRate` setting, read once at capture start. Not a measured rate. |
| `frame_rates_binning` | camera | `BinningHorizontal × 30`, computed by the recorder. Not a measured rate. |
| `camera_info` | file | `camera-info` section of the camera config, keyed by camera serial. |
| `meta_info` | file | `meta-info` section of the camera config (`system`, `location`). |
| `camera_config_hash` | file | First 10 hex digits of the SHA-256 of the camera config (as JSON, sorted keys). Same hash, same config. |
| `software_version`, `git_commit`, `git_describe` | file | Recorder version. `-dirty` means uncommitted changes on the recording computer. |

The recorder copies the four per-camera fields into every frame record, and the `.json` keeps the last one.

## `real_times`

```python
# multi_camera/acquisition/flir/capture_runner.py
while ...:                                                               # one pass = one frame
    real_time = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]  # line 60
    ...
    for camera in recorder.cams:
        im_ref = get_image_with_timeout(camera, image_timeout_ms)        # line 91
```

The clock is read before the images are fetched. An image already waiting in the receive buffer was taken before `real_times`; otherwise the recorder waits for it, and it is taken after. Consecutive values are 31–37 ms apart (1st–99th percentile, median 34 ms) while frames are 33.9 ms apart, so use `real_times` for coarse alignment only.

## `timestamps`

```python
# multi_camera/acquisition/flir_recording_api.py, before recording
for c in self.cams:
    c.GevIEEE1588 = True            # PTP: cameras follow one master camera's clock

# capture_runner.py, per image
timestamp = im_ref.GetTimeStamp()   # ns on that clock
```

| Measured in late-2026 files | Value |
|---|---|
| Spread across cameras within one row | median 5–8 µs, max 18 µs |
| Frame period (median, per site) | 33.85–33.98 ms |
| Clock values | 4.1 × 10¹⁵ to 9.7 × 10¹⁵ ns (47 to 112 days) |

## `frame_id` and `frame_id_abs`

```python
# capture_runner.py lines 124–126
chunk_data = im_ref.GetChunkData()
frame_id = im_ref.GetFrameID()            # number the camera sends with the image
frame_id_abs = chunk_data.GetFrameID()    # camera's internal frame count (chunk FrameID)
```

Two examples, each from one camera:

| | `frame_id` | `frame_id_abs` |
|---|---|---|
| Clinic, last frame of segment 1 | 18,000 | 1,701,597 |
| Clinic, first frame of segment 2 | 18,001 | 1,701,598 |
| NBU, last frame of a recording | | 13,432,502 |
| NBU, first frame of the next recording, 462 s later | 1 | 13,432,504 |

`frame_id` restarts at 1 with each recording and wraps after 65,535, about every 37 minutes ([category 4](../understanding-anomalies/discontinuity-in-json.md#4-frame_id-wraps-at-65535)). `frame_id_abs` counts only frames the camera captures, so it moved by 2 over 462 s of idle time. Both skip a frame the camera dropped ([category 3](../understanding-anomalies/discontinuity-in-json.md#3-dropped-frames)).

## `chunk_serial_data`

The sync box ([multimodal-sync-firmware](https://github.com/BCM-Neurosurgery/multimodal-sync-firmware), `arduino_EMU_camera_trigger_sync.ino`, condensed) runs this every 33,333 µs on its own timer:

```cpp
digitalWrite(trigger_pin, HIGH);   // rising edge starts the frame (clinic config: line0 'ArduinoTrigger')
Serial1.write(bytesToSend, 5);     // counter as 5 bytes of 7 bits; Serial1 = audio, 9600 baud
Serial2.write(bytesToSend, 5);     // 115200 baud
Serial3.write(bytesToSend, 5);     // 115200 baud
Serial1.flush(); Serial2.flush(); Serial3.flush();   // wait until sent
digitalWrite(trigger_pin, LOW);
count++;
```

The camera reads the bytes on Line 3 at 115200 baud and sends them with the image. The recorder rebuilds the counter (`capture_runner.py` lines 129–140, condensed):

```python
frame_count = -1                                  # stays -1 unless 5 bytes arrived
if recorder.gpio_settings["line3"] == "SerialOn":
    if camera.ChunkSerialDataLength == 5:
        split_chunk = [ord(ch) for ch in camera.ChunkSerialData]
        frame_count = 0
        for i, b in enumerate(split_chunk):
            frame_count |= (b & 0x7F) << (7 * i)  # 7 bits per byte, first byte lowest
```

The first frame of the example, worked through:

```python
>>> msg = "\x02A$-\x01"   # bytes 2, 65, 36, 45, 1
>>> sum((ord(ch) & 0x7F) << (7 * i) for i, ch in enumerate(msg))
363405442
```

## Things to watch for

**Truncated serials.** `ChunkSerialData` is a string that ends at the first zero byte, so the bytes after it are lost. When the counter's lowest byte is 0 (every 128 frames) the value is 0; when a later byte is 0 the value is too small. In one NBU lounge segment, 268 of 18,000 rows were affected on all 8 cameras, and each value equalled the true counter cut at its first zero byte. video-sync restores them with `restore_truncated_serials` ([category 1](../understanding-anomalies/discontinuity-in-json.md#1-serial-truncated-at-its-first-zero-byte)).

**`-1`.** Mostly in the first few frames of a segment. The frame is fine; its serial is a neighbour's ±1. A camera at `-1` for a whole file was not receiving the serial.

**Short rows.** A camera that times out or returns an incomplete image is skipped for that frame (`continue` in the capture loop). The row then has fewer values than `serials`, and nothing says which camera is missing ([category 9](../understanding-anomalies/discontinuity-in-json.md#9-rows-with-missing-camera-entries)). Check row lengths before reading columns by camera.

## How the recorder writes it

Each capture-loop pass puts one record on a queue (`capture_runner.py` line 179):

```python
put_metadata_or_fail(recorder.json_queue, frame_metadata, ...)
```

A writer thread appends each record as one line of `<prefix>_<YYYYMMDD_HHMMSS>.metadata.jsonl`. When the segment's file name changes, it queues the finished segment for conversion (`workers/metadata_workers.py`, `write_metadata_queue`, condensed):

```python
frame = json_queue.get(timeout=1.0)                                       # line 155
if current_filename != base_filename:                                     # new segment
    repo.enqueue_job(base_filename=current_filename, ...)                 # line 169: finish the old one
    out = open(current_filename + ".metadata.jsonl", "a", buffering=1)    # line 176
out.write(json.dumps(record))                                             # line 180
out.write("\n")
```

A second thread turns each finished `.metadata.jsonl` into the `.json` (`finalize_legacy_json`, condensed):

```python
journal_file = base_filename + ".metadata.jsonl"                          # line 27
json_file = base_filename + ".json"
tmp_file = json_file + ".tmp"
for line in handle:                                                       # line 53: one line per frame
    row = json.loads(line)
    json_data["real_times"].append(row["real_times"])
    ...
json_data["serials"] = last_row["camera_serials"]                         # line 77: per-camera fields
...                                                                       #   come from the last frame
with open(tmp_file, "w") as handle:                                       # line 82
    json.dump(json_data, handle)
os.replace(tmp_file, json_file)                                           # line 88: no half-written .json
```

In the datalake folders checked, only the `.json` was uploaded; the `.metadata.jsonl` stayed on the recording computer.
