# ARGUS Session Viewer — video + photometry browser

> A standalone desktop app shipped with ARGUS (installed by `conda env create -f environment.yml`, or `pip install -e ".[viewer]"`). Back to the [project README](../../README.md).

A standalone PyQt6 desktop app for watching video recordings synchronized with the photometry trace. Useful for inspecting what the rat was doing during a specific moment in a signal.

### Launch

Just run it — the viewer discovers your built sessions and you **pick the animal
and session from dropdowns** in the toolbar. No paths to type, and you hop
between sessions without relaunching:

```bash
session-viewer
```

It reads the ARGUS data root (`ARGUS_DATA_ROOT` / `.env` / `<repo>/data`); point it
elsewhere with `--root path/to/data`. Picking a session loads its photometry
trace, its video (auto-resolved from `data/session_viewer/…`), and its pose/arena
if present; trace-only sessions just hide the video panel.

> **Requires a built dataset.** The picker reads `data/session_store/` — run
> `python scripts/build_dataset.py` first. Sessions whose store file is missing
> or iCloud-offloaded are skipped from the dropdown.

You can still open a specific session by path (it pre-selects in the picker):

```bash
session-viewer data/session_store/P7763/P7763_S001.h5                       # opens + selects it
session-viewer data/session_store/P7763/P7763_S001.h5 --video path/to/video.mp4
```

If installed via `pip install -e .` instead of conda, add the viewer extras first: `pip install -e ".[viewer]"`.

### Features

- **All photometry channels stacked** (control, green, red_VS, red_DS) sharing the time axis
- **Signal variant switcher** — toolbar dropdown flips the traces between `Raw`, `Isosbestic dF/F`, `Detrend + Isosbestic dF/F`, and `Moving avg z-score` on the fly. Compare preprocessing methods interactively on the same session.
- **Synchronized cursor** across video and trace — click anywhere on the trace to seek the video to that time
- **Trial markers** color-coded by outcome (green = win, orange = loss, dashed gray = trial end)
- **Head tracker (two modes)** — a live click-to-lock tracker (CSRT + Kalman + color fallback) for quick browsing, and an offline high-accuracy mode that loads a cached pose file from DeepLabCut SuperAnimal (see [Offline head tracking](#offline-head-tracking-deeplabcut-superanimal) below). The "Head Position" panel shows a live 2D map with a fading trail.
- **Video sync calibration** — for sessions where the camera clock differs from photometry, set a sync point manually (Sync menu) or load a saved offset YAML

### Navigation

| Control | Action |
| --- | --- |
| **Toolbar — Go to time** | Type any time in seconds, press Enter |
| **Toolbar — Trial / Prev / Next** | Jump to a specific trial's tone onset |
| **Toolbar — Window** | Choose visible time range (1 s up to 10 min) |
| **Toolbar — 🔍+ / 🔍− / Fit Y / Reset** | Zoom and rescale traces |
| **Click on the trace** | Seek video to that time |
| **Scroll wheel on trace** | Zoom around the cursor |
| **Right-click drag on trace** | Pan |
| **Click on video** | Lock the head tracker on that pixel |

### Offline head tracking (DeepLabCut SuperAnimal)

The click-to-lock tracker is useful for quick browsing but isn't accurate enough for analysis. For publication-quality head position and head direction, run DeepLabCut's pretrained **SuperAnimal-TopViewMouse** model (works on rats zero-shot) once per video and cache the result. The viewer auto-loads the cache when it opens the video.

**1. Install the pose extra**. If you created the env with `environment.yml`, DeepLabCut is already included — skip to step 2. Otherwise, in a Python 3.10–3.12 env (DLC 3.x doesn't yet support 3.13+):

```bash
pip install -e ".[pose]"
```

On Apple Silicon, PyTorch will use the MPS backend. On Intel Mac, it falls back to CPU (slower but still works for offline runs).

> **Note on DLC 3.x**: the PyTorch branch of DeepLabCut is still in release-candidate at the time of writing. The pyproject pin (`deeplabcut>=3.0.0rc1`) tells pip to accept RC versions. If pip fails to resolve, your Python is likely outside DLC's supported range — use a Python 3.11 env (`conda env create -f environment.yml` handles this automatically).

**2. Generate the pose cache** for a video:

```bash
session-viewer-extract-pose path/to/video.mp4
```

This writes `path/to/video_pose.h5` next to the video. A few relevant flags:

- `--device mps` — force Apple Silicon GPU (default: autodetect, prefers MPS → CUDA → CPU)
- `--device cpu` — force CPU if MPS misbehaves
- `--output path/to/custom.h5` — override the output location
- `--max-individuals N` — cap detected animals per frame (default 1)
- `--batch-size N` — pose-network batch (default 16 — DLC's own default of 1 is very slow)
- `--detector-batch-size N` — detector batch (default 8). Lower if you hit out-of-memory.
- `--scale F` — run inference at scale F (e.g. `--scale 0.5` = half resolution, ~4x faster, minor accuracy cost)
- `--video-adapt` — enable DLC's online adaptation pass (slow, rarely helps fixed-camera setups; off by default)
- `--keep-dlc-output` — keep DLC's raw files (h5, pickle, labeled video) next to the video for auditing

**Runtime guidance** (1152×1080 @ 30 fps video, ~45 min session, ~82k frames):

| Config | Throughput | Wall time |
|---|---|---|
| DLC defaults (CPU, batch=1) | ~1.5 it/s | ~16 hours |
| MPS + batch defaults (our default) | ~10–25 it/s | 1–2 hours |
| MPS + `--scale 0.5` + batch defaults | ~40–60 it/s | 20–35 min |

For most browsing/visualization use, `--scale 0.5` is a great tradeoff. For publication analyses of fine head movement, stick with native resolution.

**3. Launch the viewer as usual.** When you open the video, the status bar reports `Using pose cache (superanimal_topviewmouse:hrnet_w32, N frames @ fps)` if the cache was found. If not, it falls back to the click-to-lock tracker and tells you how to generate one.

**Menu controls** (File menu): *Open Pose Cache…* to load a cache from anywhere on disk, and *Clear Pose Cache* to detach it and revert to the live tracker (useful for comparing the two on a tricky segment).

**What the cache contains.** Per-frame keypoints (nose, ears, body center, tail base, etc.) with x/y/confidence, plus derived `head_x`, `head_y`, `head_conf` (confidence-weighted centroid of nose+ears) and `head_angle_rad` (heading from ear-midpoint toward nose). Load programmatically with `from session_viewer.pose import load_pose`.

### Keyboard shortcuts

| Keys | Action |
| --- | --- |
| `Space`, `K` | Play / Pause |
| `←` / `→` | Step one frame |
| `Shift+←/→`, `J` / `L` | Back / Forward 1 second |
| `Ctrl+←/→` | Back / Forward 10 seconds |
| `PageUp` / `PageDown`, `[` / `]` | Previous / Next trial |
| `+` / `−` | Zoom in / out |
| `0` | Reset zoom |
| `Y` | Fit Y-axis to visible data |
| `?` | Show shortcuts dialog |
