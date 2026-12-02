# Anomalies in Camera JSON Files

Each recorder segment (about 10 minutes) has one JSON file. For every frame and every camera it stores:

| Field | What it is | Healthy step between two frames |
| --- | --- | --- |
| `chunk_serial_data` | The sync serial the sync box sent with the frame; the same serial is recorded in the NEV | +1 |
| `frame_id` | The camera's own frame counter | +1 |
| `frame_id_abs` | The same counter without wrapping | +1 |
| `timestamps` | The camera's hardware clock, in nanoseconds | one frame period, about 33.37 ms |
| `real_times` | The recorder computer's clock when it handled the frame | about 33 ms, with jitter |

## Summary

| # | Category | How common | Is the frame in the MP4? | Fixed in video-sync? |
| --- | --- | --- | --- | --- |
| 1 | [Serial truncated at its first zero byte](#1-serial-truncated-at-its-first-zero-byte) | 2.3% (26.8 million frames), every patient | yes | **Fixed**: `restore_truncated_serials` rebuilds the full serial, both for matching (`get_camera_df`) and for the serial-range camera search (`get_min_max_chunk_serial`) |
| 2 | [Serial not read (-1)](#2-serial-not-read-1) | 0.00003% (335 frames), mostly the first frames of a segment | yes | **Not yet**: the serial can be filled in from its neighbours (±1); today the frame is left out |
| 3 | [Dropped frames](#3-dropped-frames) | 0.006% (72,006 gaps), 14 patients | no | **Can't be fixed**: the frames were never recorded; their serials are listed with `mp4_frame_idx = -1` |
| 4 | [`frame_id` wraps at 65,535](#4-frame_id-wraps-at-65535) | 0.0015% (17,809 wraps), every patient | yes | **No fix needed**: matching uses the serial, and restoring cut serials (category 1) undoes the wrap when it counts frames by `frame_id`. The `frame_id` column of the serial-sync CSV is the raw, wrapping value; `frame_id_abs` does not wrap |
| 5 | [Wrong hardware timestamp](#5-wrong-hardware-timestamp) | 0.000015% (about 130 frames set to 0, about 50 shifted runs) | yes | **Not yet**: the timestamp can be interpolated from neighbouring frames; serial sync does not use it |
| 6 | [Frame written out of order](#6-frame-written-out-of-order) | 0.0000002% (2 cases) | yes | **No fix needed**: each frame is matched by its own serial |
| 7 | [Stale frame](#7-stale-frame) | 0.0000002% (2 cases) | yes, probably an old image | **Not yet**: the stale row can be dropped; today the old image gets the current frame's NEV time, and if it repeats a serial it replaces the real frame |
| 8 | [Camera stall](#8-camera-stall) | 0.0000001% (1 case) | yes, repeated images | **Not yet**: keep the first row of each serial; today each repeated serial maps to its later, replayed row, and the original frames are left out |
| 9 | [Rows with missing camera entries](#9-rows-with-missing-camera-entries) | 0.0000008% (9 rows in 1 segment) | unknown | **Can't be fixed**: the values cannot be assigned to cameras. video-sync should skip these rows; today the segment fails with `IndexError` |

Percentages are counts divided by the 1.18 billion frames surveyed (see [How the Survey Was Done](#how-the-survey-was-done)).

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
| byte 3 | 0 ... 16,383 | every 2,097,152 serials (about 19.4 h) | 16,384 frames (about 9 min) | 0.71% |

### Examples

Bytes are written from the highest to the lowest, `[byte 4, byte 3, byte 2, byte 1]`. Each table shows consecutive frames of one camera.

**Lowest byte is 0:**

| Frame | True serial | Bytes | Stored |
| ---: | ---: | --- | ---: |
| 79 | 19,398,015 | [9, 31, 122, 127] | 19,398,015 |
| 80 | 19,398,016 | [9, 31, 123, **0**] | **0** |
| 81 | 19,398,017 | [9, 31, 123, 1] | 19,398,017 |

**Second byte is 0:**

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

**Third byte is 0:**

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
2. Each cut value is replaced by the serial that lies between its neighbouring serials and, cut at its first zero byte (`truncate_at_first_zero_byte()`), gives exactly the stored value.
3. To pick that serial, the number of frames between the cut value and a neighbour is read from `frame_id`, which counts every frame the camera takes, dropped ones included (category 4 explains its wrap). This makes the result exact even when the camera dropped frames next to the cut value: with `[19,398,015, 0, 19,398,529]` and 512 frames missing, the 0 is 19,398,016 if `frame_id` goes 1,000, 1,001, 1,514 and 19,398,528 if it goes 1,000, 1,513, 1,514. At every restored frame in the survey, the serial and `frame_id` advanced by the same amount.
4. If the serial from `frame_id` does not fit between the neighbours, as in a stale or out-of-order row (categories 6 and 7), the fitting serial closest to a straight line between the neighbours is used.
5. A value this cannot explain is treated like `-1`. In the survey, every short value was explained.

On one patient's 392 synced segments this raised the frames matched to the NEV from 98.0% to 99.5%, and no frame that was already matched changed its NEV timestamp.

`get_min_max_chunk_serial()`, which finds the recorder segments overlapping a NEV by serial range when a neural-window job has no UTC anchor, restores the serials the same way before taking their range.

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

The recorder writes `-1` when `ChunkSerialDataLength` is not 5 (see the code in category 1). 335 frames in the survey, in all 30 patients; about three quarters of them are in the first three frames of a segment, the rest scattered.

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

72,006 such gaps were found, in 14 of 30 patients; 98% of them are a single frame. Three patients account for 86% of the gaps.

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

Matching uses the serial. Restoring cut serials (category 1) counts frames by `frame_id` and undoes the wrap (`frame_id_step()`). The `frame_id` column that the serial-sync CSV reports is the raw value and wraps; use `frame_id_abs` where a continuous counter is needed.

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

An error in the camera's timestamp. About 130 zero timestamps (in 13 patients) and about 50 shifted runs (in 19 patients) were found.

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

The recorder wrote one frame two places late, with a zero timestamp. Two cases in the survey, in two patients.

### Fix

Serial-based sync matches each row by its own serial, so the late frame still gets the right NEV time. The frame probably also sits two places late in the MP4.

---

## 7. Stale frame

### What it looks like

One row carries the `frame_id` and hardware timestamp of a frame 8 to 10 places earlier, and a neighbouring row has a zero timestamp.

| Row | `chunk_serial_data` | `frame_id` | `frame_id_abs` | `timestamps` (ns) |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 598,237,226 | 65,049 | 110,222,089 | 15,656,503,893,417,224 |
| 2 | 598,237,227 | 65,050 | 110,222,090 | 15,656,503,926,800,616 |
| 3 | **598,237,227** | **65,042** | **0** | **15,656,503,659,787,384** |
| 4 | 598,237,228 | 65,051 | 110,222,091 | **0** |
| 5 | 598,237,230 | 65,053 | 110,222,093 | 15,656,504,026,932,936 |

Row 3 has the `frame_id` and timestamp of the frame 8 places earlier (267 ms, exactly 8 frame periods), the serial of the row before it, and `frame_id_abs` 0. Row 4 has a zero timestamp, and the frame after it (serial 598,237,229) is missing.

In the other case the serials stay intact:

| Row | `chunk_serial_data` | `frame_id` | `timestamps` (ns) |
| ---: | ---: | ---: | ---: |
| 1 | 602,287,836 | 52,489 | 15,791,706,954,097,936 |
| 2 | 602,287,837 | 52,490 | **0** |
| 3 | 602,287,838 | 52,491 | 15,791,707,020,856,136 |
| 4 | 602,287,839 | **52,482** | **15,791,706,720,466,880** |
| 5 | 602,287,840 | 52,493 | 15,791,707,087,596,376 |

Row 4 has a `frame_id` 10 too low and a timestamp about 300 ms (9 frame periods) early.

### Cause

The recorder wrote a frame from an earlier position, most likely an old image from the camera buffer. Two cases in the survey, both in one patient.

### Fix

Drop the stale row: its `frame_id` (or a `frame_id_abs` of 0) shows it does not belong there. Today it is matched by its serial, so the old image gets the NEV time of the current frame, about 0.3 s off. When it repeats the serial of the row before (first example), the later row wins: serial 598,237,227 maps to the stale row 3 and the real frame in row 2 is left out.

---

## 8. Camera stall

### What it looks like

| Row | `chunk_serial_data` | `frame_id` | `frame_id_abs` | `real_times` step |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 2,243,130 | 12,286 | 32,201,001 | 33 ms |
| 2 | 2,243,131 | 12,287 | 32,201,002 | 33 ms |
| 3 | **2,243,123** | **12,279** | **32,216,906** | **2.0 s** |
| 4 | 2,243,124 | 12,280 | 32,216,907 | 4.0 s |
| ... | 2,243,125 ... 2,243,133 | 12,281 ... 12,289 | | 4.0 s each |
| 13 | **2,243,253** | 12,409 | 32,217,036 | 4.0 s |
| 14 | **2,243,373** | 12,529 | 32,217,156 | 4.0 s |

The serial, `frame_id` and hardware timestamp all go back 8 frames and the last frames are written again, then the camera delivers only about one frame every 4 seconds, the serial advancing by about 120 each time. `frame_id_abs` jumps by 15,904 when the replay starts. Several cameras of the segment show it at the same time.

### Cause

The cameras stalled: they re-sent frames from their buffer and then delivered frames far below their normal rate. One case in the survey.

### Fix

The replayed rows repeat serials that already appeared. `interpolate_stream()` keeps the last row of each serial, so today every repeated serial maps to its replayed row and the original frames are left out (in this case 8 of the 9 repeated serials map to a replayed row and none to its first row). Keeping the first row of each serial instead would match the original frames. The slow part afterwards is a series of dropped frames (category 3).

---

## 9. Rows with missing camera entries

### What it looks like

The JSON lists 8 cameras, but in 9 of its 18,000 rows `chunk_serial_data`, `frame_id`, `frame_id_abs` and `timestamps` hold 0, 1, 2, 3 or 6 values instead of 8.

### Cause

Unknown. One segment in the survey.

### Fix

When a row has fewer values than cameras, there is no way to tell which camera each value belongs to, so these rows cannot be used. video-sync reads a camera's value by its position in every row, so a camera past the end of a short row raises `IndexError`. Some of the rows here are empty, so every camera fails and the whole segment is lost. A camera still inside a short row would get a value without any check that it is its own. video-sync should skip such rows instead.

---

## Recorder Computer Time (`real_times`)

`real_times` is when the recorder computer handled the frame, not when the camera exposed it. Consecutive steps vary, for example 24, 20, 15 and 25 ms where the frame period is 33.37 ms. In about 0.07% of frame pairs the step is about 0 or two or more frame periods. It never went backwards in the survey. Use it for coarse alignment only, not for per-frame timing.

## File-Level Observations

- The number of rows in a JSON matches the number of frames in its MP4. Category 3 frames are missing from both.
- 8 of the 8,997 sampled JSONs had no frames at all.
- The number of cameras is 4 to 8 depending on the patient, and a camera can be missing from part of a stay.
- Newer recorder versions add `git_commit`, `git_describe` and `software_version` to the JSON.
- The frame period is between 33.374 and 33.384 ms in every patient.
- A JSON can carry a slightly different time in its name than its MP4s, or be missing: see [JSON Timestamp Anomalies](json-diff-timestamp.md).

## How the Survey Was Done

The categories and counts on this page come from a survey of 30 patients in two samples: 100 segments per patient spread evenly over the stay, then 200 more per patient drawn at random from the rest. That is 8,997 segments and 1.18 billion pairs of consecutive frames in total; the second sample was taken to check that the first had found every kind of anomaly, and it added categories 8 and 9. For every camera, each pair of consecutive frames was described by how much each field changed: the serial (after `restore_truncated_serials`), `frame_id`, and the hardware timestamp in frame periods. Every combination other than "+1, +1, +1 frame" was counted and examples were kept, which separated the categories above. In particular, a serial jump with `frame_id` and timestamp jumping the same amount is a dropped frame (category 3), whereas a serial change with `frame_id` and timestamp advancing by one is a serial problem (categories 1 and 2).

In 99.992% of frame pairs, after undoing the truncation in category 1, the serial, `frame_id` and hardware timestamp all advance by exactly one frame.
