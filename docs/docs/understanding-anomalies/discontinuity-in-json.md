## **Discontinuity of Serial**

### **The Problem**

`chunk_serial_data` in the JSON should go up by one for every serial the sync box sends. In practice four patterns break this:

- **Type I**: a single serial is 0, between two normal serials.
- **Type II**: the serial drops to 0, counts 1, 2, ... 127, 0, then returns to the normal stream.
- **Type III**: consecutive serials differ by more than 1 (skipped values).
- **Type IV**: the serial is `-1` (not read).

Type I and Type II have one cause, explained below, which also produces a third, longer pattern that was not described before. Type III and Type IV are different and are covered at the end.

---

### **Cause: serials cut at their first zero byte**

The sync box sends each serial as 5 bytes of 7 bits, least significant byte first. The recorder reads them like this:

```python
frame_count = -1
if self.gpio_settings['line3'] == 'SerialOn':
    # We expect only 5 bytes to be sent
    if c.ChunkSerialDataLength == 5:
        chunk_serial_data = c.ChunkSerialData
        serial_msg = chunk_serial_data
        split_chunk = [ord(c) for c in chunk_serial_data]

        # Reconstruct the current count from the chunk serial data
        frame_count = 0
        for i, b in enumerate(split_chunk):
            frame_count |= (b & 0x7F) << (7 * i)

frame_metadata["chunk_serial_data"].append(frame_count)
```

`c.ChunkSerialData` comes back as a string. A C string ends at its first byte that is 0, so the bytes from the lowest zero byte upward are lost, and `frame_count` is built only from the bytes below it.

The same rule in decimal digits, reading from the right and stopping at the first 0:

| True number | Read from the right | Stored |
| ---: | --- | ---: |
| 3,152 | 2, 5, 1, 3 (no 0) | 3,152 |
| 3,052 | 2, 5, then 0: stop | 52 |
| 3,005 | 5, then 0: stop | 5 |
| 3,050 | 0: stop at once | 0 |

With 7-bit bytes, each "digit" runs from 0 to 127. Where the lowest zero byte is decides what the JSON shows:

| Lowest zero byte | Stored value | How often | Lasts | Known as |
| --- | --- | --- | --- | --- |
| byte 1 (lowest) | 0 | every 128 serials | 1 serial | Type I |
| byte 2 | 1 ... 127 | every 16,384 serials | 128 serials | Type II |
| byte 3 | 0 ... 16,383 | every 2,097,152 serials (about 19.4 h at 30 Hz) | 16,384 serials (about 9 min at 30 Hz) | not described before |

The frames themselves are fine; only their serial was stored wrongly.

---

### **Examples**

Bytes are written from the highest to the lowest, `[byte 4, byte 3, byte 2, byte 1]`. The examples below are consecutive frames of one camera recorded at 30 Hz.

#### **Lowest byte is 0 (Type I)**

| Frame | True serial | Bytes | Stored |
| ---: | ---: | --- | ---: |
| 79 | 19,398,015 | [9, 31, 122, 127] | 19,398,015 |
| 80 | 19,398,016 | [9, 31, 123, **0**] | **0** |
| 81 | 19,398,017 | [9, 31, 123, 1] | 19,398,017 |

The same pattern in an example file, where 20,323,584 = [9, 88, 58, **0**] was stored as 0:

[YFC_20240719_091054.json](discontinuity-in-json/YFC_20240719_091054.json)

```json
"chunk_serial_data": [
        20323583,
        20323583,
        20323583,
        20323583,
        20323583
    ], 
    [
        0,
        0,
        0,
        0,
        0
    ],
    [
        20323585,
        20323585,
        20323585,
        20323585,
        20323585
    ],
```

#### **Second byte is 0 (Type II)**

| Frame | True serial | Bytes | Stored |
| ---: | ---: | --- | ---: |
| 719 | 19,398,655 | [9, 31, 127, 127] | 19,398,655 |
| 720 | 19,398,656 | [9, 32, **0**, **0**] | **0** |
| 721 | 19,398,657 | [9, 32, **0**, 1] | **1** |
| ... | ... | ... | ... |
| 847 | 19,398,783 | [9, 32, **0**, 127] | **127** |
| 848 | 19,398,784 | [9, 32, 1, **0**] | **0** |
| 849 | 19,398,785 | [9, 32, 1, 1] | 19,398,785 |

While the second byte is 0, only the lowest byte survives, so 128 frames read 0, 1, ... 127. In the example files below, 20,332,544 = [9, 89, 0, 0] starts the same run. In the slower camera of the last two files the serial advances about 5 per frame, so the run reads 1, 6, 11, ...: 5,537,792 = [2, 82, 0, 0] starts it.

[YFC_20240719_091054.json](discontinuity-in-json/YFC_20240719_091054.json)

```json
"chunk_serial_data": [
        20332543,
        20332543,
        20332543,
        20332543,
        20332543
    ],
    [
        0,
        0,
        0,
        0,
        0
    ],
    [
        1,
        1,
        1,
        1,
        1
    ],
    ...
    [
        127,
        127,
        127,
        127,
        127
    ],
    [
        0,
        0,
        0,
        0,
        0
    ],
    [
        20332673,
        20332673,
        20332673,
        20332673,
        20332673
    ],
```

[utsw_TRD011_day_3_20240718_095846.json](discontinuity-in-json/utsw_TRD011_day_3_20240718_095846.json)

```json
"chunk_serial_data": 
        [
            5537789
        ],
        [
            1
        ],
        [
            6
        ],
        [
            11
        ],
        [
            16
        ],
        [
            21
        ],
        [
            25
        ],
        [
            33
        ],
        [
            38
        ],
        [
            42
        ],
        [
            47
        ],
        [
            51
        ],
        [
            59
        ],
        [
            63
        ],
        [
            67
        ],
        [
            72
        ],
        [
            76
        ],
        [
            81
        ],
        [
            86
        ],
        [
            93
        ],
        [
            98
        ],
        [
            103
        ],
        [
            108
        ],
        [
            113
        ],
        [
            118
        ],
        [
            122
        ],
        [
            127
        ],
        [
            5537923
        ],
```

[utsw_TRD011_day_3_20240718_180417.json](discontinuity-in-json/utsw_TRD011_day_3_20240718_180417.json)

```json
"chunk_serial_data": 
        [
            6422523
        ],
        [
            1
        ],
        [
            10
        ],
        [
            18
        ],
        [
            26
        ],
        [
            32
        ],
        [
            43
        ],
        [
            50
        ],
        [
            54
        ],
        [
            63
        ],
        [
            70
        ],
        [
            79
        ],
        [
            86
        ],
        [
            94
        ],
        [
            101
        ],
        [
            109
        ],
        [
            120
        ],
        [
            125
        ],
        [
            6422659
        ],
```

#### **Third byte is 0 (new)**

| Frame | True serial | Bytes | Stored |
| ---: | ---: | --- | ---: |
| 7,583 | 20,971,519 | [9, 127, 127, 127] | 20,971,519 |
| 7,584 | 20,971,520 | [10, **0**, **0**, **0**] | **0** |
| ... | ... | ... | ... |
| 7,711 | 20,971,647 | [10, **0**, **0**, 127] | **127** |
| 7,712 | 20,971,648 | [10, **0**, 1, **0**] | **0** |
| 7,713 | 20,971,649 | [10, **0**, 1, 1] | **129** (= 1 × 128 + 1) |
| 7,714 | 20,971,650 | [10, **0**, 1, 2] | **130** |
| ... | ... | ... | ... |
| | 20,987,903 | [10, **0**, 127, 127] | **16,383** |
| | 20,987,904 | [10, 1, **0**, **0**] | **0** |

While the third byte is 0, only the two lowest bytes survive, for 16,384 serials. The stored values (128 to 16,383 apart from the Type I and Type II patterns inside) look like ordinary serials, so the old handling kept them, and none of these frames matched the NEV. A 10-minute segment that falls in this stretch loses up to 9 minutes of sync.

---

### **Other Discontinuities**

These are not caused by truncation and are handled separately.

#### **Type III Discontinuity**  
[YFB_20240504_052717.json](discontinuity-in-json/YFB_20240504_052717.json)

```json
"chunk_serial_data": [
        30133802,
        30133802,
        30133803,
        30133803,
        30133803
    ],
    [
        30133804,
        30133804,
        30133804,
        30133804,
        30133804
    ],
```

#### **Type IV Discontinuity**  
[YFC_20240719_091054.json](discontinuity-in-json/YFC_20240719_091054.json)

```json
"chunk_serial_data": [
        20323571,
        20323571,
        -1,
        -1,
        -1
    ],
    [
        20323572,
        20323572,
        20323572,
        20323572,
        20323572
    ],
```

> When `chunk_serial_data == -1`, it was set by the recorder because `ChunkSerialDataLength` was not 5 (see the code above).

The number of entries in `chunk_serial_data` still matches the length of the recording, so none of these patterns means a frame is missing from the video:

```python
>>> with open(json_path, "r") as f:
>>>     json_dic = json.load(f)
>>> len(json_dic["chunk_serial_data"])
36000
```

---

### **How video-sync Handles It**

`Videojson.get_camera_df()` calls `pyvideosync.fixanomaly.restore_truncated_serials()` on each camera's serials:

1. A serial is complete when it has as many 7-bit bytes as the longest serial in the segment. A shorter one was cut.
2. Each cut value is replaced by the serial that lies between its neighbouring serials and, cut at its first zero byte, gives exactly the stored value (`truncate_at_first_zero_byte()`). When several fit, the one closest to a straight line between the neighbours is used. No frame rate is assumed.
3. Values that this cannot explain are treated like `-1`.

What remains are real skips (Type III) and unread serials (Type IV). `interpolate_stream()` lists every serial from the first to the last one and gives those without a frame `mp4_frame_idx = -1`.

On one patient's 392 synced segments (3,136 camera recordings, 56.4 million frames), this raised the frames matched to the NEV from 98.0% to 99.5%. Rows without a video frame fell from 1,348,522 to 47, and no frame that was already matched changed its NEV timestamp.

A fix at the source would be to read the 5 serial bytes as raw bytes instead of as a string in the recorder.

---

### **Download Example Data**

- [2024-07-19_09:10:54_chunk_discontinuities.json](discontinuity-in-json/2024-07-19_09:10:54_chunk_discontinuities.json)
- [YFC_20240719_091054.json](discontinuity-in-json/YFC_20240719_091054.json)
- [Jupyter Notebook to Reproduce Results](notebooks/json_discontinuities.ipynb)

## **Discontinuity of Frame ID**

### **The Problem**

In some cases, the JSON metadata file shows frame counters that jump unexpectedly. However, the **total frame count** remains consistent across multiple verification methods, suggesting that frames are **not actually lost**, but rather the frame ID counter has anomalies.

---

### **Examples**

#### **Type III Discontinuity**  
[`YFB_20240504_052717.json`](discontinuity-in-json/YFB_20240504_052717.json)

```json
{
  "frames": [
    [19393, 19393, 19392, 19393, 19392],
    [19400, 19400, 19399, 19400, 19399]
  ]
}
```

In this case, the frame IDs jump from `19392 → 19399`, indicating a possible counter skip.

#### **Special Discontinuity (Overflow)**  
[`YFB_20240504_052717.json`](discontinuity-in-json/YFB_20240504_052717.json)

```json
[
    65534, 65534, 65535, 65535, 65535
],
[
    65535, 65535, 1, 1, 1
],
[
    1, 1, 2, 2, 2
],
[
    2, 2, 3, 3, 3
]
```

This suggests a **16-bit counter overflow** where the frame ID resets after reaching `65535`.

---

### **Observations**

Even when frame IDs show discontinuities:

```python
>>> len(yfb_json["frame_id"])
18000
```

The count still returns `18000` frames, indicating **no data loss**.

Verifying the video file with `ffmpeg` confirms the full frame count:

```python
import subprocess

def count_frames_ffmpeg(video_path: str) -> int:
    cmd = [
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-count_packets", "-show_entries", "stream=nb_read_packets",
        "-of", "csv=p=0", video_path
    ]
    result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    return int(result.stdout.strip())
```

Alternatively, with OpenCV:

```python
self.frame_count = int(self.capture.get(cv2.CAP_PROP_FRAME_COUNT))
```

Both methods confirm the actual number of frames rendered in the MP4 file matches expectations.

---

### **Conclusion**

The irregularities in `frame_id` (such as jumps or resets) are best understood as **counter inconsistencies**, not actual frame drops.

- **Total frame count is preserved** in both metadata and video.
- **Frame ID jumps** (e.g., `19392 → 19399`) or overflows (e.g., `65535 → 1`) are internal to the acquisition system or serialization process.
- This issue is a **metadata anomaly**, not a data loss or sync error.

These anomalies **do not affect** the video content and can be corrected or ignored during post-processing.

---

### **Download Reference JSON File**

- [`YFB_20240505_133351.json`](discontinuity-in-json/YFB_20240505_133351.json)
