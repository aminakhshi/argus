"""Tests for :mod:`argus.runs` — AnalysisRunHandle (Phase 6 minimal).

# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"AnalysisRunHandle" lines 218-230
# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §6 #9 line 425 — "no modeled
#       feature writes without valid AnalysisRun"
# SPEC: ROADMAP §5 Phase 6 line 299 (Required test #1: ProvenanceError on
#       modeled write without run)
# SPEC: DATA_ARCHITECTURE_v0.35.md §"analysis_runs.parquet" lines 606-622
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from argus.errors import ProvenanceError
from argus.features import (
    FeatureRecord,
    clear_registry,
    register_feature,
)
from argus.runs import AnalysisRunHandle, _new_run_id
from argus.schemas import AnalysisRunsSchema, EntityFeaturesSchema


def _register_test_feature(
    name: str,
    *,
    dtype: str = "bool",
    feature_class: str = "observed",
) -> None:
    """Register a minimal FeatureRecord for tests that call write_features."""
    register_feature(
        FeatureRecord(
            feature_name=name,
            entity_kind="interval",
            public_alias_kind="trial",
            feature_class=feature_class,
            dtype=dtype,
            units=None,
            description=f"test fixture: {name}",
            default_view="default_view_v1",
            requires_run_record=(feature_class == "model"),
            active=True,
        )
    )


@pytest.fixture(autouse=True)
def _clean_registry():
    clear_registry()
    yield
    clear_registry()


class _MockSelection:
    """Minimal duck-typed Selection for write_features tests.

    Real Selections come from Dataset.trials(...) etc.; for unit-testing
    AnalysisRunHandle we only need .kind and .ids.
    """

    def __init__(self, kind: str, ids):
        self.kind = kind
        self.ids = np.array(ids)


def _make_handle(tmp_path: Path | None = None, **kwargs) -> AnalysisRunHandle:
    # When tmp_path is supplied, write into <tmp_path>/tables/ so the
    # canonical reader (argus.tables.read_table) can find the partitioned
    # output under the standard dataset-root layout (<root>/tables/<name>/).
    tables_root = (tmp_path / "tables") if tmp_path is not None else None
    if tables_root is not None:
        tables_root.mkdir(parents=True, exist_ok=True)
    return AnalysisRunHandle(
        run_id=_new_run_id(),
        run_name="test",
        parameters={"alpha": 1},
        tables_root=tables_root,
        environment={"git_commit": "abc1234", "git_dirty": False,
                     "argus_version": "0.1", "python_version": "3.13.9"},
        **kwargs,
    )


# ---------------------------------------------------------------------------
# Construction
# ---------------------------------------------------------------------------


def test_handle_requires_nonempty_run_id():
    with pytest.raises(ProvenanceError, match="non-empty run_id"):
        AnalysisRunHandle(
            run_id="",
            run_name="test",
            parameters={},
        )


def test_new_run_id_is_unique_and_prefixed():
    a = _new_run_id()
    b = _new_run_id()
    assert a != b
    assert a.startswith("RUN_") and b.startswith("RUN_")


def test_handle_starts_unfinalized():
    handle = _make_handle()
    assert handle.is_finalized is False


# ---------------------------------------------------------------------------
# Required test #1 — modeled write without valid run raises ProvenanceError
# ---------------------------------------------------------------------------


def test_modeled_write_against_finalized_run_raises_provenance_error():
    _register_test_feature("my_model_feature", dtype="float", feature_class="model")
    handle = _make_handle()
    handle.finish()
    sel = _MockSelection("interval", ["I1", "I2"])
    with pytest.raises(ProvenanceError, match="modeled features require an active AnalysisRun"):
        handle.write_features(sel, "my_model_feature", [0.5, 0.7], feature_class="model")


def test_any_write_against_finalized_run_raises_provenance_error():
    _register_test_feature("win_stay")
    handle = _make_handle()
    handle.finish()
    sel = _MockSelection("interval", ["I1"])
    with pytest.raises(ProvenanceError, match="finalized"):
        handle.write_features(sel, "win_stay", [True], feature_class="observed")


def test_finish_twice_raises():
    handle = _make_handle()
    handle.finish()
    with pytest.raises(ProvenanceError, match="already been finalized"):
        handle.finish()


# ---------------------------------------------------------------------------
# write_features — schema conformance + value dispatch
# ---------------------------------------------------------------------------


def test_write_features_bool_values_produce_schema_valid_partition(tmp_path: Path):
    _register_test_feature("win_stay")
    handle = _make_handle(tmp_path)
    sel = _MockSelection("interval", ["I1", "I2", "I3"])
    handle.write_features(sel, "win_stay", [True, False, True], feature_class="observed")
    part = tmp_path / "tables" / "entity_features" / f"run_id={handle.run_id}" / "part-000.parquet"
    assert part.exists()
    df = pd.read_parquet(part)
    EntityFeaturesSchema.validate(df)
    assert len(df) == 3
    assert df["feature_name"].iloc[0] == "win_stay"
    assert df["value_bool"].dropna().tolist() == [True, False, True]


def test_write_features_float_values_dispatch_to_value_num(tmp_path: Path):
    _register_test_feature("iti_s", dtype="float", feature_class="derived")
    handle = _make_handle(tmp_path)
    sel = _MockSelection("interval", ["I1", "I2"])
    handle.write_features(sel, "iti_s", [0.5, 1.2], feature_class="derived")
    part = tmp_path / "tables" / "entity_features" / f"run_id={handle.run_id}" / "part-000.parquet"
    df = pd.read_parquet(part)
    assert df["value_num"].dropna().tolist() == [0.5, 1.2]
    assert df["value_bool"].isna().all()


def test_write_features_string_values_dispatch_to_value_text(tmp_path: Path):
    _register_test_feature("choice", dtype="text")
    handle = _make_handle(tmp_path)
    sel = _MockSelection("interval", ["I1"])
    handle.write_features(sel, "choice", ["left"], feature_class="observed")
    part = tmp_path / "tables" / "entity_features" / f"run_id={handle.run_id}" / "part-000.parquet"
    df = pd.read_parquet(part)
    assert df["value_text"].dropna().tolist() == ["left"]


def test_write_features_model_class_populates_source_run_id(tmp_path: Path):
    _register_test_feature("model_score", dtype="float", feature_class="model")
    handle = _make_handle(tmp_path)
    sel = _MockSelection("interval", ["I1"])
    handle.write_features(sel, "model_score", [0.5], feature_class="model")
    df = pd.read_parquet(
        tmp_path / "tables" / "entity_features" / f"run_id={handle.run_id}" / "part-000.parquet"
    )
    assert df["source_run_id"].dropna().tolist() == [handle.run_id]


def test_write_features_observed_class_leaves_source_run_id_null(tmp_path: Path):
    _register_test_feature("win_stay")
    handle = _make_handle(tmp_path)
    sel = _MockSelection("interval", ["I1"])
    handle.write_features(sel, "win_stay", [True], feature_class="observed")
    df = pd.read_parquet(
        tmp_path / "tables" / "entity_features" / f"run_id={handle.run_id}" / "part-000.parquet"
    )
    assert df["source_run_id"].isna().all()


def test_write_features_rejects_misaligned_values():
    _register_test_feature("win_stay")
    handle = _make_handle()
    sel = _MockSelection("interval", ["I1", "I2"])
    with pytest.raises(ValueError, match="align 1:1"):
        handle.write_features(sel, "win_stay", [True], feature_class="observed")


def test_write_features_rejects_unknown_feature_class():
    _register_test_feature("win_stay")
    handle = _make_handle()
    sel = _MockSelection("interval", ["I1"])
    with pytest.raises(ValueError, match="feature_class must be"):
        handle.write_features(sel, "win_stay", [True], feature_class="alchemical")


def test_write_features_rejects_unregistered_feature_name():
    """SPEC FUNCTIONS_AND_OBJECTS_SPEC §6 #8 — feature_registry is the controlled vocabulary."""
    handle = _make_handle()
    sel = _MockSelection("interval", ["I1"])
    # No _register_test_feature(...) call → unregistered name.
    with pytest.raises(ValueError, match="is not registered"):
        handle.write_features(sel, "totally_unregistered", [True], feature_class="observed")


def test_write_features_skips_nan_values(tmp_path: Path):
    """CR5 fix: NaN/None values are filtered, not crash-raised."""
    import numpy as np

    _register_test_feature("iti_s", dtype="float", feature_class="derived")
    handle = _make_handle(tmp_path)
    sel = _MockSelection("interval", ["I1", "I2", "I3"])
    handle.write_features(sel, "iti_s", [0.5, np.nan, 1.2], feature_class="derived")
    part = pd.read_parquet(
        tmp_path / "tables" / "entity_features" / f"run_id={handle.run_id}" / "part-000.parquet"
    )
    # Only 2 rows — the NaN row is skipped, not written.
    assert len(part) == 2
    assert part["entity_id"].tolist() == ["I1", "I3"]


def test_write_features_returns_resolved_version_string():
    _register_test_feature("win_stay")
    handle = _make_handle()
    sel = _MockSelection("interval", ["I1"])
    v = handle.write_features(sel, "win_stay", [True], feature_class="observed")
    assert v == "v1"
    v_explicit = handle.write_features(
        sel, "win_stay", [True], feature_class="observed", version="v7"
    )
    assert v_explicit == "v7"


# ---------------------------------------------------------------------------
# finish — analysis_runs row
# ---------------------------------------------------------------------------


def test_finish_writes_schema_valid_analysis_runs_row(tmp_path: Path):
    """Phase 6 close-out audit Blocker 2: ``analysis_runs`` is now a
    run-partitioned hive table — the ``run_id`` column lives in the
    directory path, not the file body. The schema applies to the
    logical table, so validation goes through :func:`argus.tables.read_table`
    which reconstructs the partition column from the path.
    """
    from argus.tables import read_table

    _register_test_feature("win_stay")
    handle = _make_handle(tmp_path)
    sel = _MockSelection("interval", ["I1"])
    handle.write_features(sel, "win_stay", [True], feature_class="observed")
    handle.finish(notes="smoke")
    part = tmp_path / "tables" / "analysis_runs" / f"run_id={handle.run_id}" / "part-000.parquet"
    assert part.exists()
    # File body must NOT carry run_id (it's reconstructed from the path).
    body = pd.read_parquet(part)
    assert "run_id" not in body.columns, (
        "Blocker 2: partition-key column must not be duplicated in the file body."
    )
    # Canonical reader reconstructs run_id and applies the schema.
    df = read_table(tmp_path, "analysis_runs")
    AnalysisRunsSchema.validate(df)
    assert df["run_id"].iloc[0] == handle.run_id
    assert df["output_kind"].iloc[0] == "feature"
    assert df["flag_policy_id"].iloc[0] == "default_view_v1"
    assert df["notes"].iloc[0] == "smoke"


def test_finish_records_input_hash_from_consumed_ids(tmp_path: Path):
    from argus.tables import read_table

    _register_test_feature("win_stay")
    handle = _make_handle(tmp_path)
    sel = _MockSelection("interval", ["I1", "I2"])
    handle.write_features(sel, "win_stay", [True, False], feature_class="observed")
    handle.finish()
    df = read_table(tmp_path, "analysis_runs")
    assert df["input_hash"].iloc[0].startswith("sha256:")


def test_finish_persists_environment_capture(tmp_path: Path):
    """Phase 6 close-out audit F4: ROADMAP §5 Phase 6 line 303 requires
    AnalysisRun to capture git commit + dirty flag + package versions.
    All four fields must survive to disk on the analysis_runs row,
    not only in the in-memory handle.
    """
    _register_test_feature("win_stay")
    tables_root = tmp_path / "tables"
    tables_root.mkdir(parents=True, exist_ok=True)
    handle = AnalysisRunHandle(
        run_id=_new_run_id(),
        run_name="env-persist",
        parameters={},
        tables_root=tables_root,
        environment={
            "git_commit": "deadbeef1234",
            "git_dirty": True,
            "argus_version": "0.35.0",
            "python_version": "3.13.9",
        },
    )
    from argus.tables import read_table

    sel = _MockSelection("interval", ["I1"])
    handle.write_features(sel, "win_stay", [True], feature_class="observed")
    handle.finish()
    # Read through the canonical table reader; Blocker 2 fix means the
    # partition-key column comes from the path, not the file body.
    df = read_table(tmp_path, "analysis_runs")
    assert df["code_version"].iloc[0] == "deadbeef1234"
    assert bool(df["code_dirty"].iloc[0]) is True
    assert df["argus_version"].iloc[0] == "0.35.0"
    assert df["python_version"].iloc[0] == "3.13.9"


def test_analysis_runs_readable_through_canonical_table_path(tmp_path: Path):
    """Phase 6 close-out audit Blocker 2 regression: ``analysis_runs``
    must be readable as a single logical table via
    :func:`argus.tables.read_table` (and equivalently as a partitioned
    pandas read on the directory), not only file-by-file via
    ``pd.read_parquet(part)``. Prior to the fix, the directory path
    failed with ``Field run_id has incompatible types: string vs
    dictionary<values=string, ...>`` because the ``run_id`` column was
    in both the parquet body and the hive partition path.
    """
    from argus.tables import read_table

    _register_test_feature("win_stay")
    # Two independent runs so the table reader has two partitions to merge.
    h1 = _make_handle(tmp_path)
    h1.write_features(_MockSelection("interval", ["I1"]), "win_stay", [True], feature_class="observed")
    h1.finish()
    h2 = _make_handle(tmp_path)
    h2.write_features(_MockSelection("interval", ["I2"]), "win_stay", [False], feature_class="observed")
    h2.finish()

    df = read_table(tmp_path, "analysis_runs")
    AnalysisRunsSchema.validate(df)
    assert len(df) == 2
    assert set(df["run_id"]) == {h1.run_id, h2.run_id}

    # Equivalent through pandas: pd.read_parquet on the directory must
    # also succeed now (no type-merge error).
    df_pd = pd.read_parquet(tmp_path / "tables" / "analysis_runs")
    assert len(df_pd) == 2
    assert set(df_pd["run_id"].astype(str)) == {h1.run_id, h2.run_id}


# ---------------------------------------------------------------------------
# Phase 7/10 stubs
# ---------------------------------------------------------------------------


def test_write_events_is_phase7_stub():
    handle = _make_handle()
    with pytest.raises(NotImplementedError, match="Phase 7"):
        handle.write_events(pd.DataFrame(), event_type="detected_lick")


def test_write_intervals_is_phase7_stub():
    handle = _make_handle()
    with pytest.raises(NotImplementedError, match="Phase 7"):
        handle.write_intervals(pd.DataFrame(), interval_type="block")


def test_write_artifact_is_phase10_stub():
    handle = _make_handle()
    with pytest.raises(NotImplementedError, match="Phase 10"):
        handle.write_artifact("feature_matrix", "/tmp/x.parquet", {})


def test_save_table_lifted_to_phase7_for_b1_closeout(tmp_path: Path):
    """`save_table` lifted from a Phase 10 stub to a Phase 7 placeholder
    mechanism on 2026-05-23 to close B1's final two slices
    (ROADMAP §5 Phase 7 line 316). Full ``analysis_artifacts.parquet``
    registration remains Phase 10 (ADR-007). See
    :mod:`tests.argus.test_runs_save_table` for the full behaviour spec.
    """
    handle = _make_handle(tmp_path)
    out = handle.save_table(
        "x.parquet",
        pd.DataFrame({"a": [1]}),
        function_id="test_lift",
        parameters={},
    )
    assert out.exists()


def test_save_figure_is_phase10_stub():
    handle = _make_handle()
    with pytest.raises(NotImplementedError, match="Phase 10"):
        handle.save_figure("/tmp/x.png", None)


# ---------------------------------------------------------------------------
# Regression: analysis_runs round-trips across partitions with null columns
# ---------------------------------------------------------------------------


def test_analysis_runs_read_table_roundtrips_with_null_string_columns(tmp_path: Path):
    """``read_table('analysis_runs')`` must unify run partitions even when a
    nullable string column is None in some partitions and filled in others.

    Regression for the provenance reader bug: ``parent_run_id`` is always None
    (no chained runs yet) and ``notes`` is None for a run finished with no note.
    A plain all-None column serialized as a pyarrow ``null``-typed field, and
    unifying ``null`` vs ``string`` across the run partitions raised
    ``ArrowNotImplementedError`` ("Unsupported cast from string to null") — so
    the provenance table was unreadable on any data root with >= 1 run. The fix
    is two-sided: the writer (``finish``) now emits nullable string columns with
    the ``string`` dtype, and the reader (``_read_run_partitioned``) coerces any
    inferred ``null`` field to ``string`` so legacy partitions still read.
    """
    from argus.tables import read_table

    rid_empty = _make_handle(tmp_path).finish(notes="")            # notes -> None
    rid_noted = _make_handle(tmp_path).finish(notes="has a note")  # notes -> str

    runs = read_table(tmp_path, "analysis_runs")

    assert set(runs["run_id"]) == {rid_empty, rid_noted}
    # parent_run_id is all-None today; it must read back as null, not crash.
    assert runs["parent_run_id"].isna().all()
    # the mixed null/filled notes column survives cross-partition unification.
    notes_by_run = dict(zip(runs["run_id"], runs["notes"]))
    assert notes_by_run[rid_noted] == "has a note"
    assert pd.isna(notes_by_run[rid_empty])
