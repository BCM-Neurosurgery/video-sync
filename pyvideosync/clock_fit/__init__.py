"""Fit a camera's hardware clock to a Blackrock NSP clock using the shared sync serials.

The sync box sends an increasing serial number to the NSP, where the NEV file
records it as digital events, and to every camera, where the recorder JSON
stores it next to each frame. A serial seen on both sides pairs one camera_ns
with one NSP tick. A straight line through those pairs converts any camera_ns
to a tick, and the NSP recording's clock anchor converts ticks to UTC.

Inputs come from pyvideosync.videojson (Videojson.get_observed_frames) and
pyvideosync.nev (read_observed_serial_events).

Modules:
    models      data classes and table columns
    fitting     match frames to serials and fit camera time to NSP time
    conversion  convert NSP ticks to NSx sample indices
"""

from pyvideosync.clock_fit.conversion import ticks_to_nsx_sample_indices
from pyvideosync.clock_fit.fitting import (
    fit_camera_to_nsp,
    fit_line,
    match_frames_to_serial_events,
    split_at_clock_gaps,
)
from pyvideosync.clock_fit.models import (
    FRAME_COLUMNS,
    MATCH_COLUMNS,
    SERIAL_EVENT_COLUMNS,
    CameraToNsp,
    FitDiagnostics,
    FitResult,
    FitSettings,
    NspClockAnchor,
    NspSerials,
    require_columns,
)

__all__ = [
    "FRAME_COLUMNS",
    "MATCH_COLUMNS",
    "SERIAL_EVENT_COLUMNS",
    "CameraToNsp",
    "FitDiagnostics",
    "FitResult",
    "FitSettings",
    "NspClockAnchor",
    "NspSerials",
    "fit_camera_to_nsp",
    "fit_line",
    "match_frames_to_serial_events",
    "require_columns",
    "split_at_clock_gaps",
    "ticks_to_nsx_sample_indices",
]
