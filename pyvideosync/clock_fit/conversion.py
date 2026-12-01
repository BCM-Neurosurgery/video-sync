"""Convert NSP ticks to NSx sample indices."""

from collections.abc import Iterable

import numpy as np

from pyvideosync.utils import as_int64


def ticks_to_nsx_sample_indices(
    ticks, nsx_packets: Iterable[tuple[int, int]], ticks_per_sample
) -> np.ndarray:
    """Return the NSx sample index at or before each tick, or -1 for ticks outside the packets.

    nsx_packets are (first_tick, sample_count) pairs of one NSP recording, in
    file order. Samples are counted across packets; gaps between packets are
    not filled.
    """
    if not isinstance(ticks_per_sample, (int, np.integer)) or ticks_per_sample <= 0:
        raise ValueError("ticks_per_sample must be a positive integer")
    ticks = as_int64(ticks, "ticks")
    sample_indices = np.full(ticks.shape, -1, dtype="int64")
    samples_before_packet, previous_end_tick = 0, None
    for first_tick, sample_count in nsx_packets:
        if sample_count <= 0:
            raise ValueError("NSx packets must contain samples")
        if previous_end_tick is not None and first_tick < previous_end_tick:
            raise ValueError("NSx packets overlap or reset")
        end_tick = first_tick + sample_count * ticks_per_sample
        in_packet = (ticks >= first_tick) & (ticks < end_tick)
        sample_indices[in_packet] = (
            samples_before_packet + (ticks[in_packet] - first_tick) // ticks_per_sample
        )
        samples_before_packet += sample_count
        previous_end_tick = end_tick
    return sample_indices
