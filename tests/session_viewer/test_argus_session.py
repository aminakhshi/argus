"""Tests for the session-viewer ARGUS session adapter (argus_session).

The viewer reads the canonical ARGUS session store + trials view (not the legacy
``photometry_analysis`` extracted ``.h5``). These tests exercise the adapter
against a built session store when one is present, and skip cleanly otherwise
(the store is gitignored derived data — same skip-if-absent policy as the B3/B4
photometry regression tests).
"""

from __future__ import annotations

from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
_STORE = _REPO / "data" / "session_store"


def _any_session() -> Path | None:
    if not _STORE.is_dir():
        return None
    files = sorted(_STORE.glob("*/*.h5"))
    return files[0] if files else None


pytestmark = pytest.mark.skipif(
    _any_session() is None,
    reason="no built session_store (gitignored derived data) — run build_dataset",
)


def test_load_viewer_session_shape():
    """Adapter yields the PhotometrySession shape the viewer widgets consume."""
    from session_viewer.argus_session import load_viewer_session

    s = load_viewer_session(_any_session())

    # raw: time_s + at least the green channel; metadata carries fs + ids.
    assert "time_s" in s.raw.columns
    assert "green" in s.raw.columns
    assert s.metadata["fs"] > 0
    assert s.metadata["animal_id"]
    assert s.metadata["session_id"]

    # baked default signals (isosbestic dF/F) present for the first combo entry.
    assert s.has_baked_signals()

    # trial-wide events: the exact columns the strip / info / trace read.
    for col in ("trial_number", "tone_on_s", "choice", "outcome"):
        assert col in s.events.columns, col
    assert len(s.events) > 0
    # outcome is 0=win / 1=loss; choice is L/R or null.
    assert set(s.events["outcome"].dropna().unique()) <= {0.0, 1.0}
    assert set(s.events["choice"].dropna().unique()) <= {"L", "R"}


def test_variant_switcher_recomputes():
    """All four signal variants the switcher offers compute from raw."""
    from session_viewer.argus_session import load_viewer_session

    s = load_viewer_session(_any_session())
    for method in ("raw", "isosbestic_dff", "detrend_isosbestic_dff",
                   "moving_avg_zscore"):
        df = s.get_signals(method)
        assert "time_s" in df.columns
        assert len(df) == len(s.raw)

    # Baked default equals a fresh isosbestic_dff recompute (parity check).
    import numpy as np
    baked = s.get_signals(None)["green"].to_numpy()
    recomputed = s.get_signals("isosbestic_dff")["green"].to_numpy()
    np.testing.assert_allclose(baked, recomputed, atol=1e-6, equal_nan=True)


def test_rejects_legacy_layout(tmp_path):
    """A non-session-store .h5 is rejected with a clear error."""
    import h5py

    from session_viewer.argus_session import load_viewer_session

    legacy = tmp_path / "legacy.h5"
    with h5py.File(legacy, "w") as f:
        f.create_group("signals")  # legacy extracted layout, no 'streams'
    with pytest.raises(ValueError, match="session store"):
        load_viewer_session(legacy)
