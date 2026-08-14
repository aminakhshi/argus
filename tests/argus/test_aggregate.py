"""Tests for ``argus.aggregate`` — Phase 5 Block 3.

SPEC references:
- FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Dataset" line 136-137
  (``aggregate(selection_or_grouping, metric, *, by, hierarchy, missing,
  flag_policy) → AggregatedMeasure``).
- FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"AggregatedMeasure" lines 184-203.
- ROADMAP §5 Phase 5 lines 267-268, 270.

The Phase 5 acceptance gate's B2 parity test lives in
``tests/regression_v035/test_argus_parity.py`` (separate file, alongside
the existing Phase 4 B2 parity test).
"""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from argus import (
    AggregatedMeasure,
    Dataset,
    Selection,
    TrialGrouping,
    aggregate,
)


def test_top_level_callable_survives_same_named_submodule_import():
    """The public callable must not be shadowed by its implementation module."""
    import argus
    import argus.aggregate

    assert callable(argus.aggregate)


# ---------------------------------------------------------------------------
# Real-data fixtures (same idiom as test_selection.py / test_grouping.py)
# ---------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).parent.parent.parent
DATA_ROOT = PROJECT_ROOT / "data"
_REAL_DATA = pytest.mark.skipif(
    not (DATA_ROOT / "views" / "trials.parquet").is_file(),
    reason="trials view not present",
)


@pytest.fixture(scope="module")
def ds() -> Dataset:
    return Dataset(DATA_ROOT)


@pytest.fixture(scope="module")
def trials_df(ds: Dataset) -> pd.DataFrame:
    return ds.view("trials", assert_fresh=False, flag_policy=None)


@pytest.fixture(scope="module")
def trial_sel(ds: Dataset, trials_df: pd.DataFrame) -> Selection:
    return Selection(
        kind="trial",
        ids=trials_df["trial_id"].to_numpy(),
        _dataset=ds,
    )


# ---------------------------------------------------------------------------
# Group 1 — AggregatedMeasure dataclass shape & methods (pure-Python)
# ---------------------------------------------------------------------------


def _empty_measure(entity_kind: str = "trial") -> AggregatedMeasure:
    return AggregatedMeasure(
        entity_kind=entity_kind,
        data=pd.DataFrame({"k": [1, 2], "mean": [0.5, 0.7], "sem": [0.01, 0.02]}),
        metric_names=("m",),
        counts=pd.DataFrame(
            {"k": [1, 2], "n_trials": [10, 20], "n_sessions": [2, 3], "n_animals": [1, 2]}
        ),
        dropped=pd.DataFrame(),
        provenance={"by": ("k",)},
    )


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"AggregatedMeasure" line 187
def test_aggregated_measure_is_frozen() -> None:
    m = _empty_measure()
    with pytest.raises(FrozenInstanceError):
        m.entity_kind = "event"  # type: ignore[misc]


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"AggregatedMeasure" lines 188-194
def test_aggregated_measure_field_set_matches_spec() -> None:
    m = _empty_measure()
    public_fields = {n for n in m.__dataclass_fields__ if not n.startswith("_")}
    assert public_fields == {
        "entity_kind",
        "data",
        "metric_names",
        "counts",
        "dropped",
        "provenance",
    }


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"AggregatedMeasure" line 202
def test_to_dataframe_joins_data_and_counts() -> None:
    m = _empty_measure()
    flat = m.to_dataframe(include_counts=True)
    # Combined columns: k + mean + sem + n_trials + n_sessions + n_animals
    assert set(flat.columns) == {"k", "mean", "sem", "n_trials", "n_sessions", "n_animals"}
    assert len(flat) == 2


def test_to_dataframe_excludes_counts_when_false() -> None:
    m = _empty_measure()
    flat = m.to_dataframe(include_counts=False)
    assert set(flat.columns) == {"k", "mean", "sem"}


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"AggregatedMeasure" line 200
def test_merge_concatenates_aggregated_measures() -> None:
    a = _empty_measure()
    b = AggregatedMeasure(
        entity_kind="trial",
        data=pd.DataFrame({"k": [3], "mean": [0.9], "sem": [0.05]}),
        metric_names=("m",),
        counts=pd.DataFrame(
            {"k": [3], "n_trials": [5], "n_sessions": [1], "n_animals": [1]}
        ),
        dropped=pd.DataFrame(),
        provenance={"by": ("k",)},
    )
    merged = a.merge(b)
    assert len(merged.data) == 3
    assert len(merged.counts) == 3
    assert merged.provenance["merged"] is True


def test_merge_rejects_entity_kind_mismatch() -> None:
    a = _empty_measure("trial")
    b = _empty_measure("event")
    with pytest.raises(ValueError, match="entity_kind mismatch"):
        a.merge(b)


# ---------------------------------------------------------------------------
# Group 2 — aggregate() against real trials view
# ---------------------------------------------------------------------------


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Dataset" line 136
@_REAL_DATA
def test_aggregate_string_metric_looks_up_source_column(
    trial_sel: Selection,
) -> None:
    # reward_delivered is a real column on the trials view; aggregate by
    # condition (also a real column) using direct groupby (no hierarchy).
    result = aggregate(
        trial_sel,
        metric="reward_delivered",
        by=["condition"],
        hierarchy=["trial", "session", "animal"],
    )
    assert isinstance(result, AggregatedMeasure)
    assert result.entity_kind == "trial"
    # Two conditions: 'clon', 'none' (+ NaN from photometry catalog sessions)
    assert "condition" in result.data.columns
    assert "mean" in result.data.columns
    assert "sem" in result.data.columns


# SPEC: aggregate's metric=Series form (Phase 5 deviation; see contract Block 1 §3)
@_REAL_DATA
def test_aggregate_series_metric_uses_pre_computed_values(
    trial_sel: Selection, trials_df: pd.DataFrame
) -> None:
    # Inject a derived Series (here, just reward_delivered cast to float —
    # the test isn't about WSLS; it's that the Series merge path works).
    series = pd.Series(
        trials_df["reward_delivered"].astype(float).values,
        index=trials_df["trial_id"].values,
        name="reward_rate",
    )
    result = aggregate(
        trial_sel,
        metric=series,
        by=["condition"],
        hierarchy=["trial", "session", "animal"],
    )
    assert isinstance(result, AggregatedMeasure)
    # Provenance records the Series path
    assert result.provenance["metric_kind"] == "series"


# ROADMAP §5 Phase 5 line 267 (count reporting requirement)
@_REAL_DATA
def test_aggregate_counts_report_n_trials_sessions_animals(
    trial_sel: Selection,
) -> None:
    result = aggregate(
        trial_sel,
        metric="reward_delivered",
        by=["condition"],
        hierarchy=["trial", "session", "animal"],
    )
    cols = set(result.counts.columns)
    assert "n_trials" in cols
    assert "n_sessions" in cols
    assert "n_animals" in cols


@_REAL_DATA
def test_aggregate_grouping_label_in_output_column(
    trial_sel: Selection,
) -> None:
    """Grouping input adds a 'group' column to data and counts."""
    buckets = trial_sel.bucket_consecutive(
        size=20, within="session", order_by="trial_number_in_session"
    )
    result = aggregate(
        buckets,
        metric="reward_delivered",
        by=["condition"],
        hierarchy=["trial", "session", "animal"],
    )
    assert "group" in result.data.columns
    assert "group" in result.counts.columns
    # Bucket labels appear in the group column
    assert any(str(g).startswith("bucket_") for g in result.data["group"])


# ROADMAP §5 Phase 5 line 268 ("Hierarchical aggregation: hierarchy=
# ['trial','session','animal'] does not let sessions with more trials
# dominate the animal mean.")
def test_aggregate_hierarchical_does_not_let_long_sessions_dominate(
    tmp_path,
) -> None:
    """Synthetic dataset: animal A has 100 trials of value=1.0;
    animal B has 10 trials of value=0.0. Hierarchical mean = 0.5 (animal A
    contributes 1.0, animal B contributes 0.0). A flat trial-level mean
    would be 100/(100+10) ≈ 0.91 — wrong.
    """
    # Build a tiny synthetic trials DataFrame
    trials = pd.DataFrame({
        "trial_id": [f"T{i}" for i in range(110)],
        "animal_id": ["A"] * 100 + ["B"] * 10,
        "session_id": ["A_S1"] * 100 + ["B_S1"] * 10,
        "metric": [1.0] * 100 + [0.0] * 10,
        "group_label": ["all"] * 110,  # placeholder for output groupby
    })

    # Call the math layer directly to confirm the hierarchical result.
    # (aggregate() requires a Selection wired to a Dataset; for this pure
    # synthetic test we exercise the same underlying math the function
    # delegates to.)
    from mp_analysis.metrics import _hierarchical_means

    out = _hierarchical_means(trials, "metric", ["group_label"])
    # Single row: group_label='all'
    assert len(out) == 1
    # Mean is the across-animal mean: (1.0 + 0.0) / 2 = 0.5
    np.testing.assert_allclose(out["mean"].iloc[0], 0.5, atol=1e-12)
    # Definitively NOT the flat trial-level mean
    flat_mean = trials["metric"].mean()
    assert abs(flat_mean - 0.5) > 0.3  # flat is ~0.909
    # count = n_animals = 2
    assert int(out["count"].iloc[0]) == 2


# Dataset method wrapper
@_REAL_DATA
def test_dataset_aggregate_delegates_to_module(
    ds: Dataset, trial_sel: Selection
) -> None:
    via_method = ds.aggregate(
        trial_sel,
        metric="reward_delivered",
        by=["condition"],
        hierarchy=["trial", "session", "animal"],
    )
    via_module = aggregate(
        trial_sel,
        metric="reward_delivered",
        by=["condition"],
        hierarchy=["trial", "session", "animal"],
    )
    pd.testing.assert_frame_equal(via_method.data, via_module.data)
    pd.testing.assert_frame_equal(via_method.counts, via_module.counts)


# Selection input path (no Grouping → no 'group' column)
@_REAL_DATA
def test_aggregate_selection_input_has_no_group_column(
    trial_sel: Selection,
) -> None:
    result = aggregate(
        trial_sel,
        metric="reward_delivered",
        by=["condition"],
        hierarchy=["trial", "session", "animal"],
    )
    assert "group" not in result.data.columns
    assert "group" not in result.counts.columns


def test_aggregate_rejects_missing_warn() -> None:
    # Per DEFERRED.md row 15 (2026-05-21): 'warn' and 'raise' are deferred
    # with a stated trigger; the NotImplementedError text was rewritten
    # from the obsolete "Phase 5 supports 'drop'" phrasing.
    sel = Selection(kind="trial", ids=np.array(["T1"]))
    with pytest.raises(NotImplementedError, match="only 'drop' is wired"):
        aggregate(sel, metric="x", by="condition", missing="warn")


def test_aggregate_rejects_dict_metric() -> None:
    sel = Selection(kind="trial", ids=np.array(["T1"]))
    with pytest.raises(NotImplementedError, match="dict"):
        aggregate(sel, metric={"a": pd.Series()}, by="condition")


# N1 — hierarchy honesty: only None and ['trial','session','animal'] are
# applied today. Anything else must raise rather than silently using the
# default chain (silent-wrong-answer mode is exactly what v0.35 prevents).
# Per DEFERRED.md row 13 (2026-05-21): configurable chains are deferred
# with a stated trigger; the NotImplementedError text was rewritten from
# the obsolete "lands in Phase 7" phrasing.
def test_aggregate_rejects_custom_hierarchy() -> None:
    sel = Selection(kind="trial", ids=np.array(["T1"]))
    with pytest.raises(NotImplementedError, match="Configurable hierarchy chains"):
        aggregate(
            sel,
            metric="x",
            by="condition",
            hierarchy=["trial", "animal"],  # skips session level
        )


def test_aggregate_rejects_event_hierarchy() -> None:
    sel = Selection(kind="event", ids=np.array(["E1"]))
    with pytest.raises(NotImplementedError, match="Configurable hierarchy chains"):
        aggregate(
            sel,
            metric="x",
            by="condition",
            hierarchy=["event", "session", "animal"],
        )


# ROADMAP §5 Phase 5 line 268 verbatim: "Hierarchical aggregation:
# hierarchy=['trial','session','animal'] does not let sessions with more
# trials dominate the animal mean."  End-to-end through the public
# ``Dataset.aggregate(...)`` API (the existing
# ``test_aggregate_hierarchical_does_not_let_long_sessions_dominate`` covers
# the math layer directly).
@_REAL_DATA
def test_dataset_aggregate_no_session_dominance_end_to_end(
    ds: Dataset, trials_df: pd.DataFrame
) -> None:
    """Verify the dominance invariant through the *public* aggregate path.

    Construction: pick two animals whose trial counts differ by ≥3×. Build
    a synthetic ``win_stay`` metric Series where animal A's trials are 1.0
    and animal B's trials are 0.0, indexed by ``trial_id``. The
    across-animal mean is 0.5 by construction; the flat trial-level mean
    would be skewed toward whichever animal has more trials.
    """
    counts = trials_df.groupby("animal_id").size().sort_values(ascending=False)
    if len(counts) < 2 or counts.iloc[0] < 3 * counts.iloc[-1]:
        pytest.skip("Real data lacks a 3×-imbalanced animal pair")

    big_animal, small_animal = counts.index[0], counts.index[-1]
    pair = trials_df.loc[trials_df["animal_id"].isin([big_animal, small_animal])].copy()
    pair["_metric"] = (pair["animal_id"] == big_animal).astype(float)

    flat_mean = pair["_metric"].mean()
    n_big, n_small = int(counts.iloc[0]), int(counts.iloc[-1])
    # Across-animal mean (no dominance) = 0.5; flat (with dominance) ≈ n_big/(n_big+n_small).
    assert flat_mean > 0.6  # confirms the imbalance is large enough to detect

    sel = ds.selection_from_ids("trial", pair["trial_id"].to_numpy())
    metric = pd.Series(pair["_metric"].values, index=pair["trial_id"].values, name="ws")

    measure = ds.aggregate(
        sel,
        metric=metric,
        by=["task_id"],
        hierarchy=["trial", "session", "animal"],
    )
    assert isinstance(measure, AggregatedMeasure)
    assert len(measure.data) == 1
    observed = float(measure.data["mean"].iloc[0])
    # Across-animal mean is 0.5; tolerance lets per-session aggregation absorb
    # the small-animal's session structure.
    np.testing.assert_allclose(observed, 0.5, atol=0.1)
    # And critically: the observed mean must NOT be the flat trial mean.
    assert abs(observed - flat_mean) > 0.1, (
        f"ds.aggregate produced the flat trial mean {flat_mean:.3f}, "
        f"not the across-animal mean — session dominance not prevented."
    )
    # n_animals == 2 in counts
    assert int(measure.counts["n_animals"].iloc[0]) == 2


def _build_synthetic_dominance_dataset(tmp_path: Path) -> tuple[Dataset, list[str], list[str]]:
    """Build a tiny TrialsViewSchema-compliant Dataset for ds.aggregate testing.

    100 trials for animal A in 1 session, 10 trials for animal B in 1 session.
    Returns ``(ds, big_trial_ids, small_trial_ids)``.
    """
    import json as _json

    tables_dir = tmp_path / "tables"
    views_dir = tmp_path / "views"
    tables_dir.mkdir(parents=True)
    views_dir.mkdir(parents=True)

    rows = []
    big_ids: list[str] = []
    small_ids: list[str] = []
    for i in range(1, 101):
        tid = f"TA{i:03d}"
        big_ids.append(tid)
        rows.append({
            "trial_id": tid, "animal_id": "A", "session_id": "A_S1",
            "group_id": "synth/clon", "task_id": "matching_pennies",
            "condition": "synth",
            "trial_number_in_session": i, "trial_number_in_animal": i,
            "session_number_in_animal": 1,
            "block_id": None, "block_number_in_session": pd.NA,
            "trial_number_in_block": pd.NA, "trials_since_block_start": pd.NA,
            "session_elapsed_time_s": float(i),
            "reinforcement_time_s": np.nan,
            "iti_s": np.nan, "log_iti_s": np.nan,
            "np_delay_time_s": np.nan, "reward_delay_time_s": np.nan,
            "response_time_s": np.nan,
            "reward_delivered": True, "choice": "L",
            "sampled_both_wells": np.nan, "trial_flags": tuple(),
        })
    for i in range(1, 11):
        tid = f"TB{i:03d}"
        small_ids.append(tid)
        rows.append({
            "trial_id": tid, "animal_id": "B", "session_id": "B_S1",
            "group_id": "synth/ctrl", "task_id": "matching_pennies",
            "condition": "synth",
            "trial_number_in_session": i, "trial_number_in_animal": i,
            "session_number_in_animal": 1,
            "block_id": None, "block_number_in_session": pd.NA,
            "trial_number_in_block": pd.NA, "trials_since_block_start": pd.NA,
            "session_elapsed_time_s": float(i),
            "reinforcement_time_s": np.nan,
            "iti_s": np.nan, "log_iti_s": np.nan,
            "np_delay_time_s": np.nan, "reward_delay_time_s": np.nan,
            "response_time_s": np.nan,
            "reward_delivered": True, "choice": "R",
            "sampled_both_wells": np.nan, "trial_flags": tuple(),
        })
    view_df = pd.DataFrame(rows)
    # All-NaN columns default to object dtype in pandas; force the
    # nullable-numeric columns to the dtypes TrialsViewSchema declares.
    for col in (
        "reinforcement_time_s",
        "iti_s", "log_iti_s", "np_delay_time_s", "reward_delay_time_s",
        "response_time_s", "sampled_both_wells",
    ):
        view_df[col] = view_df[col].astype("float64")
    for col in (
        "block_number_in_session", "trial_number_in_block",
        "trials_since_block_start",
    ):
        view_df[col] = view_df[col].astype("Int64")
    view_df.to_parquet(views_dir / "trials.parquet", index=False)

    # Minimal view_manifest matching the freshly-built view.
    import hashlib as _hashlib
    src_hash = _hashlib.sha256(
        (views_dir / "trials.parquet").read_bytes()
    ).hexdigest()
    # No source tables required for this synthetic case — record an empty
    # source-table dict so assert_fresh sees nothing to compare.
    pd.DataFrame([{
        "view_name": "trials",
        "view_build_id": "VIEW_synth_dominance_0001",
        "schema_version": "trials_view_v1",
        "source_table_hashes_json": _json.dumps({}),
        "feature_versions_json": None,
        "flag_policy_id": "default_view_v1",
        "built_at": "2026-05-15T00:00:00+00:00",
        "built_by": "test",
        "notes": _json.dumps({"view_sha256": src_hash}),
    }]).to_parquet(tables_dir / "view_manifest.parquet", index=False)

    return Dataset(tmp_path), big_ids, small_ids


# ROADMAP §5 Phase 5 line 268 — REQUIRED test, CI-runnable version.
# The synthetic-math version (test_aggregate_hierarchical_does_not_let_long_sessions_dominate)
# calls _hierarchical_means directly; the real-data end-to-end version
# (test_dataset_aggregate_no_session_dominance_end_to_end) can pytest.skip on
# CI when data is absent. This version pins the public ``ds.aggregate(...)``
# claim with synthetic data so CI verifies the invariant regardless.
def test_dataset_aggregate_no_session_dominance_synthetic_ci(tmp_path) -> None:
    ds, big_ids, small_ids = _build_synthetic_dominance_dataset(tmp_path)
    sel = ds.selection_from_ids("trial", big_ids + small_ids)
    metric = pd.Series(
        [1.0] * len(big_ids) + [0.0] * len(small_ids),
        index=big_ids + small_ids,
        name="ws",
    )
    measure = ds.aggregate(
        sel,
        metric=metric,
        by=["condition"],
        hierarchy=["trial", "session", "animal"],
    )
    assert isinstance(measure, AggregatedMeasure)
    assert len(measure.data) == 1
    observed = float(measure.data["mean"].iloc[0])
    # Across-animal mean: animal A contributes 1.0, animal B contributes 0.0 → 0.5.
    np.testing.assert_allclose(observed, 0.5, atol=1e-9)
    flat_mean = 100.0 / 110.0  # ≈ 0.909
    assert abs(observed - flat_mean) > 0.3, (
        f"ds.aggregate produced ≈ flat trial mean ({flat_mean:.3f}); "
        f"session dominance not prevented."
    )
    assert int(measure.counts["n_animals"].iloc[0]) == 2
    assert int(measure.counts["n_trials"].iloc[0]) == 110
    assert int(measure.counts["n_sessions"].iloc[0]) == 2


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 136 — flag_policy in signature.
def test_dataset_aggregate_accepts_flag_policy_kwarg(tmp_path) -> None:
    """``Dataset.aggregate`` accepts the SPEC-declared ``flag_policy`` kwarg.

    Phase 5 stashes the value in ``provenance``; Phase 6 wires it up to
    the flag-policy resolver. This test pins the SPEC signature surface.
    """
    ds, big_ids, small_ids = _build_synthetic_dominance_dataset(tmp_path)
    sel = ds.selection_from_ids("trial", big_ids[:10])
    metric = pd.Series([1.0] * 10, index=big_ids[:10])
    measure = ds.aggregate(
        sel, metric=metric, by=["condition"],
        hierarchy=["trial", "session", "animal"],
        flag_policy="default_view_v1",  # explicit kwarg
    )
    assert measure.provenance["flag_policy"] == "default_view_v1"


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 201 — join_metadata.
def test_aggregated_measure_join_metadata_noop_returns_data_copy() -> None:
    """``join_metadata(columns=None)`` returns a copy of ``data``."""
    data = pd.DataFrame({"k": [1, 2], "mean": [0.5, 0.7], "sem": [0.1, 0.1]})
    measure = AggregatedMeasure(
        entity_kind="trial",
        data=data,
        metric_names=("m",),
        counts=pd.DataFrame(),
        dropped=pd.DataFrame(),
    )
    out = measure.join_metadata()
    pd.testing.assert_frame_equal(out, data)
    # Confirm it's a copy, not the same object.
    out.loc[0, "mean"] = 99.0
    assert measure.data.loc[0, "mean"] == 0.5


def test_aggregated_measure_join_metadata_explicit_columns_raises() -> None:
    """``join_metadata(columns=...)`` is deferred per DEFERRED.md row 12."""
    measure = AggregatedMeasure(
        entity_kind="trial",
        data=pd.DataFrame({"k": [1]}),
        metric_names=("m",),
        counts=pd.DataFrame(),
        dropped=pd.DataFrame(),
    )
    with pytest.raises(NotImplementedError, match="deferred per docs/dev/ARGUS_v0.35_DEFERRED.md"):
        measure.join_metadata(columns=["animal_id"])


# ---------------------------------------------------------------------------
# Group 4 — metric=<feature_name> resolution via Dataset.features
#
# SPEC: ROADMAP §5 Phase 7 line 311 — "Re-prove B1, B2, B5 entirely through
#       Dataset + Selection + registered functions."
# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Dataset" line 136 (signature
#       declares `metric: str | dict`; this group tests the str-as-feature
#       mode, the third documented resolution path).
# SPEC: DATA_ARCHITECTURE_v0.35.md:480-515 — feature_registry + entity_features
#       (the on-disk shape the str→feature path reads through).
# ---------------------------------------------------------------------------


from argus.features import (  # noqa: E402  — group-local import is intentional
    clear_registry,
    compute_win_stay,
)
from tests.argus.test_compute_win_stay import (  # noqa: E402
    _make_synthetic_dataset,
)


@pytest.fixture
def _clean_feature_registry():
    clear_registry()
    yield
    clear_registry()


def _bake_win_stay(ds: Dataset) -> Selection:
    """Bake ``win_stay`` (variant='all') on the full synthetic trial set
    and return the Selection that was baked. Helper for the
    metric=<feature_name> tests below."""
    sel = Selection(
        kind="trial",
        ids=np.array([f"T{i:02d}" for i in range(1, 13)]),
        label="all",
        _dataset=ds,
    )
    run = ds.begin_run(name="ws_for_aggregate", parameters={"variant": "all"})
    compute_win_stay(ds, sel, run=run, variant="all")
    run.finish()
    return sel


def test_aggregate_resolves_registered_feature_name(
    tmp_path: Path, _clean_feature_registry
) -> None:
    """``metric='win_stay'`` (a registered feature name, not a source
    column) is resolved through Dataset.features and merged on trial_id.
    Result equals the math-layer path on the same Series.
    """
    ds = _make_synthetic_dataset(tmp_path)
    sel = _bake_win_stay(ds)

    # Aggregate via the new feature-name path.
    by_feature = aggregate(
        sel,
        metric="win_stay",
        by=["condition"],
        hierarchy=["trial", "session", "animal"],
    )
    assert isinstance(by_feature, AggregatedMeasure)
    assert by_feature.provenance["metric_kind"] == "feature"

    # Reference: read the same win_stay values out of entity_features and
    # aggregate via the Series path. The two paths must agree row-for-row.
    feature_df = ds.features(sel, "win_stay")
    series = pd.Series(
        feature_df["win_stay"].astype(float).values,
        index=feature_df["entity_id"].values,
        name="win_stay_series",
    )
    by_series = aggregate(
        sel,
        metric=series,
        by=["condition"],
        hierarchy=["trial", "session", "animal"],
    )

    pd.testing.assert_frame_equal(
        by_feature.data.sort_values("condition").reset_index(drop=True),
        by_series.data.sort_values("condition").reset_index(drop=True),
        check_like=True,
    )


def test_aggregate_raises_clear_error_for_unknown_metric_name(
    tmp_path: Path, _clean_feature_registry
) -> None:
    """A string metric that is neither a source-table column NOR a
    registered feature raises a KeyError naming both possibilities.
    """
    ds = _make_synthetic_dataset(tmp_path)
    sel = Selection(
        kind="trial",
        ids=np.array([f"T{i:02d}" for i in range(1, 13)]),
        label="all",
        _dataset=ds,
    )
    with pytest.raises(KeyError) as excinfo:
        aggregate(
            sel,
            metric="not_a_column_and_not_a_feature",
            by=["condition"],
            hierarchy=["trial", "session", "animal"],
        )
    msg = str(excinfo.value)
    assert "not a column" in msg, f"error message should mention column path: {msg!r}"
    assert "not registered as a feature" in msg, (
        f"error message should mention registry path: {msg!r}"
    )


def test_aggregate_records_resolved_feature_version_in_provenance(
    tmp_path: Path, _clean_feature_registry
) -> None:
    """When metric is resolved as a feature, the provenance records
    the actual feature_version that was read (e.g. 'v1+all' for win_stay
    under variant='all').
    """
    ds = _make_synthetic_dataset(tmp_path)
    sel = _bake_win_stay(ds)
    result = aggregate(
        sel,
        metric="win_stay",
        by=["condition"],
        hierarchy=["trial", "session", "animal"],
    )
    feature_versions = result.provenance["feature_versions"]
    assert "win_stay" in feature_versions, (
        f"provenance should record win_stay version; got "
        f"{feature_versions!r}"
    )
    assert feature_versions["win_stay"] == "v1+all", (
        f"resolved version should be 'v1+all' (variant baked into version "
        f"per Blocker-1 contract); got {feature_versions['win_stay']!r}"
    )


def test_aggregate_column_metric_still_works_after_feature_path_added(
    tmp_path: Path, _clean_feature_registry
) -> None:
    """Backward compat: a string metric that IS a source column still
    resolves via the column path, not the feature-registry fallback.
    The provenance reports metric_kind='column', not 'feature'.
    """
    ds = _make_synthetic_dataset(tmp_path)
    sel = Selection(
        kind="trial",
        ids=np.array([f"T{i:02d}" for i in range(1, 13)]),
        label="all",
        _dataset=ds,
    )
    result = aggregate(
        sel,
        metric="reward_delivered",
        by=["condition"],
        hierarchy=["trial", "session", "animal"],
    )
    assert result.provenance["metric_kind"] == "column"
    assert result.provenance["feature_versions"] == {}
