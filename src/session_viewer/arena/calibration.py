"""Arena calibration data class with homography transform and JSON I/O.

A calibration is four pixel-space corners of the arena floor (TL, TR, BR,
BL) plus the image dimensions they were detected in. The homography maps
pixel coordinates → arena coordinates on the unit square — TL = (0, 0),
BR = (1, 1), Y increases downward — so downstream code can plot or analyze
in an arena-relative frame regardless of camera placement.

Persistence is a small JSON file next to the video (``foo.mp4`` →
``foo_arena.json``), versioned so future schema changes can migrate.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import cv2
import numpy as np


CALIBRATION_VERSION = 1

# Unit-square destination corners in TL, TR, BR, BL order — matches the
# ordering produced by `_order_corners` in detector.py.
_UNIT_SQUARE = np.array(
    [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]],
    dtype=np.float32,
)


def arena_path_for_video(video_path: str | Path) -> Path:
    """Return the conventional arena-calibration path for *video_path*."""
    p = Path(video_path)
    return p.with_name(f"{p.stem}_arena.json")


@dataclass
class ArenaCalibration:
    """Four-corner arena calibration with pixel↔arena transforms.

    Parameters
    ----------
    corners : np.ndarray
        ``(4, 2)`` float array in TL, TR, BR, BL order, in pixel
        coordinates of the source video.
    image_size : tuple[int, int]
        ``(height, width)`` of the video frame the corners were
        detected in. Used to guard against applying a calibration to a
        differently-sized stream.
    source : str
        How the calibration was obtained: ``"auto"``, ``"manual"``, or
        ``"auto+adjusted"``.
    confidence : float
        Detector confidence at the time of saving (0 for purely manual).
    created_at : str
        ISO-8601 UTC timestamp.
    metadata : dict
        Free-form extra fields (e.g., source video filename).
    """

    corners: np.ndarray
    image_size: tuple[int, int]
    source: str = "auto"
    confidence: float = 0.0
    created_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds")
    )
    metadata: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.corners = np.asarray(self.corners, dtype=np.float32).reshape(4, 2)
        h, w = self.image_size
        self.image_size = (int(h), int(w))
        self._H_pixel_to_arena: np.ndarray | None = None
        self._H_arena_to_pixel: np.ndarray | None = None

    # ------------------------------------------------------------------
    # Lazy homography
    # ------------------------------------------------------------------

    def _ensure_homographies(self) -> None:
        if self._H_pixel_to_arena is None:
            self._H_pixel_to_arena = cv2.getPerspectiveTransform(
                self.corners.astype(np.float32), _UNIT_SQUARE,
            )
        if self._H_arena_to_pixel is None:
            self._H_arena_to_pixel = cv2.getPerspectiveTransform(
                _UNIT_SQUARE, self.corners.astype(np.float32),
            )

    # ------------------------------------------------------------------
    # Transforms
    # ------------------------------------------------------------------

    def pixel_to_arena(
        self, x: float | np.ndarray, y: float | np.ndarray,
    ) -> tuple[np.ndarray, np.ndarray]:
        """Map pixel coords → arena unit-square coords.

        Returns ``(ax, ay)`` with the same shape as the inputs. Points
        inside the arena fall in ``[0, 1] × [0, 1]``; points outside
        extrapolate (no clipping) so callers can decide how to handle
        out-of-arena positions.
        """
        self._ensure_homographies()
        pts = _stack_points(x, y)
        out = cv2.perspectiveTransform(pts[None, :, :], self._H_pixel_to_arena)[0]
        return _unstack_points(out, np.asarray(x).shape)

    def arena_to_pixel(
        self, ax: float | np.ndarray, ay: float | np.ndarray,
    ) -> tuple[np.ndarray, np.ndarray]:
        """Map arena unit-square coords → pixel coords."""
        self._ensure_homographies()
        pts = _stack_points(ax, ay)
        out = cv2.perspectiveTransform(pts[None, :, :], self._H_arena_to_pixel)[0]
        return _unstack_points(out, np.asarray(ax).shape)

    # ------------------------------------------------------------------
    # Mutation (used by the confirmation dialog)
    # ------------------------------------------------------------------

    def with_corners(
        self, corners: np.ndarray, source: str = "auto+adjusted",
    ) -> "ArenaCalibration":
        """Return a copy with new corners and an updated source label."""
        return ArenaCalibration(
            corners=np.asarray(corners, dtype=np.float32).reshape(4, 2),
            image_size=self.image_size,
            source=source,
            confidence=self.confidence,
            metadata=dict(self.metadata),
        )

    # ------------------------------------------------------------------
    # JSON I/O
    # ------------------------------------------------------------------

    def to_dict(self) -> dict:
        return {
            "version": CALIBRATION_VERSION,
            "corners": self.corners.tolist(),
            "image_size": [int(self.image_size[0]), int(self.image_size[1])],
            "source": self.source,
            "confidence": float(self.confidence),
            "created_at": self.created_at,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "ArenaCalibration":
        version = int(data.get("version", 1))
        if version > CALIBRATION_VERSION:
            raise ValueError(
                f"arena calibration version {version} is newer than supported "
                f"({CALIBRATION_VERSION})"
            )
        return cls(
            corners=np.asarray(data["corners"], dtype=np.float32),
            image_size=tuple(data["image_size"]),  # type: ignore[arg-type]
            source=str(data.get("source", "auto")),
            confidence=float(data.get("confidence", 0.0)),
            created_at=str(
                data.get(
                    "created_at",
                    datetime.now(timezone.utc).isoformat(timespec="seconds"),
                )
            ),
            metadata=dict(data.get("metadata", {})),
        )

    def save(self, path: str | Path) -> Path:
        path = Path(path)
        path.write_text(json.dumps(self.to_dict(), indent=2))
        return path

    @classmethod
    def load(cls, path: str | Path) -> "ArenaCalibration":
        path = Path(path)
        if not path.exists():
            raise FileNotFoundError(f"arena calibration not found: {path}")
        return cls.from_dict(json.loads(path.read_text()))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _stack_points(x, y) -> np.ndarray:
    """Convert scalar or array (x, y) inputs to an ``(N, 2)`` float32 array."""
    xa = np.atleast_1d(np.asarray(x, dtype=np.float32)).ravel()
    ya = np.atleast_1d(np.asarray(y, dtype=np.float32)).ravel()
    return np.stack([xa, ya], axis=1)


def _unstack_points(out: np.ndarray, shape: tuple) -> tuple[np.ndarray, np.ndarray]:
    """Reshape transform output back to caller's input shape."""
    if shape == ():
        return out[0, 0], out[0, 1]
    return out[:, 0].reshape(shape), out[:, 1].reshape(shape)
