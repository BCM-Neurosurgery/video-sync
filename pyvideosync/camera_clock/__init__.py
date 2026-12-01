"""Fit a camera's hardware clock to a Blackrock NSP clock using the shared sync serials.

The sync box sends an increasing serial number to the NSP, where the NEV file
records it as digital events, and to every camera, where the recorder JSON
stores it next to each frame. A serial seen on both sides pairs one camera
hardware timestamp (ns) with one Blackrock tick. A straight line through those
pairs converts any camera timestamp to a tick, and the NSP recording's clock
anchor converts ticks to UTC.

Modules:
    frames       read camera frames from a recorder JSON
    nev_serials  decode sync serials from a NEV file
    fitting      match frames to serials and fit the camera clock
    conversion   convert camera ns to ticks, UTC and NSx sample indices
"""

from pyvideosync.camera_clock._arrays import as_int64
from pyvideosync.camera_clock.conversion import (
    CameraClockFit, CameraClockMapping, NspClockAnchor, ticks_to_nsx_sample_indices,
)
from pyvideosync.camera_clock.fitting import (
    ClockFitSettings, NspRecording, RecordingFit, fit_camera_clock, fit_camera_to_recordings,
    match_frames_to_serial_events, split_at_clock_gaps,
)
from pyvideosync.camera_clock.frames import load_recorder_metadata, select_camera_frames
from pyvideosync.camera_clock.nev_serials import NevHeader, read_nev_header, read_nev_serial_events

__all__ = [
    'CameraClockFit', 'CameraClockMapping', 'ClockFitSettings', 'NevHeader', 'NspClockAnchor',
    'NspRecording', 'RecordingFit', 'as_int64', 'fit_camera_clock', 'fit_camera_to_recordings',
    'load_recorder_metadata', 'match_frames_to_serial_events', 'read_nev_header',
    'read_nev_serial_events', 'select_camera_frames', 'split_at_clock_gaps',
    'ticks_to_nsx_sample_indices',
]
