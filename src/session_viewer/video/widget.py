"""Video display widget with transport controls and scrub slider."""

from __future__ import annotations

from PyQt6.QtCore import pyqtSignal, Qt
from PyQt6.QtGui import QBrush, QColor, QImage, QMouseEvent, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import (
    QHBoxLayout, QLabel, QPushButton, QSlider, QStyle,
    QStyleOptionSlider, QVBoxLayout, QWidget,
)


# Step sizes (seconds) for transport shortcut buttons
_STEP_SIZES_S = [-10.0, -1.0, 1.0, 10.0]


class _ClickableLabel(QLabel):
    """QLabel that emits a ``clicked(x, y)`` signal on left-click."""

    clicked = pyqtSignal(int, int)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(event.pos().x(), event.pos().y())
            event.accept()
            return
        super().mousePressEvent(event)


class ClickableSlider(QSlider):
    """QSlider that jumps to the clicked position on left-click.

    Default Qt behavior steps by pageStep on groove click — users expect
    scrubbing to the exact click position.
    """

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            opt = QStyleOptionSlider()
            self.initStyleOption(opt)
            handle_rect = self.style().subControlRect(
                QStyle.ComplexControl.CC_Slider, opt,
                QStyle.SubControl.SC_SliderHandle, self,
            )
            # If the click is on the handle itself, let Qt handle the drag
            if handle_rect.contains(event.pos()):
                super().mousePressEvent(event)
                return
            # Otherwise jump to the clicked position
            if self.orientation() == Qt.Orientation.Horizontal:
                pos = event.pos().x()
                span = self.width()
            else:
                pos = event.pos().y()
                span = self.height()
            value = QStyle.sliderValueFromPosition(
                self.minimum(), self.maximum(), pos, span,
                opt.upsideDown,
            )
            self.setValue(value)
            self.sliderMoved.emit(value)
            event.accept()
            return
        super().mousePressEvent(event)


class VideoWidget(QWidget):
    """Video display with play/pause, step, and timeline slider.

    Signals
    -------
    slider_scrubbed(float)
        Emitted with the scrubbed position as a fraction [0, 1],
        only when the user drags the slider (not programmatic updates).
    """

    slider_scrubbed = pyqtSignal(float)
    step_requested = pyqtSignal(float)  # seconds, positive = forward
    video_clicked = pyqtSignal(float, float)  # x_frac, y_frac — for lock-on-click

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._programmatic = False
        self._overlay_pos: tuple[float, float, float] | None = None
        self._overlay_trail: list[tuple[float, float]] = []  # fractions
        self._arena_corners_frac: list[tuple[float, float]] | None = None

        # --- Video display ---
        self._display = _ClickableLabel()
        self._display.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._display.setMinimumSize(320, 240)
        self._display.setStyleSheet(
            "background-color: #111827; border-radius: 6px;"
        )
        self._display.setMouseTracking(False)
        self._display.setCursor(Qt.CursorShape.CrossCursor)
        self._display.clicked.connect(self._on_display_clicked)

        # --- Transport controls ---
        # FocusPolicy.NoFocus prevents buttons from capturing keyboard focus
        # so arrow-key shortcuts keep working after a button click.
        self._play_btn = QPushButton("\u25B6")
        self._play_btn.setFixedWidth(40)
        self._play_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._step_back_btn = QPushButton("\u25C0|")
        self._step_back_btn.setFixedWidth(40)
        self._step_back_btn.setToolTip("Previous frame (Left)")
        self._step_back_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._step_fwd_btn = QPushButton("|\u25B6")
        self._step_fwd_btn.setFixedWidth(40)
        self._step_fwd_btn.setToolTip("Next frame (Right)")
        self._step_fwd_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._time_label = QLabel("0.000 s")
        self._time_label.setMinimumWidth(80)

        # Multi-step buttons (-10s, -1s, +1s, +10s)
        self._jump_buttons: list[QPushButton] = []
        jump_layout = QHBoxLayout()
        jump_layout.setSpacing(2)
        for delta in _STEP_SIZES_S:
            label = f"{delta:+.0f}s"
            btn = QPushButton(label)
            btn.setFixedWidth(45)
            btn.setToolTip(f"Jump {delta:+.0f} seconds")
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.clicked.connect(lambda _=False, d=delta: self.step_requested.emit(d))
            self._jump_buttons.append(btn)
            jump_layout.addWidget(btn)

        transport = QHBoxLayout()
        transport.addWidget(self._step_back_btn)
        transport.addWidget(self._play_btn)
        transport.addWidget(self._step_fwd_btn)
        transport.addSpacing(12)
        transport.addLayout(jump_layout)
        transport.addSpacing(12)
        transport.addWidget(self._time_label)
        transport.addStretch()

        # --- Timeline slider ---
        self._slider = ClickableSlider(Qt.Orientation.Horizontal)
        self._slider.setRange(0, 10000)  # fine-grained position
        self._slider.sliderMoved.connect(self._on_slider_moved)

        # --- Layout ---
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        layout.addWidget(self._display, stretch=1)
        layout.addLayout(transport)
        layout.addWidget(self._slider)
        self._time_label.setStyleSheet(
            "color: #c7cbd1; font-family: Menlo, Consolas, monospace; "
            "font-size: 12px;"
        )

    @property
    def play_button(self) -> QPushButton:
        return self._play_btn

    @property
    def step_back_button(self) -> QPushButton:
        return self._step_back_btn

    @property
    def step_forward_button(self) -> QPushButton:
        return self._step_fwd_btn

    def __init_overlay(self) -> None:
        # Called lazily from __init__ (inline to keep one-method set_frame)
        pass

    def set_frame(self, qimage: QImage) -> None:
        """Display a video frame, scaled to fit, with tracking overlay."""
        pixmap = QPixmap.fromImage(qimage)
        scaled = pixmap.scaled(
            self._display.size(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )

        overlay = getattr(self, "_overlay_pos", None)
        trail = getattr(self, "_overlay_trail", None) or []
        arena = getattr(self, "_arena_corners_frac", None)
        if overlay is not None or trail or arena:
            painter = QPainter(scaled)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            w = scaled.width()
            h = scaled.height()

            # Arena outline (drawn first so the trail/dot stay on top)
            if arena and len(arena) == 4:
                painter.setPen(QPen(QColor(96, 165, 250, 180), 2.0))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                pts = [(int(fx * w), int(fy * h)) for (fx, fy) in arena]
                for i in range(4):
                    x0, y0 = pts[i]
                    x1, y1 = pts[(i + 1) % 4]
                    painter.drawLine(x0, y0, x1, y1)

            # Draw fading trail (oldest → newest)
            if len(trail) >= 2:
                n = len(trail)
                for i in range(n - 1):
                    a = int(60 + (140 * (i + 1) / n))  # 60..200 alpha
                    painter.setPen(QPen(QColor(251, 191, 36, a), 2.2))
                    x0 = int(trail[i][0] * w)
                    y0 = int(trail[i][1] * h)
                    x1 = int(trail[i + 1][0] * w)
                    y1 = int(trail[i + 1][1] * h)
                    painter.drawLine(x0, y0, x1, y1)

            # Draw current position
            if overlay is not None:
                x_frac, y_frac, confidence = overlay
                if confidence > 0.0 and 0.0 <= x_frac <= 1.0 and 0.0 <= y_frac <= 1.0:
                    cx = int(x_frac * w)
                    cy = int(y_frac * h)
                    # Outer ring (large, high-contrast)
                    painter.setPen(QPen(QColor(255, 255, 255, 230), 3))
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.drawEllipse(cx - 18, cy - 18, 36, 36)
                    # Middle amber ring
                    painter.setPen(QPen(QColor(251, 191, 36, 255), 3))
                    painter.drawEllipse(cx - 12, cy - 12, 24, 24)
                    # Inner dot
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QBrush(QColor(251, 191, 36, 255)))
                    painter.drawEllipse(cx - 5, cy - 5, 10, 10)
            painter.end()

        self._display.setPixmap(scaled)

    def set_overlay_position(
        self,
        x_frac: float | None,
        y_frac: float | None,
        confidence: float = 0.0,
        trail: list[tuple[float, float]] | None = None,
    ) -> None:
        """Set the overlay dot position (as fractions of frame size).

        Parameters
        ----------
        x_frac, y_frac : float
            Position as fractions [0, 1] of scaled display width/height.
        confidence : float
            Tracker confidence; 0 means "no position".
        trail : list of (x_frac, y_frac) or None
            Optional recent positions (in time order, oldest → newest)
            to draw as a fading line on the video.
        """
        if x_frac is None or y_frac is None or confidence <= 0.0:
            self._overlay_pos = None
        else:
            self._overlay_pos = (float(x_frac), float(y_frac), float(confidence))
        if trail is not None:
            self._overlay_trail = list(trail)

    def clear_overlay_trail(self) -> None:
        self._overlay_trail = []

    def set_arena_corners(
        self, corners_frac: list[tuple[float, float]] | None,
    ) -> None:
        """Show or hide the calibrated arena outline on the video.

        Parameters
        ----------
        corners_frac : list of 4 (x_frac, y_frac) tuples, or None
            Corners in fractional frame coordinates [0, 1] in TL, TR,
            BR, BL order. None hides the overlay.
        """
        if corners_frac is None or len(corners_frac) != 4:
            self._arena_corners_frac = None
        else:
            self._arena_corners_frac = [
                (float(x), float(y)) for (x, y) in corners_frac
            ]

    def _on_display_clicked(self, px: int, py: int) -> None:
        """Map click pixel → fraction of video frame (accounting for letterbox)."""
        pixmap = self._display.pixmap()
        if pixmap is None or pixmap.isNull():
            return
        label_w = self._display.width()
        label_h = self._display.height()
        pm_w = pixmap.width()
        pm_h = pixmap.height()
        # Centered pixmap inside label (aspect-preserving scaling)
        x0 = (label_w - pm_w) // 2
        y0 = (label_h - pm_h) // 2
        lx = px - x0
        ly = py - y0
        if lx < 0 or ly < 0 or lx >= pm_w or ly >= pm_h:
            return
        self.video_clicked.emit(lx / pm_w, ly / pm_h)

    def set_slider_value(self, fraction: float) -> None:
        """Programmatically set slider position (0..1). Does not emit signal."""
        self._programmatic = True
        self._slider.setValue(int(fraction * 10000))
        self._programmatic = False

    def set_time_text(self, text: str) -> None:
        """Update the time display label."""
        self._time_label.setText(text)

    def update_play_button(self, is_playing: bool) -> None:
        """Toggle play/pause button icon."""
        self._play_btn.setText("\u23F8" if is_playing else "\u25B6")

    def _on_slider_moved(self, value: int) -> None:
        """Handle user-initiated slider drag."""
        if not self._programmatic:
            self.slider_scrubbed.emit(value / 10000.0)
