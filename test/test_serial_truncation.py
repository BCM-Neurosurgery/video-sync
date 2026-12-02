"""Tests for restoring camera chunk serials that the recorder truncated at a zero byte.

Most tests build a camera stream whose true serials and frame_ids are known, apply what the
recorder does (truncation, unread serials, rows out of place), and check the restored serials
against the truth. The categories refer to docs/understanding-anomalies/discontinuity-in-json.md.
"""
import json
import random

import pytest

from pyvideosync.fixanomaly import (
    FRAME_ID_WRAP,
    frame_id_step,
    restore_truncated_serials,
    serial_byte_count,
    truncate_at_first_zero_byte,
)
from pyvideosync.utils import fill_missing_serials_with_gap
from pyvideosync.videojson import Videojson

LOW = 19398016       # lowest byte 0: one serial every 128
SECOND = 19398656    # second byte 0: the 128 serials from here are stored as 0..127
THIRD = 20971520     # third byte 0: the 16,384 serials from here are stored as 0..16,383


def camera(start, rows, first_frame_id=1, dropped_before=None):
    """True serials and frame_ids of `rows` delivered frames.

    `dropped_before` maps a row to the number of frames the camera dropped just before it. The
    serial and frame_id both count dropped frames; frame_id wraps from 65535 to 1.
    """
    dropped_before = dropped_before or {}
    serials, frame_ids = [], []
    taken = 0
    for row in range(rows):
        taken += dropped_before.get(row, 0)
        serials.append(start + taken)
        frame_ids.append((first_frame_id - 1 + taken) % FRAME_ID_WRAP + 1)
        taken += 1
    return serials, frame_ids


def recorded(true_serials):
    """What the recorder writes for a list of true serials."""
    return [truncate_at_first_zero_byte(s) for s in true_serials]


def assert_restored(stored, frame_ids, expected, may_stay_unknown=()):
    """Every stored value is restored to `expected`; -1 stays -1; rows in `may_stay_unknown` may become -1."""
    restored = restore_truncated_serials(stored, frame_ids)
    assert len(restored) == len(stored)
    for row, (value, got, want) in enumerate(zip(stored, restored, expected)):
        if value == -1:
            assert got == -1, f"row {row}: unread serial became {got}"
        elif got == -1:
            assert row in may_stay_unknown, f"row {row}: stored {value} not restored, true {want}"
        else:
            assert got == want, f"row {row}: stored {value} restored to {got}, true {want}"
            assert truncate_at_first_zero_byte(got) == value
    return restored


# --- truncation itself ---------------------------------------------------------------------

@pytest.mark.parametrize("serial, stored", [
    (19398017, 19398017),   # bytes [9, 31, 123, 1]
    (19398016, 0),          # [9, 31, 123, 0]
    (19398657, 1),          # [9, 32, 0, 1]
    (19398783, 127),        # [9, 32, 0, 127]
    (20971649, 129),        # [10, 0, 1, 1]
    (20971520, 0),          # [10, 0, 0, 0]
    (0, 0),
])
def test_truncation_keeps_bytes_below_the_first_zero_byte(serial, stored):
    assert truncate_at_first_zero_byte(serial) == stored


def test_byte_count():
    assert [serial_byte_count(v) for v in (0, 1, 127, 128, 16383, 16384, 2**21)] == [0, 1, 1, 2, 2, 3, 4]


@pytest.mark.parametrize("before, after, step", [(1000, 1001, 1), (1000, 1050, 50), (65535, 1, 1), (65530, 4, 9)])
def test_frame_id_step_undoes_the_wrap(before, after, step):
    assert frame_id_step(before, after) == step


# --- streams the camera delivered, with and without the anomalies seen in real data ---------

def _stream_cases():
    """(id, true serials, frame_ids, stored values, rows that may stay unknown)."""
    rng = random.Random(1)
    cases = []

    def add(case_id, true, frame_ids, stored=None, unknown=()):
        cases.append(pytest.param(true, frame_ids, recorded(true) if stored is None else stored, set(unknown), id=case_id))

    # Seen in real data (category 1: where the truncated stretch falls in the segment).
    add("lowest-byte-0", *camera(LOW - 60, 300))
    add("second-byte-0", *camera(SECOND - 60, 300))
    add("third-byte-0", *camera(THIRD - 300, 17000))
    add("starts-inside-second-byte-block", *camera(SECOND + 10, 300))
    add("starts-inside-third-byte-block", *camera(THIRD + 50, 17000))
    add("ends-inside-third-byte-block", *camera(THIRD - 300, 5000))
    # Category 3: dropped frames.
    add("single-drops", *camera(THIRD - 300, 17000, dropped_before={r: 1 for r in range(5, 16900, 97)}))
    add("49-dropped-inside-third-byte-block", *camera(THIRD - 300, 17000, dropped_before={5000: 49}))
    add("drops-of-3-to-5-every-other-row", *camera(THIRD - 1000, 6000, dropped_before={r: 3 + r % 3 for r in range(0, 6000, 2)}))
    # Category 4: frame_id wraps from 65535 to 1 inside the truncated stretch.
    add("frame-id-wraps-inside-third-byte-block", *camera(THIRD - 100, 2000, first_frame_id=FRAME_ID_WRAP - 150))
    # Not seen, but possible.
    add("first-row-truncated", *camera(LOW, 50))
    add("last-row-truncated", *camera(LOW - 49, 50))
    add("512-dropped-after-a-short-value", *camera(LOW - 1, 3, dropped_before={2: 512}))
    add("512-dropped-before-a-short-value", *camera(LOW - 1, 3, dropped_before={1: 512}))
    add("256-dropped-on-each-side", *camera(LOW - 1, 3, dropped_before={1: 256, 2: 256}))
    add("segment-starts-with-a-short-value-then-a-drop", *camera(LOW, 3, dropped_before={1: 600}))
    add("300-dropped-inside-third-byte-block", *camera(THIRD - 100, 2000, dropped_before={500: 300}))
    add("drop-skips-a-whole-second-byte-block", *camera(SECOND - 50, 200, dropped_before={50: 200}))
    add("drop-skips-the-whole-third-byte-block", *camera(THIRD - 100, 200, dropped_before={100: 17000}))
    add("drop-ends-inside-third-byte-block", *camera(THIRD - 100, 400, dropped_before={100: 1000}))
    add("frame-id-wraps-next-to-a-drop", *camera(THIRD - 100, 600, first_frame_id=FRAME_ID_WRAP - 200, dropped_before={150: 500}))
    add("random-bursts", *camera(THIRD - 2000, 15000, dropped_before={rng.randrange(15000): rng.randrange(1, 3000) for _ in range(20)}))

    # Category 2: unread serials (-1), at the start and scattered, also next to short values.
    true, frame_ids = camera(LOW - 60, 300)
    stored = recorded(true)
    for row in (0, 1, 2, 100, 187, 59, 61):   # rows 59 and 61 are next to the short value at row 60
        stored[row] = -1
    add("unread-serials", true, frame_ids, stored)
    true, frame_ids = camera(THIRD - 3, 50)
    stored = recorded(true)
    stored[2] = -1   # the last complete serial before the third-byte block is not read
    add("unread-serial-before-third-byte-block", true, frame_ids, stored)
    return cases


@pytest.mark.parametrize("true, frame_ids, stored, unknown", _stream_cases())
def test_restores_with_frame_ids(true, frame_ids, stored, unknown):
    assert_restored(stored, frame_ids, true, unknown)


@pytest.mark.parametrize("true, frame_ids, stored, unknown", [
    case for case in _stream_cases()
    if case.id not in {
        # Without frame_id these are ambiguous: several serials fit and the guess is wrong.
        "512-dropped-after-a-short-value", "512-dropped-before-a-short-value",
        "256-dropped-on-each-side", "segment-starts-with-a-short-value-then-a-drop",
    }
])
def test_restores_without_frame_ids_when_unambiguous(true, frame_ids, stored, unknown):
    assert_restored(stored, None, true, unknown)


def test_without_frame_ids_an_ambiguous_value_is_still_a_fitting_serial():
    restored = restore_truncated_serials([19398015, 0, 19398529])
    assert restored[1] in {19398016, 19398144, 19398272, 19398400, 19398528}


def test_frame_ids_of_another_length_are_ignored():
    true, _ = camera(LOW - 5, 10)
    assert restore_truncated_serials(recorded(true), [1, 2, 3]) == true


# --- rows the recorder wrote out of place (categories 6, 7, 8) ------------------------------
# Real rows from the docs: every serial is complete, so nothing may change.

@pytest.mark.parametrize("serials, frame_ids", [
    pytest.param([-1, 28482773, -1, 28482775, 28482776], [1, 2, 3, 4, 5], id="category-2-unread"),
    pytest.param([305297982, 305297984, 305297985, 305297983, 305297986],
                 [37203, 37205, 37206, 37204, 37207], id="category-6-out-of-order"),
    pytest.param([598237226, 598237227, 598237227, 598237228, 598237230],
                 [65049, 65050, 65042, 65051, 65053], id="category-7-stale-repeats-serial"),
    pytest.param([602287836, 602287837, 602287838, 602287839, 602287840],
                 [52489, 52490, 52491, 52482, 52493], id="category-7-stale-frame-id"),
    pytest.param([2243130, 2243131] + list(range(2243123, 2243134)) + [2243253, 2243373],
                 [12286, 12287] + list(range(12279, 12290)) + [12409, 12529], id="category-8-stall"),
])
def test_complete_serials_from_the_docs_are_unchanged(serials, frame_ids):
    assert restore_truncated_serials(serials, frame_ids) == serials


def test_short_value_written_out_of_order_becomes_unknown():
    # Like category 6, but the late row is a short value: no serial between its neighbours fits.
    true = [LOW - 2, LOW - 1, LOW + 1, LOW + 2, LOW, LOW + 3]
    frame_ids = [s - LOW + 1000 for s in true]
    assert_restored(recorded(true), frame_ids, true, may_stay_unknown={4})


def test_short_value_with_a_stale_frame_id_falls_back_to_its_neighbours():
    # Like the second category 7 case: the serial is current, the frame_id is 10 too low.
    true, frame_ids = camera(LOW - 3, 7)
    frame_ids[3] -= 10
    assert_restored(recorded(true), frame_ids, true)


def test_stall_replaying_a_short_value():
    # Like category 8: the camera re-sends the last 8 frames, one of them a short value.
    first, first_ids = camera(LOW - 4, 10)
    true = first + first[2:] + [first[-1] + 120, first[-1] + 240]
    frame_ids = first_ids + first_ids[2:] + [first_ids[-1] + 120, first_ids[-1] + 240]
    assert_restored(recorded(true), frame_ids, true)


# --- lists with little or nothing in them ----------------------------------------------------

@pytest.mark.parametrize("serials", [[], [-1, -1, -1], [0, 1, 2, 127, 0, 1], [19398017], [-1, 0, -1]])
def test_lists_with_nothing_to_restore_are_unchanged(serials):
    assert restore_truncated_serials(serials, list(range(1, len(serials) + 1))) == serials


@pytest.mark.xfail(strict=True, reason="no complete serial: the short values look like a camera with small serials")
def test_segment_entirely_inside_the_third_byte_block():
    true, frame_ids = camera(THIRD + 100, 5000)
    assert restore_truncated_serials(recorded(true), frame_ids) == true


def test_unexplained_short_value_becomes_unknown():
    true, frame_ids = camera(LOW - 10, 50)
    stored = recorded(true)
    stored[30] = 77   # not what truncation of any serial near there gives
    restored = restore_truncated_serials(stored, frame_ids)
    assert restored[30] == -1
    assert restored[:30] == true[:30] and restored[31:] == true[31:]


# --- random streams ---------------------------------------------------------------------------

def _random_stream(rng, max_drop):
    block = rng.choice([128, 16384, 2**21])
    start = rng.randrange(2**21, 2**30) // block * block + rng.randrange(-3000, 3000)
    rows = rng.randrange(20, 4000)
    drops = {rng.randrange(rows): rng.randrange(1, max_drop + 1) for _ in range(rng.randrange(0, 30))}
    true, frame_ids = camera(start, rows, rng.randrange(1, FRAME_ID_WRAP + 1), drops)
    stored = recorded(true)
    for _ in range(rng.randrange(0, 5)):
        stored[rng.randrange(rows)] = -1
    longest = max(serial_byte_count(t) for t in true)
    has_complete = any(v >= 0 and serial_byte_count(v) == longest for v in stored)
    return true, frame_ids, stored, has_complete


def test_random_streams_with_frame_ids():
    rng = random.Random(0)
    checked = 0
    for _ in range(300):
        true, frame_ids, stored, has_complete = _random_stream(rng, max_drop=5000)
        if has_complete:
            assert_restored(stored, frame_ids, true)
            checked += 1
    assert checked > 250


def test_random_streams_with_small_drops_without_frame_ids():
    rng = random.Random(0)
    for _ in range(300):
        true, _, stored, has_complete = _random_stream(rng, max_drop=2)
        if has_complete:
            assert_restored(stored, None, true)


# --- through Videojson ------------------------------------------------------------------------

def _write_json(tmp_path, cameras):
    """cameras: list of (stored serials, frame_ids), all the same length."""
    rows = len(cameras[0][0])
    path = tmp_path / "segment.json"
    path.write_text(json.dumps({
        "serials": [111 * (k + 1) for k in range(len(cameras))],
        "timestamps": [[i] * len(cameras) for i in range(rows)],
        "chunk_serial_data": [[c[0][i] for c in cameras] for i in range(rows)],
        "frame_id": [[c[1][i] for c in cameras] for i in range(rows)],
        "real_times": ["2026-01-01 00:00:00.000"] * rows,
    }))
    return Videojson(str(path))


def test_camera_df_maps_every_frame_to_its_true_serial(tmp_path):
    true, frame_ids = camera(THIRD - 200, 1500, first_frame_id=FRAME_ID_WRAP - 700,
                             dropped_before={100: 3, 199: 400, 201: 1, 900: 49})
    stored = recorded(true)
    stored[10] = -1
    df = _write_json(tmp_path, [(stored, frame_ids)]).get_camera_df(111)
    mapping = dict(zip(df.chunk_serial_data, df.mp4_frame_idx))
    assert len(df) == true[-1] - true[0] + 1
    for row, serial in enumerate(true):
        assert mapping[serial] == (-1 if row == 10 else row)
    mapped = df.mp4_frame_idx[df.mp4_frame_idx >= 0]
    assert mapped.is_unique and len(mapped) == len(true) - 1


def test_min_max_chunk_serial_uses_restored_serials(tmp_path):
    true, frame_ids = camera(THIRD - 100, 500)
    assert _write_json(tmp_path, [(recorded(true), frame_ids)]).get_min_max_chunk_serial() == (true[0], true[-1])


def test_min_max_chunk_serial_uses_frame_ids(tmp_path):
    true, frame_ids = camera(LOW, 3, dropped_before={1: 600})   # starts with a short value, then a drop
    assert _write_json(tmp_path, [(recorded(true), frame_ids)]).get_min_max_chunk_serial() == (true[0], true[-1])


def test_min_max_chunk_serial_skips_a_camera_without_serials(tmp_path):
    v = _write_json(tmp_path, [([-1, -1], [1, 2]), ([19398017, 19398018], [1, 2])])
    assert v.get_min_max_chunk_serial() == (19398017, 19398018)


def test_gap_filler_accepts_no_serials():
    assert fill_missing_serials_with_gap([]) == []
