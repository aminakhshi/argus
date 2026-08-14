"""Tests for AnalysisRunHandle.save_table + MANIFEST.json (Phase 7).

# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"AnalysisRunHandle" line 205, 227
#       (``save_table(path, df)``)
# SPEC: ROADMAP §5 Phase 7 line 316 ("an AnalysisArtifact placeholder for
#       the binned table — full artifact support comes in Phase 10")
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from argus.errors import ProvenanceError
from argus.runs import AnalysisRunHandle, _new_run_id


def _make_handle(tmp_path: Path) -> AnalysisRunHandle:
    tables_root = tmp_path / "tables"
    tables_root.mkdir(parents=True, exist_ok=True)
    return AnalysisRunHandle(
        run_id=_new_run_id(),
        run_name="save_table_test",
        parameters={"alpha": 1},
        tables_root=tables_root,
        environment={
            "git_commit": "abc1234",
            "git_dirty": False,
            "argus_version": "0.1",
            "python_version": "3.13.9",
        },
    )


def _draft_root(tmp_path: Path, run_id: str) -> Path:
    return tmp_path / "draft_artifacts" / run_id


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


def test_save_table_writes_parquet_under_draft_artifacts_root(tmp_path: Path):
    handle = _make_handle(tmp_path)
    df = pd.DataFrame({"a": [1, 2, 3], "b": ["x", "y", "z"]})
    abs_path = handle.save_table(
        "subdir/my_table.parquet",
        df,
        function_id="compute_test",
        parameters={"metric": "demo"},
    )
    expected = _draft_root(tmp_path, handle.run_id) / "subdir" / "my_table.parquet"
    assert abs_path == expected.resolve()
    assert expected.exists()
    round_trip = pd.read_parquet(expected)
    pd.testing.assert_frame_equal(round_trip, df)


def test_save_table_returns_absolute_path(tmp_path: Path):
    handle = _make_handle(tmp_path)
    df = pd.DataFrame({"a": [1]})
    abs_path = handle.save_table(
        "x.parquet", df, function_id="f", parameters={}
    )
    assert abs_path.is_absolute()


def test_save_table_records_entry_in_saved_tables(tmp_path: Path):
    handle = _make_handle(tmp_path)
    handle.save_table(
        "t1.parquet",
        pd.DataFrame({"a": [1]}),
        function_id="fn_one",
        parameters={"metric": "ws"},
    )
    handle.save_table(
        "t2.parquet",
        pd.DataFrame({"a": [2]}),
        function_id="fn_two",
        parameters={"metric": "ls"},
    )
    assert len(handle._saved_tables) == 2
    rel_paths = [entry["rel_path"] for entry in handle._saved_tables]
    function_ids = [entry["function_id"] for entry in handle._saved_tables]
    assert rel_paths == ["t1.parquet", "t2.parquet"]
    assert function_ids == ["fn_one", "fn_two"]


def test_save_table_duplicate_rel_path_replaces_entry(tmp_path: Path):
    """Re-writing the same rel_path within one run replaces the manifest entry."""
    handle = _make_handle(tmp_path)
    handle.save_table(
        "dup.parquet",
        pd.DataFrame({"a": [1]}),
        function_id="fn",
        parameters={"v": 1},
    )
    handle.save_table(
        "dup.parquet",
        pd.DataFrame({"a": [99]}),
        function_id="fn",
        parameters={"v": 2},
    )
    assert len(handle._saved_tables) == 1
    assert handle._saved_tables[0]["parameters"] == {"v": 2}


# ---------------------------------------------------------------------------
# finalize state
# ---------------------------------------------------------------------------


def test_save_table_after_finish_raises_provenance_error(tmp_path: Path):
    handle = _make_handle(tmp_path)
    handle.finish()
    with pytest.raises(ProvenanceError, match="finalized"):
        handle.save_table(
            "x.parquet",
            pd.DataFrame({"a": [1]}),
            function_id="f",
            parameters={},
        )


def test_save_table_without_tables_root_raises(tmp_path: Path):
    handle = AnalysisRunHandle(
        run_id=_new_run_id(),
        run_name="no_root",
        parameters={},
        tables_root=None,
    )
    with pytest.raises(ProvenanceError, match="tables_root"):
        handle.save_table(
            "x.parquet",
            pd.DataFrame({"a": [1]}),
            function_id="f",
            parameters={},
        )


# ---------------------------------------------------------------------------
# Input validation
# ---------------------------------------------------------------------------


def test_save_table_rejects_non_dataframe_df(tmp_path: Path):
    handle = _make_handle(tmp_path)
    with pytest.raises(TypeError, match="DataFrame"):
        handle.save_table(
            "x.parquet",
            {"a": [1]},  # type: ignore[arg-type]
            function_id="f",
            parameters={},
        )


def test_save_table_rejects_empty_function_id(tmp_path: Path):
    handle = _make_handle(tmp_path)
    with pytest.raises(ValueError, match="function_id"):
        handle.save_table(
            "x.parquet",
            pd.DataFrame({"a": [1]}),
            function_id="",
            parameters={},
        )


def test_save_table_rejects_non_dict_parameters(tmp_path: Path):
    handle = _make_handle(tmp_path)
    with pytest.raises(TypeError, match="parameters must be dict"):
        handle.save_table(
            "x.parquet",
            pd.DataFrame({"a": [1]}),
            function_id="f",
            parameters="not a dict",  # type: ignore[arg-type]
        )


def test_save_table_rejects_non_jsonable_parameters(tmp_path: Path):
    handle = _make_handle(tmp_path)

    class _NotJsonable:
        def __repr__(self):
            return "<NotJsonable>"

    # default=str escape hatch catches most things; need something that
    # really can't be coerced. A set of non-strings still serializes via
    # default=str. Use a type with __repr__ that raises.
    class _Bomb:
        def __repr__(self):
            raise RuntimeError("kaboom")

    with pytest.raises(TypeError, match="JSON-serializable"):
        handle.save_table(
            "x.parquet",
            pd.DataFrame({"a": [1]}),
            function_id="f",
            parameters={"bad": _Bomb()},
        )


def test_save_table_rejects_absolute_rel_path(tmp_path: Path):
    handle = _make_handle(tmp_path)
    abs_path = "/etc/passwd"
    with pytest.raises(ValueError, match="must be relative"):
        handle.save_table(
            abs_path,
            pd.DataFrame({"a": [1]}),
            function_id="f",
            parameters={},
        )


def test_save_table_rejects_parent_escape_in_rel_path(tmp_path: Path):
    handle = _make_handle(tmp_path)
    with pytest.raises(ValueError, match=r"\.\."):
        handle.save_table(
            "../evil.parquet",
            pd.DataFrame({"a": [1]}),
            function_id="f",
            parameters={},
        )


def test_save_table_rejects_empty_rel_path(tmp_path: Path):
    handle = _make_handle(tmp_path)
    with pytest.raises(ValueError, match="non-empty"):
        handle.save_table(
            "",
            pd.DataFrame({"a": [1]}),
            function_id="f",
            parameters={},
        )


# ---------------------------------------------------------------------------
# MANIFEST.json emission via finish()
# ---------------------------------------------------------------------------


def test_finish_writes_manifest_when_save_table_used(tmp_path: Path):
    handle = _make_handle(tmp_path)
    handle.save_table(
        "binned.parquet",
        pd.DataFrame({"x": [1.0, 2.0]}),
        function_id="compute_condition_iti_binned",
        parameters={"metric": "lose_switch", "condition": "none"},
    )
    handle.save_table(
        "regression.parquet",
        pd.DataFrame({"slope": [-0.3]}),
        function_id="compute_condition_iti_regression",
        parameters={"metric": "lose_switch"},
    )
    handle.finish()
    manifest_path = _draft_root(tmp_path, handle.run_id) / "MANIFEST.json"
    assert manifest_path.exists()
    body = json.loads(manifest_path.read_text())
    assert body["run_id"] == handle.run_id
    assert body["run_name"] == "save_table_test"
    assert len(body["saved_tables"]) == 2
    entries = {e["rel_path"]: e for e in body["saved_tables"]}
    assert entries["binned.parquet"]["function_id"] == "compute_condition_iti_binned"
    assert (
        entries["binned.parquet"]["parameters"]
        == {"metric": "lose_switch", "condition": "none"}
    )
    assert (
        entries["regression.parquet"]["function_id"]
        == "compute_condition_iti_regression"
    )
    # parameters_json should NOT leak into the manifest body (internal-only).
    for e in body["saved_tables"]:
        assert "parameters_json" not in e


def test_finish_emits_no_manifest_when_no_tables_saved(tmp_path: Path):
    handle = _make_handle(tmp_path)
    handle.finish()
    manifest_path = _draft_root(tmp_path, handle.run_id) / "MANIFEST.json"
    assert not manifest_path.exists()


def test_finish_manifest_includes_finalized_at(tmp_path: Path):
    handle = _make_handle(tmp_path)
    handle.save_table(
        "t.parquet",
        pd.DataFrame({"a": [1]}),
        function_id="f",
        parameters={"k": "v"},
    )
    handle.finish()
    manifest = json.loads(
        (_draft_root(tmp_path, handle.run_id) / "MANIFEST.json").read_text()
    )
    assert "finalized_at" in manifest
    assert manifest["finalized_at"].endswith("Z")


def test_finish_then_save_table_raises(tmp_path: Path):
    handle = _make_handle(tmp_path)
    handle.save_table(
        "t.parquet",
        pd.DataFrame({"a": [1]}),
        function_id="f",
        parameters={},
    )
    handle.finish()
    with pytest.raises(ProvenanceError, match="finalized"):
        handle.save_table(
            "t2.parquet",
            pd.DataFrame({"a": [2]}),
            function_id="f",
            parameters={},
        )


# ---------------------------------------------------------------------------
# Robustness — manifest still records when many tables are written
# ---------------------------------------------------------------------------


def test_save_table_many_writes_all_recorded(tmp_path: Path):
    handle = _make_handle(tmp_path)
    for i in range(10):
        handle.save_table(
            f"t_{i}.parquet",
            pd.DataFrame({"i": [i]}),
            function_id=f"fn_{i}",
            parameters={"i": i},
        )
    handle.finish()
    body = json.loads(
        (_draft_root(tmp_path, handle.run_id) / "MANIFEST.json").read_text()
    )
    assert len(body["saved_tables"]) == 10
    # Check that physical files exist too.
    for i in range(10):
        p = _draft_root(tmp_path, handle.run_id) / f"t_{i}.parquet"
        assert p.exists()


def test_save_table_subdirectory_is_created(tmp_path: Path):
    handle = _make_handle(tmp_path)
    handle.save_table(
        "a/b/c/deep.parquet",
        pd.DataFrame({"a": [1]}),
        function_id="f",
        parameters={},
    )
    assert (_draft_root(tmp_path, handle.run_id) / "a" / "b" / "c" / "deep.parquet").exists()
