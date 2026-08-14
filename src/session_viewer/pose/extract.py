"""Offline pose extraction via DeepLabCut SuperAnimal.

Runs the pretrained ``superanimal_topviewmouse`` model (works on rats
zero-shot) on a video, then converts DLC's native HDF5 output into our
compact :mod:`session_viewer.pose.loader` cache format.

DeepLabCut is imported lazily so the rest of the viewer stays usable
without ``torch``. Install the optional extra to enable extraction::

    pip install -e ".[pose]"
"""

from __future__ import annotations

import datetime as _dt
import shutil
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from session_viewer.pose.loader import (
    compute_head_columns,
    pose_path_for_video,
    save_pose,
)


def _video_fps(video_path: Path) -> float:
    """Read fps from a video file. Prefers PyAV; falls back to OpenCV.

    PyAV gives an exact ``Fraction`` rate (e.g. 30000/1001 for 29.97).
    OpenCV is the Colab fallback since Colab doesn't ship PyAV.
    """
    try:
        import av  # noqa: F401 — optional fast path
    except ImportError:
        import cv2
        cap = cv2.VideoCapture(str(video_path))
        fps = float(cap.get(cv2.CAP_PROP_FPS))
        cap.release()
        return fps or 30.0
    import av
    with av.open(str(video_path)) as container:
        stream = container.streams.video[0]
        return float(stream.average_rate or 30.0)


def _autodetect_device() -> str:
    """Pick the fastest torch backend available.

    Prefers MPS (Apple Silicon) and CUDA (NVIDIA) over CPU. DLC's own
    default leaves ``device=None`` which usually resolves to CPU — not
    what you want on a 16-hour video.
    """
    try:
        import torch
    except ImportError:
        return "cpu"
    if getattr(torch.backends, "mps", None) is not None and (
        torch.backends.mps.is_available()
    ):
        return "mps"
    if torch.cuda.is_available():
        return "cuda"
    return "cpu"


def _flatten_dlc_output(dlc_h5: Path) -> tuple[pd.DataFrame, list[str]]:
    """Convert a DLC SuperAnimal h5 into a flat per-frame DataFrame.

    DLC output is a DataFrame with a 3- or 4-level MultiIndex on columns
    (scorer, [individuals,] bodypart, coords). We flatten to one column
    per ``{bodypart}_{x|y|conf}`` and take the first (or highest-confidence)
    individual if the output is multi-animal.
    """
    dlc_df = pd.read_hdf(dlc_h5)
    cols = dlc_df.columns
    if not isinstance(cols, pd.MultiIndex):
        raise ValueError(f"unexpected DLC output format at {dlc_h5}")

    names = cols.names
    has_individuals = "individuals" in names

    if has_individuals:
        # Pick the individual with the highest mean likelihood per frame.
        # For single-animal SuperAnimal runs there's usually only one.
        individuals = list(dict.fromkeys(cols.get_level_values("individuals")))
        if len(individuals) == 1:
            chosen = individuals[0]
        else:
            mean_conf = {}
            for ind in individuals:
                sub = dlc_df.xs((ind, "likelihood"), level=("individuals", "coords"), axis=1)
                mean_conf[ind] = float(np.nanmean(sub.to_numpy()))
            chosen = max(mean_conf, key=mean_conf.get)
        dlc_df = dlc_df.xs(chosen, level="individuals", axis=1)

    # Now columns are (scorer, bodypart, coords) — drop the scorer level.
    if "scorer" in dlc_df.columns.names:
        scorers = list(dict.fromkeys(dlc_df.columns.get_level_values("scorer")))
        dlc_df = dlc_df.xs(scorers[0], level="scorer", axis=1)

    bodyparts = list(dict.fromkeys(dlc_df.columns.get_level_values("bodyparts")))

    out = pd.DataFrame(index=dlc_df.index)
    out["frame"] = np.arange(len(dlc_df), dtype=np.int64)
    for bp in bodyparts:
        out[f"{bp}_x"] = dlc_df[(bp, "x")].to_numpy(dtype=float)
        out[f"{bp}_y"] = dlc_df[(bp, "y")].to_numpy(dtype=float)
        out[f"{bp}_conf"] = dlc_df[(bp, "likelihood")].to_numpy(dtype=float)
    return out.reset_index(drop=True), bodyparts


def _find_dlc_output(dest: Path, video_stem: str) -> Path:
    """Locate the h5 written by DLC in *dest*, preferring the full-video file."""
    candidates = sorted(dest.glob(f"{video_stem}*.h5"))
    if not candidates:
        raise FileNotFoundError(
            f"DLC produced no h5 output for {video_stem} in {dest}"
        )
    # Prefer names without extra suffixes; otherwise take the largest file.
    exact = [c for c in candidates if "filtered" not in c.name.lower()]
    if exact:
        return max(exact, key=lambda p: p.stat().st_size)
    return max(candidates, key=lambda p: p.stat().st_size)


def extract_pose(
    video_path: str | Path,
    output_path: str | Path | None = None,
    *,
    model_name: str = "superanimal_topviewmouse",
    model_backbone: str = "hrnet_w32",
    detector_backbone: str = "fasterrcnn_resnet50_fpn_v2",
    device: str | None = None,
    max_individuals: int = 1,
    batch_size: int = 1,
    detector_batch_size: int = 1,
    video_adapt: bool = False,
    scale_list: list[float] | None = None,
    bbox_threshold: float = 0.9,
    pcutoff: float = 0.1,
    keep_dlc_output: bool = False,
) -> Path:
    """Run DLC SuperAnimal on *video_path* and write a pose cache.

    Parameters
    ----------
    video_path : str | Path
        Path to the video to analyze.
    output_path : str | Path, optional
        Where to write the cache. Defaults to ``<video_stem>_pose.h5``
        next to the video.
    model_name : str
        SuperAnimal model family. ``superanimal_topviewmouse`` is the
        right choice for overhead rodent recordings.
    model_backbone, detector_backbone : str
        Backbones for the pose network and detector. Defaults match
        DLC's recommended top-view configuration.
    device : str, optional
        ``"cpu"``, ``"mps"`` (Apple Silicon), ``"cuda"``, or ``None``
        to let DLC autodetect.
    max_individuals : int
        Cap detected animals per frame. Set 1 for single-animal sessions.
    batch_size : int
        Pose-network batch size. Default is 1 — which is counterintuitive
        but consistently faster on Apple Silicon MPS (DLC issue #2845) due
        to MPS op-dispatch overhead. On CUDA, raise to 16–32 for real
        batching benefits.
    detector_batch_size : int
        Object-detector batch size. Same MPS-vs-CUDA advice as ``batch_size``.
    video_adapt : bool
        DLC's online adaptation pass (re-tunes to this video's lighting).
        Slow and rarely helps a well-lit, fixed-camera setup.
    scale_list : list of float, optional
        Downsample factors to try (e.g. ``[0.5]`` halves resolution → ~4x
        speedup with minor accuracy cost). Default: native resolution only.
    bbox_threshold : float
        Detector confidence threshold. DLC's default 0.9 is too strict
        for animals whose silhouette is altered by implants, tethers, or
        cables — drop to 0.3 or 0.1 if most frames get no detection.
    pcutoff : float
        Keypoint confidence cutoff below which a keypoint is masked.
        DLC's default is 0.1; drop to 0.05 to keep borderline detections.
    keep_dlc_output : bool
        If True, leave DLC's raw h5 / pickle / video files in place
        next to the video. Otherwise they're written to a temp dir and
        cleaned up.

    Returns
    -------
    Path
        Path to the saved pose cache.
    """
    import deeplabcut  # deferred — requires torch

    video_path = Path(video_path).resolve()
    if not video_path.exists():
        raise FileNotFoundError(video_path)
    if output_path is None:
        output_path = pose_path_for_video(video_path)
    output_path = Path(output_path).resolve()

    fps = _video_fps(video_path)

    # DLC writes auxiliary files (pickles, labeled videos, etc.) next to the
    # video by default. Put them in a temp dir so the user's data folder
    # stays clean unless they opt in with ``keep_dlc_output``.
    if keep_dlc_output:
        dest = video_path.parent
        tmp_ctx = None
    else:
        tmp_ctx = tempfile.TemporaryDirectory(prefix="dlc_superanimal_")
        dest = Path(tmp_ctx.name)

    if device is None:
        device = _autodetect_device()

    try:
        kwargs: dict[str, Any] = dict(
            videos=[str(video_path)],
            superanimal_name=model_name,
            model_name=model_backbone,
            detector_name=detector_backbone,
            videotype=video_path.suffix.lstrip("."),
            dest_folder=str(dest),
            max_individuals=max_individuals,
            batch_size=batch_size,
            detector_batch_size=detector_batch_size,
            video_adapt=video_adapt,
            bbox_threshold=bbox_threshold,
            pcutoff=pcutoff,
            device=device,
        )
        if scale_list is not None:
            kwargs["scale_list"] = scale_list
        print(
            f"Running DLC on {device.upper()} "
            f"(pose batch={batch_size}, detector batch={detector_batch_size}, "
            f"video_adapt={video_adapt})"
        )
        deeplabcut.video_inference_superanimal(**kwargs)

        dlc_h5 = _find_dlc_output(dest, video_path.stem)
        flat, keypoints = _flatten_dlc_output(dlc_h5)
        flat["time_s"] = flat["frame"].astype(float) / fps
        flat = compute_head_columns(flat, keypoints)

        metadata = {
            "fps": float(fps),
            "n_frames": int(len(flat)),
            "video_path": str(video_path),
            "model_name": f"{model_name}:{model_backbone}",
            "detector_name": detector_backbone,
            "keypoints": list(keypoints),
            "created_at": _dt.datetime.now().isoformat(timespec="seconds"),
        }
        save_pose(output_path, flat, metadata)

        if keep_dlc_output:
            # Copy the DLC h5 next to the cache for auditing.
            shutil.copy2(dlc_h5, output_path.with_suffix(".dlc.h5"))
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()

    return output_path
