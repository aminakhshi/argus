"""Functional tests for the ARGUS photometry QC accessor (Phase 9.5 S6 / gap G4).

No frozen QC baseline exists (B1-B5 don't cover QC), so these verify (a) the
accessor returns the frozen ``quality_report`` shape, (b) the alignment grade
matches the canonical ``session_alignment`` residuals, and (c) the >50 ms
max-residual signal surfaces as a warning. Read-only against the built ``data``
root; skipped when the session store / alignment table are absent (e.g. a fresh
clone without the ingested store).

# SPEC: docs/ARGUS_BOUNDARY.md §QC.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from argus.dataset import Dataset

_ROOT = Path(__file__).resolve().parents[2] / "data"


def _skip_if_no_store():
    if not (_ROOT / "tables" / "session_alignment.parquet").is_file():
        pytest.skip("session_alignment table not built")
    store = _ROOT / "session_store"
    if not store.exists() or not list(store.rglob("*.h5")):
        pytest.skip("session store .h5 not built (gitignored; run build_dataset)")


def _skip_if_session_absent(session_id: str):
    """Skip if *session_id* has no built photometry streams. P7763_S001 (the
    Medium session) is the only 'good' (<10 ms) alignment, but its .doric is the
    861 MB lab-store file — gitignored, so absent on a fresh clone (DATA-2)."""
    import pandas as pd

    streams_p = _ROOT / "tables" / "streams.parquet"
    present = streams_p.is_file() and session_id in set(
        pd.read_parquet(streams_p, columns=["session_id"])["session_id"]
    )
    if not present:
        pytest.skip(f"{session_id} photometry not built (.doric is lab-store/gitignored)")


def test_quality_report_good_alignment_session():
    _skip_if_no_store()
    _skip_if_session_absent("P7763_S001")
    rep = Dataset(_ROOT).quality_report("P7763_S001")
    for key in ("signal_quality", "alignment_quality", "warnings", "n_trials", "duration_s"):
        assert key in rep
    aq = rep["alignment_quality"]
    assert aq["quality"] == "good"  # rms ~2.5 ms < 10 ms
    assert aq["status"] == "provisional"
    assert np.isfinite(aq["max_residual_error_ms"])
    # per-raw-channel signal metrics with a finite SNR
    assert "green" in rep["signal_quality"]
    assert np.isfinite(rep["signal_quality"]["green"]["snr"])


def test_quality_report_surfaces_high_max_residual_warning():
    _skip_if_no_store()
    rep = Dataset(_ROOT).quality_report("P7763_S002")  # max residual ~72 ms
    assert rep["alignment_quality"]["max_residual_error_ms"] > 50.0
    assert any("max residual" in w for w in rep["warnings"])


def test_quality_report_unknown_session_raises():
    _skip_if_no_store()
    with pytest.raises(KeyError):
        Dataset(_ROOT).quality_report("NOPE_S999")
