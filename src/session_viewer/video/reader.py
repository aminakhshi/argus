"""Video frame reader using PyAV.

Provides sequential playback and frame-accurate seeking for large
MP4 files. PyAV seeks to the nearest keyframe then decodes forward,
which is reliable for compressed video.
"""

from __future__ import annotations

from pathlib import Path

import av
import numpy as np


class VideoReader:
    """Read video frames from an MP4 file using PyAV.

    Parameters
    ----------
    path : Path
        Path to the video file.
    """

    def __init__(self, path: Path) -> None:
        self._path = Path(path)
        self._container = av.open(str(self._path))
        self._stream = self._container.streams.video[0]
        self._stream.thread_type = "AUTO"

        self._fps = float(self._stream.average_rate or 30)
        self._duration_s = float(self._stream.duration * self._stream.time_base) \
            if self._stream.duration else 0.0
        self._frame_count = self._stream.frames or int(self._duration_s * self._fps)

        self._current_time_s: float = 0.0
        self._frame_iter = self._container.decode(video=0)

    @property
    def fps(self) -> float:
        return self._fps

    @property
    def duration_s(self) -> float:
        return self._duration_s

    @property
    def frame_count(self) -> int:
        return self._frame_count

    @property
    def current_time_s(self) -> float:
        return self._current_time_s

    def next_frame(self) -> np.ndarray | None:
        """Read the next frame sequentially.

        Returns
        -------
        np.ndarray or None
            RGB frame as (H, W, 3) uint8 array, or None at end of stream.
        """
        try:
            frame = next(self._frame_iter)
            self._current_time_s = float(frame.pts * self._stream.time_base) \
                if frame.pts is not None else self._current_time_s + 1.0 / self._fps
            return frame.to_ndarray(format="rgb24")
        except StopIteration:
            return None

    def seek_to_time(self, seconds: float) -> np.ndarray | None:
        """Seek to the given time and return the frame.

        PyAV seeks to the nearest keyframe before *seconds*, then
        decodes forward to the exact position.

        Parameters
        ----------
        seconds : float
            Target time in video seconds.

        Returns
        -------
        np.ndarray or None
            RGB frame at the target time, or None if past end.
        """
        seconds = max(0.0, min(seconds, self._duration_s))
        # Seek in stream time base
        target_pts = int(seconds / self._stream.time_base)
        self._container.seek(target_pts, stream=self._stream)
        self._frame_iter = self._container.decode(video=0)

        # Decode forward to reach exact position
        target_frame = None
        for frame in self._frame_iter:
            pts_s = float(frame.pts * self._stream.time_base) if frame.pts else 0.0
            target_frame = frame
            if pts_s >= seconds - 0.5 / self._fps:
                break

        if target_frame is not None:
            self._current_time_s = float(
                target_frame.pts * self._stream.time_base
            ) if target_frame.pts is not None else seconds
            return target_frame.to_ndarray(format="rgb24")
        return None

    def close(self) -> None:
        """Release video resources."""
        self._container.close()

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass
