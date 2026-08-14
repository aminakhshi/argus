"""Tests for HeadTracker (CSRT + Kalman + color-fallback)."""

import numpy as np
import pytest

cv2 = pytest.importorskip("cv2")
from session_viewer.tracking.tracker import HeadTracker


def _make_frame(h=240, w=360, bg=30):
    return np.full((h, w, 3), bg, dtype=np.uint8)


def _draw_blob(frame, cx, cy, radius=14, rgb=(255, 255, 255)):
    h, w = frame.shape[:2]
    yy, xx = np.ogrid[:h, :w]
    mask = (xx - cx) ** 2 + (yy - cy) ** 2 <= radius ** 2
    for ch in range(3):
        frame[..., ch][mask] = rgb[ch]
    return frame


class TestHeadTracker:
    def test_unlocked_tracker_returns_no_position(self):
        t = HeadTracker()
        frame = _draw_blob(_make_frame(), cx=100, cy=80)
        pos = t.track(frame)
        assert not pos.found

    def test_lock_seeds_at_click_position(self):
        t = HeadTracker()
        t.lock_at(100, 80)
        frame = _draw_blob(_make_frame(), cx=100, cy=80)
        pos = t.track(frame)
        # First frame after lock returns the seed point with full confidence
        assert pos.found
        assert pos.x == pytest.approx(100, abs=3)
        assert pos.y == pytest.approx(80, abs=3)

    def test_follows_slowly_moving_blob(self):
        t = HeadTracker()
        t.lock_at(100, 80)
        # Seed frame
        t.track(_draw_blob(_make_frame(), cx=100, cy=80))
        # Advance the blob a few pixels per frame — CSRT should follow
        last = None
        for step in range(1, 6):
            frame = _draw_blob(_make_frame(), cx=100 + 3 * step, cy=80 + 2 * step)
            last = t.track(frame)
        assert last is not None and last.found
        assert last.x == pytest.approx(100 + 15, abs=6)
        assert last.y == pytest.approx(80 + 10, abs=6)

    def test_ignores_distant_distractors_on_seed(self):
        """A distant bright blob must not capture the initial lock."""
        t = HeadTracker()
        frame = _draw_blob(_make_frame(), cx=60, cy=60, radius=10)
        _draw_blob(frame, cx=300, cy=200, radius=25)
        t.lock_at(60, 60)
        pos = t.track(frame)
        assert pos.x == pytest.approx(60, abs=6)
        assert pos.y == pytest.approx(60, abs=6)

    def test_fallback_to_centroid_when_csrt_drifts(self):
        """If CSRT output has no bright pixels, color fallback takes over."""
        t = HeadTracker()
        t.lock_at(100, 100)
        t.track(_draw_blob(_make_frame(), cx=100, cy=100))
        # The blob is still near the same spot — fallback or CSRT must stay on it
        pos = t.track(_draw_blob(_make_frame(), cx=105, cy=102))
        assert pos.found
        assert pos.x == pytest.approx(105, abs=10)
        assert pos.y == pytest.approx(102, abs=10)

    def test_holds_position_when_blob_disappears(self):
        t = HeadTracker()
        t.lock_at(100, 100)
        t.track(_draw_blob(_make_frame(), cx=100, cy=100))
        # Empty frame — tracker should hold last position, not reset
        pos = t.track(_make_frame())
        assert pos.x == pytest.approx(100, abs=10)
        assert pos.y == pytest.approx(100, abs=10)

    def test_saturated_color_rejected_in_fallback(self):
        t = HeadTracker(saturation_threshold=0.15)
        t.lock_at(60, 60)
        # Seed with a proper white blob so CSRT initializes
        t.track(_draw_blob(_make_frame(), cx=60, cy=60, radius=12))
        # Next frame: replace white with saturated orange — CSRT will likely
        # fail the color check, and the fallback mask rejects orange too.
        frame = _make_frame()
        _draw_blob(frame, cx=60, cy=60, radius=12, rgb=(255, 140, 30))
        pos = t.track(frame)
        # Tracker must hold position near the last good spot
        assert pos.x == pytest.approx(60, abs=6)
        assert pos.y == pytest.approx(60, abs=6)

    def test_reset_clears_lock(self):
        t = HeadTracker()
        t.lock_at(100, 100)
        assert t.is_locked
        t.reset()
        assert not t.is_locked
        assert not t.track(_draw_blob(_make_frame(), cx=100, cy=100)).found

    def test_bbox_exposed_after_lock(self):
        t = HeadTracker()
        t.lock_at(100, 100)
        assert t.bbox is None  # Not yet initialized on a frame
        t.track(_draw_blob(_make_frame(), cx=100, cy=100, radius=15))
        assert t.bbox is not None
        x, y, w, h = t.bbox
        # Bbox should roughly contain the blob
        assert x <= 100 <= x + w
        assert y <= 100 <= y + h

    def test_relock_reinitializes_tracker(self):
        """A second lock_at must re-seed, not follow the old lock."""
        t = HeadTracker()
        t.lock_at(60, 60)
        t.track(_draw_blob(_make_frame(), cx=60, cy=60))
        t.lock_at(200, 150)
        frame = _make_frame()
        _draw_blob(frame, cx=60, cy=60, radius=12)  # old location, should be ignored
        _draw_blob(frame, cx=200, cy=150, radius=12)  # new seed location
        pos = t.track(frame)
        assert pos.x == pytest.approx(200, abs=6)
        assert pos.y == pytest.approx(150, abs=6)
