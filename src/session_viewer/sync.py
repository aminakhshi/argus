"""Video-to-photometry time synchronization.

Maps between three independent clocks: video camera, photometry system,
and behavioral system. The photometry session already has behavioral
timestamps mapped to photometry time. This module adds the video clock
mapping via a simple offset model:

    phot_time_s = video_time_s + offset_s
"""

from dataclasses import dataclass, field
from pathlib import Path

import yaml


@dataclass
class VideoSync:
    """Maps video frame time to photometry time.

    Parameters
    ----------
    offset_s : float
        Offset in seconds. ``phot_time = video_time + offset``.
        Positive means video started before photometry recording.
    fps : float
        Video frame rate (frames per second). Set automatically from
        the video file when opened.
    """

    offset_s: float = 0.0
    fps: float = 30.0

    def video_to_phot(self, video_time_s: float) -> float:
        """Convert video time (seconds) to photometry time (seconds)."""
        return video_time_s + self.offset_s

    def phot_to_video(self, phot_time_s: float) -> float:
        """Convert photometry time (seconds) to video time (seconds)."""
        return phot_time_s - self.offset_s

    def frame_to_phot(self, frame_idx: int) -> float:
        """Convert video frame index to photometry time (seconds)."""
        return self.video_to_phot(frame_idx / self.fps)

    def phot_to_frame(self, phot_time_s: float) -> int:
        """Convert photometry time to the nearest video frame index."""
        video_time = self.phot_to_video(phot_time_s)
        return max(0, int(video_time * self.fps))

    def calibrate(self, video_time_s: float, phot_time_s: float) -> None:
        """Set offset from a known sync point.

        Parameters
        ----------
        video_time_s : float
            Time in the video where the event occurs.
        phot_time_s : float
            Corresponding photometry time for the same event.
        """
        self.offset_s = phot_time_s - video_time_s

    def save(self, path: Path) -> None:
        """Save sync parameters to a YAML sidecar file."""
        data = {"offset_s": self.offset_s, "fps": self.fps}
        path = Path(path)
        with open(path, "w") as f:
            yaml.safe_dump(data, f, default_flow_style=False)

    @classmethod
    def load(cls, path: Path) -> "VideoSync":
        """Load sync parameters from a YAML sidecar file."""
        path = Path(path)
        with open(path) as f:
            data = yaml.safe_load(f)
        return cls(offset_s=data.get("offset_s", 0.0), fps=data.get("fps", 30.0))
