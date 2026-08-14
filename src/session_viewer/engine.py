"""Playback engine — owns canonical time state and drives frame updates.

The engine coordinates video playback, time tracking, and frame delivery
via Qt signals. All other widgets react to the engine's ``time_changed``
signal rather than tracking time independently.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PyQt6.QtCore import QObject, QTimer, pyqtSignal
from PyQt6.QtGui import QImage

from session_viewer.pose.loader import PoseCache
from session_viewer.sync import VideoSync
from session_viewer.tracking.tracker import HeadTracker, Position
from session_viewer.video.reader import VideoReader


class PlaybackEngine(QObject):
    """Coordinates video playback and time synchronization.

    Signals
    -------
    time_changed(float)
        Emitted with the current photometry time (seconds) on every
        frame advance or seek.
    frame_ready(QImage)
        Emitted with the decoded video frame as a QImage.
    state_changed(bool)
        Emitted when playback starts (True) or stops (False).
    """

    time_changed = pyqtSignal(float)
    frame_ready = pyqtSignal(object)  # QImage
    position_ready = pyqtSignal(object)  # Position dataclass (x, y, confidence)
    state_changed = pyqtSignal(bool)
    seeked = pyqtSignal()  # emitted whenever the user seeks (to reset trails)

    def __init__(
        self,
        sync: VideoSync,
        tracker: HeadTracker | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._sync = sync
        self._tracker = tracker
        self._pose: PoseCache | None = None
        self._reader: VideoReader | None = None
        self._playing = False
        self._frame_size: tuple[int, int] | None = None  # (height, width)
        self._playback_speed: float = 1.0
        self._frames_per_tick: int = 1

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._on_tick)

        # Photometry time bounds (set when session is loaded)
        self._phot_start: float = 0.0
        self._phot_end: float = 0.0
        self._current_phot_time: float = 0.0

    @property
    def sync(self) -> VideoSync:
        return self._sync

    @property
    def current_phot_time(self) -> float:
        return self._current_phot_time

    @property
    def is_playing(self) -> bool:
        return self._playing

    @property
    def has_video(self) -> bool:
        return self._reader is not None

    @property
    def video_duration_s(self) -> float:
        if self._reader is None:
            return 0.0
        return self._reader.duration_s

    def set_phot_bounds(self, start: float, end: float) -> None:
        """Set the photometry time range for the session."""
        self._phot_start = start
        self._phot_end = end
        self._current_phot_time = start

    def open_video(self, path: Path) -> None:
        """Open a video file and configure playback timing."""
        if self._reader is not None:
            self._reader.close()
        self._reader = VideoReader(path)
        self._sync.fps = self._reader.fps
        self._apply_timer_interval()
        # Fresh video → fresh tracker (any previous lock is meaningless)
        if self._tracker is not None:
            self._tracker.reset()

    @property
    def playback_speed(self) -> float:
        return self._playback_speed

    def set_playback_speed(self, speed: float) -> None:
        """Set playback speed multiplier (1.0 = native, 2.0 = 2x, 0.5 = half)."""
        if speed <= 0:
            return
        self._playback_speed = float(speed)
        self._apply_timer_interval()

    def _apply_timer_interval(self) -> None:
        """Update QTimer interval and frame-skip from current fps and speed.

        For speeds that would require firing faster than the display/decoder
        can sustain (~60 Hz), we keep the timer at a comfortable interval and
        advance multiple frames per tick — decoding every frame but only
        painting the last. This is the standard video-player fast-forward.
        """
        if self._reader is None:
            return
        effective_fps = self._reader.fps * self._playback_speed
        max_display_fps = 60.0
        if effective_fps <= max_display_fps:
            self._frames_per_tick = 1
            interval_ms = max(1, int(round(1000 / effective_fps)))
        else:
            import math
            self._frames_per_tick = max(1, math.ceil(effective_fps / max_display_fps))
            interval_ms = max(
                1, int(round(1000 * self._frames_per_tick / effective_fps))
            )
        self._timer.setInterval(interval_ms)

    def play(self) -> None:
        if self._reader is None or self._playing:
            return
        self._playing = True
        self._timer.start()
        self.state_changed.emit(True)

    def pause(self) -> None:
        if not self._playing:
            return
        self._playing = False
        self._timer.stop()
        self.state_changed.emit(False)

    def toggle(self) -> None:
        if self._playing:
            self.pause()
        else:
            self.play()

    @property
    def frame_size(self) -> tuple[int, int] | None:
        """Return (height, width) of the video frames, or None if not open."""
        return self._frame_size

    def seek_to_phot_time(self, phot_time_s: float) -> None:
        """Seek video and update all listeners to the given photometry time."""
        phot_time_s = np.clip(phot_time_s, self._phot_start, self._phot_end)
        self._current_phot_time = phot_time_s

        if self._reader is not None:
            # NOTE: don't reset the tracker here — the user's click-to-lock
            # must survive seeks. If the rat is far from the last known
            # position after a large scrub, the tracker's jump-limit logic
            # will hold position until the user clicks to re-acquire.
            self.seeked.emit()
            video_time = self._sync.phot_to_video(phot_time_s)
            frame_arr = self._reader.seek_to_time(video_time)
            if frame_arr is not None:
                self._dispatch_frame(frame_arr)

        self.time_changed.emit(phot_time_s)

    def step_forward(self) -> None:
        """Advance one frame (or 1/30 s if no video)."""
        dt = 1.0 / self._sync.fps if self._reader else 1.0 / 30.0
        self.seek_to_phot_time(self._current_phot_time + dt)

    def step_backward(self) -> None:
        """Go back one frame (or 1/30 s if no video)."""
        dt = 1.0 / self._sync.fps if self._reader else 1.0 / 30.0
        self.seek_to_phot_time(self._current_phot_time - dt)

    def seek_relative(self, delta_s: float) -> None:
        """Jump by *delta_s* seconds from the current time."""
        self.seek_to_phot_time(self._current_phot_time + delta_s)

    def close(self) -> None:
        self.pause()
        if self._reader is not None:
            self._reader.close()
            self._reader = None

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _on_tick(self) -> None:
        """Called by QTimer on each playback frame.

        Decodes ``_frames_per_tick`` frames and paints only the last — this
        lets high-speed playback advance faster than the display rate.
        """
        if self._reader is None:
            self.pause()
            return

        frame_arr = None
        for _ in range(self._frames_per_tick):
            nf = self._reader.next_frame()
            if nf is None:
                break
            frame_arr = nf

        if frame_arr is None:
            self.pause()
            return

        self._current_phot_time = self._sync.frame_to_phot(
            int(self._reader.current_time_s * self._reader.fps)
        )
        self._dispatch_frame(frame_arr)
        self.time_changed.emit(self._current_phot_time)

    def _dispatch_frame(self, frame_arr: np.ndarray) -> None:
        """Run tracker (or read pose cache), then emit frame and position."""
        self._frame_size = (frame_arr.shape[0], frame_arr.shape[1])
        position: Position | None = None
        if self._pose is not None and self._reader is not None:
            position = self._pose.at_video_time(self._reader.current_time_s)
        elif self._tracker is not None:
            position = self._tracker.track(frame_arr)
        if position is not None:
            self.position_ready.emit(position)
        self.frame_ready.emit(self._to_qimage(frame_arr))

    # ------------------------------------------------------------------
    # Pose cache
    # ------------------------------------------------------------------

    @property
    def pose(self) -> PoseCache | None:
        return self._pose

    def set_pose(self, pose: PoseCache | None) -> None:
        """Attach a cached-pose source. Overrides the live tracker."""
        self._pose = pose

    @staticmethod
    def _to_qimage(rgb_array: np.ndarray) -> QImage:
        """Convert an RGB numpy array to QImage."""
        h, w, ch = rgb_array.shape
        bytes_per_line = ch * w
        return QImage(
            rgb_array.data, w, h, bytes_per_line, QImage.Format.Format_RGB888
        ).copy()  # .copy() to detach from numpy buffer
