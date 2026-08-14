"""Tests for VideoSync time mapping."""

import pytest
from pathlib import Path

from session_viewer.sync import VideoSync


class TestVideoSync:
    """VideoSync round-trip and calibration tests."""

    def test_default_offset_zero(self):
        sync = VideoSync()
        assert sync.offset_s == 0.0
        assert sync.video_to_phot(10.0) == 10.0
        assert sync.phot_to_video(10.0) == 10.0

    def test_positive_offset(self):
        # Video started 5 seconds before photometry
        sync = VideoSync(offset_s=5.0)
        assert sync.video_to_phot(0.0) == 5.0
        assert sync.video_to_phot(10.0) == 15.0
        assert sync.phot_to_video(15.0) == 10.0

    def test_negative_offset(self):
        # Photometry started 3 seconds before video
        sync = VideoSync(offset_s=-3.0)
        assert sync.video_to_phot(5.0) == 2.0
        assert sync.phot_to_video(2.0) == 5.0

    def test_round_trip(self):
        sync = VideoSync(offset_s=42.7)
        for t in [0.0, 1.5, 100.0, 999.999]:
            assert sync.phot_to_video(sync.video_to_phot(t)) == pytest.approx(t)
            assert sync.video_to_phot(sync.phot_to_video(t)) == pytest.approx(t)

    def test_frame_to_phot(self):
        sync = VideoSync(offset_s=10.0, fps=30.0)
        # Frame 0 → video time 0.0 → phot time 10.0
        assert sync.frame_to_phot(0) == pytest.approx(10.0)
        # Frame 30 → video time 1.0 → phot time 11.0
        assert sync.frame_to_phot(30) == pytest.approx(11.0)

    def test_phot_to_frame(self):
        sync = VideoSync(offset_s=10.0, fps=30.0)
        assert sync.phot_to_frame(10.0) == 0
        assert sync.phot_to_frame(11.0) == 30
        # Negative video time clamps to frame 0
        assert sync.phot_to_frame(5.0) == 0

    def test_calibrate(self):
        sync = VideoSync()
        # Event at video time 15.0 corresponds to phot time 120.5
        sync.calibrate(video_time_s=15.0, phot_time_s=120.5)
        assert sync.offset_s == pytest.approx(105.5)
        assert sync.video_to_phot(15.0) == pytest.approx(120.5)

    def test_save_load(self, tmp_path):
        sync = VideoSync(offset_s=42.123, fps=25.0)
        path = tmp_path / "sync.yaml"
        sync.save(path)

        loaded = VideoSync.load(path)
        assert loaded.offset_s == pytest.approx(42.123)
        assert loaded.fps == pytest.approx(25.0)

    def test_save_load_round_trip(self, tmp_path):
        sync = VideoSync(offset_s=-7.5, fps=60.0)
        path = tmp_path / "sync.yaml"
        sync.save(path)
        loaded = VideoSync.load(path)

        for t in [0.0, 5.0, 100.0]:
            assert loaded.video_to_phot(t) == pytest.approx(sync.video_to_phot(t))
            assert loaded.phot_to_video(t) == pytest.approx(sync.phot_to_video(t))
