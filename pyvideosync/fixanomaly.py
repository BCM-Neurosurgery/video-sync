from bisect import bisect_right
from typing import Any, List, Optional, Tuple

import numpy as np


# The sync box sends each serial as 5 bytes of 7 bits, least significant first. The recorder
# reads them as a C string, which ends at the first byte that is 0, so it keeps only the bytes
# below the lowest zero byte. See docs/understanding-anomalies/discontinuity-in-json.md.
SERIAL_BYTE_BITS = 7
SERIAL_BYTE_COUNT = 5
SERIAL_BYTE_MASK = (1 << SERIAL_BYTE_BITS) - 1


def serial_byte_count(serial: int) -> int:
    """Number of 7-bit bytes up to the highest non-zero one (0 for the serial 0)."""
    count = 0
    while serial > 0:
        serial >>= SERIAL_BYTE_BITS
        count += 1
    return count


def truncate_at_first_zero_byte(serial: int) -> int:
    """Return the value the recorder stores for this serial.

    Bytes are kept from the least significant one up to, not including, the first byte that is 0.

    >>> truncate_at_first_zero_byte(19398017)  # bytes [9, 31, 123, 1]: no zero byte
    19398017
    >>> truncate_at_first_zero_byte(19398016)  # bytes [9, 31, 123, 0]: lowest byte is 0
    0
    >>> truncate_at_first_zero_byte(19398657)  # bytes [9, 32, 0, 1]: second byte is 0
    1
    >>> truncate_at_first_zero_byte(20971649)  # bytes [10, 0, 1, 1]: third byte is 0
    129
    """
    kept = 0
    while kept < SERIAL_BYTE_COUNT and (serial >> (SERIAL_BYTE_BITS * kept)) & SERIAL_BYTE_MASK:
        kept += 1
    return serial & ((1 << (SERIAL_BYTE_BITS * kept)) - 1)


# frame_id is the camera's own 16-bit frame counter. It counts every frame the camera takes,
# including frames it then drops, and runs 1..65535 before starting again at 1 (0 is skipped).
FRAME_ID_WRAP = 65535


def frame_id_step(before: int, after: int) -> int:
    """Frames the camera took from the frame with id `before` to the one with id `after`.

    >>> frame_id_step(1000, 1003)
    3
    >>> frame_id_step(65534, 2)  # 65534, 65535, 1, 2
    3
    """
    step = after - before
    return step + FRAME_ID_WRAP if step < 0 else step


def _restore_one(
    recorded: int,
    before: Optional[int],
    after: Optional[int],
    expected: float,
    exact: Tuple[Optional[int], ...] = (),
) -> Optional[int]:
    """The true serial stored as `recorded`, strictly between `before` and `after` (either may be None).

    The true serial is `high * step + recorded`, where `step` spans the kept bytes plus the zero
    byte that ended the string. The values in `exact` (worked out from frame_id) are tried first,
    in order, and the first one that truncates to `recorded` and lies between the neighbours is
    returned. Otherwise `high` is taken next to a neighbour and, among the candidates that
    truncate back to `recorded`, the one closest to `expected` is returned; None if there is none.
    """

    def fits(candidate: int) -> bool:
        return (
            (before is None or candidate > before)
            and (after is None or candidate < after)
            and truncate_at_first_zero_byte(candidate) == recorded
        )

    for candidate in exact:
        if candidate is not None and candidate >= 0 and fits(candidate):
            return candidate
    step = 1 << (SERIAL_BYTE_BITS * (serial_byte_count(recorded) + 1))
    candidates = {
        high * step + recorded
        for value in (before, after)
        if value is not None
        for high in (value // step - 1, value // step, value // step + 1)
        if high >= 0
    }
    plausible = [candidate for candidate in candidates if fits(candidate)]
    return min(plausible, key=lambda candidate: abs(candidate - expected)) if plausible else None


def restore_truncated_serials(serials: List[int], frame_ids: Optional[List[int]] = None) -> List[int]:
    """Undo the recorder's truncation of camera chunk serials.

    A serial is complete when it has as many 7-bit bytes as the longest serial in the list; a
    shorter one was cut at a zero byte. Each short value is replaced by the serial that lies
    between its neighbours (the previous serial, complete or already restored, and the next
    complete one) and truncates back to the stored value.

    With `frame_ids` (the camera's frame counter, one per serial), the serial is worked out from
    the neighbour and the number of frames between them, so it is exact even when the camera
    dropped frames next to the short value. The serial and frame_id advance by the same amount
    in the recorded data. If frame_id gives no serial that fits (for example a stale or
    out-of-order row), or without `frame_ids`, the fitting serial closest to a straight line
    between the two neighbours, by list position, is taken; that is a guess when frames were
    dropped next to the short value. Short values before the first complete serial are
    restored backwards from it. At least one complete serial is needed.

    Values of -1 (serial not read) are kept. Short values that cannot be explained are set to -1.
    If no serial reaches 128, the list is returned unchanged.

    >>> restore_truncated_serials([19398015, 0, 19398017])                  # lowest byte 0
    [19398015, 19398016, 19398017]
    >>> restore_truncated_serials([19398655, 0, 1, 2, 19398785])            # second byte 0
    [19398655, 19398656, 19398657, 19398658, 19398785]
    >>> restore_truncated_serials([20971519, 0, 1, 127, 0, 129, 20988033])  # third byte 0
    [20971519, 20971520, 20971521, 20971647, 20971648, 20971649, 20988033]

    The camera dropped 512 frames around the short value; frame_id shows on which side:

    >>> restore_truncated_serials([19398015, 0, 19398529], frame_ids=[1000, 1001, 1514])
    [19398015, 19398016, 19398529]
    >>> restore_truncated_serials([19398015, 0, 19398529], frame_ids=[1000, 1513, 1514])
    [19398015, 19398528, 19398529]
    """
    result = list(serials)
    present = [value for value in result if value >= 0]
    if not present or max(present) < 128:
        return result
    full_length = max(serial_byte_count(value) for value in present)
    complete = [i for i, value in enumerate(result) if value >= 0 and serial_byte_count(value) == full_length]
    if not complete:
        return result
    use_frame_ids = frame_ids is not None and len(frame_ids) == len(serials)

    def by_frame_id(i: int, j: int, serial_j: int) -> Optional[int]:
        """The serial at row i, counting frames by frame_id from row j whose serial is serial_j."""
        if not use_frame_ids:
            return None
        try:
            if i > j:
                return serial_j + frame_id_step(int(frame_ids[j]), int(frame_ids[i]))
            return serial_j - frame_id_step(int(frame_ids[i]), int(frame_ids[j]))
        except (TypeError, ValueError):
            return None

    # Before the first complete serial: walk backwards, each value next to the one after it.
    following = (complete[0], serials[complete[0]])  # (index, serial) of the next known serial
    for i in range(complete[0] - 1, -1, -1):
        if serials[i] < 0:
            continue
        exact = (by_frame_id(i, *following),)
        restored = _restore_one(serials[i], None, following[1], following[1], exact)
        result[i] = restored if restored is not None else -1
        if restored is not None:
            following = (i, restored)

    # From the first complete serial on: walk forwards between the previous and the next complete one.
    previous = (complete[0], serials[complete[0]])  # (index, serial) of the last complete or restored serial
    for i in range(complete[0] + 1, len(serials)):
        value = serials[i]
        if value < 0:
            continue
        if serial_byte_count(value) == full_length:
            previous = (i, value)
            continue
        position = bisect_right(complete, i)
        if position < len(complete):
            (i0, v0), (i1, v1) = previous, (complete[position], serials[complete[position]])
            after, expected = v1, v0 + (v1 - v0) * (i - i0) / (i1 - i0)
            exact = (by_frame_id(i, i0, v0), by_frame_id(i, i1, v1))
        else:
            after, expected = None, previous[1]
            exact = (by_frame_id(i, *previous),)
        restored = _restore_one(value, previous[1], after, expected, exact)
        result[i] = restored if restored is not None else -1
        if restored is not None:
            previous = (i, restored)
    return result


def fix_discontinuities(arr: List[int]) -> List[int]:
    """
    Repairs type I to type IV anomalies in a 1-D integer list.

    Anomalies:
        1. Type I: [20323583, 0, 20323585]
        2. Type II: [20332543, 0, 1, 2, 3, ..., 127, 0, 20332673, 20332674]
        3. Type III: [30133802, 30133804, 30133805]
        4. Type IV: [-1, 20323572]

    Observation:
        1. The anomalies usually go from -1 to 127, the maximum is 127.
        2. There shouldn't be adjacent 0s.
        3. -1 appears at the beginning of the list; there can be adjacent -1s.

    Heuristic approach:
        - Replace everything < 128 with -1.
        - If max value ≤ 127, or list is empty, return early.
        - Fill leading -1s based on the first valid number.
        - Fill -1 gaps in the middle exhaustively between surrounding valid numbers.
        - Gaps between valid numbers > 1 are filled exhaustively.

    Args:
        arr (List[int]): 1-D list of integers.

    Returns:
        List[int]: Gap-filled integer sequence.
    """
    # Copy to avoid mutating the input
    seq = arr.copy()
    if not seq:
        return []

    # If everything is ≤ 127, assume it's already "just 0..127" and do nothing
    if max(seq) <= 127:
        return seq.copy()

    # Step 1: replace small values with -1
    rep = [-1 if x < 128 else x for x in seq]
    n = len(rep)
    result: List[int] = []

    # Step 2: find the first real value (> -1)
    first_valid_idx = next((i for i, x in enumerate(rep) if x != -1), None)
    if first_valid_idx is None:
        return []

    first_val = rep[first_valid_idx]
    # Fill any leading -1s by counting backward from the first valid
    for k in range(first_valid_idx):
        result.append(first_val - (first_valid_idx - k))
    result.append(first_val)

    prev = first_val
    i = first_valid_idx + 1

    # Step 3: walk through the rest
    while i < n:
        cur = rep[i]
        if cur == -1:
            # find next valid
            j = i + 1
            while j < n and rep[j] == -1:
                j += 1
            if j < n:
                next_val = rep[j]
                # fill all the in‑between values
                for fill in range(prev + 1, next_val):
                    result.append(fill)
                result.append(next_val)
                prev = next_val
                i = j + 1
            else:
                # trailing -1s: fill forward from prev
                trailing_count = n - i
                for offset in range(1, trailing_count + 1):
                    result.append(prev + offset)
                break
        else:
            # a real value; if there's a numeric gap, fill it
            if cur > prev + 1:
                for fill in range(prev + 1, cur):
                    result.append(fill)
            result.append(cur)
            prev = cur
            i += 1

    return result


def fix_discontinuities_with_fill(
    arr: List[int], arr2: List[Any], fill_number: Any
) -> Tuple[List[int], List[Any]]:
    """Fixes discontinuities in one array and fills corresponding positions in a second array.

    Wherever `arr` is “fixed” or interpolated by `fix_discontinuities()`, this function
    will insert `fill_number` into `arr2` at the same positions.

    Args:
        arr (List[int]): Original list of integers, possibly with gaps.
        arr2 (List[Any]): A parallel list (same length as `arr`) whose values should be
                          carried over when `arr` values match, or replaced by `fill_number`
                          for each inserted/interpolated entry.
        fill_number (Any): The value to insert into the second list wherever `arr` was
                           interpolated.

    Returns:
        List[Any]:
            - The second element is a new list the same length as the fixed array, where
              original `arr2` values are preserved when `arr` wasn't changed, and
              `fill_number` is used for each new/interpolated entry.

    Raises:
        ValueError: If `arr` and `arr2` are not the same length.
    """
    if len(arr) != len(arr2):
        raise ValueError("`arr` and `arr2` must be the same length")

    # Assume fix_discontinuities is already defined elsewhere
    fixed_arr = fix_discontinuities(arr)

    filled_arr2: List[Any] = []
    j = 0  # pointer into the original arr/arr2
    n_orig = len(arr)

    for v in fixed_arr:
        if j < n_orig and v == arr[j]:
            # this value came from the original array: carry over arr2[j]
            filled_arr2.append(arr2[j])
            j += 1
        else:
            # this value was interpolated/inserted: use fill_number
            filled_arr2.append(fill_number)

    return filled_arr2
