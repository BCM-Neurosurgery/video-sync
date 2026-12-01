"""Tests for pyvideosync.camera_clock.conversion."""

import numpy as np
import pytest

from pyvideosync.camera_clock import CameraClockFit, CameraClockMapping, ticks_to_nsx_sample_indices


def test_large_camera_counters_use_integer_arithmetic(mapping):
    camera_ns = np.array([mapping.fit.camera_origin_ns, mapping.fit.camera_origin_ns + 1_000_000_000])
    np.testing.assert_array_equal(mapping.fit.camera_ns_to_ticks(camera_ns), [31000, 61000])
    np.testing.assert_array_equal(mapping.camera_ns_to_utc(camera_ns),
                                  np.array(['2025-01-01T00:00:01', '2025-01-01T00:00:02'], dtype='datetime64[ns]'))
    one_tick_per_ns = CameraClockFit(mapping.fit.camera_origin_ns, 31000, 1, 0, mapping.fit.start_ns, mapping.fit.end_ns)
    np.testing.assert_array_equal(one_tick_per_ns.camera_ns_to_ticks(camera_ns[:1] + 1), [31001])


def test_conversion_rejects_extrapolation_and_float_counters(mapping):
    with pytest.raises(ValueError, match='outside'):
        mapping.fit.camera_ns_to_ticks([mapping.fit.end_ns + 1])
    with pytest.raises(ValueError, match='integers'):
        mapping.fit.camera_ns_to_ticks([float(mapping.fit.camera_origin_ns)])
    with pytest.raises(ValueError, match='positive'):
        CameraClockFit(0, 31000, -1, 0, 0, 100)


def test_mapping_round_trips_through_a_dict(mapping):
    assert CameraClockMapping.from_dict(mapping.to_dict()) == mapping


def test_nsx_sample_indices_use_the_period_and_leave_gaps_unfilled():
    packets = [(100, 3), (200, 2)]
    np.testing.assert_array_equal(
        ticks_to_nsx_sample_indices([99, 100, 115, 144, 145, 199, 200, 215, 230], packets, 15),
        [-1, 0, 1, 2, -1, -1, 3, 4, -1])
    with pytest.raises(ValueError, match='overlap'):
        ticks_to_nsx_sample_indices([100], [(100, 3), (110, 2)], 15)
