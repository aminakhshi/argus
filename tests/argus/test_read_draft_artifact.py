"""Tests for the draft-artifact reader (Phase 9.5 S1, gap G1).

# SPEC: stop-gap reader for AnalysisRunHandle.save_table (runs.py). The
#       full artifact API (artifact()/artifacts()/lineage(),
#       FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §1026-1028, backed by
#       analysis_artifacts.parquet) is Phase 10, deferred per ADR-007.
#       Tracked in ADR-040.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from argus import Dataset
from argus.errors import ProvenanceError
from argus.runs import AnalysisRunHandle, _new_run_id, read_draft_artifact


def _make_handle(tmp_path: Path) -> AnalysisRunHandle:
    tables_root = tmp_path / "tables"
    tables_root.mkdir(parents=True, exist_ok=True)
    return AnalysisRunHandle(
        run_id=_new_run_id(),
        run_name="read_draft_artifact_test",
        parameters={"alpha": 1},
        tables_root=tables_root,
        environment={
            "git_commit": "abc1234",
            "git_dirty": False,
            "argus_version": "0.1",
            "python_version": "3.13.9",
        },
    )


def _run_with_saved_table(
    tmp_path: Path, df: pd.DataFrame, rel: str = "binned.parquet"
) -> str:
    """Save a draft table through the real writer, then finish() so both
    analysis_runs.parquet and MANIFEST.json land on disk."""
    handle = _make_handle(tmp_path)
    handle.save_table(
        rel,
        df,
        function_id="compute_condition_iti_binned",
        parameters={"metric": "lose_switch"},
    )
    handle.finish()
    return handle.run_id


# ---------------------------------------------------------------------------
# Happy path — round-trip via both the module helper and the Dataset method
# ---------------------------------------------------------------------------


def test_read_draft_artifact_round_trip(tmp_path: Path):
    df = pd.DataFrame({"trial_bin": [0, 1, 2], "lose_switch": [0.4, 0.5, 0.6]})
    run_id = _run_with_saved_table(tmp_path, df)

    out = read_draft_artifact(tmp_path, run_id, "binned.parquet")
    pd.testing.assert_frame_equal(out, df)

    out_method = Dataset(tmp_path).read_draft_artifact(run_id, "binned.parquet")
    pd.testing.assert_frame_equal(out_method, df)


def test_read_draft_artifact_subdir_rel_path(tmp_path: Path):
    df = pd.DataFrame({"slope": [-0.3]})
    run_id = _run_with_saved_table(tmp_path, df, rel="sub/reg.parquet")
    out = read_draft_artifact(tmp_path, run_id, "sub/reg.parquet")
    pd.testing.assert_frame_equal(out, df)


# ---------------------------------------------------------------------------
# Validation — typed errors
# ---------------------------------------------------------------------------


def test_unknown_run_id_raises_provenance_error(tmp_path: Path):
    _run_with_saved_table(tmp_path, pd.DataFrame({"a": [1]}))
    with pytest.raises(ProvenanceError, match="not present in"):
        read_draft_artifact(tmp_path, "run_does_not_exist", "binned.parquet")


def test_unknown_rel_path_raises_file_not_found(tmp_path: Path):
    run_id = _run_with_saved_table(tmp_path, pd.DataFrame({"a": [1]}))
    with pytest.raises(FileNotFoundError, match="not a saved table"):
        read_draft_artifact(tmp_path, run_id, "never_saved.parquet")


def test_absolute_rel_path_rejected(tmp_path: Path):
    run_id = _run_with_saved_table(tmp_path, pd.DataFrame({"a": [1]}))
    with pytest.raises(ValueError, match="must be relative"):
        read_draft_artifact(tmp_path, run_id, "/etc/passwd")


def test_parent_escape_rel_path_rejected(tmp_path: Path):
    run_id = _run_with_saved_table(tmp_path, pd.DataFrame({"a": [1]}))
    with pytest.raises(ValueError, match="must not contain"):
        read_draft_artifact(tmp_path, run_id, "../escape.parquet")
