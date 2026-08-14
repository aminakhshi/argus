"""Pose-cache support for the session viewer.

Offline pose tracking (DeepLabCut SuperAnimal) is run once per video
with :func:`session_viewer.pose.extract.extract_pose` and cached to a
small HDF5 file next to the video. The viewer loads it via
:func:`load_pose` and uses the cached positions in place of the live
click-to-lock head tracker.
"""

from session_viewer.pose.loader import (
    PoseCache,
    load_pose,
    pose_path_for_video,
    save_pose,
)

__all__ = ["PoseCache", "load_pose", "pose_path_for_video", "save_pose"]
