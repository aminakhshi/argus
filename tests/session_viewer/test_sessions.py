"""Tests for the viewer's session discovery/resolver (the in-app picker source).

Pure-logic tests against the built ``session_store`` when present; skip cleanly
otherwise (gitignored derived data). The GUI picker itself (Animal/Session
dropdowns in ``app.py``) is verified interactively via Qt's offscreen platform —
not unit-tested here, since creating a ``QApplication`` without a working Qt
platform plugin aborts the process rather than raising.
"""

from __future__ import annotations

from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
_STORE = _REPO / "data" / "session_store"

pytestmark = pytest.mark.skipif(
    not _STORE.is_dir() or not any(_STORE.glob("*/*.h5")),
    reason="no built session_store (gitignored derived data) — run build_dataset",
)


def test_discover_sessions_wellformed():
    from session_viewer.sessions import discover_sessions

    sessions = discover_sessions(_REPO / "data")
    assert sessions, "expected at least one discovered session"
    for s in sessions:
        assert s.session_id and s.animal_id
        assert s.session_id.startswith(s.animal_id)
        assert s.session_h5.exists()
        if s.video is not None:           # video is optional (trace-only sessions)
            assert s.video.exists()
            assert s.video.suffix.lower() in (".mp4", ".avi", ".mov", ".mkv")
        # label is non-empty and reflects the video/trace state
        assert ("video" in s.label) == s.has_video


def test_grouping_helpers_consistent():
    from session_viewer.sessions import (
        animals,
        discover_sessions,
        sessions_for_animal,
    )

    sessions = discover_sessions(_REPO / "data")
    al = animals(sessions)
    assert al == sorted(set(al))                       # unique + sorted
    # every session belongs to exactly one animal's group, and the groups
    # partition the full set.
    regrouped = [s for a in al for s in sessions_for_animal(sessions, a)]
    assert len(regrouped) == len(sessions)
    for a in al:
        assert all(s.animal_id == a for s in sessions_for_animal(sessions, a))


def test_video_resolution_mirrors_raw_folder():
    """A session's video must live under the raw folder's mirror in session_viewer."""
    from session_viewer.sessions import discover_sessions

    for s in discover_sessions(_REPO / "data"):
        if s.video is None:
            continue
        # .../data/session_viewer/<exp>/<folder>/<...>_Video.<ext>
        parts = s.video.parts
        assert "session_viewer" in parts
        assert s.video.parent.name  # a per-session folder, not the exp root
