"""Auto-detect the four corners of the arena floor in a video frame.

Pipeline (single frame):

1. Convert RGB → grayscale; the arena floor is the brightest connected
   region in the scene.
2. Otsu threshold + morphological close to fill perforation holes.
3. Take the largest connected component as the floor candidate.
4. Approximate its contour with progressively coarser ``approxPolyDP``
   epsilons until exactly four vertices remain.
5. Validate the quadrilateral: convex, sensible aspect ratio, area
   above a fraction of the frame.

For robustness across frames where the rat occludes a corner or shadows
shift, :func:`detect_arena_corners_robust` runs the single-frame detector
on N sampled frames and takes the per-corner median (after consistent
TL/TR/BR/BL ordering). This trades a small detection cost (≲1 s) for a
silent-failure rate that drops well below the per-frame rate.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

import cv2
import numpy as np


# ---------------------------------------------------------------------------
# Sanity-check thresholds. These bound a reasonable arena: not a tiny smudge,
# not the whole frame, not a paper-thin strip, and not self-intersecting.
# ---------------------------------------------------------------------------

_MIN_AREA_FRAC = 0.05  # arena must be >= 5 % of frame area
_MAX_AREA_FRAC = 0.95  # but not the whole frame (else we picked up the bg)
_MIN_ASPECT = 0.35     # short / long edge ratio; arenas are square-ish
_APPROX_EPSILONS = (0.01, 0.02, 0.03, 0.04, 0.05, 0.06, 0.08, 0.10)


@dataclass
class DetectionResult:
    """Outcome of a single auto-detection attempt.

    Attributes
    ----------
    corners : np.ndarray or None
        ``(4, 2)`` float32 array in TL, TR, BR, BL order (image coords),
        or None if detection failed.
    confidence : float
        Heuristic 0–1 score combining shape regularity, area share, and
        per-corner agreement (only meaningful from the robust detector).
    reason : str
        Empty on success; short human-readable failure reason otherwise.
    n_frames : int
        Number of frames that contributed to a successful detection
        (``1`` for single-frame, up to N for the robust variant).
    """

    corners: np.ndarray | None
    confidence: float
    reason: str = ""
    n_frames: int = 0

    @property
    def ok(self) -> bool:
        return self.corners is not None


# ---------------------------------------------------------------------------
# Single-frame detection
# ---------------------------------------------------------------------------


def detect_arena_corners(rgb_frame: np.ndarray) -> DetectionResult:
    """Detect the arena quadrilateral in *rgb_frame*.

    Parameters
    ----------
    rgb_frame : np.ndarray
        ``(H, W, 3)`` uint8 RGB frame.

    Returns
    -------
    DetectionResult
        ``corners`` is ``(4, 2)`` in TL, TR, BR, BL order if successful.
    """
    if rgb_frame.ndim != 3 or rgb_frame.shape[2] != 3:
        return DetectionResult(None, 0.0, "frame must be HxWx3 RGB")

    h, w = rgb_frame.shape[:2]
    frame_area = float(h * w)

    gray = cv2.cvtColor(rgb_frame, cv2.COLOR_RGB2GRAY)
    # Otsu picks a threshold automatically — robust across lighting setups.
    _, mask = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)

    # Close the perforation holes so the floor becomes a single solid blob.
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=2)

    contours, _ = cv2.findContours(
        mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE,
    )
    if not contours:
        return DetectionResult(None, 0.0, "no bright region found")

    contour = max(contours, key=cv2.contourArea)
    area = float(cv2.contourArea(contour))
    if area < _MIN_AREA_FRAC * frame_area:
        return DetectionResult(None, 0.0, "largest region too small")
    if area > _MAX_AREA_FRAC * frame_area:
        return DetectionResult(None, 0.0, "bright region fills the frame")

    quad = _contour_to_quad(contour)
    if quad is None:
        return DetectionResult(None, 0.0, "could not fit a quadrilateral")

    if not _is_convex(quad):
        return DetectionResult(None, 0.0, "quad is not convex")

    aspect = _quad_aspect(quad)
    if aspect < _MIN_ASPECT:
        return DetectionResult(None, 0.0, f"aspect ratio {aspect:.2f} too extreme")

    ordered = _order_corners(quad)
    confidence = _shape_score(ordered, area, frame_area)
    return DetectionResult(corners=ordered, confidence=confidence, n_frames=1)


# ---------------------------------------------------------------------------
# Robust multi-frame detection
# ---------------------------------------------------------------------------


def detect_arena_corners_robust(
    frames: Iterable[np.ndarray],
    min_successes: int = 5,
) -> DetectionResult:
    """Detect arena corners by aggregating across multiple frames.

    Each frame is detected independently; corners are reordered to TL,
    TR, BR, BL and the per-corner median across successes is returned.
    This survives frames where the rat occludes a corner or a shadow
    biases the threshold.

    Parameters
    ----------
    frames : iterable of (H, W, 3) uint8 arrays
        Frames sampled from across the video. Order does not matter.
    min_successes : int
        Minimum number of single-frame detections that must succeed
        before the aggregate is trusted.

    Returns
    -------
    DetectionResult
        ``confidence`` reflects per-corner agreement (lower scatter →
        higher score) blended with the mean per-frame confidence.
    """
    successes: list[np.ndarray] = []
    confidences: list[float] = []
    last_reason = "no frames provided"
    for frame in frames:
        r = detect_arena_corners(frame)
        if r.ok:
            successes.append(r.corners)  # type: ignore[arg-type]
            confidences.append(r.confidence)
        else:
            last_reason = r.reason

    if len(successes) < min_successes:
        return DetectionResult(
            None, 0.0,
            f"only {len(successes)} of {min_successes} required frames "
            f"detected (last: {last_reason})",
            n_frames=len(successes),
        )

    stack = np.stack(successes, axis=0)  # (N, 4, 2)
    median = np.median(stack, axis=0).astype(np.float32)
    # Per-corner scatter, in pixels — smaller is better.
    scatter = np.median(np.linalg.norm(stack - median, axis=2), axis=0)
    # Normalize scatter against the diagonal of the median quad as a scale.
    diag = float(np.linalg.norm(median[0] - median[2]))
    agreement = float(np.exp(-scatter.mean() / max(diag * 0.02, 1.0)))
    mean_per_frame_conf = float(np.mean(confidences))
    confidence = 0.5 * agreement + 0.5 * mean_per_frame_conf
    return DetectionResult(
        corners=median,
        confidence=min(1.0, max(0.0, confidence)),
        n_frames=len(successes),
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _contour_to_quad(contour: np.ndarray) -> np.ndarray | None:
    """Approximate *contour* with a 4-vertex polygon.

    Tries progressively looser ``approxPolyDP`` epsilons and accepts
    the first one that yields exactly four points. Falls back to the
    minimum-area rotated rectangle when no epsilon works.
    """
    perimeter = cv2.arcLength(contour, closed=True)
    if perimeter <= 0:
        return None
    for eps_frac in _APPROX_EPSILONS:
        approx = cv2.approxPolyDP(contour, eps_frac * perimeter, closed=True)
        if len(approx) == 4:
            return approx.reshape(4, 2).astype(np.float32)
    # Fallback: minAreaRect always returns 4 corners. Less accurate when
    # the arena isn't axis-aligned but still useful as a starting point
    # the user can nudge in the confirm dialog.
    rect = cv2.minAreaRect(contour)
    box = cv2.boxPoints(rect)
    return np.asarray(box, dtype=np.float32)


def _is_convex(quad: np.ndarray) -> bool:
    return bool(cv2.isContourConvex(quad.astype(np.float32)))


def _quad_aspect(quad: np.ndarray) -> float:
    """Return min(edge) / max(edge) for the four edges of *quad*."""
    edges = np.linalg.norm(np.diff(np.vstack([quad, quad[:1]]), axis=0), axis=1)
    if edges.max() <= 0:
        return 0.0
    return float(edges.min() / edges.max())


def _order_corners(pts: np.ndarray) -> np.ndarray:
    """Return *pts* re-ordered as TL, TR, BR, BL (image coords).

    Uses the standard sum/diff trick: TL has the smallest x+y, BR the
    largest; TR has the smallest y-x, BL the largest. Robust under
    arbitrary input ordering and mild rotation.
    """
    pts = np.asarray(pts, dtype=np.float32).reshape(-1, 2)
    s = pts.sum(axis=1)
    d = pts[:, 1] - pts[:, 0]
    tl = pts[np.argmin(s)]
    br = pts[np.argmax(s)]
    tr = pts[np.argmin(d)]
    bl = pts[np.argmax(d)]
    return np.stack([tl, tr, br, bl], axis=0).astype(np.float32)


def _shape_score(quad: np.ndarray, area: float, frame_area: float) -> float:
    """Heuristic 0–1 confidence for a single-frame quad."""
    aspect = _quad_aspect(quad)  # 0 (degenerate) to 1 (square)
    area_share = area / frame_area
    # Prefer arenas that fill 15–60 % of the frame; outside that, taper.
    if area_share <= 0.15:
        area_score = area_share / 0.15
    elif area_share <= 0.60:
        area_score = 1.0
    else:
        area_score = max(0.0, 1.0 - (area_share - 0.60) / 0.35)
    return float(0.5 * aspect + 0.5 * area_score)
