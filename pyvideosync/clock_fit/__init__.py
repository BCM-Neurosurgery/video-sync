"""Fit a camera's hardware clock to a Blackrock NSP clock using the shared sync serials.

The sync box sends an increasing serial number to the NSP, where the NEV file
records it as digital events, and to every camera, where the recorder JSON
stores it next to each frame. A serial seen on both sides pairs one camera
hardware timestamp (ns) with one Blackrock tick. A straight line through those
pairs converts any camera timestamp to a tick, and the NSP recording's clock
anchor converts ticks to UTC.

Inputs come from pyvideosync.videojson (load_videojson, Videojson.get_observed_frames)
and pyvideosync.nev (read_observed_serial_events).

Modules:
    fitting     match frames to serials and fit the camera clock
    conversion  convert camera ns to ticks, UTC and NSx sample indices
"""

from pyvideosync.clock_fit.conversion import (
    CameraClockFit, CameraClockMapping, NspClockAnchor, ticks_to_nsx_sample_indices,
)
from pyvideosync.clock_fit.fitting import (
    ClockFitSettings, NspRecording, RecordingFit, fit_camera_clock, fit_camera_to_recordings,
    match_frames_to_serial_events, split_at_clock_gaps,
)

__all__ = [
    'CameraClockFit', 'CameraClockMapping', 'ClockFitSettings', 'NspClockAnchor', 'NspRecording',
    'RecordingFit', 'fit_camera_clock', 'fit_camera_to_recordings', 'match_frames_to_serial_events',
    'split_at_clock_gaps', 'ticks_to_nsx_sample_indices',
]
