"""Modal dialog: confirm or nudge auto-detected arena corners.

Shows a single video frame with the four corners overlaid as draggable
handles. The user can:

* Accept the detection as-is.
* Drag any corner to refine.
* Reset to the auto-detected positions.
* Cancel out, leaving the existing calibration (if any) untouched.

Used by :meth:`MainWindow._on_calibrate_arena`.
"""

from __future__ import annotations

import numpy as np
from PyQt6.QtCore import QPoint, QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QBrush, QColor, QImage, QMouseEvent, QPainter, QPen, QPixmap,
)
from PyQt6.QtWidgets import (
    QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QPushButton,
    QSizePolicy, QVBoxLayout, QWidget,
)

from session_viewer.arena.calibration import ArenaCalibration

_HANDLE_RADIUS = 9      # pixels in the displayed (scaled) image
_HIT_RADIUS = 14        # mouse-pickup tolerance, scaled image pixels
_LABELS = ("TL", "TR", "BR", "BL")
_QUAD_COLOR = QColor(96, 165, 250, 200)
_HANDLE_COLOR = QColor(251, 191, 36, 230)
_HANDLE_OUTLINE = QColor(255, 255, 255, 255)
_LABEL_BG = QColor(30, 31, 34, 200)


class _CornerCanvas(QWidget):
    """Frame display with four draggable corner handles."""

    def __init__(
        self,
        rgb_frame: np.ndarray,
        initial_corners: np.ndarray,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        h, w = rgb_frame.shape[:2]
        self._image_h = h
        self._image_w = w
        self._pixmap = QPixmap.fromImage(_to_qimage(rgb_frame))
        self._corners_img: np.ndarray = np.asarray(
            initial_corners, dtype=np.float32,
        ).reshape(4, 2)
        self._dragging: int | None = None
        self.setMinimumSize(640, 360)
        self.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding,
        )
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.CrossCursor)

    # ------------------------------------------------------------------
    # Public
    # ------------------------------------------------------------------

    def corners_image_coords(self) -> np.ndarray:
        """Return the current corner positions in source-image pixels."""
        return self._corners_img.copy()

    def set_corners(self, corners: np.ndarray) -> None:
        self._corners_img = np.asarray(corners, dtype=np.float32).reshape(4, 2)
        self.update()

    # ------------------------------------------------------------------
    # Coord transforms (image ↔ widget)
    # ------------------------------------------------------------------

    def _scaled_rect(self) -> QRectF:
        """Aspect-preserving rect where the pixmap is drawn."""
        widget_w = self.width()
        widget_h = self.height()
        if self._image_w <= 0 or self._image_h <= 0:
            return QRectF(0, 0, widget_w, widget_h)
        scale = min(widget_w / self._image_w, widget_h / self._image_h)
        draw_w = self._image_w * scale
        draw_h = self._image_h * scale
        x0 = (widget_w - draw_w) / 2
        y0 = (widget_h - draw_h) / 2
        return QRectF(x0, y0, draw_w, draw_h)

    def _image_to_widget(self, x: float, y: float) -> QPointF:
        rect = self._scaled_rect()
        sx = rect.width() / self._image_w
        sy = rect.height() / self._image_h
        return QPointF(rect.x() + x * sx, rect.y() + y * sy)

    def _widget_to_image(self, p: QPoint) -> tuple[float, float]:
        rect = self._scaled_rect()
        sx = rect.width() / self._image_w
        sy = rect.height() / self._image_h
        ix = (p.x() - rect.x()) / sx if sx else 0.0
        iy = (p.y() - rect.y()) / sy if sy else 0.0
        return ix, iy

    # ------------------------------------------------------------------
    # Painting
    # ------------------------------------------------------------------

    def paintEvent(self, _event) -> None:  # noqa: D401
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor("#1e1f22"))
        rect = self._scaled_rect()
        painter.drawPixmap(rect, self._pixmap, QRectF(self._pixmap.rect()))

        # Quadrilateral outline
        pen = QPen(_QUAD_COLOR, 2.0)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        widget_pts = [
            self._image_to_widget(float(x), float(y))
            for (x, y) in self._corners_img
        ]
        for i in range(4):
            painter.drawLine(widget_pts[i], widget_pts[(i + 1) % 4])

        # Handles + labels
        for i, p in enumerate(widget_pts):
            painter.setPen(QPen(_HANDLE_OUTLINE, 2.0))
            painter.setBrush(QBrush(_HANDLE_COLOR))
            painter.drawEllipse(p, _HANDLE_RADIUS, _HANDLE_RADIUS)
            label_pos = QPointF(p.x() + 12, p.y() - 12)
            label_rect = QRectF(label_pos.x() - 4, label_pos.y() - 14, 32, 18)
            painter.setBrush(QBrush(_LABEL_BG))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(label_rect, 3, 3)
            painter.setPen(QPen(QColor("#e5e7eb")))
            painter.drawText(label_rect, Qt.AlignmentFlag.AlignCenter, _LABELS[i])
        painter.end()

    # ------------------------------------------------------------------
    # Mouse interaction
    # ------------------------------------------------------------------

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        idx = self._hit_test(event.pos())
        if idx is not None:
            self._dragging = idx
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._dragging is None:
            # Hover affordance
            idx = self._hit_test(event.pos())
            self.setCursor(
                Qt.CursorShape.OpenHandCursor if idx is not None
                else Qt.CursorShape.CrossCursor
            )
            return
        ix, iy = self._widget_to_image(event.pos())
        ix = float(np.clip(ix, 0, self._image_w - 1))
        iy = float(np.clip(iy, 0, self._image_h - 1))
        self._corners_img[self._dragging] = (ix, iy)
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._dragging is not None:
            self._dragging = None
            self.setCursor(Qt.CursorShape.CrossCursor)

    def _hit_test(self, p: QPoint) -> int | None:
        for i, (x, y) in enumerate(self._corners_img):
            wp = self._image_to_widget(float(x), float(y))
            dx = wp.x() - p.x()
            dy = wp.y() - p.y()
            if dx * dx + dy * dy <= _HIT_RADIUS * _HIT_RADIUS:
                return i
        return None


class ArenaCalibrationDialog(QDialog):
    """Modal arena-corner confirmation dialog.

    Parameters
    ----------
    rgb_frame : np.ndarray
        Frame to display (HxWx3 uint8 RGB).
    initial_corners : np.ndarray
        Auto-detected corners in TL, TR, BR, BL order.
    confidence : float
        Detector confidence to show in the header (0–1).
    auto_source : bool
        If True, accepting unchanged corners records source as ``"auto"``;
        if any corner was moved, source becomes ``"auto+adjusted"``.
    """

    def __init__(
        self,
        rgb_frame: np.ndarray,
        initial_corners: np.ndarray,
        image_size: tuple[int, int],
        confidence: float = 0.0,
        auto_source: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Calibrate Arena Corners")
        self.resize(960, 720)
        self._image_size = image_size
        self._initial_corners = np.asarray(
            initial_corners, dtype=np.float32,
        ).reshape(4, 2).copy()
        self._auto_source = auto_source
        self._result: ArenaCalibration | None = None
        self._confidence = float(confidence)

        # --- Header ---
        if confidence > 0:
            header_text = (
                f"Auto-detected corners (confidence {confidence:.0%}). "
                "Drag any corner to nudge it, then click <b>Accept</b>."
            )
        else:
            header_text = (
                "Auto-detection failed. Drag the corners to the four "
                "corners of the arena floor, then click <b>Accept</b>."
            )
        header = QLabel(header_text)
        header.setWordWrap(True)
        header.setStyleSheet("color: #c7cbd1; padding: 4px 2px;")

        # --- Canvas ---
        self._canvas = _CornerCanvas(rgb_frame, initial_corners, parent=self)

        # --- Buttons ---
        reset_btn = QPushButton("Reset to detected")
        reset_btn.setToolTip("Restore the originally detected corner positions")
        reset_btn.clicked.connect(self._on_reset)

        button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        button_box.button(QDialogButtonBox.StandardButton.Ok).setText("Accept")
        button_box.accepted.connect(self._on_accept)
        button_box.rejected.connect(self.reject)

        button_row = QHBoxLayout()
        button_row.addWidget(reset_btn)
        button_row.addStretch(1)
        button_row.addWidget(button_box)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)
        layout.addWidget(header)
        layout.addWidget(self._canvas, stretch=1)
        layout.addLayout(button_row)

    # ------------------------------------------------------------------
    # Public result accessor
    # ------------------------------------------------------------------

    def result_calibration(self) -> ArenaCalibration | None:
        """Return the accepted calibration, or None if the dialog was cancelled."""
        return self._result

    # ------------------------------------------------------------------
    # Slots
    # ------------------------------------------------------------------

    def _on_reset(self) -> None:
        self._canvas.set_corners(self._initial_corners)

    def _on_accept(self) -> None:
        final = self._canvas.corners_image_coords()
        moved = not np.allclose(final, self._initial_corners, atol=0.5)
        if self._auto_source:
            source = "auto+adjusted" if moved else "auto"
        else:
            source = "manual"
        self._result = ArenaCalibration(
            corners=final,
            image_size=self._image_size,
            source=source,
            confidence=self._confidence,
        )
        self.accept()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _to_qimage(rgb: np.ndarray) -> QImage:
    h, w, ch = rgb.shape
    return QImage(
        rgb.data, w, h, ch * w, QImage.Format.Format_RGB888,
    ).copy()
