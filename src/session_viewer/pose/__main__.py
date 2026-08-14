"""CLI for offline pose extraction.

Usage::

    session-viewer-extract-pose path/to/video.mp4
    session-viewer-extract-pose path/to/video.mp4 --output path/to/pose.h5
    session-viewer-extract-pose path/to/video.mp4 --device mps

Or::

    python -m session_viewer.pose path/to/video.mp4
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Run DeepLabCut SuperAnimal on a video and cache the pose "
            "for the session viewer. Writes '<video_stem>_pose.h5' next "
            "to the video by default."
        ),
    )
    parser.add_argument("video", type=Path, help="Path to the video file")
    parser.add_argument(
        "--output", "-o", type=Path, default=None,
        help="Output pose cache path (default: <video_stem>_pose.h5)",
    )
    parser.add_argument(
        "--model", default="superanimal_topviewmouse",
        help="SuperAnimal model name (default: superanimal_topviewmouse)",
    )
    parser.add_argument(
        "--pose-backbone", default="hrnet_w32",
        help=(
            "Pose network (default: hrnet_w32). Options include "
            "hrnet_w18/w32/w48, resnet_50, resnet_101, rtmpose_s/m/x. "
            "rtmpose_s / hrnet_w18 are faster than the default at some "
            "accuracy cost."
        ),
    )
    parser.add_argument(
        "--detector-backbone", default="fasterrcnn_resnet50_fpn_v2",
        help=(
            "Object detector (default: fasterrcnn_resnet50_fpn_v2). "
            "fasterrcnn_mobilenet_v3_large_fpn and ssdlite are much "
            "faster — good first choice if the default detector is your "
            "bottleneck (which it is on Apple Silicon MPS)."
        ),
    )
    parser.add_argument(
        "--device", default=None,
        choices=[None, "cpu", "mps", "cuda"],
        help="Torch device (default: autodetect)",
    )
    parser.add_argument(
        "--max-individuals", type=int, default=1,
        help="Max animals per frame (default: 1 for single-animal sessions)",
    )
    parser.add_argument(
        "--batch-size", type=int, default=1,
        help=(
            "Pose-network batch size (default: 1). On Apple Silicon MPS "
            "batch=1 is counterintuitively faster (DLC issue #2845); on "
            "CUDA raise this to 16–32."
        ),
    )
    parser.add_argument(
        "--detector-batch-size", type=int, default=1,
        help=(
            "Object-detector batch size (default: 1). Same MPS-vs-CUDA "
            "advice as --batch-size."
        ),
    )
    parser.add_argument(
        "--scale", type=float, default=None,
        help=(
            "Downsample factor for inference (e.g. 0.5 = half resolution, "
            "~4x speedup). Default: native resolution."
        ),
    )
    parser.add_argument(
        "--video-adapt", action="store_true",
        help=(
            "Enable DLC's online video adaptation pass. Slow and rarely "
            "helps a well-lit, fixed-camera setup."
        ),
    )
    parser.add_argument(
        "--bbox-threshold", type=float, default=0.9,
        help=(
            "Detector confidence cutoff (default 0.9 — DLC's default). "
            "Drop to 0.3 or 0.1 for tethered / implanted animals where "
            "Faster R-CNN's confidence stays low."
        ),
    )
    parser.add_argument(
        "--pcutoff", type=float, default=0.1,
        help="Keypoint confidence cutoff (default 0.1). Lower keeps borderline detections.",
    )
    parser.add_argument(
        "--keep-dlc-output", action="store_true",
        help="Keep DLC's raw output files next to the video",
    )
    args = parser.parse_args()

    try:
        from session_viewer.pose.extract import extract_pose
    except ImportError as exc:
        print(
            "DeepLabCut is not installed. Run:  "
            "pip install -e '.[pose]'",
            file=sys.stderr,
        )
        raise SystemExit(1) from exc

    out = extract_pose(
        args.video,
        output_path=args.output,
        model_name=args.model,
        model_backbone=args.pose_backbone,
        detector_backbone=args.detector_backbone,
        device=args.device,
        max_individuals=args.max_individuals,
        batch_size=args.batch_size,
        detector_batch_size=args.detector_batch_size,
        scale_list=[args.scale] if args.scale is not None else None,
        video_adapt=args.video_adapt,
        bbox_threshold=args.bbox_threshold,
        pcutoff=args.pcutoff,
        keep_dlc_output=args.keep_dlc_output,
    )
    print(f"Pose cache written: {out}")


if __name__ == "__main__":
    main()
