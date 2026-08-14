"""Tests for :class:`argus.Dataset` — Phase 1 acceptance gate.

The acceptance gate, per ROADMAP §5 Phase 1:

    from argus import Dataset
    ds = Dataset("data")
    ds.table("animals")          # must work on a hand-crafted Parquet fixture
"""

from __future__ import annotations

import os
from pathlib import Path

import pandas as pd
import pytest

from argus import Dataset
from argus.errors import SchemaValidationError


# --- construction ----------------------------------------------------------


def test_construct_from_str(dataset_root: Path):
    ds = Dataset(str(dataset_root))
    assert ds.root == dataset_root.resolve()


def test_construct_from_path(dataset_root: Path):
    ds = Dataset(dataset_root)
    assert isinstance(ds.root, Path)
    assert ds.root.is_absolute()


def test_construct_from_relative_path(dataset_root: Path, monkeypatch):
    """Relative paths are resolved against the current working directory."""
    monkeypatch.chdir(dataset_root.parent)
    ds = Dataset(dataset_root.name)
    assert ds.root == dataset_root.resolve()


def test_construct_raises_when_root_missing(tmp_path: Path):
    missing = tmp_path / "does_not_exist"
    with pytest.raises(FileNotFoundError, match="does_not_exist"):
        Dataset(missing)


def test_construct_raises_when_root_is_a_file(tmp_path: Path):
    not_a_dir = tmp_path / "afile"
    not_a_dir.write_text("hello")
    with pytest.raises(FileNotFoundError):
        Dataset(not_a_dir)


def test_repr_contains_root(dataset_root: Path):
    ds = Dataset(dataset_root)
    assert "Dataset" in repr(ds)
    assert str(dataset_root.resolve()) in repr(ds)


def test_tables_dir(dataset_root: Path):
    ds = Dataset(dataset_root)
    assert ds.tables_dir == dataset_root.resolve() / "tables"


# --- table loading (acceptance gate) --------------------------------------


def test_acceptance_gate(dataset_root: Path):
    """The Phase 1 acceptance gate, verbatim."""
    ds = Dataset(dataset_root)
    df = ds.table("animals")
    assert isinstance(df, pd.DataFrame)
    assert "animal_id" in df.columns
    assert len(df) == 3


def test_table_missing_raises_filenotfound(dataset_root: Path):
    ds = Dataset(dataset_root)
    with pytest.raises(FileNotFoundError):
        ds.table("sessions")


def test_table_bad_schema_raises_typed_error(
    tmp_path: Path, animals_df: pd.DataFrame
):
    bad = animals_df.copy()
    bad.loc[0, "group_id"] = None  # required column, must be non-null
    tables = tmp_path / "tables"
    tables.mkdir()
    bad.to_parquet(tables / "animals.parquet", index=False)

    ds = Dataset(tmp_path)
    with pytest.raises(SchemaValidationError):
        ds.table("animals")


# --- Dataset.table SPEC signature (Phase 5 close-out) ---------------------
# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 118 —
# table(selection_or_kind, ids=None, columns=None) -> pd.DataFrame


def test_table_kind_string_routes_to_canonical_source(dataset_root: Path):
    """Kind string ``'animal'`` resolves through the canonical source.

    The fixture has 3 animals; both ``table('animal')`` (kind) and
    ``table('animals')`` (canonical name) return the same 3 rows.
    """
    ds = Dataset(dataset_root)
    by_kind = ds.table("animal")
    by_name = ds.table("animals")
    assert list(by_kind["animal_id"]) == list(by_name["animal_id"])
    assert len(by_kind) == 3


def test_table_kind_with_ids_filter(dataset_root: Path):
    """``ids=`` filters rows by the kind's ID column."""
    ds = Dataset(dataset_root)
    df = ds.table("animal", ids=["P3316", "P3318"])
    assert sorted(df["animal_id"]) == ["P3316", "P3318"]


def test_table_kind_with_columns_projection(dataset_root: Path):
    """``columns=`` projects the returned DataFrame."""
    ds = Dataset(dataset_root)
    df = ds.table("animal", columns=["animal_id", "group_id"])
    assert list(df.columns) == ["animal_id", "group_id"]


def test_table_canonical_name_rejects_ids(dataset_root: Path):
    """``ids=`` is supported only for kind strings."""
    ds = Dataset(dataset_root)
    with pytest.raises(ValueError, match="ids is supported only for kind"):
        ds.table("animals", ids=["P3316"])


def test_table_unknown_input_type_raises(dataset_root: Path):
    """Non-Selection / non-string inputs raise a clear ValueError."""
    ds = Dataset(dataset_root)
    with pytest.raises(ValueError, match="expected a Selection"):
        ds.table(42)


def test_table_selection_input_delegates_to_selection_table(dataset_root: Path):
    """``ds.table(selection)`` returns selection-order rows; ``ids=`` rejected."""
    from argus import Selection
    import numpy as np

    ds = Dataset(dataset_root)
    sel = ds.selection_from_ids("animal", np.array(["P3318", "P3316"]))
    df = ds.table(sel)
    assert isinstance(df, pd.DataFrame)
    assert list(df["animal_id"]) == ["P3318", "P3316"]  # selection order

    with pytest.raises(ValueError, match="A Selection already carries"):
        ds.table(sel, ids=["P3316"])


# --- Phase 5 surface stubs (SPEC lines 131-141) ---------------------------
# ROADMAP §5 Phase 5 line 248: Dataset's full public method list must be
# present. Methods owned by later phases ship as typed NotImplementedError
# stubs so introspection / IDE autocomplete surface them with a phase
# pointer instead of AttributeError at call time.


def test_dataset_features_returns_nan_when_no_partitions(dataset_root: Path):
    """Phase 6 concrete: features(...) returns a NaN-filled frame when
    the feature is registered but no entity_features partitions exist.

    SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Dataset" line 131
    + ANALYSIS_OPERATIONS_v0.35.md §"Features" lines 436-454.
    """
    import numpy as np

    from argus import Selection
    from argus.features import WIN_STAY_REGISTRY_RECORD, clear_registry, register_feature

    clear_registry()
    register_feature(WIN_STAY_REGISTRY_RECORD)
    try:
        ds = Dataset(dataset_root)
        sel = Selection(kind="trial", ids=np.array(["T1", "T2"]), _dataset=ds)
        df = ds.features(sel, "win_stay")
        assert list(df.columns) == ["entity_id", "win_stay"]
        assert len(df) == 2
        assert df["win_stay"].isna().all()
    finally:
        clear_registry()


def test_dataset_features_raises_on_unregistered_name(dataset_root: Path):
    """SPEC FUNCTIONS_AND_OBJECTS_SPEC §6 #8 — registry is the controlled vocabulary.

    Requesting a feature that isn't registered (and has no rows) raises
    FeatureVersionError. Catches typos that previously returned NaN silently.
    """
    import numpy as np

    from argus import Selection
    from argus.errors import FeatureVersionError
    from argus.features import clear_registry

    clear_registry()
    ds = Dataset(dataset_root)
    sel = Selection(kind="trial", ids=np.array(["T1"]), _dataset=ds)
    with pytest.raises(FeatureVersionError, match="not in feature_registry"):
        ds.features(sel, "win_stey")  # typo


def test_dataset_segments_rejects_non_interval_selection(dataset_root: Path):
    """segments() is implemented (Phase 8 G1) but native-mode supports only
    interval/block selections; an event selection is rejected loudly."""
    import numpy as np

    from argus.selection import Selection

    ds = Dataset(dataset_root)
    sel = Selection(kind="event", ids=np.array(["E1"]), _dataset=ds)
    with pytest.raises(NotImplementedError, match="interval/block"):
        ds.segments(sel, streams=["green"])


def test_dataset_segments_resample_to_is_deferred(dataset_root: Path):
    """resample_to needs the deferred resampling-projection layer (DEFERRED #25)."""
    import numpy as np

    from argus.errors import ProjectionRequiredError
    from argus.selection import Selection

    ds = Dataset(dataset_root)
    sel = Selection(kind="interval", ids=np.array(["I1"]), _dataset=ds)
    with pytest.raises(ProjectionRequiredError, match="resampling-projection"):
        ds.segments(sel, streams=["green"], resample_to=50)


def test_dataset_begin_run_returns_analysis_run_handle(dataset_root: Path):
    """Phase 6 concrete: begin_run constructs an AnalysisRunHandle.

    SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Dataset" line 138 +
    §"AnalysisRunHandle" lines 218-230.
    """
    from argus.runs import AnalysisRunHandle

    ds = Dataset(dataset_root)
    handle = ds.begin_run(name="trial_run", parameters={"alpha": 1})
    assert isinstance(handle, AnalysisRunHandle)
    assert handle.run_id.startswith("RUN_")
    assert handle.is_finalized is False
    assert handle.parameters == {"alpha": 1}


def test_dataset_build_feature_matrix_stub_points_to_phase_10(dataset_root: Path):
    ds = Dataset(dataset_root)
    with pytest.raises(NotImplementedError, match="ADR-007"):
        ds.build_feature_matrix(spec=None)


def test_dataset_fit_model_stub_points_to_phase_10(dataset_root: Path):
    ds = Dataset(dataset_root)
    with pytest.raises(NotImplementedError, match="ADR-007"):
        ds.fit_model(spec=None)


def test_dataset_fit_residual_model_stub_points_to_phase_10(dataset_root: Path):
    ds = Dataset(dataset_root)
    with pytest.raises(NotImplementedError, match="ADR-007"):
        ds.fit_residual_model(spec=None)


# Introspection check — all 7 stubs surface in dir(ds).
def test_dataset_phase5_full_surface_introspectable(dataset_root: Path):
    """ROADMAP §5 Phase 5 line 248 requires the full method list on Dataset."""
    ds = Dataset(dataset_root)
    expected_methods = {
        # Phase-5 implemented
        "view", "assert_fresh", "table", "select", "selection_from_ids",
        "trials", "intervals", "events", "relate", "aggregate",
        # Phase-5 stubs for later phases
        "features", "snippets", "segments", "begin_run",
        "build_feature_matrix", "fit_model", "fit_residual_model",
    }
    actual = set(dir(ds))
    missing = expected_methods - actual
    assert not missing, f"Dataset missing SPEC methods: {sorted(missing)}"
