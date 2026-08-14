"""Photometry trace widget with synchronized cursor and event markers.

Displays all signal channels as stacked subplots sharing the x-axis.
Uses blitting for efficient cursor updates during video playback.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from matplotlib.ticker import MaxNLocator
from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import QVBoxLayout, QWidget

# Dark-theme colors
_WIN_COLOR = "#34d399"    # bright green for wins
_LOSS_COLOR = "#f97316"   # orange for losses
_TRIAL_END_COLOR = "#9ca3af"  # gray dashed line for trial end
_CURSOR_COLOR = "#fbbf24"  # amber cursor

_FIG_BG = "#1e1f22"
_AX_BG = "#26272b"
_FG = "#d1d5db"
_GRID = "#3b3d43"

# Per-channel trace colors (brighter for dark background)
_CHANNEL_COLORS = {
    "green": "#34d399",
    "red_VS": "#f97316",
    "red_DS": "#f472b6",
    "control": "#60a5fa",
}
_DEFAULT_COLOR = "#93c5fd"


class TraceWidget(QWidget):
    """Stacked photometry traces (one subplot per channel) with synced cursor.

    Signals
    -------
    trace_clicked(float)
        Emitted on left-click with the photometry time (x-data) of the click.
    """

    trace_clicked = pyqtSignal(float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._time: np.ndarray | None = None
        self._signals_df: pd.DataFrame | None = None
        self._events_df: pd.DataFrame | None = None
        self._channels: list[str] = []
        self._visible_window_s = 60.0

        self._fig = Figure(figsize=(10, 6), dpi=100, facecolor=_FIG_BG)
        self._fig.subplots_adjust(
            left=0.07, right=0.985, top=0.96, bottom=0.09, hspace=0.15,
        )
        self._canvas = FigureCanvasQTAgg(self._fig)
        self._canvas.mpl_connect("button_press_event", self._on_press)
        self._canvas.mpl_connect("button_release_event", self._on_release)
        self._canvas.mpl_connect("motion_notify_event", self._on_motion)
        self._canvas.mpl_connect("scroll_event", self._on_scroll)

        self._axes: list = []
        self._cursor_lines: list = []
        self._autoscale_y: bool = True  # rescale Y to visible range on zoom/pan
        # Drag-to-pan state
        self._pan_start: tuple[float, float, float] | None = None

        self.setObjectName("traceWidget")
        self.setStyleSheet(
            "QWidget#traceWidget { background: #1e1f22;"
            " border: 1px solid #3b3d43; border-radius: 6px; }"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.addWidget(self._canvas, stretch=1)

    def set_window_size(self, seconds: float) -> None:
        """Change the visible time window. Recenters on current cursor."""
        if seconds <= 0 or not self._axes:
            return
        self._visible_window_s = seconds
        # Recenter on current cursor position
        current = self._current_cursor_time()
        half = seconds / 2
        self._set_xlim_all(current - half, current + half)
        self._autoscale_y_to_visible()
        self._canvas.draw_idle()

    def zoom_in(self) -> None:
        """Halve the visible time window, centered on cursor."""
        self._zoom(0.5)

    def zoom_out(self) -> None:
        """Double the visible time window, centered on cursor."""
        self._zoom(2.0)

    def reset_zoom(self) -> None:
        """Restore the default window size and autoscale Y."""
        self.set_window_size(self._visible_window_s)

    def autoscale_y(self) -> None:
        """Rescale Y-axis of each subplot to fit its visible data."""
        self._autoscale_y_to_visible()
        self._canvas.draw_idle()

    def set_autoscale_y(self, enabled: bool) -> None:
        """Toggle whether Y autoscaling runs automatically on zoom/pan."""
        self._autoscale_y = enabled
        if enabled:
            self.autoscale_y()

    def load_session(self, signals: pd.DataFrame, events: pd.DataFrame,
                     default_channel: str = "green") -> None:
        """Load photometry signals and events into stacked subplots.

        Parameters
        ----------
        signals : DataFrame
            Must contain ``time_s`` plus one column per channel.
        events : DataFrame
            Must contain ``tone_on_s`` and ``outcome`` columns.
        default_channel : str
            Kept for API compatibility — all channels are shown regardless.
        """
        self._signals_df = signals
        self._events_df = events
        self._time = signals["time_s"].values
        self._channels = [c for c in signals.columns if c != "time_s"]
        self._draw_full()

    def set_signals(self, signals: pd.DataFrame) -> None:
        """Swap the signal DataFrame while preserving view state.

        Used when the user switches between signal variants (raw,
        different preprocessings). Keeps the current x-window and cursor
        position; rescales Y to fit the new data.
        """
        if self._events_df is None:
            self.load_session(signals, pd.DataFrame())
            return
        xlim = self._axes[0].get_xlim() if self._axes else None
        cursor_t = self._current_cursor_time()
        self._signals_df = signals
        self._time = signals["time_s"].values
        self._channels = [c for c in signals.columns if c != "time_s"]
        self._draw_full()
        if xlim is not None:
            self._set_xlim_all(xlim[0], xlim[1])
        for cursor in self._cursor_lines:
            cursor.set_xdata([cursor_t, cursor_t])
        self._autoscale_y_to_visible()
        self._canvas.draw_idle()

    def update_cursor(self, phot_time_s: float) -> None:
        """Move the cursor in all subplots to *phot_time_s*."""
        if not self._cursor_lines:
            return

        # Auto-pan if cursor is outside the visible window
        xlim = self._axes[0].get_xlim()
        margin = (xlim[1] - xlim[0]) * 0.1
        if phot_time_s < xlim[0] or phot_time_s > xlim[1] - margin:
            half_win = (xlim[1] - xlim[0]) / 2
            self._set_xlim_all(phot_time_s - half_win, phot_time_s + half_win)
            self._autoscale_y_to_visible()

        for cursor in self._cursor_lines:
            cursor.set_xdata([phot_time_s, phot_time_s])
        self._canvas.draw_idle()

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _draw_full(self) -> None:
        """Rebuild all subplots from scratch."""
        self._fig.clear()
        self._axes = []
        self._cursor_lines = []

        if self._signals_df is None or not self._channels:
            self._canvas.draw()
            return

        n = len(self._channels)
        time = self._time
        t_start = time[0]
        t_end = min(time[-1], t_start + self._visible_window_s)

        # Precompute event marker data
        events = self._events_df
        tone_times = np.array([])
        tone_outcomes = np.array([])
        end_times = np.array([])
        if events is not None and "tone_on_s" in events.columns:
            tone_times = events["tone_on_s"].values
            tone_outcomes = events.get(
                "outcome", pd.Series(np.full(len(tone_times), np.nan))
            ).values
        # Find a "trial end" column: reinforcement time, reward time,
        # or fall back to the next trial's start.
        if events is not None:
            for col in ("reinforcement_s", "reward_s", "trial_end_s",
                        "reward_on_s", "outcome_s"):
                if col in events.columns:
                    end_times = events[col].values
                    break
        if end_times.size == 0 and tone_times.size > 1:
            # Use next trial's tone_on as an approximate end marker
            end_times = np.concatenate([tone_times[1:], [np.nan]])

        first_ax = None
        for i, ch in enumerate(self._channels):
            ax = self._fig.add_subplot(n, 1, i + 1, sharex=first_ax)
            if first_ax is None:
                first_ax = ax

            signal = self._signals_df[ch].values
            color = _CHANNEL_COLORS.get(ch, _DEFAULT_COLOR)
            ax.plot(time, signal, color=color, linewidth=0.9, alpha=0.95, zorder=5)

            # Trial start lines — solid, color-coded by outcome, clearly visible
            for t, outcome in zip(tone_times, tone_outcomes):
                if np.isnan(t):
                    continue
                c = _WIN_COLOR if outcome == 0.0 else _LOSS_COLOR
                ax.axvline(t, color=c, alpha=0.55, linewidth=1.1, zorder=3)
            # Trial end lines — dashed gray
            for t in end_times:
                if np.isnan(t):
                    continue
                ax.axvline(t, color=_TRIAL_END_COLOR, alpha=0.45,
                           linewidth=0.9, linestyle="--", zorder=3)

            # Cursor on top
            cursor = ax.axvline(
                t_start, color=_CURSOR_COLOR, linewidth=1.6, zorder=10,
            )
            self._cursor_lines.append(cursor)

            # In-plot channel label
            ax.text(
                0.006, 0.92, ch,
                transform=ax.transAxes,
                fontsize=9, fontweight="bold",
                color=color,
                va="top", ha="left",
                bbox=dict(
                    boxstyle="round,pad=0.28",
                    facecolor=_AX_BG, edgecolor="none", alpha=0.85,
                ),
            )

            # Dark-theme styling
            ax.set_facecolor(_AX_BG)
            for spine in ("top", "right"):
                ax.spines[spine].set_visible(False)
            ax.spines["left"].set_color(_GRID)
            ax.spines["bottom"].set_color(_GRID)
            ax.tick_params(axis="both", labelsize=8, colors=_FG,
                           length=3, width=0.7)
            ax.yaxis.set_major_locator(MaxNLocator(3))
            ax.grid(True, axis="x", alpha=0.25, linewidth=0.5,
                    color=_GRID, zorder=1)
            ax.margins(x=0)

            if i < n - 1:
                ax.tick_params(labelbottom=False)
                ax.spines["bottom"].set_visible(False)
            else:
                ax.set_xlabel("Time (s)", fontsize=9, color=_FG)

            self._axes.append(ax)

        self._set_xlim_all(t_start, t_end)
        self._autoscale_y_to_visible()
        self._canvas.draw_idle()

    def _set_xlim_all(self, left: float, right: float) -> None:
        """Set x-limits on all subplots simultaneously."""
        # Clamp to data range
        if self._time is not None:
            left = max(self._time[0], left)
            right = min(self._time[-1], right)
        for ax in self._axes:
            ax.set_xlim(left, right)

    def _current_cursor_time(self) -> float:
        """Return the current cursor time, or the session start if unset."""
        if self._cursor_lines:
            try:
                return float(self._cursor_lines[0].get_xdata()[0])
            except (IndexError, TypeError):
                pass
        return float(self._time[0]) if self._time is not None else 0.0

    def _zoom(self, factor: float) -> None:
        """Scale the x-window by *factor*, centered on cursor."""
        if not self._axes:
            return
        xlim = self._axes[0].get_xlim()
        center = self._current_cursor_time()
        if center < xlim[0] or center > xlim[1]:
            center = (xlim[0] + xlim[1]) / 2
        half_range = (xlim[1] - xlim[0]) * factor / 2
        self._set_xlim_all(center - half_range, center + half_range)
        self._autoscale_y_to_visible()
        self._canvas.draw_idle()

    def _autoscale_y_to_visible(self) -> None:
        """Per-subplot: rescale Y to fit only the currently visible data."""
        if not self._autoscale_y or self._signals_df is None or self._time is None:
            return
        xlim = self._axes[0].get_xlim() if self._axes else (None, None)
        if xlim[0] is None:
            return
        mask = (self._time >= xlim[0]) & (self._time <= xlim[1])
        if not mask.any():
            return
        for ax, ch in zip(self._axes, self._channels):
            vals = self._signals_df[ch].values[mask]
            vals = vals[~np.isnan(vals)]
            if vals.size == 0:
                continue
            lo, hi = float(vals.min()), float(vals.max())
            if hi == lo:
                hi = lo + 1.0
            pad = (hi - lo) * 0.08
            ax.set_ylim(lo - pad, hi + pad)

    def _on_press(self, event) -> None:
        """Left-click seeks; right-click starts pan drag."""
        if event.button is None or event.inaxes not in self._axes:
            return
        btn = getattr(event.button, "value", event.button)
        if btn == 1 and event.xdata is not None:
            self.trace_clicked.emit(float(event.xdata))
        elif btn == 3 and event.xdata is not None:
            xlim = self._axes[0].get_xlim()
            self._pan_start = (event.xdata, xlim[0], xlim[1])

    def _on_motion(self, event) -> None:
        """Right-drag pans the visible window."""
        if self._pan_start is None or event.xdata is None:
            return
        start_x, xlim_lo, xlim_hi = self._pan_start
        dx = start_x - event.xdata
        self._set_xlim_all(xlim_lo + dx, xlim_hi + dx)
        self._autoscale_y_to_visible()
        self._canvas.draw_idle()

    def _on_release(self, event) -> None:
        self._pan_start = None

    def _on_scroll(self, event) -> None:
        """Scroll wheel zooms x-axis around the pointer."""
        if event.inaxes not in self._axes or event.xdata is None:
            return
        factor = 0.8 if event.button == "up" else 1.25
        xlim = self._axes[0].get_xlim()
        center = event.xdata
        half_range = (xlim[1] - xlim[0]) * factor / 2
        self._set_xlim_all(center - half_range, center + half_range)
        self._autoscale_y_to_visible()
        self._canvas.draw_idle()
