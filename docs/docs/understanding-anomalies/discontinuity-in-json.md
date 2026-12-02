# Anomalies in Camera JSON Files

Each recorder segment (about 10 minutes) has one JSON file. For every frame and every camera it stores:

| Field | What it is | Healthy step between two frames |
| --- | --- | --- |
| `chunk_serial_data` | The sync serial the sync box sent with the frame; the same serial is recorded in the NEV | +1 |
| `frame_id` | The camera's own frame counter | +1 |
| `frame_id_abs` | The same counter without wrapping | +1 |
| `timestamps` | The camera's hardware clock, in nanoseconds | one frame period, about 33.37 ms |
| `real_times` | The recorder computer's clock when it handled the frame | about 33 ms, with jitter |

This page lists every way these fields break, what causes it, and what can be done about it. It is based on a survey of 30 patients: 2,998 segments, 393 million pairs of consecutive frames. In 99.985% of frame pairs, after undoing the truncation described in category 1, the serial, `frame_id` and hardware timestamp all advance by exactly one frame.

## Summary

| # | Category | How common | Is the frame in the MP4? | Can it be fixed? | video-sync |
| --- | --- | --- | --- | --- | --- |
| 1 | [Serial truncated at its first zero byte](#1-serial-truncated-at-its-first-zero-byte) | 2.2% of frames, every patient | yes | yes | restored by `restore_truncated_serials` |
| 2 | [Serial not read (-1)](#2-serial-not-read-1) | 261 frames, mostly the first frames of a segment | yes | yes, from the neighbouring serials | frame left out |
| 3 | [Dropped frames](#3-dropped-frames) | about 50,000 gaps, 99% in two patients | no | nothing to fix | serials without a frame get `mp4_frame_idx = -1` |
| 4 | [`frame_id` wraps at 65,535](#4-frame_id-wraps-at-65535) | every 65,535 frames, every patient | yes | use `frame_id_abs` | `frame_id` not used for sync |
| 5 | [Wrong hardware timestamp](#5-wrong-hardware-timestamp) | about 50 frames set to 0, about 10 shifted stretches | yes | yes, by interpolation | not used by serial sync |
| 6 | [Frame written out of order](#6-frame-written-out-of-order) | 1 case | yes | not needed for serial sync | each frame keeps its own serial |
| 7 | [Corrupted frame metadata](#7-corrupted-frame-metadata) | 1 case | yes | not needed for serial sync | serial is intact |

Formerly used names: Type I and Type II are category 1, Type III is category 3, Type IV is category 2, and the frame ID overflow is category 4.

The recorder computer time (`real_times`) has its own limits, described [at the end](#recorder-computer-time-real_times), along with [file-level observations](#file-level-observations).

---

## 1. Serial truncated at its first zero byte

### What it looks like

The serial suddenly becomes a small number for one frame or for a run of frames, while `frame_id` and the hardware timestamp continue normally.

### Cause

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

`c.ChunkSerialData` comes back as a string. A C string ends at its first byte that is 0, so the bytes from the lowest zero byte upward are lost and `frame_count` is built only from the bytes below it.

The same rule in decimal digits, reading from the right and stopping at the first 0:

| True number | Read from the right | Stored |
| ---: | --- | ---: |
| 3,152 | 2, 5, 1, 3 (no 0) | 3,152 |
| 3,052 | 2, 5, then 0: stop | 52 |
| 3,005 | 5, then 0: stop | 5 |
| 3,050 | 0: stop at once | 0 |

With 7-bit bytes each "digit" runs from 0 to 127. Which byte is the lowest zero decides what the JSON shows:

| Lowest zero byte | Stored value | How often | Lasts | Share of frames |
| --- | --- | --- | --- | ---: |
| byte 1 (lowest) | 0 | every 128 serials | 1 frame | 0.78% |
| byte 2 | 1 ... 127 | every 16,384 serials | 128 frames | 0.77% |
| byte 3 | 0 ... 16,383 | every 2,097,152 serials (about 19.4 h) | 16,384 frames (about 9 min) | 0.67% |

### Examples

Bytes are written from the highest to the lowest, `[byte 4, byte 3, byte 2, byte 1]`. Each table shows consecutive frames of one camera.

**Lowest byte is 0** (formerly Type I):

| Frame | True serial | Bytes | Stored |
| ---: | ---: | --- | ---: |
| 79 | 19,398,015 | [9, 31, 122, 127] | 19,398,015 |
| 80 | 19,398,016 | [9, 31, 123, **0**] | **0** |
| 81 | 19,398,017 | [9, 31, 123, 1] | 19,398,017 |

**Second byte is 0** (formerly Type II):

| Frame | True serial | Bytes | Stored |
| ---: | ---: | --- | ---: |
| 719 | 19,398,655 | [9, 31, 127, 127] | 19,398,655 |
| 720 | 19,398,656 | [9, 32, **0**, **0**] | **0** |
| 721 | 19,398,657 | [9, 32, **0**, 1] | **1** |
| ... | ... | ... | ... |
| 847 | 19,398,783 | [9, 32, **0**, 127] | **127** |
| 848 | 19,398,784 | [9, 32, 1, **0**] | **0** |
| 849 | 19,398,785 | [9, 32, 1, 1] | 19,398,785 |

A camera running slower than the sync box shows the same run with gaps, for example 1, 6, 11, 16, ... after 5,537,792 = [2, 82, 0, 0].

**Third byte is 0** (not described before):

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

Values from 128 to 16,383 look like ordinary serials, so before the fix they were matched against the NEV, found nothing, and a segment in this stretch lost up to 9 minutes of sync.

### Fix

`Videojson.get_camera_df()` calls `pyvideosync.fixanomaly.restore_truncated_serials()`:

1. A serial is complete when it has as many 7-bit bytes as the longest serial in the segment; a shorter one was cut.
2. Each cut value is replaced by the serial that lies between its neighbouring serials and, cut at its first zero byte (`truncate_at_first_zero_byte()`), gives exactly the stored value. When several fit, the one closest to a straight line between the neighbours is used. No frame rate is assumed.
3. A value this cannot explain is treated like `-1`. In the survey, every short value was explained.

On one patient's 392 synced segments this raised the frames matched to the NEV from 98.0% to 99.5%, and no frame that was already matched changed its NEV timestamp.

A fix at the source would be to read the 5 serial bytes as raw bytes instead of as a string in the recorder.

---

## 2. Serial not read (-1)

### What it looks like

The serial is `-1`. `frame_id` and the hardware timestamp continue normally.

| Frame | `chunk_serial_data` | `frame_id` | `timestamps` (ns) |
| ---: | ---: | ---: | ---: |
| 0 | **-1** | 1 | 950,696,078,449,232 |
| 1 | 28,482,773 | 2 | 950,696,111,823,680 |
| 2 | **-1** | 3 | 950,696,145,198,216 |
| 3 | 28,482,775 | 4 | 950,696,178,590,664 |
| 4 | 28,482,776 | 5 | 950,696,211,956,080 |

### Cause

The recorder writes `-1` when `ChunkSerialDataLength` is not 5 (see the code in category 1). 261 frames in the survey, in 28 of 30 patients; 234 of them (90%) are in the first three frames of a segment, the rest scattered.

### Fix

The frame is fine and its neighbours are complete, so its serial is the neighbouring serial ±1 (28,482,772 and 28,482,774 above). video-sync does not do this yet; the frame is left out of the sync.

---

## 3. Dropped frames

### What it looks like

The serial, `frame_id` and hardware timestamp all jump by the same number of frames:

| Missing frames | `chunk_serial_data` | `frame_id` | Timestamp step |
| ---: | --- | --- | ---: |
| 1 | 30,133,802 → 30,133,804 | 12,656 → 12,658 | 66.77 ms (2 frames) |
| 6 | 33,879,636 → 33,879,643 | 45,325 → 45,332 | 233.66 ms (7 frames) |
| 49 | 25,915,209 → 25,915,259 | 20,666 → 20,716 | 1,668.83 ms (50 frames) |

### Cause

The camera did not deliver these frames. Because its own frame counter and clock skip together with the serial, this is not a serial error: the frames do not exist in the JSON or in the MP4.

About 50,000 such gaps were found, mostly of one frame. Two patients account for 99% of them (86% and 13%); ten others have between 1 and 212.

### Fix

Nothing to restore. `interpolate_stream()` lists the skipped serials with `mp4_frame_idx = -1`, so a NEV serial without a video frame is visible as such.

---

## 4. `frame_id` wraps at 65,535

### What it looks like

| `frame_id` | 65,534 | 65,535 | **1** | 2 | 3 |
| --- | ---: | ---: | ---: | ---: | ---: |
| `frame_id_abs` | 13,837,244 | 13,837,245 | 13,837,246 | 13,837,247 | 13,837,248 |

The serial and hardware timestamp continue normally.

### Cause

`frame_id` is a 16-bit counter; after 65,535 it starts again at 1 (0 is skipped). This happens every 65,535 frames, about every 36 minutes, in every patient.

### Fix

Use `frame_id_abs`, which does not wrap. Sync does not use `frame_id`.

---

## 5. Wrong hardware timestamp

### What it looks like

Either a single frame's timestamp is 0:

| Frame | `chunk_serial_data` | `frame_id` | `timestamps` (ns) |
| ---: | ---: | ---: | ---: |
| 9,704 | 20,704,147 | 35,564 | 691,057,895,369,208 |
| 9,705 | 20,704,148 | 35,565 | 691,057,928,752,688 |
| 9,706 | 20,704,149 | 35,566 | **0** |
| 9,707 | 20,704,150 | 35,567 | 691,057,995,519,480 |

or a run of frames is shifted by several seconds. In one case the timestamp steps forward by 8,044.69 ms instead of 33.37 ms and, 60 frames later, back by 7,977.91 ms, while the serial and `frame_id` advance by 1 throughout.

### Cause

An error in the camera's timestamp. About 50 zero timestamps and about 10 shifted runs were found, in fewer than 10 patients.

### Fix

The serial and `frame_id` are correct, so the timestamp can be interpolated from the neighbouring frames. Serial-based sync does not use the hardware timestamp; anything that does (for example fitting the camera clock to the NSP clock) has to skip or repair these frames.

---

## 6. Frame written out of order

### What it looks like

| Row | `chunk_serial_data` | `frame_id` | `timestamps` (ns) |
| ---: | ---: | ---: | ---: |
| 1 | 305,297,982 | 37,203 | 5,878,609,141,611,272 |
| 2 | 305,297,984 | 37,205 | 5,878,609,208,369,344 |
| 3 | 305,297,985 | 37,206 | 5,878,609,241,752,720 |
| 4 | **305,297,983** | **37,204** | **0** |
| 5 | 305,297,986 | 37,207 | 5,878,609,275,127,240 |

### Cause

The recorder wrote one frame two places late, with a zero timestamp. One case in the survey.

### Fix

Serial-based sync matches each row by its own serial, so the late frame still gets the right NEV time. The frame probably also sits two places late in the MP4.

---

## 7. Corrupted frame metadata

### What it looks like

| Row | `chunk_serial_data` | `frame_id` | `timestamps` (ns) |
| ---: | ---: | ---: | ---: |
| 1 | 602,287,836 | 52,489 | 15,791,706,954,097,936 |
| 2 | 602,287,837 | 52,490 | **0** |
| 3 | 602,287,838 | 52,491 | 15,791,707,020,856,136 |
| 4 | 602,287,839 | **52,482** | **15,791,706,720,466,880** |
| 5 | 602,287,840 | 52,493 | 15,791,707,087,596,376 |

Row 2 has a zero timestamp; row 4 has a `frame_id` 10 too low and a timestamp about 300 ms early. The serials are intact.

### Cause

Unknown. One case in the survey.

### Fix

Serial-based sync is not affected. The hardware timestamps of rows 2 and 4 can be interpolated as in category 5.

---

## Recorder Computer Time (`real_times`)

`real_times` is when the recorder computer handled the frame, not when the camera exposed it. Consecutive steps vary, for example 24, 20, 15 and 25 ms where the frame period is 33.37 ms. In about 0.1% of frame pairs the step is about 0 or two or more frame periods. It never went backwards in the survey. Use it for coarse alignment only, not for per-frame timing.

## File-Level Observations

- The number of rows in a JSON matches the number of frames in its MP4. Category 3 frames are missing from both.
- 3 of the 2,998 sampled JSONs had no frames at all.
- The number of cameras is 4 to 8 depending on the patient, and a camera can be missing from part of a stay.
- Newer recorder versions add `git_commit`, `git_describe` and `software_version` to the JSON.
- The frame period is between 33.374 and 33.384 ms in every patient.
- A JSON can carry a slightly different time in its name than its MP4s, or be missing: see [JSON Timestamp Anomalies](json-diff-timestamp.md).

## How the Survey Was Done

For 100 segments per patient, spread over the stay, and every camera in them, each pair of consecutive frames was described by how much each field changed: the serial (after `restore_truncated_serials`), `frame_id`, and the hardware timestamp in frame periods. Every combination other than "+1, +1, +1 frame" was counted and examples were kept, which separated the categories above. In particular, a serial jump with `frame_id` and timestamp jumping the same amount is a dropped frame (category 3), whereas a serial change with `frame_id` and timestamp advancing by one is a serial problem (categories 1 and 2).
