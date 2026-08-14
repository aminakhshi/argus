"""Tests for the pose cache format, loader, and derived head columns."""

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("tables")  # pandas HDF with format="table" needs PyTables

from session_viewer.pose.loader import (
    PoseCache,
    compute_head_columns,
    load_pose,
    pose_path_for_video,
    save_pose,
)


def _fake_pose_frame(n: int = 10) -> tuple[pd.DataFrame, list[str]]:
    """Build a synthetic per-frame DataFrame with nose + ears."""
    t = np.arange(n)
    df = pd.DataFrame({
        "frame": t.astype(np.int64),
        "time_s": t.astype(float) / 30.0,
        # Nose moves diagonally; ears are symmetric around it
        "nose_x": 100.0 + t * 2.0,
        "nose_y": 80.0 + t * 1.0,
        "nose_conf": np.full(n, 0.9),
        "left_ear_x": 90.0 + t * 2.0,
        "left_ear_y": 85.0 + t * 1.0,
        "left_ear_conf": np.full(n, 0.8),
        "right_ear_x": 110.0 + t * 2.0,
        "right_ear_y": 85.0 + t * 1.0,
        "right_ear_conf": np.full(n, 0.8),
    })
    return df, ["nose", "left_ear", "right_ear"]


class TestComputeHeadColumns:
    def test_head_is_weighted_centroid_of_nose_and_ears(self):
        df, kps = _fake_pose_frame(n=5)
        out = compute_head_columns(df, kps)
        # Hand-computed expected centroid at frame 0
        w = np.array([0.9, 0.8, 0.8])
        xs = np.array([100.0, 90.0, 110.0])
        ys = np.array([80.0, 85.0, 85.0])
        expected_x = (xs * w).sum() / w.sum()
        expected_y = (ys * w).sum() / w.sum()
        assert out["head_x"].iloc[0] == pytest.approx(expected_x, rel=1e-6)
        assert out["head_y"].iloc[0] == pytest.approx(expected_y, rel=1e-6)

    def test_head_angle_from_ear_midpoint_to_nose(self):
        df, kps = _fake_pose_frame(n=3)
        out = compute_head_columns(df, kps)
        # Ear midpoint at frame 0 is (100, 85); nose at (100, 80)
        # → dx=0, dy=-5 → atan2(-5, 0) = -pi/2 (nose is "up" in image coords)
        assert out["head_angle_rad"].iloc[0] == pytest.approx(-np.pi / 2, rel=1e-6)

    def test_low_confidence_zeros_angle(self):
        df, kps = _fake_pose_frame(n=3)
        df.loc[1, "nose_conf"] = 0.05  # below threshold
        out = compute_head_columns(df, kps)
        assert np.isnan(out["head_angle_rad"].iloc[1])
        # Other rows are still valid
        assert np.isfinite(out["head_angle_rad"].iloc[0])

    def test_falls_back_to_all_keypoints_when_primary_missing(self):
        df = pd.DataFrame({
            "frame": np.arange(3, dtype=np.int64),
            "time_s": np.arange(3) / 30.0,
            "body_center_x": [50.0, 55.0, 60.0],
            "body_center_y": [40.0, 42.0, 44.0],
            "body_center_conf": [0.7, 0.7, 0.7],
        })
        out = compute_head_columns(df, ["body_center"])
        assert out["head_x"].iloc[1] == pytest.approx(55.0)
        assert out["head_y"].iloc[1] == pytest.approx(42.0)
        # No nose/ears → angle is NaN
        assert np.isnan(out["head_angle_rad"].iloc[0])


class TestSaveLoadRoundTrip:
    def test_round_trip(self, tmp_path):
        df, kps = _fake_pose_frame(n=6)
        df = compute_head_columns(df, kps)
        meta = {"fps": 30.0, "keypoints": kps, "model_name": "test:unit"}
        out = save_pose(tmp_path / "vid_pose.h5", df, meta)
        assert out.exists()

        cache = load_pose(out)
        assert cache.n_frames == 6
        assert cache.fps == pytest.approx(30.0)
        assert cache.keypoints == kps
        assert cache.model_name == "test:unit"
        # Round-tripped column values match
        np.testing.assert_allclose(
            cache.df["head_x"].to_numpy(), df["head_x"].to_numpy(),
        )

    def test_save_requires_head_columns(self, tmp_path):
        bad = pd.DataFrame({"frame": [0], "time_s": [0.0]})
        with pytest.raises(ValueError, match="missing columns"):
            save_pose(tmp_path / "bad.h5", bad, {"fps": 30.0, "keypoints": []})

    def test_save_requires_fps_and_keypoints(self, tmp_path):
        df, kps = _fake_pose_frame(n=2)
        df = compute_head_columns(df, kps)
        with pytest.raises(ValueError, match="fps"):
            save_pose(tmp_path / "a.h5", df, {"keypoints": kps})
        with pytest.raises(ValueError, match="keypoints"):
            save_pose(tmp_path / "b.h5", df, {"fps": 30.0})


class TestPoseCacheAccessors:
    def _cache(self, n: int = 10) -> PoseCache:
        df, kps = _fake_pose_frame(n)
        df = compute_head_columns(df, kps)
        return PoseCache(df=df, fps=30.0, metadata={"fps": 30.0, "keypoints": kps})

    def test_at_video_time_returns_nearest_frame(self):
        cache = self._cache()
        # t = 0.1 s at 30 fps → frame 3
        pos = cache.at_video_time(3 / 30.0)
        assert pos.found
        expected_x = cache.df["head_x"].iloc[3]
        assert pos.x == pytest.approx(expected_x, rel=1e-6)

    def test_at_video_time_clamps_out_of_range(self):
        cache = self._cache(n=5)
        pos_low = cache.at_video_time(-10.0)
        pos_high = cache.at_video_time(1000.0)
        # Both clamp to a valid frame — no crash, found=True
        assert pos_low.found
        assert pos_high.found
        assert pos_low.x == pytest.approx(cache.df["head_x"].iloc[0])
        assert pos_high.x == pytest.approx(cache.df["head_x"].iloc[-1])

    def test_low_confidence_reports_not_found(self):
        df, kps = _fake_pose_frame(n=3)
        df = compute_head_columns(df, kps)
        # Force head_conf below threshold
        df.loc[1, "head_conf"] = 0.05
        cache = PoseCache(
            df=df, fps=30.0, metadata={"fps": 30.0, "keypoints": kps},
        )
        pos = cache.at_video_time(1 / 30.0)
        assert not pos.found

    def test_keypoint_at_returns_triple(self):
        cache = self._cache()
        tup = cache.keypoint_at("nose", 2 / 30.0)
        assert tup is not None
        x, y, c = tup
        assert x == pytest.approx(cache.df["nose_x"].iloc[2])
        assert y == pytest.approx(cache.df["nose_y"].iloc[2])
        assert c == pytest.approx(cache.df["nose_conf"].iloc[2])

    def test_keypoint_at_unknown_returns_none(self):
        cache = self._cache()
        assert cache.keypoint_at("tail_base", 0.1) is None


class TestPosePath:
    def test_pose_path_next_to_video(self):
        p = pose_path_for_video("/data/sessions/rat1_day7.mp4")
        assert p.name == "rat1_day7_pose.h5"
        assert str(p).endswith("/data/sessions/rat1_day7_pose.h5")
