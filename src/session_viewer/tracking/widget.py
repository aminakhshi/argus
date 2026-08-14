"""Top-down arena map showing tracked position + fading trail.

Receives ``Position`` updates from the PlaybackEngine and plots a
live 2D map: current position highlighted, recent path fades out
over the last ``trail_seconds`` worth of frames.
"""

from __future__ import annotations

from collections import deque

import numpy as np
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.collections import LineCollection
from matplotlib.figure import Figure
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QLabel, QVBoxLayout, QWidget

from session_viewer.arena.calibration import ArenaCalibration
from session_viewer.tracking.tracker import Position

_FIG_BG = "#1e1f22"
_AX_BG = "#26272b"
_FG = "#d1d5db"
_GRID = "#3b3d43"
_TRAIL_COLOR = "#60a5fa"
_DOT_COLOR = "#fbbf24"
_ARENA_OUTLINE = "#94a3b8"


class LocationTrackerWidget(QWidget):
    """Shows the rat's position in 2D arena coordinates with a fading trail."""

    def __init__(
        self,
        trail_seconds: float = 20.0,
        fps: float = 30.0,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._trail_capacity = int(max(30, trail_seconds * fps))
        self._trail: deque[tuple[float, float]] = deque(maxlen=self._trail_capacity)
        self._all_positions: list[tuple[float, float]] = []  # full-session extent
        self._frame_size: tuple[int, int] | None = None  # (h, w)
        self._current: tuple[float, float] | None = None
        self._has_seen: bool = False
        self._has_pose: bool = True   # accurate DLC pose loaded? False -> warn (approximate)
        self._arena: ArenaCalibration | None = None
        self._arena_outline_artist = None

        self.setObjectName("locationTracker")
        self.setStyleSheet(
            "QWidget#locationTracker { background: #1e1f22;"
            " border: 1px solid #3b3d43; border-radius: 6px; }"
        )
        self.setMinimumHeight(260)

        self._fig = Figure(figsize=(5, 4), dpi=100, facecolor=_FIG_BG)
        self._fig.subplots_adjust(left=0.08, right=0.98, top=0.93, bottom=0.10)
        self._ax = self._fig.add_subplot(111)
        self._canvas = FigureCanvasQTAgg(self._fig)

        self._style_axes()
        self._trail_artist: LineCollection | None = None
        self._dot_artist = None

        self._title_label = QLabel("Head Position")
        self._title_label.setStyleSheet(
            "color: #e5e7eb; font-size: 13px; font-weight: 600;"
            "padding: 2px 4px; background: transparent;"
        )
        title = self._title_label
        self._status_label = QLabel("Click the rat's head in the video to start tracking")
        self._status_label.setStyleSheet(
            "color: #9ca3af; padding: 2px 4px; background: transparent;"
            "font-family: Menlo, Consolas, monospace; font-size: 11px;"
        )
        self._status_label.setAlignment(Qt.AlignmentFlag.AlignLeft)

        header = QVBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(0)
        header.addWidget(title)
        header.addWidget(self._status_label)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 10)
        layout.setSpacing(4)
        layout.addLayout(header)
        layout.addWidget(self._canvas, stretch=1)

    def set_frame_size(self, height: int, width: int) -> None:
        """Set the arena extent from the video frame dimensions."""
        if self._frame_size == (height, width):
            return
        self._frame_size = (height, width)
        self._apply_axis_limits()
        self._canvas.draw_idle()

    def set_arena(self, arena: ArenaCalibration | None) -> None:
        """Switch the map to arena-relative coords (or back to pixels).

        Pixel positions stay in the trail buffer; the homography is
        applied at draw time so toggling calibration is immediate and
        non-destructive.
        """
        self._arena = arena
        self._refresh_title()
        self._apply_axis_limits()
        self._redraw()

    def set_tracking_mode(self, has_pose: bool) -> None:
        """Reflect whether an accurate DLC pose cache is loaded.

        When no pose cache is present the head position/direction come from the
        rough live click-to-lock tracker, so the panel shows a persistent
        warning that the estimate is approximate.
        """
        if self._has_pose == has_pose:
            return
        self._has_pose = has_pose
        self._refresh_title()

    def _refresh_title(self) -> None:
        """Compose the panel title from the pose-mode + arena state."""
        base = (
            "Head Position (arena coords)"
            if self._arena is not None else "Head Position"
        )
        if self._has_pose:
            self._title_label.setText(base)
            self._title_label.setStyleSheet(
                "color: #e5e7eb; font-size: 13px; font-weight: 600;"
                " padding: 2px 4px; background: transparent;"
            )
            self._title_label.setToolTip("")
        else:
            self._title_label.setText(f"⚠ {base} — approximate")
            self._title_label.setStyleSheet(
                "color: #fbbf24; font-size: 13px; font-weight: 600;"
                " padding: 2px 4px; background: transparent;"
            )
            self._title_label.setToolTip(
                "No DLC pose cache for this video — head position/direction "
                "come from the rough live click-to-lock tracker, not the accurate "
                "model.\nGenerate one with:  session-viewer-extract-pose <video>"
            )

    def _apply_axis_limits(self) -> None:
        """Set xlim/ylim depending on whether arena calibration is active."""
        if self._arena is not None:
            # Show a small margin around the unit square so the user can
            # see when the rat strays outside the calibrated region.
            self._ax.set_xlim(-0.05, 1.05)
            self._ax.set_ylim(1.05, -0.05)
        elif self._frame_size is not None:
            h, w = self._frame_size
            self._ax.set_xlim(0, w)
            self._ax.set_ylim(h, 0)
        self._ax.set_aspect("equal", adjustable="box")

    def _update_view_to_trajectory(self) -> None:
        """Zoom the map to fit the visited area with some padding.

        Skipped when arena calibration is active — a fixed [0, 1] view
        is more useful than auto-zooming inside an already-bounded arena.
        """
        if self._arena is not None or not self._all_positions or self._frame_size is None:
            return
        h, w = self._frame_size
        xs = [p[0] for p in self._all_positions]
        ys = [p[1] for p in self._all_positions]
        x_min, x_max = min(xs), max(xs)
        y_min, y_max = min(ys), max(ys)
        # Ensure a minimum extent so a still rat doesn't show a zero-size view
        min_span = min(w, h) * 0.25
        if x_max - x_min < min_span:
            cx = (x_min + x_max) / 2
            x_min, x_max = cx - min_span / 2, cx + min_span / 2
        if y_max - y_min < min_span:
            cy = (y_min + y_max) / 2
            y_min, y_max = cy - min_span / 2, cy + min_span / 2
        # 15 % padding
        px = (x_max - x_min) * 0.15
        py = (y_max - y_min) * 0.15
        # Clamp to frame bounds
        x_lo = max(0, x_min - px)
        x_hi = min(w, x_max + px)
        y_lo = max(0, y_min - py)
        y_hi = min(h, y_max + py)
        self._ax.set_xlim(x_lo, x_hi)
        self._ax.set_ylim(y_hi, y_lo)  # image-style Y flip

    def update_position(self, position: Position) -> None:
        """Slot for ``PlaybackEngine.position_ready``."""
        if not position.found:
            self._current = None
            self._redraw()
            self._status_label.setText(
                "Click the rat's head in the video to start tracking"
            )
            return

        x, y = position.x, position.y
        self._current = (x, y)
        self._trail.append((x, y))
        self._all_positions.append((x, y))
        # Cap full-session history to avoid unbounded memory; keep 30 min at 30 fps
        if len(self._all_positions) > 54000:
            self._all_positions = self._all_positions[-54000:]
        self._has_seen = True
        if self._arena is not None:
            ax, ay = self._arena.pixel_to_arena(x, y)
            self._status_label.setText(
                f"arena=({float(ax):+.2f}, {float(ay):+.2f})  "
                f"conf={position.confidence:.2f}"
            )
        else:
            self._status_label.setText(
                f"x={x:.0f}  y={y:.0f}  conf={position.confidence:.2f}"
            )
        # Re-zoom the view occasionally (every 30 frames = 1 s)
        if len(self._all_positions) % 30 == 1:
            self._update_view_to_trajectory()
        self._redraw()

    def clear_trail(self) -> None:
        """Forget the recent path (e.g. after a seek)."""
        self._trail.clear()
        self._redraw()

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _style_axes(self) -> None:
        ax = self._ax
        ax.set_facecolor(_AX_BG)
        for spine in ax.spines.values():
            spine.set_color(_GRID)
        ax.tick_params(axis="both", labelsize=7, colors=_FG,
                       length=2, width=0.6)
        ax.grid(True, alpha=0.2, linewidth=0.4, color=_GRID)

    def _redraw(self) -> None:
        """Draw trail + current position using blitting-free updates."""
        # Remove previous artists
        for attr in ("_trail_artist", "_dot_artist", "_arena_outline_artist"):
            artist = getattr(self, attr, None)
            if artist is not None:
                try:
                    artist.remove()
                except (ValueError, AttributeError):
                    pass
                setattr(self, attr, None)

        # Arena outline (unit square) when calibrated
        if self._arena is not None:
            self._arena_outline_artist = self._ax.plot(
                [0, 1, 1, 0, 0], [0, 0, 1, 1, 0],
                color=_ARENA_OUTLINE, linewidth=1.0, linestyle="--",
                alpha=0.6, zorder=1,
            )[0]

        # Trail as LineCollection with fading alpha
        if len(self._trail) >= 2:
            pts = np.array(self._trail)  # shape (N, 2)
            pts = self._project(pts)
            segs = np.stack([pts[:-1], pts[1:]], axis=1)  # (N-1, 2, 2)
            n = len(segs)
            # Alpha from 0.05 (oldest) to 0.9 (newest)
            alphas = np.linspace(0.05, 0.9, n)
            colors = np.zeros((n, 4))
            colors[:, 0] = 0x60 / 255
            colors[:, 1] = 0xA5 / 255
            colors[:, 2] = 0xFA / 255
            colors[:, 3] = alphas
            self._trail_artist = LineCollection(
                segs, colors=colors, linewidths=1.8, zorder=3,
            )
            self._ax.add_collection(self._trail_artist)

        # Current dot
        if self._current is not None:
            x, y = self._current
            if self._arena is not None:
                ax, ay = self._arena.pixel_to_arena(x, y)
                x, y = float(ax), float(ay)
            self._dot_artist = self._ax.scatter(
                [x], [y], s=90,
                facecolor=_DOT_COLOR, edgecolor="#ffffff",
                linewidth=1.5, zorder=10,
            )

        self._canvas.draw_idle()

    def _project(self, pts: np.ndarray) -> np.ndarray:
        """Apply arena projection to ``(N, 2)`` pixel points if calibrated."""
        if self._arena is None:
            return pts
        ax, ay = self._arena.pixel_to_arena(pts[:, 0], pts[:, 1])
        return np.stack([np.asarray(ax), np.asarray(ay)], axis=1)
