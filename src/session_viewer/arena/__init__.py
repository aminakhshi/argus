"""Arena calibration: detect and store the four corners of the task arena.

The arena is the bright, perforated floor where the rat performs trials.
Pixel coordinates from the head tracker are meaningful only relative to
this floor — its corners change with camera placement, so we detect them
once per video and store the result alongside it.

Public API:

* :func:`detect_arena_corners` — single-frame detection (used internally).
* :func:`detect_arena_corners_robust` — multi-frame median; the function
  most callers want.
* :class:`ArenaCalibration` — corners + homography + JSON persistence.
* :func:`arena_path_for_video` — convention for where to save calibration.
"""

from session_viewer.arena.calibration import (
    ArenaCalibration,
    arena_path_for_video,
)
from session_viewer.arena.detector import (
    DetectionResult,
    detect_arena_corners,
    detect_arena_corners_robust,
)

__all__ = [
    "ArenaCalibration",
    "DetectionResult",
    "arena_path_for_video",
    "detect_arena_corners",
    "detect_arena_corners_robust",
]
