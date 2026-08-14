"""Discover analyzable sessions for the viewer's in-app animal/session picker.

Enumerates the built ARGUS ``session_store`` and pairs each session with its
video (pose/arena are auto-derived from the video by the viewer), so the app
can offer an Animal -> Session dropdown instead of requiring CLI paths. The
viewer runs independently of any one session; the user hops between animals and
sessions from the interface.

The video folder name mirrors between ``data/raw/<exp>/<folder>/`` (recorded in
each session store's ``doric_source_file``) and ``data/session_viewer/<exp>/
<folder>/`` — so resolution is deterministic, no catalog read needed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import h5py

_VIDEO_EXTS = (".mp4", ".avi", ".mov", ".mkv")
_DATE_RE = re.compile(r"_(\d{4})_(\d{2})_(\d{2})_\d{2}_\d{2}_\d{2}")


@dataclass(frozen=True)
class SessionInfo:
    """One analyzable session: its store file + (optional) paired video."""

    session_id: str
    animal_id: str
    date: str          # "YYYY-MM-DD" or "?" if unknown
    session_h5: Path
    video: Path | None

    @property
    def has_video(self) -> bool:
        return self.video is not None

    @property
    def label(self) -> str:
        """Dropdown label, e.g. ``S001  ·  2026-03-20  ·  video``."""
        num = self.session_id.split("_", 1)[-1]
        return f"{num}  ·  {self.date}  ·  {'video' if self.has_video else 'trace only'}"


def discover_sessions(data_root: str | Path) -> list[SessionInfo]:
    """Return every built session under ``<data_root>/session_store``.

    Sorted by (animal, session_id). Sessions whose store file can't be opened
    (e.g. an iCloud-offloaded placeholder) are skipped — the picker only offers
    what it can actually load.
    """
    data_root = Path(data_root)
    store = data_root / "session_store"
    out: list[SessionInfo] = []
    if not store.is_dir():
        return out
    for h5 in sorted(store.glob("*/*.h5")):
        try:
            with h5py.File(h5, "r") as f:
                meta = dict(f["/session/metadata"].attrs)
        except Exception:
            continue  # offloaded / unreadable — omit from the picker
        sid = str(meta.get("session_id", h5.stem))
        animal = str(meta.get("animal_id", h5.parent.name))
        out.append(
            SessionInfo(
                session_id=sid,
                animal_id=animal,
                date=_date_from(meta),
                session_h5=h5,
                video=_video_for(data_root, meta),
            )
        )
    out.sort(key=lambda s: (s.animal_id, s.session_id))
    return out


def animals(sessions: list[SessionInfo]) -> list[str]:
    """Unique animal IDs present, in sorted order."""
    return sorted({s.animal_id for s in sessions})


def sessions_for_animal(
    sessions: list[SessionInfo], animal_id: str
) -> list[SessionInfo]:
    """Sessions belonging to *animal_id*, in session order."""
    return [s for s in sessions if s.animal_id == animal_id]


def _date_from(meta: dict) -> str:
    doric = str(meta.get("doric_source_file", ""))
    m = _DATE_RE.search(Path(doric).name)
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else "?"


def _video_for(data_root: Path, meta: dict) -> Path | None:
    """Resolve the video that mirrors this session's raw folder, or None."""
    doric = meta.get("doric_source_file")
    if not doric:
        return None
    parts = Path(doric).parts
    if "raw" not in parts:
        return None
    i = len(parts) - 1 - parts[::-1].index("raw")   # last 'raw' segment
    rel = Path(*parts[i + 1 : -1])                  # <exp>/<session_folder>
    vdir = data_root / "session_viewer" / rel
    if not vdir.is_dir():
        return None
    vids = sorted(
        p for p in vdir.iterdir()
        if p.suffix.lower() in _VIDEO_EXTS and "Labeled" not in p.name
    )
    return vids[0] if vids else None
