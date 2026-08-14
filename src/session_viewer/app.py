"""Main application window — assembles all widgets and wires signals.

Layout:
    ┌─────────────────────────┐
    │      VideoWidget        │  (hidden if no video)
    ├─────────────────────────┤
    │      TraceWidget        │
    ├────────────┬────────────┤
    │  InfoPanel │ placeholder │  (location tracker — future)
    └────────────┴────────────┘
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QAction, QKeySequence
from PyQt6.QtWidgets import (
    QComboBox, QDoubleSpinBox, QFileDialog, QHBoxLayout, QInputDialog,
    QLabel, QMainWindow, QPushButton, QSpinBox, QSplitter, QToolBar,
    QVBoxLayout, QWidget,
)

from session_viewer.argus_session import load_viewer_session

from session_viewer.arena import (
    ArenaCalibration,
    arena_path_for_video,
    detect_arena_corners_robust,
)
from session_viewer.arena.dialog import ArenaCalibrationDialog
from session_viewer.engine import PlaybackEngine
from session_viewer.info.trials import TrialStripWidget, backfill_efs
from session_viewer.info.widget import InfoPanel
from session_viewer.pose.loader import load_pose, pose_path_for_video
from session_viewer.sync import VideoSync
from session_viewer.trace.widget import TraceWidget
from session_viewer.tracking.tracker import HeadTracker
from session_viewer.tracking.widget import LocationTrackerWidget
from session_viewer.video.reader import VideoReader
from session_viewer.video.widget import VideoWidget

# Number of frames sampled across the video for robust arena detection.
# At ~50 ms per detection that's ~1 s total — fast enough to run on every
# video open, slow enough to wash out frames where the rat occludes a corner.
_ARENA_DETECT_FRAMES = 20


def _default_corners(image_size: tuple[int, int]) -> np.ndarray:
    """Fallback corner positions when auto-detection fails — a centered
    rectangle covering 60 % of the frame, in TL, TR, BR, BL order."""
    h, w = image_size
    mx = w * 0.20
    my = h * 0.20
    return np.array(
        [[mx, my], [w - mx, my], [w - mx, h - my], [mx, h - my]],
        dtype=np.float32,
    )


def _resolve_data_root(explicit: Path | None, session_path: Path | None) -> Path:
    """Best-effort ARGUS data root for the in-app session picker.

    Priority: explicit ``--root``; else infer from a CLI ``session_store`` path;
    else ``argus.resolve_data_root`` (honors ``ARGUS_DATA_ROOT`` / ``.env``); else
    ``./data``.
    """
    if explicit:
        return Path(explicit)
    if session_path:
        parts = Path(session_path).parts
        if "session_store" in parts:
            return Path(*parts[: parts.index("session_store")])
    try:
        from argus import resolve_data_root
        return Path(resolve_data_root())
    except Exception:
        return Path("data")


class MainWindow(QMainWindow):
    """Session viewer main window."""

    def __init__(
        self,
        session_path: Path | None = None,
        video_path: Path | None = None,
        sync_path: Path | None = None,
        data_root: Path | None = None,
    ) -> None:
        super().__init__()
        self.setWindowTitle("Session Viewer")
        self.resize(1480, 960)
        self._apply_theme()

        # Data root + discovered sessions for the in-app Animal/Session picker.
        self._data_root = _resolve_data_root(data_root, session_path)
        self._sessions: list = []

        # --- Core objects ---
        self._sync = VideoSync()
        if sync_path and sync_path.exists():
            self._sync = VideoSync.load(sync_path)

        self._tracker = HeadTracker()
        self._engine = PlaybackEngine(self._sync, tracker=self._tracker, parent=self)
        self._session = None
        self._video_path: Path | None = None
        self._arena: ArenaCalibration | None = None
        self._signal_labels: dict[str, str | None] = {}

        # --- Widgets ---
        self._video_widget = VideoWidget()
        self._trace_widget = TraceWidget()
        self._info_panel = InfoPanel()
        self._trial_strip = TrialStripWidget()
        self._location_widget = LocationTrackerWidget()

        # --- Layout: horizontal split — left column (video + [info | trials]),
        #            right column (trace + location tracker) ---
        info_row = QWidget()
        info_row_lay = QHBoxLayout(info_row)
        info_row_lay.setContentsMargins(0, 0, 0, 0)
        info_row_lay.setSpacing(8)
        info_row_lay.addWidget(self._info_panel, stretch=1)
        info_row_lay.addWidget(self._trial_strip, stretch=1)

        left_splitter = QSplitter(Qt.Orientation.Vertical)
        left_splitter.addWidget(self._video_widget)
        left_splitter.addWidget(info_row)
        left_splitter.setStretchFactor(0, 5)  # video
        left_splitter.setStretchFactor(1, 1)  # info + trials
        left_splitter.setSizes([620, 220])
        left_splitter.setChildrenCollapsible(False)

        right_splitter = QSplitter(Qt.Orientation.Vertical)
        right_splitter.addWidget(self._trace_widget)
        right_splitter.addWidget(self._location_widget)
        right_splitter.setStretchFactor(0, 3)  # trace
        right_splitter.setStretchFactor(1, 2)  # location (more room than before)
        right_splitter.setSizes([500, 340])
        right_splitter.setChildrenCollapsible(False)

        main_splitter = QSplitter(Qt.Orientation.Horizontal)
        main_splitter.addWidget(left_splitter)
        main_splitter.addWidget(right_splitter)
        main_splitter.setStretchFactor(0, 5)
        main_splitter.setStretchFactor(1, 5)
        main_splitter.setSizes([720, 720])
        main_splitter.setChildrenCollapsible(False)

        main_splitter.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCentralWidget(main_splitter)
        main_splitter.setFocus()

        # --- Navigation toolbar ---
        self._create_nav_toolbar()

        # --- Wire signals/slots ---
        self._wire_signals()

        # --- Menu ---
        self._create_menus()

        # --- Keyboard shortcuts ---
        self._create_shortcuts()

        # --- Populate the in-app Animal/Session picker. With no CLI session it
        #     auto-loads the first discovered session; an explicit --session /
        #     --video still works and overrides the picker default. ---
        self._populate_session_picker(auto_load=session_path is None)
        if session_path:
            self._load_session(session_path)
            self._select_in_picker(str(session_path))
        if video_path:
            self._load_video(video_path)
        if self._video_path is None:
            self._video_widget.hide()

    # ------------------------------------------------------------------
    # Signal wiring
    # ------------------------------------------------------------------

    def _wire_signals(self) -> None:
        # Engine -> tracking overlay + location map
        self._engine.position_ready.connect(self._on_position_ready)
        self._engine.seeked.connect(self._location_widget.clear_trail)
        self._engine.seeked.connect(self._video_widget.clear_overlay_trail)

        # Engine -> video display
        self._engine.frame_ready.connect(self._video_widget.set_frame)

        # Engine -> trace cursor
        self._engine.time_changed.connect(self._trace_widget.update_cursor)

        # Engine -> info panel
        self._engine.time_changed.connect(self._info_panel.update_info)

        # Engine -> trial strip
        self._engine.time_changed.connect(self._trial_strip.update_info)

        # Engine -> video slider (programmatic)
        self._engine.time_changed.connect(self._on_time_changed_slider)

        # Engine -> video time label
        self._engine.time_changed.connect(
            lambda t: self._video_widget.set_time_text(f"{t:.3f} s")
        )

        # Engine -> play button state
        self._engine.state_changed.connect(self._video_widget.update_play_button)

        # Video slider (user scrub) -> engine seek
        self._video_widget.slider_scrubbed.connect(self._on_slider_scrubbed)

        # Trace click -> engine seek
        self._trace_widget.trace_clicked.connect(self._engine.seek_to_phot_time)

        # Transport buttons
        self._video_widget.play_button.clicked.connect(self._engine.toggle)
        self._video_widget.step_back_button.clicked.connect(self._engine.step_backward)
        self._video_widget.step_forward_button.clicked.connect(self._engine.step_forward)
        self._video_widget.step_requested.connect(self._engine.seek_relative)

        # Click on video -> lock tracker on that pixel
        self._video_widget.video_clicked.connect(self._on_video_clicked)

        # Reflect current time into the toolbar spinbox without feedback loops
        self._engine.time_changed.connect(self._update_time_spin)

    # ------------------------------------------------------------------
    # Menus and shortcuts
    # ------------------------------------------------------------------

    def _apply_theme(self) -> None:
        """Apply a dark Qt stylesheet across the app."""
        self.setStyleSheet("""
            QMainWindow, QWidget {
                background-color: #1e1f22;
                color: #e5e7eb;
                font-family: "Helvetica Neue", "Segoe UI", Arial, sans-serif;
                font-size: 12px;
            }
            QToolBar {
                background: #26272b;
                border-bottom: 1px solid #0f1012;
                spacing: 4px;
                padding: 4px 6px;
            }
            QToolBar QLabel { color: #c7cbd1; }
            QPushButton {
                background-color: #2e3035;
                border: 1px solid #3b3d43;
                border-radius: 4px;
                padding: 4px 10px;
                color: #e5e7eb;
            }
            QPushButton:hover {
                background-color: #383a40;
                border-color: #5b5e66;
            }
            QPushButton:pressed { background-color: #42454c; }
            QPushButton:disabled { color: #6b7280; border-color: #2a2c31; }
            QSpinBox, QDoubleSpinBox, QComboBox {
                background-color: #26272b;
                border: 1px solid #3b3d43;
                border-radius: 4px;
                padding: 3px 6px;
                color: #e5e7eb;
                min-height: 20px;
            }
            QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {
                border-color: #3b82f6;
            }
            QComboBox::drop-down { border: none; }
            QSlider::groove:horizontal {
                height: 4px; background: #3b3d43; border-radius: 2px;
            }
            QSlider::handle:horizontal {
                background: #3b82f6; border: none; width: 14px;
                margin: -5px 0; border-radius: 7px;
            }
            QSplitter::handle { background: #0f1012; }
            QMenuBar {
                background: #26272b; color: #e5e7eb;
                border-bottom: 1px solid #0f1012;
            }
            QMenuBar::item:selected { background: #383a40; }
            QMenu { background: #26272b; color: #e5e7eb; border: 1px solid #3b3d43; }
            QMenu::item:selected { background: #383a40; }
            QStatusBar { background: #26272b; border-top: 1px solid #0f1012; color: #c7cbd1; }
        """)

    def _create_nav_toolbar(self) -> None:
        """Create a top toolbar with time/trial jump and window size controls."""
        tb = QToolBar("Navigation", self)
        tb.setMovable(False)
        self.addToolBar(tb)

        # Session picker — pick an animal, then a session; the viewer loads it
        # (and its paired video, if any) on the spot. No relaunch to switch.
        tb.addWidget(QLabel("  Animal: "))
        self._animal_combo = QComboBox()
        self._animal_combo.setMinimumWidth(80)
        self._animal_combo.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._animal_combo.currentTextChanged.connect(self._on_animal_changed)
        tb.addWidget(self._animal_combo)

        tb.addWidget(QLabel("  Session: "))
        self._session_combo = QComboBox()
        self._session_combo.setMinimumWidth(230)
        self._session_combo.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._session_combo.currentIndexChanged.connect(self._on_session_picked)
        tb.addWidget(self._session_combo)
        tb.addSeparator()

        tb.addWidget(QLabel("  Go to time: "))
        self._time_spin = QDoubleSpinBox()
        self._time_spin.setRange(0.0, 1e9)
        self._time_spin.setDecimals(3)
        self._time_spin.setSuffix(" s")
        self._time_spin.setSingleStep(1.0)
        self._time_spin.setMinimumWidth(110)
        self._time_spin.editingFinished.connect(self._on_goto_time)
        tb.addWidget(self._time_spin)

        tb.addSeparator()
        tb.addWidget(QLabel("  Trial: "))
        self._trial_spin = QSpinBox()
        self._trial_spin.setRange(1, 99999)
        self._trial_spin.setMinimumWidth(70)
        self._trial_spin.editingFinished.connect(self._on_goto_trial)
        tb.addWidget(self._trial_spin)

        prev_trial = QPushButton("\u25C0 Prev trial")
        prev_trial.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        prev_trial.clicked.connect(lambda: self._step_trial(-1))
        tb.addWidget(prev_trial)
        next_trial = QPushButton("Next trial \u25B6")
        next_trial.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        next_trial.clicked.connect(lambda: self._step_trial(+1))
        tb.addWidget(next_trial)

        tb.addSeparator()
        tb.addWidget(QLabel("  Speed: "))
        self._speed_combo = QComboBox()
        self._speed_combo.addItems(
            ["0.1x", "0.25x", "0.5x", "1x", "1.5x", "2x", "4x", "8x"]
        )
        self._speed_combo.setCurrentText("1x")
        self._speed_combo.currentTextChanged.connect(self._on_speed_changed)
        tb.addWidget(self._speed_combo)

        tb.addSeparator()
        tb.addWidget(QLabel("  Signal: "))
        self._signal_combo = QComboBox()
        self._signal_combo.setMinimumWidth(180)
        self._signal_combo.currentTextChanged.connect(self._on_signal_variant_changed)
        tb.addWidget(self._signal_combo)

        tb.addSeparator()
        tb.addWidget(QLabel("  Window: "))
        self._window_combo = QComboBox()
        self._window_combo.addItems(
            ["1 s", "5 s", "10 s", "30 s", "60 s", "2 min", "5 min", "10 min"]
        )
        self._window_combo.setCurrentText("60 s")
        self._window_combo.currentTextChanged.connect(self._on_window_changed)
        tb.addWidget(self._window_combo)

        tb.addSeparator()
        for btn, tip, handler in (
            (QPushButton("\U0001F50D +"), "Zoom in (halve time window)",
             lambda: self._trace_widget.zoom_in()),
            (QPushButton("\U0001F50D \u2212"), "Zoom out (double time window)",
             lambda: self._trace_widget.zoom_out()),
            (QPushButton("Fit Y"), "Rescale Y-axis to visible data",
             lambda: self._trace_widget.autoscale_y()),
            (QPushButton("Reset"), "Reset view to selected window size",
             lambda: self._trace_widget.reset_zoom()),
        ):
            btn.setToolTip(tip)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.clicked.connect(handler)
            tb.addWidget(btn)

    def _create_menus(self) -> None:
        file_menu = self.menuBar().addMenu("&File")

        open_session = QAction("Open &Session...", self)
        open_session.setShortcut(QKeySequence("Ctrl+O"))
        open_session.triggered.connect(self._on_open_session)
        file_menu.addAction(open_session)

        open_video = QAction("Open &Video...", self)
        open_video.setShortcut(QKeySequence("Ctrl+Shift+O"))
        open_video.triggered.connect(self._on_open_video)
        file_menu.addAction(open_video)

        open_pose = QAction("Open &Pose Cache...", self)
        open_pose.triggered.connect(self._on_open_pose)
        file_menu.addAction(open_pose)

        clear_pose = QAction("&Clear Pose Cache (use live tracker)", self)
        clear_pose.triggered.connect(self._on_clear_pose)
        file_menu.addAction(clear_pose)

        file_menu.addSeparator()

        arena_menu = self.menuBar().addMenu("&Arena")

        calibrate_arena = QAction("&Calibrate Arena Corners...", self)
        calibrate_arena.triggered.connect(self._on_calibrate_arena)
        arena_menu.addAction(calibrate_arena)

        clear_arena = QAction("Clear Arena &Calibration", self)
        clear_arena.triggered.connect(self._on_clear_arena)
        arena_menu.addAction(clear_arena)

        sync_menu = self.menuBar().addMenu("S&ync")

        set_offset = QAction("Set &Offset...", self)
        set_offset.triggered.connect(self._on_set_offset)
        sync_menu.addAction(set_offset)

        set_sync_point = QAction("Set Sync &Point (current video → trace click)", self)
        set_sync_point.setShortcut(QKeySequence("Ctrl+P"))
        set_sync_point.triggered.connect(self._on_set_sync_point)
        sync_menu.addAction(set_sync_point)

        save_sync = QAction("&Save Sync...", self)
        save_sync.triggered.connect(self._on_save_sync)
        sync_menu.addAction(save_sync)

        help_menu = self.menuBar().addMenu("&Help")
        shortcuts = QAction("&Keyboard Shortcuts", self)
        shortcuts.setShortcut(QKeySequence("?"))
        shortcuts.triggered.connect(self._show_shortcuts)
        help_menu.addAction(shortcuts)

    def _create_shortcuts(self) -> None:
        def add(name: str, keys, handler) -> None:
            act = QAction(name, self)
            if isinstance(keys, (list, tuple)):
                act.setShortcuts([QKeySequence(k) for k in keys])
            else:
                act.setShortcut(QKeySequence(keys))
            # WindowShortcut + focus-return-after-edit strategy: shortcuts
            # work anywhere in the window unless a spinbox is being edited.
            act.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
            act.triggered.connect(handler)
            self.addAction(act)

        # --- Playback ---
        add("Play/Pause", Qt.Key.Key_Space, self._engine.toggle)
        add("Play/Pause (K)", "K", self._engine.toggle)

        # --- Seeking ---
        # Frame-accurate step
        add("Frame Back", Qt.Key.Key_Left, self._engine.step_backward)
        add("Frame Forward", Qt.Key.Key_Right, self._engine.step_forward)
        # 1-second jumps
        add("Back 1 s", "Shift+Left", lambda: self._engine.seek_relative(-1.0))
        add("Forward 1 s", "Shift+Right", lambda: self._engine.seek_relative(+1.0))
        add("Back 1 s (J)", "J", lambda: self._engine.seek_relative(-1.0))
        add("Forward 1 s (L)", "L", lambda: self._engine.seek_relative(+1.0))
        # 10-second jumps
        add("Back 10 s", "Ctrl+Left", lambda: self._engine.seek_relative(-10.0))
        add("Forward 10 s", "Ctrl+Right", lambda: self._engine.seek_relative(+10.0))

        # --- Trial navigation ---
        add("Previous Trial", Qt.Key.Key_PageUp, lambda: self._step_trial(-1))
        add("Next Trial", Qt.Key.Key_PageDown, lambda: self._step_trial(+1))
        add("Previous Trial ([)", "[", lambda: self._step_trial(-1))
        add("Next Trial (])", "]", lambda: self._step_trial(+1))

        # --- Zoom ---
        add("Zoom In", ["+", "=", "Ctrl++"],
            lambda: self._trace_widget.zoom_in())
        add("Zoom Out", ["-", "Ctrl+-"],
            lambda: self._trace_widget.zoom_out())
        add("Reset Zoom", "0",
            lambda: self._trace_widget.reset_zoom())
        add("Fit Y", "Y", lambda: self._trace_widget.autoscale_y())

    # ------------------------------------------------------------------
    # Slot handlers
    # ------------------------------------------------------------------

    def _on_time_changed_slider(self, phot_time_s: float) -> None:
        """Update video slider to reflect current time."""
        if self._engine.has_video:
            total = self._engine.video_duration_s
            if total > 0:
                video_time = self._sync.phot_to_video(phot_time_s)
                fraction = max(0.0, min(1.0, video_time / total))
                self._video_widget.set_slider_value(fraction)

    def _on_slider_scrubbed(self, fraction: float) -> None:
        """Handle user slider scrub — convert fraction to phot time."""
        if self._engine.has_video:
            video_time = fraction * self._engine.video_duration_s
            phot_time = self._sync.video_to_phot(video_time)
            self._engine.seek_to_phot_time(phot_time)

    def _show_shortcuts(self) -> None:
        """Pop up a list of all keyboard shortcuts."""
        from PyQt6.QtWidgets import QMessageBox
        text = """
<b>Playback</b><br>
Space, K — Play / Pause<br>
← → — Step one frame<br>
Shift+←, J — Back 1 s  &nbsp;&nbsp;Shift+→, L — Forward 1 s<br>
Ctrl+← — Back 10 s &nbsp;&nbsp;Ctrl+→ — Forward 10 s<br>
<br>
<b>Trials</b><br>
PageUp, [ — Previous trial &nbsp;&nbsp;PageDown, ] — Next trial<br>
<br>
<b>Zoom / View</b><br>
+ / = — Zoom in &nbsp;&nbsp;− — Zoom out &nbsp;&nbsp;0 — Reset<br>
Y — Fit Y-axis &nbsp;&nbsp;Scroll wheel — Zoom on cursor<br>
Right-click drag on trace — Pan<br>
<br>
<b>File / Sync</b><br>
Ctrl+O — Open session &nbsp;&nbsp;Ctrl+Shift+O — Open video<br>
Ctrl+P — Set sync point<br>
? — Show this help
        """
        QMessageBox.information(self, "Keyboard Shortcuts", text.strip())

    def _on_video_clicked(self, x_frac: float, y_frac: float) -> None:
        """Lock the head tracker on the clicked pixel."""
        size = self._engine.frame_size
        if size is None:
            return
        h, w = size
        x = x_frac * w
        y = y_frac * h
        self._tracker.lock_at(x, y)
        # Clear stale trail so the new lock starts a fresh path
        self._location_widget.clear_trail()
        self._video_widget.clear_overlay_trail()
        self.statusBar().showMessage(
            f"Head tracker locked at ({x:.0f}, {y:.0f}) — will follow nearest white blob",
            4000,
        )
        # Immediately re-process current frame so the dot jumps to the new lock
        self._engine.seek_to_phot_time(self._engine.current_phot_time)

    def _on_position_ready(self, position) -> None:
        """Forward tracker output to the video overlay and location map."""
        size = self._engine.frame_size
        # Always update location widget first (it owns the trail buffer)
        if size is not None:
            self._location_widget.set_frame_size(size[0], size[1])
        self._location_widget.update_position(position)

        if size is None:
            return
        h, w = size
        # Build a short trail (last ~30 positions = 1 s) in fraction coords
        trail_pts = list(self._location_widget._trail)[-30:]
        trail_frac = [(x / w, y / h) for (x, y) in trail_pts]
        if position.found:
            self._video_widget.set_overlay_position(
                position.x / w, position.y / h, position.confidence,
                trail=trail_frac,
            )
        else:
            self._video_widget.set_overlay_position(None, None, 0.0,
                                                    trail=trail_frac)

    def _release_focus(self) -> None:
        """Return focus to the main window so keyboard shortcuts work."""
        self.centralWidget().setFocus()

    def _on_goto_time(self) -> None:
        """Jump to the time entered in the toolbar spinbox."""
        self._engine.seek_to_phot_time(self._time_spin.value())
        self._release_focus()

    def _on_goto_trial(self) -> None:
        """Jump to the given trial's tone_on_s (or trial_start_s)."""
        if self._session is None:
            return
        trial_num = self._trial_spin.value()
        events = self._session.events
        if "trial_number" not in events.columns:
            return
        match = events[events["trial_number"] == trial_num]
        if match.empty:
            return
        row = match.iloc[0]
        t = row.get("tone_on_s", row.get("trial_start_s", None))
        if t is not None and not pd.isna(t):
            self._engine.seek_to_phot_time(float(t))
        self._release_focus()

    def _step_trial(self, direction: int) -> None:
        """Move to the neighboring trial in *direction* (+1 or -1)."""
        if self._session is None:
            return
        events = self._session.events
        if "trial_number" not in events.columns or "tone_on_s" not in events.columns:
            return
        times = events["tone_on_s"].values
        trials = events["trial_number"].values
        t_now = self._engine.current_phot_time
        if direction > 0:
            idx = np.searchsorted(times, t_now + 1e-6, side="left")
        else:
            idx = np.searchsorted(times, t_now - 1e-6, side="right") - 1
        idx = int(np.clip(idx, 0, len(times) - 1))
        t = times[idx]
        if not np.isnan(t):
            self._trial_spin.blockSignals(True)
            self._trial_spin.setValue(int(trials[idx]))
            self._trial_spin.blockSignals(False)
            self._engine.seek_to_phot_time(float(t))

    def _on_speed_changed(self, text: str) -> None:
        """Handle playback-speed combo change (e.g. '0.5x', '2x')."""
        try:
            speed = float(text.rstrip("xX"))
        except ValueError:
            return
        self._engine.set_playback_speed(speed)
        self._release_focus()

    def _on_signal_variant_changed(self, label: str) -> None:
        """Switch the trace display to a different signal variant."""
        if self._session is None or not label:
            return
        method = self._signal_labels.get(label)
        try:
            df = self._session.get_signals(method)
        except Exception as exc:
            self.statusBar().showMessage(
                f"Signal variant '{label}' failed: {type(exc).__name__}: {exc}",
                6000,
            )
            return
        self._trace_widget.set_signals(df)
        self.statusBar().showMessage(f"Showing signal: {label}", 3000)
        self._release_focus()

    def _populate_signal_combo(self) -> None:
        """Fill the signal-variant combo based on what the session supports.

        Label → method string mapping is stored on ``_signal_labels`` and
        passed to :meth:`PhotometrySession.get_signals`. ``None`` means
        the baked-in default (available only for preprocessed files).
        """
        self._signal_combo.blockSignals(True)
        self._signal_combo.clear()
        self._signal_labels = {}

        if self._session.has_baked_signals():
            loaded_method = self._session.preprocessing.get("method", "identity")
            loaded_label = f"Processed (loaded: {loaded_method})"
            self._signal_labels[loaded_label] = None
            self._signal_combo.addItem(loaded_label)

        self._signal_labels["Raw"] = "raw"
        self._signal_combo.addItem("Raw")

        has_control = "control" in self._session.raw.columns
        has_fs = float(self._session.metadata.get("fs", 0.0)) > 0
        if has_fs:
            if has_control:
                self._signal_labels["Isosbestic dF/F"] = "isosbestic_dff"
                self._signal_combo.addItem("Isosbestic dF/F")
                self._signal_labels["Detrend + Isosbestic dF/F"] = (
                    "detrend_isosbestic_dff"
                )
                self._signal_combo.addItem("Detrend + Isosbestic dF/F")
            self._signal_labels["Moving avg z-score"] = "moving_avg_zscore"
            self._signal_combo.addItem("Moving avg z-score")

        default_label = next(iter(self._signal_labels))
        self._signal_combo.setCurrentText(default_label)
        self._signal_combo.blockSignals(False)

    def _on_window_changed(self, text: str) -> None:
        """Handle window-size combo change (e.g. '30 s', '2 min')."""
        parts = text.split()
        if len(parts) < 2:
            return
        try:
            value = float(parts[0])
        except ValueError:
            return
        unit = parts[1].lower()
        seconds = value * 60 if unit.startswith("min") else value
        self._trace_widget.set_window_size(seconds)
        self._release_focus()

    def _update_time_spin(self, phot_time_s: float) -> None:
        """Update time spinbox without triggering its editingFinished signal."""
        self._time_spin.blockSignals(True)
        self._time_spin.setValue(phot_time_s)
        self._time_spin.blockSignals(False)

    def _on_open_session(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Open Session", "", "HDF5 Files (*.h5);;All Files (*)"
        )
        if path:
            self._load_session(Path(path))

    def _on_open_video(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Open Video", "", "Video Files (*.mp4 *.avi *.mkv);;All Files (*)"
        )
        if path:
            self._load_video(Path(path))

    def _on_set_offset(self) -> None:
        value, ok = QInputDialog.getDouble(
            self, "Set Sync Offset",
            "Offset (seconds):\n"
            "(positive = video started before photometry)",
            value=self._sync.offset_s, decimals=4,
            min=-10000.0, max=10000.0,
        )
        if ok:
            self._sync.offset_s = value

    def _on_set_sync_point(self) -> None:
        """Calibrate sync from current video time.

        After pressing this, the next click on the trace sets the
        corresponding photometry time, computing the offset.
        """
        if not self._engine.has_video:
            return
        video_time = self._sync.phot_to_video(self._engine.current_phot_time)
        # Temporarily connect trace click to calibration
        self._pending_video_time = video_time
        self.statusBar().showMessage(
            "Click on the trace at the matching event to set sync point..."
        )
        self._trace_widget.trace_clicked.disconnect(self._engine.seek_to_phot_time)
        self._trace_widget.trace_clicked.connect(self._finish_sync_calibration)

    def _finish_sync_calibration(self, phot_time_s: float) -> None:
        """Complete sync calibration with the clicked trace time."""
        self._sync.calibrate(self._pending_video_time, phot_time_s)
        self.statusBar().showMessage(
            f"Sync offset set to {self._sync.offset_s:.4f} s", 5000
        )
        # Restore normal trace click behavior
        self._trace_widget.trace_clicked.disconnect(self._finish_sync_calibration)
        self._trace_widget.trace_clicked.connect(self._engine.seek_to_phot_time)

    def _on_save_sync(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Sync File", "", "YAML Files (*.yaml);;All Files (*)"
        )
        if path:
            self._sync.save(Path(path))

    # ------------------------------------------------------------------
    # Session picker (in-app Animal/Session selection)
    # ------------------------------------------------------------------

    def _populate_session_picker(self, auto_load: bool = True) -> None:
        """Discover built sessions and fill the Animal dropdown."""
        from session_viewer.sessions import animals as _animals
        from session_viewer.sessions import discover_sessions
        try:
            self._sessions = discover_sessions(self._data_root)
        except Exception:
            self._sessions = []
        self._animal_combo.blockSignals(True)
        self._animal_combo.clear()
        for a in _animals(self._sessions):
            self._animal_combo.addItem(a)
        self._animal_combo.blockSignals(False)
        if self._animal_combo.count():
            self._on_animal_changed(
                self._animal_combo.currentText(), auto_load=auto_load
            )
        else:
            self.statusBar().showMessage(
                f"No built sessions under {self._data_root}/session_store — "
                "run `python scripts/build_dataset.py`.", 10000
            )

    def _on_animal_changed(self, animal: str, auto_load: bool = True) -> None:
        """Refill the Session dropdown for *animal*; optionally load the first."""
        from session_viewer.sessions import sessions_for_animal
        if not animal:
            return
        self._session_combo.blockSignals(True)
        self._session_combo.clear()
        for s in sessions_for_animal(self._sessions, animal):
            self._session_combo.addItem(s.label, s)
        self._session_combo.blockSignals(False)
        if auto_load and self._session_combo.count():
            self._on_session_picked(0)

    def _on_session_picked(self, index: int) -> None:
        """Load the session selected in the Session dropdown."""
        if index < 0:
            return
        info = self._session_combo.itemData(index)
        if info is not None:
            self._load_session_info(info)

    def _load_session_info(self, info) -> None:
        """Load a discovered ``SessionInfo`` — its store + paired video (if any)."""
        self.statusBar().showMessage(f"Loading {info.session_id}…", 3000)
        try:
            self._load_session(info.session_h5)
        except Exception as exc:
            self.statusBar().showMessage(
                f"Failed to load {info.session_id}: {type(exc).__name__}: {exc}",
                8000,
            )
            return
        if info.video is not None:
            self._load_video(info.video)
        else:
            self._engine.close()
            self._video_path = None
            self._video_widget.hide()
            self._location_widget.set_tracking_mode(True)  # no video -> no pose warning

    def _select_in_picker(self, session_path: str) -> None:
        """Reflect a CLI-opened session in the dropdowns without reloading it."""
        sid = Path(session_path).stem
        match = next((s for s in self._sessions if s.session_id == sid), None)
        if match is None:
            return
        self._animal_combo.blockSignals(True)
        self._animal_combo.setCurrentText(match.animal_id)
        self._animal_combo.blockSignals(False)
        self._on_animal_changed(match.animal_id, auto_load=False)
        for i in range(self._session_combo.count()):
            data = self._session_combo.itemData(i)
            if data is not None and data.session_id == sid:
                self._session_combo.blockSignals(True)
                self._session_combo.setCurrentIndex(i)
                self._session_combo.blockSignals(False)
                return

    # ------------------------------------------------------------------
    # Data loading
    # ------------------------------------------------------------------

    def _load_session(self, path: Path) -> None:
        """Load a photometry session and populate all widgets."""
        self._session = load_viewer_session(path)

        # EFS (sampled_both_wells) isn't produced by the photometry extraction
        # pipeline — compute it here from the source CSV if missing.
        self._session.events, efs_status = backfill_efs(
            self._session.events, self._session.metadata
        )
        self.statusBar().showMessage(efs_status, 8000)
        print(efs_status)

        # Time bounds come from raw — always populated, even for extracted files.
        time_s = self._session.raw["time_s"].values
        self._engine.set_phot_bounds(time_s[0], time_s[-1])

        self._info_panel.load_session(self._session.metadata, self._session.events)
        self._trial_strip.load_session(self._session.events)

        self._populate_signal_combo()
        initial_label = self._signal_combo.currentText()
        initial_df = self._session.get_signals(self._signal_labels[initial_label])
        default_ch = "green"
        channels = [c for c in initial_df.columns if c != "time_s"]
        if default_ch not in channels and channels:
            default_ch = channels[0]
        self._trace_widget.load_session(
            initial_df, self._session.events, default_ch
        )

        # Configure toolbar ranges from session data
        self._time_spin.setRange(float(time_s[0]), float(time_s[-1]))
        if "trial_number" in self._session.events.columns:
            trials = self._session.events["trial_number"].dropna()
            if len(trials) > 0:
                self._trial_spin.setRange(int(trials.min()), int(trials.max()))
        self.setWindowTitle(
            f"Session Viewer — {self._session.metadata.get('animal_id', '?')} "
            f"({self._session.metadata.get('session_date', '?')})"
        )

    def _load_video(self, path: Path) -> None:
        """Open a video file for synchronized playback."""
        self._engine.open_video(path)
        self._video_path = path
        self._video_widget.show()
        # Auto-detect a pose cache next to the video (DLC SuperAnimal output)
        self._try_load_pose(pose_path_for_video(path), announce=True)
        # Auto-load any saved arena calibration; if none exists we leave
        # the user to invoke "Calibrate Arena..." themselves rather than
        # interrupting them with a dialog every video open.
        self._try_load_arena(arena_path_for_video(path), announce=True)
        # Show first frame
        self._engine.seek_to_phot_time(self._engine.current_phot_time)

    def _try_load_pose(self, path: Path, *, announce: bool) -> bool:
        """Attach a pose cache to the engine. Returns True on success."""
        if not path.exists():
            self._location_widget.set_tracking_mode(False)  # warn: approximate
            if announce:
                self.statusBar().showMessage(
                    "No pose cache found — using click-to-lock tracker. "
                    "Generate one with: session-viewer-extract-pose <video>",
                    8000,
                )
            return False
        try:
            pose = load_pose(path)
        except Exception as exc:  # noqa: BLE001
            self._location_widget.set_tracking_mode(False)  # warn: approximate
            self.statusBar().showMessage(
                f"Failed to load pose cache {path.name}: "
                f"{type(exc).__name__}: {exc}",
                8000,
            )
            return False
        self._engine.set_pose(pose)
        self._location_widget.set_tracking_mode(True)   # accurate pose loaded
        self._location_widget.clear_trail()
        self._video_widget.clear_overlay_trail()
        self.statusBar().showMessage(
            f"Using pose cache ({pose.model_name}, "
            f"{pose.n_frames} frames @ {pose.fps:.1f} fps)",
            6000,
        )
        return True

    def _on_open_pose(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Open Pose Cache", "", "HDF5 Files (*.h5);;All Files (*)"
        )
        if path:
            self._try_load_pose(Path(path), announce=True)

    def _on_clear_pose(self) -> None:
        """Detach any loaded pose cache and revert to the live tracker."""
        self._engine.set_pose(None)
        self._location_widget.set_tracking_mode(False)  # warn: approximate
        self._location_widget.clear_trail()
        self._video_widget.clear_overlay_trail()
        self.statusBar().showMessage(
            "Pose cache detached — click the rat's head to use the live tracker",
            6000,
        )

    # ------------------------------------------------------------------
    # Arena calibration
    # ------------------------------------------------------------------

    def _try_load_arena(self, path: Path, *, announce: bool) -> bool:
        """Apply a saved arena calibration if one exists at *path*."""
        if not path.exists():
            if announce:
                self.statusBar().showMessage(
                    "No arena calibration found — choose Arena → "
                    "Calibrate Arena Corners… to set one up.",
                    8000,
                )
            return False
        try:
            arena = ArenaCalibration.load(path)
        except Exception as exc:  # noqa: BLE001
            self.statusBar().showMessage(
                f"Failed to load arena calibration {path.name}: "
                f"{type(exc).__name__}: {exc}",
                8000,
            )
            return False
        self._apply_arena(arena)
        self.statusBar().showMessage(
            f"Loaded arena calibration ({arena.source}, "
            f"confidence {arena.confidence:.0%})",
            6000,
        )
        return True

    def _apply_arena(self, arena: ArenaCalibration | None) -> None:
        """Push *arena* (or None) to all widgets that depend on it."""
        self._arena = arena
        self._location_widget.set_arena(arena)
        if arena is None:
            self._video_widget.set_arena_corners(None)
            return
        h, w = arena.image_size
        if h <= 0 or w <= 0:
            self._video_widget.set_arena_corners(None)
            return
        corners_frac = [
            (float(x) / w, float(y) / h) for (x, y) in arena.corners
        ]
        self._video_widget.set_arena_corners(corners_frac)

    def _on_calibrate_arena(self) -> None:
        """Run auto-detect → confirm dialog → save."""
        if self._video_path is None or not self._video_path.exists():
            self.statusBar().showMessage(
                "Open a video first (File → Open Video…) before calibrating the arena.",
                6000,
            )
            return
        self.statusBar().showMessage(
            f"Sampling {_ARENA_DETECT_FRAMES} frames for arena auto-detection…"
        )
        try:
            sampled, image_size = self._sample_frames_for_detection()
        except Exception as exc:  # noqa: BLE001
            self.statusBar().showMessage(
                f"Frame sampling failed: {type(exc).__name__}: {exc}", 8000,
            )
            return
        if not sampled:
            self.statusBar().showMessage(
                "Could not read any frames from the video.", 6000,
            )
            return

        result = detect_arena_corners_robust(sampled)
        if result.ok:
            initial = result.corners
            confidence = result.confidence
            self.statusBar().showMessage(
                f"Auto-detected arena from {result.n_frames}/"
                f"{len(sampled)} frames (confidence {confidence:.0%}). "
                "Review and adjust if needed.",
                6000,
            )
        else:
            initial = _default_corners(image_size)
            confidence = 0.0
            self.statusBar().showMessage(
                f"Auto-detection failed ({result.reason}). "
                "Drag the corners onto the arena floor.",
                8000,
            )

        # Use a frame from the middle of the sample for display.
        display_frame = sampled[len(sampled) // 2]
        dialog = ArenaCalibrationDialog(
            rgb_frame=display_frame,
            initial_corners=initial,
            image_size=image_size,
            confidence=confidence,
            auto_source=result.ok,
            parent=self,
        )
        if dialog.exec() != dialog.DialogCode.Accepted:
            self.statusBar().showMessage("Arena calibration cancelled.", 4000)
            return
        calibration = dialog.result_calibration()
        if calibration is None:
            return

        save_path = arena_path_for_video(self._video_path)
        try:
            calibration.save(save_path)
        except Exception as exc:  # noqa: BLE001
            self.statusBar().showMessage(
                f"Could not save calibration: {type(exc).__name__}: {exc}",
                8000,
            )
            return
        self._apply_arena(calibration)
        self.statusBar().showMessage(
            f"Arena calibration saved to {save_path.name}.", 6000,
        )

    def _on_clear_arena(self) -> None:
        """Detach any active arena calibration without deleting the saved file."""
        if self._arena is None:
            self.statusBar().showMessage("No arena calibration is active.", 4000)
            return
        self._apply_arena(None)
        self.statusBar().showMessage(
            "Arena calibration cleared (saved file is preserved).", 5000,
        )

    def _sample_frames_for_detection(
        self,
    ) -> tuple[list[np.ndarray], tuple[int, int]]:
        """Sample frames evenly across the open video for auto-detection.

        Uses a fresh :class:`VideoReader` so we don't disturb the
        playback engine's seek position. Returns the frames and the
        ``(height, width)`` of the source video.
        """
        if self._video_path is None:
            return [], (0, 0)
        reader = VideoReader(self._video_path)
        try:
            duration = reader.duration_s if reader.duration_s > 0 else 0.0
            # Avoid the very first/last 5 % to skip black frames or fades.
            if duration > 0:
                t0 = duration * 0.05
                t1 = duration * 0.95
                ts = np.linspace(t0, t1, _ARENA_DETECT_FRAMES)
            else:
                ts = np.zeros(1)
            sampled: list[np.ndarray] = []
            image_size = (0, 0)
            for t in ts:
                frame = reader.seek_to_time(float(t))
                if frame is not None:
                    sampled.append(frame)
                    if image_size == (0, 0):
                        image_size = (frame.shape[0], frame.shape[1])
        finally:
            reader.close()
        return sampled, image_size

    def closeEvent(self, event) -> None:
        self._engine.close()
        super().closeEvent(event)
