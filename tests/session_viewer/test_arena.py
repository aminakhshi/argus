"""Tests for arena auto-detection and calibration."""

from __future__ import annotations

import numpy as np
import pytest

cv2 = pytest.importorskip("cv2")

from session_viewer.arena import (
    ArenaCalibration,
    arena_path_for_video,
    detect_arena_corners,
    detect_arena_corners_robust,
)


# ---------------------------------------------------------------------------
# Synthetic frame generators
# ---------------------------------------------------------------------------


def _make_arena_frame(
    h: int = 480,
    w: int = 640,
    corners: np.ndarray | None = None,
    bg: int = 25,
    floor: int = 220,
    perforations: bool = True,
    occluder: tuple[int, int, int] | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Generate a synthetic top-down arena frame.

    Returns ``(rgb_frame, true_corners_TLTRBRBL)``.
    """
    if corners is None:
        # A square-ish quad mildly rotated/skewed, like a real overhead view.
        corners = np.array(
            [[120, 90], [510, 105], [495, 405], [135, 395]], dtype=np.float32,
        )
    frame = np.full((h, w, 3), bg, dtype=np.uint8)
    cv2.fillPoly(frame, [corners.astype(np.int32)], (floor, floor, floor))
    if perforations:
        # Stipple darker holes inside the floor — mirrors the real perforation
        # pattern that morphological close should fill.
        rng = np.random.default_rng(0)
        n_holes = 800
        xs = rng.integers(int(corners[:, 0].min()) + 5,
                          int(corners[:, 0].max()) - 5, n_holes)
        ys = rng.integers(int(corners[:, 1].min()) + 5,
                          int(corners[:, 1].max()) - 5, n_holes)
        for x, y in zip(xs, ys):
            cv2.circle(frame, (int(x), int(y)), 2, (140, 140, 140), -1)
    if occluder is not None:
        cx, cy, r = occluder
        cv2.circle(frame, (int(cx), int(cy)), int(r), (60, 60, 60), -1)
    return frame, corners


# ---------------------------------------------------------------------------
# Detector
# ---------------------------------------------------------------------------


class TestDetectArenaCorners:
    def test_clean_arena_detected_within_a_few_pixels(self):
        frame, true_corners = _make_arena_frame()
        result = detect_arena_corners(frame)
        assert result.ok, result.reason
        # approxPolyDP shaves off a few px at oblique corners; <15 px on a
        # 640-wide frame is well under 2.5 % and indistinguishable visually.
        err = np.linalg.norm(result.corners - true_corners, axis=1)
        assert err.max() < 15.0, f"corner errors {err}"
        assert result.confidence > 0.5

    def test_rejects_frame_with_no_bright_region(self):
        frame = np.full((240, 320, 3), 30, dtype=np.uint8)
        result = detect_arena_corners(frame)
        assert not result.ok
        assert result.corners is None

    def test_corner_order_is_tl_tr_br_bl(self):
        frame, true_corners = _make_arena_frame()
        result = detect_arena_corners(frame)
        assert result.ok
        c = result.corners
        # TL has smallest x+y; BR the largest. TR has smallest y-x; BL largest.
        sums = c.sum(axis=1)
        diffs = c[:, 1] - c[:, 0]
        assert np.argmin(sums) == 0      # TL
        assert np.argmax(sums) == 2      # BR
        assert np.argmin(diffs) == 1     # TR
        assert np.argmax(diffs) == 3     # BL


class TestDetectRobust:
    def test_aggregates_to_a_clean_estimate(self):
        frame, true_corners = _make_arena_frame()
        # 10 identical frames — robust median should match per-frame.
        result = detect_arena_corners_robust([frame] * 10, min_successes=5)
        assert result.ok
        err = np.linalg.norm(result.corners - true_corners, axis=1)
        assert err.max() < 15.0
        assert result.n_frames == 10

    def test_survives_per_frame_corner_occlusion(self):
        """Each frame has a different corner blocked by the rat — the
        median across frames should still recover the true quad."""
        frames = []
        true_corners = None
        for occluded_idx in range(4):
            frame, true_corners = _make_arena_frame()
            cx, cy = true_corners[occluded_idx]
            # Big dark blob over one corner — aggressive enough to spoil
            # that frame's threshold/contour fit.
            cv2.circle(frame, (int(cx), int(cy)), 35, (10, 10, 10), -1)
            frames.append(frame)
        # Add a few clean frames so we always have ≥5 successes.
        for _ in range(6):
            frames.append(_make_arena_frame()[0])
        result = detect_arena_corners_robust(frames, min_successes=5)
        assert result.ok
        err = np.linalg.norm(result.corners - true_corners, axis=1)
        assert err.max() < 20.0  # Slightly looser due to per-frame contributions

    def test_fails_when_too_few_successes(self):
        # All-black frames — every detection fails.
        frames = [np.full((240, 320, 3), 20, dtype=np.uint8) for _ in range(10)]
        result = detect_arena_corners_robust(frames, min_successes=5)
        assert not result.ok
        assert "0 of 5" in result.reason


# ---------------------------------------------------------------------------
# Calibration: homography + persistence
# ---------------------------------------------------------------------------


class TestArenaCalibration:
    def test_corners_map_to_unit_square(self):
        corners = np.array(
            [[100, 50], [500, 60], [490, 400], [110, 390]], dtype=np.float32,
        )
        cal = ArenaCalibration(corners=corners, image_size=(480, 640))
        for i, expected in enumerate(
            [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
        ):
            ax, ay = cal.pixel_to_arena(corners[i, 0], corners[i, 1])
            assert float(ax) == pytest.approx(expected[0], abs=1e-4)
            assert float(ay) == pytest.approx(expected[1], abs=1e-4)

    def test_round_trip_pixel_to_arena_to_pixel(self):
        corners = np.array(
            [[120, 90], [510, 105], [495, 405], [135, 395]], dtype=np.float32,
        )
        cal = ArenaCalibration(corners=corners, image_size=(480, 640))
        xs = np.array([200, 300, 400], dtype=np.float32)
        ys = np.array([150, 250, 350], dtype=np.float32)
        ax, ay = cal.pixel_to_arena(xs, ys)
        bx, by = cal.arena_to_pixel(ax, ay)
        np.testing.assert_allclose(bx, xs, atol=1e-3)
        np.testing.assert_allclose(by, ys, atol=1e-3)

    def test_array_inputs_preserve_shape(self):
        corners = np.array(
            [[100, 50], [500, 60], [490, 400], [110, 390]], dtype=np.float32,
        )
        cal = ArenaCalibration(corners=corners, image_size=(480, 640))
        xs = np.array([100, 300, 500], dtype=np.float32)
        ys = np.array([50, 200, 400], dtype=np.float32)
        ax, ay = cal.pixel_to_arena(xs, ys)
        assert ax.shape == xs.shape
        assert ay.shape == ys.shape

    def test_save_load_roundtrip(self, tmp_path):
        corners = np.array(
            [[100, 50], [500, 60], [490, 400], [110, 390]], dtype=np.float32,
        )
        original = ArenaCalibration(
            corners=corners, image_size=(480, 640),
            source="auto", confidence=0.83,
        )
        path = tmp_path / "session_arena.json"
        original.save(path)
        loaded = ArenaCalibration.load(path)
        np.testing.assert_allclose(loaded.corners, original.corners)
        assert loaded.image_size == original.image_size
        assert loaded.source == "auto"
        assert loaded.confidence == pytest.approx(0.83)

    def test_with_corners_returns_new_instance(self):
        cal = ArenaCalibration(
            corners=np.array(
                [[10, 10], [100, 10], [100, 100], [10, 100]], dtype=np.float32,
            ),
            image_size=(200, 200),
        )
        new_corners = np.array(
            [[20, 20], [110, 15], [115, 110], [25, 105]], dtype=np.float32,
        )
        updated = cal.with_corners(new_corners)
        assert updated is not cal
        np.testing.assert_allclose(updated.corners, new_corners)
        assert updated.source == "auto+adjusted"
        # Original is untouched
        np.testing.assert_allclose(
            cal.corners,
            [[10, 10], [100, 10], [100, 100], [10, 100]],
        )

    def test_rejects_future_version(self, tmp_path):
        path = tmp_path / "future.json"
        path.write_text('{"version": 99, "corners": [[0,0],[1,0],[1,1],[0,1]],'
                        ' "image_size": [10, 10]}')
        with pytest.raises(ValueError, match="newer than supported"):
            ArenaCalibration.load(path)


class TestArenaPathForVideo:
    def test_uses_video_stem(self, tmp_path):
        video = tmp_path / "session_001.mp4"
        path = arena_path_for_video(video)
        assert path.parent == tmp_path
        assert path.name == "session_001_arena.json"
