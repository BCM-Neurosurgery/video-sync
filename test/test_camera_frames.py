"""Tests for pyvideosync.camera_clock.frames."""

import pytest

from pyvideosync.camera_clock import select_camera_frames


def test_camera_frames_keep_original_indices():
    metadata = dict(serials=[11, 22], real_times=['2025-01-01T00:00:00', '2025-01-01T00:00:01', '2025-01-01T00:00:02'],
                    timestamps=[[100, 0], [101, 201], [102, 202]], frame_id=[[10, 20], [11, 21], [12, 22]],
                    chunk_serial_data=[[500, 600], [501, 601], [502, 602]])
    frames = select_camera_frames(metadata, '22')
    assert frames.frame_index.tolist() == [1, 2]
    assert frames.frame_id.tolist() == [21, 22]
    assert frames.serial.tolist() == [601, 602]
    assert str(frames.host_time.iloc[0]) == '2025-01-01 00:00:01+00:00'


def test_camera_frames_reject_backward_time_and_unknown_cameras():
    metadata = dict(serials=[22], real_times=['2025-01-01'] * 2, timestamps=[[201], [200]],
                    frame_id=[[1], [2]], chunk_serial_data=[[600], [601]])
    with pytest.raises(ValueError, match='backwards'):
        select_camera_frames(metadata, '22')
    with pytest.raises(ValueError, match='missing'):
        select_camera_frames(metadata, '33')


def test_camera_frames_drop_a_frozen_counter_but_keep_the_frames_around_it():
    timestamps = [100, 200, 300, 300, 300, 600, 700, 0, 0]
    metadata = dict(serials=[123], real_times=['2025-01-01'] * len(timestamps),
                    timestamps=[[value] for value in timestamps],
                    frame_id=[[100 + i] for i in range(len(timestamps))],
                    chunk_serial_data=[[200 + i] for i in range(len(timestamps))])
    assert select_camera_frames(metadata, '123').frame_index.tolist() == [0, 1, 5, 6]
