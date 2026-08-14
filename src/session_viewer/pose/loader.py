"""Pose cache file format, loader, and accessors.

A pose cache is a single HDF5 file (one per video) with:

* key ``pose`` — per-frame DataFrame:
    - ``frame`` (int), ``time_s`` (float)
    - ``{keypoint}_x``, ``{keypoint}_y``, ``{keypoint}_conf`` for each keypoint
    - ``head_x``, ``head_y``, ``head_conf`` — confidence-weighted centroid
      of nose + ears (falls back to centroid of all keypoints if missing)
    - ``head_angle_rad`` — nose-relative-to-ear-midpoint heading (NaN if
      any of the three points is low-confidence)
* node attribute ``metadata`` on the ``pose`` node:
    - ``fps``, ``model_name``, ``video_path``, ``keypoints``, ``created_at``

Convention: the cache for ``foo.mp4`` lives at ``foo_pose.h5`` in the
same directory.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from session_viewer.tracking.tracker import Position


MIN_HEAD_CONF = 0.2  # below this, report "not found" to the viewer


def pose_path_for_video(video_path: str | Path) -> Path:
    """Return the conventional pose-cache path for *video_path*."""
    p = Path(video_path)
    return p.with_name(f"{p.stem}_pose.h5")


@dataclass
class PoseCache:
    """Per-frame pose data loaded from a cache file."""

    df: pd.DataFrame
    fps: float
    metadata: dict[str, Any]

    @property
    def n_frames(self) -> int:
        return len(self.df)

    @property
    def keypoints(self) -> list[str]:
        return list(self.metadata.get("keypoints", []))

    @property
    def model_name(self) -> str:
        return str(self.metadata.get("model_name", "unknown"))

    def _row_at_time(self, time_s: float) -> pd.Series | None:
        if len(self.df) == 0 or self.fps <= 0:
            return None
        idx = int(round(time_s * self.fps))
        idx = max(0, min(idx, len(self.df) - 1))
        return self.df.iloc[idx]

    def at_video_time(self, time_s: float) -> Position:
        """Return head :class:`Position` at the given video time."""
        row = self._row_at_time(time_s)
        if row is None:
            return Position(0.0, 0.0, 0.0)
        x = float(row.get("head_x", np.nan))
        y = float(row.get("head_y", np.nan))
        conf = float(row.get("head_conf", 0.0))
        if not (np.isfinite(x) and np.isfinite(y)) or conf < MIN_HEAD_CONF:
            return Position(0.0, 0.0, 0.0)
        return Position(x=x, y=y, confidence=min(1.0, conf))

    def head_angle_at(self, time_s: float) -> float | None:
        """Head heading in radians, or None if not computable."""
        row = self._row_at_time(time_s)
        if row is None:
            return None
        val = row.get("head_angle_rad", np.nan)
        if val is None or not np.isfinite(val):
            return None
        return float(val)

    def keypoint_at(
        self, keypoint: str, time_s: float,
    ) -> tuple[float, float, float] | None:
        """Return ``(x, y, conf)`` for *keypoint* at *time_s*, or None."""
        row = self._row_at_time(time_s)
        if row is None:
            return None
        try:
            x = float(row[f"{keypoint}_x"])
            y = float(row[f"{keypoint}_y"])
            c = float(row[f"{keypoint}_conf"])
        except KeyError:
            return None
        if not (np.isfinite(x) and np.isfinite(y)):
            return None
        return x, y, c


# ---------------------------------------------------------------------------
# Save / load
# ---------------------------------------------------------------------------

_POSE_KEY = "pose"


def save_pose(
    path: str | Path,
    df: pd.DataFrame,
    metadata: dict[str, Any],
) -> Path:
    """Write a pose-cache file.

    Parameters
    ----------
    path : str | Path
        Output HDF5 path. Overwritten if it exists.
    df : pd.DataFrame
        Per-frame pose DataFrame (must include ``frame``, ``time_s``,
        ``head_x``, ``head_y``, ``head_conf``).
    metadata : dict
        Cache metadata — must include ``fps`` and ``keypoints``.
    """
    path = Path(path)
    required = {"frame", "time_s", "head_x", "head_y", "head_conf"}
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f"pose DataFrame missing columns: {sorted(missing)}")
    if "fps" not in metadata:
        raise ValueError("metadata must include 'fps'")
    if "keypoints" not in metadata:
        raise ValueError("metadata must include 'keypoints'")

    # `table` format is required to attach node attributes.
    df.to_hdf(path, key=_POSE_KEY, mode="w", format="table")
    with pd.HDFStore(path, mode="a") as store:
        store.get_storer(_POSE_KEY).attrs.metadata = dict(metadata)
    return path


def load_pose(path: str | Path) -> PoseCache:
    """Load a pose cache from *path*."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"pose cache not found: {path}")
    df = pd.read_hdf(path, key=_POSE_KEY)
    with pd.HDFStore(path, mode="r") as store:
        metadata = dict(store.get_storer(_POSE_KEY).attrs.metadata)
    fps = float(metadata.get("fps", 30.0))
    return PoseCache(df=df, fps=fps, metadata=metadata)


# ---------------------------------------------------------------------------
# Derived columns (used by both extract.py and tests)
# ---------------------------------------------------------------------------

_HEAD_PRIMARY = ("nose", "left_ear", "right_ear")


def compute_head_columns(df: pd.DataFrame, keypoints: list[str]) -> pd.DataFrame:
    """Add ``head_x``, ``head_y``, ``head_conf``, ``head_angle_rad`` to *df*.

    ``head_*`` is a confidence-weighted centroid of ``nose + ears``
    when those keypoints are present in the DataFrame; otherwise it
    falls back to a confidence-weighted centroid over all keypoints.

    ``head_angle_rad`` is ``atan2(nose_y - ear_mid_y, nose_x - ear_mid_x)``
    (image coords: Y increases downward). NaN when any of nose / either
    ear is missing or low-confidence.
    """
    df = df.copy()
    primary_present = [k for k in _HEAD_PRIMARY if f"{k}_x" in df.columns]
    if len(primary_present) >= 2:
        kps = primary_present
    else:
        kps = [k for k in keypoints if f"{k}_x" in df.columns]

    if not kps:
        df["head_x"] = np.nan
        df["head_y"] = np.nan
        df["head_conf"] = 0.0
        df["head_angle_rad"] = np.nan
        return df

    xs = np.stack([df[f"{k}_x"].to_numpy(dtype=float) for k in kps], axis=0)
    ys = np.stack([df[f"{k}_y"].to_numpy(dtype=float) for k in kps], axis=0)
    cs = np.stack([df[f"{k}_conf"].to_numpy(dtype=float) for k in kps], axis=0)
    cs = np.where(np.isfinite(cs), np.clip(cs, 0.0, 1.0), 0.0)
    w_sum = cs.sum(axis=0)
    safe = np.where(w_sum > 0, w_sum, np.nan)
    hx = np.nansum(xs * cs, axis=0) / safe
    hy = np.nansum(ys * cs, axis=0) / safe
    # Mean confidence across the keypoints we used
    hconf = cs.mean(axis=0)

    df["head_x"] = hx
    df["head_y"] = hy
    df["head_conf"] = hconf

    # Head angle from nose relative to ear midpoint
    if all(f"{k}_x" in df.columns for k in _HEAD_PRIMARY):
        nose_x = df["nose_x"].to_numpy(dtype=float)
        nose_y = df["nose_y"].to_numpy(dtype=float)
        lx = df["left_ear_x"].to_numpy(dtype=float)
        ly = df["left_ear_y"].to_numpy(dtype=float)
        rx = df["right_ear_x"].to_numpy(dtype=float)
        ry = df["right_ear_y"].to_numpy(dtype=float)
        nose_c = df["nose_conf"].to_numpy(dtype=float)
        lc = df["left_ear_conf"].to_numpy(dtype=float)
        rc = df["right_ear_conf"].to_numpy(dtype=float)
        mid_x = (lx + rx) / 2.0
        mid_y = (ly + ry) / 2.0
        angle = np.arctan2(nose_y - mid_y, nose_x - mid_x)
        low_conf = (nose_c < MIN_HEAD_CONF) | (lc < MIN_HEAD_CONF) | (rc < MIN_HEAD_CONF)
        angle[low_conf] = np.nan
        df["head_angle_rad"] = angle
    else:
        df["head_angle_rad"] = np.nan

    return df
