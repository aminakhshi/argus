"""Head tracker: CSRT + Kalman + color-centroid fallback.

Drop-in replacement for the previous click-to-lock centroid tracker.
Same public interface (``lock_at``, ``track``, ``reset``, ``is_locked``,
and the :class:`Position` dataclass) so the engine and widgets do not
need to change. Internally combines three complementary layers:

1. **Appearance (CSRT)** — OpenCV's discriminative correlation filter
   with channel and spatial reliability. Seeded from the connected
   bright-pixel blob containing the user's click, it learns an online
   appearance model and follows the target through moderate rotation,
   scale, and brief occlusion. Much more robust than a single-feature
   color threshold.
2. **Motion (Kalman filter)** — constant-velocity model over ``(x, y)``.
   Predicts where to look next, smooths reported positions, and
   recenters the fallback search when CSRT loses the target.
3. **Fallback (color centroid)** — if CSRT's reported bbox fails a
   bright-pixel sanity check, a brightness-weighted centroid is
   computed around the Kalman prediction and CSRT is re-initialized
   there. This recovers from the brief dropouts that plagued the old
   pure-centroid tracker.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np


@dataclass
class Position:
    """Head position for one frame."""
    x: float
    y: float
    confidence: float  # 0.0 if no lock, else in (0, 1]

    @property
    def found(self) -> bool:
        return self.confidence > 0.0


def _create_csrt():
    """Create a CSRT tracker across OpenCV API variants."""
    cls = getattr(cv2, "TrackerCSRT", None)
    if cls is not None and hasattr(cls, "create"):
        return cls.create()
    factory = getattr(cv2, "TrackerCSRT_create", None)
    if factory is not None:
        return factory()
    legacy = getattr(cv2, "legacy", None)
    if legacy is not None:
        factory = getattr(legacy, "TrackerCSRT_create", None)
        if factory is not None:
            return factory()
    raise RuntimeError(
        "OpenCV CSRT tracker unavailable. "
        "Install with: pip install 'opencv-contrib-python>=4.8'"
    )


class HeadTracker:
    """Click-to-lock head tracker: CSRT + Kalman + color fallback.

    Parameters
    ----------
    brightness_threshold : int
        V-channel threshold (0-255) for the bright-white color mask.
        Used for blob seeding, CSRT bbox validation, and fallback.
    saturation_threshold : float
        Max saturation (0-1) for a pixel to count as "white-ish".
        Rejects warm floor highlights and colored reflections.
    init_bbox_size : int
        Fallback bbox size (px) when no bright blob is found under
        the click. When a blob is found, its own (padded) bbox is used.
    max_bbox_size : int
        Cap on CSRT bbox edge length. Prevents runaway growth if CSRT
        latches onto a large distractor.
    search_radius_px : float
        Half-width of the color-fallback search window around the
        Kalman prediction. Should exceed expected per-frame motion.
    min_pixels : int
        Minimum bright-pixel count for the color fallback to be
        trusted. Below this, the tracker holds its last position.
    sticky_frames : int
        Frames to hold the last position before confidence decays
        when both CSRT and the color fallback fail.
    reinit_bright_fraction : float
        Bright-pixel fraction inside the CSRT bbox below which the
        CSRT output is considered unreliable and fallback is invoked.
    """

    def __init__(
        self,
        brightness_threshold: int = 210,
        saturation_threshold: float = 0.22,
        init_bbox_size: int = 50,
        max_bbox_size: int = 160,
        search_radius_px: float = 60.0,
        min_pixels: int = 10,
        sticky_frames: int = 30,
        reinit_bright_fraction: float = 0.05,
    ) -> None:
        self.brightness_threshold = int(brightness_threshold)
        self.saturation_threshold = float(saturation_threshold)
        self.init_bbox_size = int(init_bbox_size)
        self.max_bbox_size = int(max_bbox_size)
        self.search_radius_px = float(search_radius_px)
        self.min_pixels = int(min_pixels)
        self.sticky_frames = int(sticky_frames)
        self.reinit_bright_fraction = float(reinit_bright_fraction)

        self._last: tuple[float, float] | None = None
        self._locked: bool = False
        self._sticky_count: int = 0
        self._pending_seed: tuple[float, float] | None = None
        self._csrt = None
        self._bbox: tuple[int, int, int, int] | None = None
        self._kalman: cv2.KalmanFilter | None = None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @property
    def is_locked(self) -> bool:
        return self._locked

    @property
    def bbox(self) -> tuple[int, int, int, int] | None:
        """Current CSRT bounding box (x, y, w, h), if any."""
        return self._bbox

    def reset(self) -> None:
        """Forget the current lock — tracker becomes idle."""
        self._last = None
        self._locked = False
        self._sticky_count = 0
        self._pending_seed = None
        self._csrt = None
        self._bbox = None
        self._kalman = None

    def lock_at(self, x: float, y: float) -> None:
        """Seed the tracker at ``(x, y)`` in original-frame pixel space.

        CSRT and Kalman are initialized on the next frame passed to
        :meth:`track`, where actual pixel data is available.
        """
        self._last = (float(x), float(y))
        self._locked = True
        self._sticky_count = 0
        self._pending_seed = (float(x), float(y))
        self._csrt = None
        self._bbox = None
        self._kalman = None

    def track(self, rgb_frame: np.ndarray) -> Position:
        """Update the position from *rgb_frame* (H x W x 3 uint8)."""
        if not self._locked or self._last is None:
            return Position(0.0, 0.0, 0.0)

        # --- Deferred initialization on the first frame after a lock ---
        if self._pending_seed is not None:
            sx, sy = self._pending_seed
            self._pending_seed = None
            self._init_from_seed(rgb_frame, sx, sy)
            x, y = self._last
            return Position(x, y, 1.0)

        # --- Kalman motion prediction ---
        if self._kalman is not None:
            pred = self._kalman.predict()
            px = float(pred[0, 0])
            py = float(pred[1, 0])
        else:
            px, py = self._last

        # --- CSRT appearance update ---
        csrt_cx: float | None = None
        csrt_cy: float | None = None
        csrt_conf = 0.0
        if self._csrt is not None:
            bgr = cv2.cvtColor(rgb_frame, cv2.COLOR_RGB2BGR)
            ok, bbox = self._csrt.update(bgr)
            if ok:
                bx, by, bw, bh = bbox
                if bw <= self.max_bbox_size and bh <= self.max_bbox_size:
                    bb_int = (int(bx), int(by), int(bw), int(bh))
                    frac = self._bright_fraction(rgb_frame, bb_int)
                    if frac >= self.reinit_bright_fraction:
                        csrt_cx = bx + bw / 2.0
                        csrt_cy = by + bh / 2.0
                        csrt_conf = min(1.0, 0.3 + frac * 4.0)
                        self._bbox = bb_int

        if csrt_cx is not None:
            self._kalman_correct(csrt_cx, csrt_cy)  # type: ignore[arg-type]
            self._last = (csrt_cx, csrt_cy)  # type: ignore[assignment]
            self._sticky_count = 0
            return Position(csrt_cx, csrt_cy, csrt_conf)  # type: ignore[arg-type]

        # --- Color-centroid fallback around the Kalman prediction ---
        fallback = self._color_fallback(rgb_frame, px, py)
        if fallback is not None:
            fx, fy, n_px = fallback
            self._reinit_csrt(rgb_frame, fx, fy)
            self._kalman_correct(fx, fy)
            self._last = (fx, fy)
            self._sticky_count = 0
            conf = min(1.0, 0.4 + n_px / 500.0)
            return Position(fx, fy, conf)

        # --- Both layers failed — hold last known position ---
        return self._hold_or_lose()

    # ------------------------------------------------------------------
    # Initialization and re-init
    # ------------------------------------------------------------------

    def _init_from_seed(self, rgb: np.ndarray, sx: float, sy: float) -> None:
        bbox = self._blob_bbox_near(rgb, sx, sy)
        if bbox is None:
            s = self.init_bbox_size
            bbox = (int(sx - s / 2), int(sy - s / 2), s, s)
        bbox = self._clamp_bbox(bbox, rgb.shape[:2])
        self._bbox = bbox

        bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        self._csrt = _create_csrt()
        self._csrt.init(bgr, bbox)

        x, y, w, h = bbox
        cx = x + w / 2.0
        cy = y + h / 2.0
        self._last = (cx, cy)
        self._init_kalman(cx, cy)

    def _reinit_csrt(self, rgb: np.ndarray, cx: float, cy: float) -> None:
        bbox = self._blob_bbox_near(rgb, cx, cy)
        if bbox is None:
            s = self.init_bbox_size
            bbox = (int(cx - s / 2), int(cy - s / 2), s, s)
        bbox = self._clamp_bbox(bbox, rgb.shape[:2])
        self._bbox = bbox
        bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        self._csrt = _create_csrt()
        self._csrt.init(bgr, bbox)

    def _clamp_bbox(
        self,
        bbox: tuple[int, int, int, int],
        shape: tuple[int, int],
    ) -> tuple[int, int, int, int]:
        H, W = shape
        x, y, w, h = bbox
        x = max(0, min(x, W - 2))
        y = max(0, min(y, H - 2))
        w = max(4, min(w, W - x))
        h = max(4, min(h, H - y))
        return (int(x), int(y), int(w), int(h))

    def _blob_bbox_near(
        self,
        rgb: np.ndarray,
        sx: float,
        sy: float,
    ) -> tuple[int, int, int, int] | None:
        """Bbox of the bright connected component nearest (sx, sy).

        Searches only a local window so blobs elsewhere on the floor
        can't dominate the seed. Returns ``None`` if no sufficiently
        large component is found.
        """
        H, W = rgb.shape[:2]
        r = max(self.init_bbox_size, 60)
        x0 = int(max(0, sx - r))
        y0 = int(max(0, sy - r))
        x1 = int(min(W, sx + r))
        y1 = int(min(H, sy + r))
        patch = rgb[y0:y1, x0:x1]
        if patch.size == 0:
            return None
        mask = self._color_mask(patch).astype(np.uint8) * 255
        if mask.sum() == 0:
            return None
        n, _, stats, centroids = cv2.connectedComponentsWithStats(mask, 8)
        if n <= 1:
            return None
        local_sx = sx - x0
        local_sy = sy - y0
        best_label = -1
        best_dist = float("inf")
        for i in range(1, n):  # skip background label 0
            if stats[i, cv2.CC_STAT_AREA] < self.min_pixels:
                continue
            cx, cy = centroids[i]
            d = (cx - local_sx) ** 2 + (cy - local_sy) ** 2
            if d < best_dist:
                best_dist = d
                best_label = i
        if best_label < 0:
            return None
        bx = int(stats[best_label, cv2.CC_STAT_LEFT])
        by = int(stats[best_label, cv2.CC_STAT_TOP])
        bw = int(stats[best_label, cv2.CC_STAT_WIDTH])
        bh = int(stats[best_label, cv2.CC_STAT_HEIGHT])
        # Pad 25% so CSRT has context around the blob
        pad_x = max(4, int(bw * 0.25))
        pad_y = max(4, int(bh * 0.25))
        return (x0 + bx - pad_x, y0 + by - pad_y, bw + 2 * pad_x, bh + 2 * pad_y)

    # ------------------------------------------------------------------
    # Color mask + fallback
    # ------------------------------------------------------------------

    def _color_mask(self, rgb_patch: np.ndarray) -> np.ndarray:
        pr = rgb_patch[..., 0].astype(np.float32)
        pg = rgb_patch[..., 1].astype(np.float32)
        pb = rgb_patch[..., 2].astype(np.float32)
        value = np.maximum(np.maximum(pr, pg), pb)
        minc = np.minimum(np.minimum(pr, pg), pb)
        saturation = (value - minc) / np.maximum(1.0, value)
        return (value > self.brightness_threshold) & (
            saturation < self.saturation_threshold
        )

    def _bright_fraction(
        self,
        rgb: np.ndarray,
        bbox: tuple[int, int, int, int],
    ) -> float:
        x, y, w, h = bbox
        x0 = max(0, x)
        y0 = max(0, y)
        x1 = min(rgb.shape[1], x + w)
        y1 = min(rgb.shape[0], y + h)
        if x1 - x0 < 2 or y1 - y0 < 2:
            return 0.0
        mask = self._color_mask(rgb[y0:y1, x0:x1])
        total = (x1 - x0) * (y1 - y0)
        if total <= 0:
            return 0.0
        return float(mask.sum()) / float(total)

    def _color_fallback(
        self,
        rgb: np.ndarray,
        px: float,
        py: float,
    ) -> tuple[float, float, int] | None:
        H, W = rgb.shape[:2]
        r = self.search_radius_px
        x0 = int(max(0, px - r))
        y0 = int(max(0, py - r))
        x1 = int(min(W, px + r))
        y1 = int(min(H, py + r))
        if x1 - x0 < 2 or y1 - y0 < 2:
            return None
        patch = rgb[y0:y1, x0:x1]
        mask = self._color_mask(patch)
        n_px = int(mask.sum())
        if n_px < self.min_pixels:
            return None
        value = np.maximum(
            np.maximum(patch[..., 0], patch[..., 1]), patch[..., 2],
        ).astype(np.float32)
        weights = np.where(mask, value, 0.0)
        total = weights.sum()
        if total <= 0:
            return None
        ys_idx, xs_idx = np.indices(patch.shape[:2])
        cx = float((xs_idx * weights).sum() / total) + x0
        cy = float((ys_idx * weights).sum() / total) + y0
        return cx, cy, n_px

    # ------------------------------------------------------------------
    # Kalman
    # ------------------------------------------------------------------

    def _init_kalman(self, x: float, y: float) -> None:
        kf = cv2.KalmanFilter(4, 2)
        kf.transitionMatrix = np.array(
            [[1, 0, 1, 0],
             [0, 1, 0, 1],
             [0, 0, 1, 0],
             [0, 0, 0, 1]],
            dtype=np.float32,
        )
        kf.measurementMatrix = np.array(
            [[1, 0, 0, 0],
             [0, 1, 0, 0]],
            dtype=np.float32,
        )
        kf.processNoiseCov = np.eye(4, dtype=np.float32) * 1.0
        kf.measurementNoiseCov = np.eye(2, dtype=np.float32) * 4.0
        kf.errorCovPost = np.eye(4, dtype=np.float32) * 10.0
        kf.statePost = np.array(
            [[x], [y], [0.0], [0.0]], dtype=np.float32,
        )
        self._kalman = kf

    def _kalman_correct(self, x: float, y: float) -> None:
        if self._kalman is None:
            self._init_kalman(x, y)
            return
        self._kalman.correct(
            np.array([[np.float32(x)], [np.float32(y)]], dtype=np.float32)
        )

    # ------------------------------------------------------------------
    # Hold-position fallback
    # ------------------------------------------------------------------

    def _hold_or_lose(self) -> Position:
        if self._last is None:
            return Position(0.0, 0.0, 0.0)
        self._sticky_count += 1
        x, y = self._last
        conf = 0.25 if self._sticky_count > self.sticky_frames else 0.5
        return Position(x, y, conf)
