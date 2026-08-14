"""Tests for the five compute_session_* registered functions.

# SPEC: ROADMAP §5 Phase 7 line 314 — "Port remaining behavior metrics as
#       registered functions writing EntityFeature rows: lose_switch,
#       session_performance, session_entropy, session_prob_*, etc."
# SPEC: src/mp_analysis/metrics.py:282-398 — add_session_metrics math (frozen).
# SPEC: ADR-031 — uniform "math-layer names win" naming policy for these
#       five features; spec name divergences recorded in registry
#       descriptions.
# SPEC: DATA_ARCHITECTURE_v0.35.md:480-515 — feature_registry +
#       entity_features schema invariants (single value column per row).
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from argus import Dataset, Selection
from argus.features import (
    SESSION_ENTROPY_REGISTRY_RECORD,
    SESSION_PERFORMANCE_REGISTRY_RECORD,
    SESSION_PROB_LOSE_SWITCH_REGISTRY_RECORD,
    SESSION_PROB_R_REGISTRY_RECORD,
    SESSION_PROB_WIN_STAY_REGISTRY_RECORD,
    clear_registry,
    compute_session_entropy,
    compute_session_performance,
    compute_session_prob_lose_switch,
    compute_session_prob_r,
    compute_session_prob_win_stay,
    is_registered,
)
from mp_analysis.metrics import add_session_metrics

# Reuse the synthetic dataset builder from the win_stay tests — same 2-session,
# 12-trial layout. We just read session-level metrics off it.
from tests.argus.test_compute_win_stay import _make_synthetic_dataset


@pytest.fixture(autouse=True)
def _clean_registry():
    clear_registry()
    yield
    clear_registry()


# ---------------------------------------------------------------------------
# Reference: per-session expected values computed via add_session_metrics on
# the same trials view rows the ARGUS functions see, with the well_id /
# error_flg rename applied.
# ---------------------------------------------------------------------------


def _expected_session_metrics(
    ds: Dataset, *, entropy_window: int = 4
) -> pd.DataFrame:
    view = ds.view("trials", assert_fresh=False, flag_policy=None).copy()
    view = view.sort_values(
        ["session_id", "trial_number_in_session"], kind="stable"
    )
    view["well_id"] = view["choice"]
    view["error_flg"] = (~view["reward_delivered"].astype(bool)).astype(int)
    enriched = add_session_metrics(
        view, entropy_window=entropy_window, wsls_variant="all"
    )
    return enriched.groupby("session_id", sort=False)[
        [
            "session_performance",
            "session_entropy",
            "session_prob_r",
            "session_prob_win_stay",
            "session_prob_lose_switch",
        ]
    ].first()


def _all_sessions_selection(ds: Dataset) -> Selection:
    sessions = ds.view("trials", assert_fresh=False, flag_policy=None)[
        "session_id"
    ].drop_duplicates().tolist()
    return Selection(
        kind="session",
        ids=np.array([str(s) for s in sessions]),
        label="all_sessions",
        _dataset=ds,
    )


def _read_feature_rows(ds: Dataset, feature_name: str) -> pd.DataFrame:
    from argus.tables import read_table

    ef = read_table(ds.root, "entity_features")
    return ef[ef["feature_name"] == feature_name].copy()


# ---------------------------------------------------------------------------
# Shape contract — applies to all five features (parametrized)
# ---------------------------------------------------------------------------

_FEATURE_CASES = [
    # (compute_fn, registry_record, feature_name, default_version)
    (
        compute_session_performance,
        SESSION_PERFORMANCE_REGISTRY_RECORD,
        "session_performance",
        "v1",
    ),
    (
        compute_session_entropy,
        SESSION_ENTROPY_REGISTRY_RECORD,
        "session_entropy",
        "v1+w4",
    ),
    (
        compute_session_prob_r,
        SESSION_PROB_R_REGISTRY_RECORD,
        "session_prob_r",
        "v1",
    ),
    (
        compute_session_prob_win_stay,
        SESSION_PROB_WIN_STAY_REGISTRY_RECORD,
        "session_prob_win_stay",
        "v1",
    ),
    (
        compute_session_prob_lose_switch,
        SESSION_PROB_LOSE_SWITCH_REGISTRY_RECORD,
        "session_prob_lose_switch",
        "v1",
    ),
]


@pytest.mark.parametrize(
    "compute_fn,registry,feature_name,default_version", _FEATURE_CASES
)
def test_registers_feature_with_session_grain_float_dtype(
    tmp_path: Path,
    compute_fn,
    registry,
    feature_name,
    default_version,
):
    """ADR-031 + DATA_ARCHITECTURE:484-495: every registered session-grain
    feature is entity_kind='session', dtype='float', units=None, with the
    math-layer name as the canonical feature_name.
    """
    ds = _make_synthetic_dataset(tmp_path)
    sel = _all_sessions_selection(ds)
    run = ds.begin_run(name=f"sm_{feature_name}", parameters={})
    compute_fn(ds, sel, run=run)
    run.finish()
    assert is_registered(feature_name)
    assert registry.feature_name == feature_name
    assert registry.entity_kind == "session"
    assert registry.public_alias_kind is None
    assert registry.feature_class == "observed"
    assert registry.dtype == "float"
    assert registry.units is None


@pytest.mark.parametrize(
    "compute_fn,registry,feature_name,default_version", _FEATURE_CASES
)
def test_requires_session_kind(
    tmp_path: Path,
    compute_fn,
    registry,
    feature_name,
    default_version,
):
    """All five session-grain functions reject non-session selections."""
    ds = _make_synthetic_dataset(tmp_path)
    sel = Selection(
        kind="trial",
        ids=np.array([f"T{i:02d}" for i in range(1, 13)]),
        label="trials",
        _dataset=ds,
    )
    run = ds.begin_run(name=f"sm_{feature_name}_bad", parameters={})
    with pytest.raises(ValueError, match="kind='session'"):
        compute_fn(ds, sel, run=run)


@pytest.mark.parametrize(
    "compute_fn,registry,feature_name,default_version", _FEATURE_CASES
)
def test_writes_one_row_per_session(
    tmp_path: Path,
    compute_fn,
    registry,
    feature_name,
    default_version,
):
    """Each session in the selection produces exactly one row in
    entity_features (assuming the metric is defined for it). The
    synthetic dataset has 2 sessions, each with 6 trials, so all five
    metrics are defined on both.
    """
    ds = _make_synthetic_dataset(tmp_path)
    sel = _all_sessions_selection(ds)
    run = ds.begin_run(name=f"sm_{feature_name}", parameters={})
    compute_fn(ds, sel, run=run)
    run.finish()
    rows = _read_feature_rows(ds, feature_name)
    assert len(rows) == 2
    assert set(rows["entity_kind"].astype(str)) == {"session"}
    assert set(rows["entity_id"].astype(str)) == {"S001", "S002"}


@pytest.mark.parametrize(
    "compute_fn,registry,feature_name,default_version", _FEATURE_CASES
)
def test_value_matches_add_session_metrics(
    tmp_path: Path,
    compute_fn,
    registry,
    feature_name,
    default_version,
):
    """Hard rule #1 verification: written values exactly equal the math
    layer's add_session_metrics column for the same input rows.
    """
    ds = _make_synthetic_dataset(tmp_path)
    sel = _all_sessions_selection(ds)
    run = ds.begin_run(name=f"sm_{feature_name}", parameters={})
    compute_fn(ds, sel, run=run)
    run.finish()

    expected = _expected_session_metrics(ds)[feature_name]
    rows = _read_feature_rows(ds, feature_name)
    written = rows.set_index(rows["entity_id"].astype(str))["value_num"].astype(float)
    for sid in expected.index:
        assert sid in written.index, (
            f"{feature_name}: no row written for session {sid!r}"
        )
        assert written.loc[sid] == pytest.approx(float(expected.loc[sid])), (
            f"{feature_name}: session {sid!r} value "
            f"{written.loc[sid]!r} != add_session_metrics "
            f"{expected.loc[sid]!r}"
        )


@pytest.mark.parametrize(
    "compute_fn,registry,feature_name,default_version", _FEATURE_CASES
)
def test_value_dispatches_to_value_num(
    tmp_path: Path,
    compute_fn,
    registry,
    feature_name,
    default_version,
):
    """DATA_ARCHITECTURE:515 — exactly one of value_num/value_text/value_bool
    populated per row. Float features land in value_num.
    """
    ds = _make_synthetic_dataset(tmp_path)
    sel = _all_sessions_selection(ds)
    run = ds.begin_run(name=f"sm_{feature_name}", parameters={})
    compute_fn(ds, sel, run=run)
    run.finish()
    rows = _read_feature_rows(ds, feature_name)
    assert rows["value_num"].notna().all()
    assert rows["value_text"].isna().all()
    assert rows["value_bool"].isna().all()


@pytest.mark.parametrize(
    "compute_fn,registry,feature_name,default_version", _FEATURE_CASES
)
def test_default_version(
    tmp_path: Path,
    compute_fn,
    registry,
    feature_name,
    default_version,
):
    """Default feature_version is 'v1' for the four constant-formula
    metrics, and 'v1+w4' for session_entropy (window baked into version).
    """
    ds = _make_synthetic_dataset(tmp_path)
    sel = _all_sessions_selection(ds)
    run = ds.begin_run(name=f"sm_{feature_name}", parameters={})
    v = compute_fn(ds, sel, run=run)
    run.finish()
    assert v == default_version
    rows = _read_feature_rows(ds, feature_name)
    assert set(rows["feature_version"].astype(str)) == {default_version}


# ---------------------------------------------------------------------------
# session_entropy-specific tests: entropy_window kwarg + version encoding
# ---------------------------------------------------------------------------


def test_session_entropy_default_window_is_4(tmp_path: Path):
    ds = _make_synthetic_dataset(tmp_path)
    sel = _all_sessions_selection(ds)
    run = ds.begin_run(name="se_default", parameters={})
    v = compute_session_entropy(ds, sel, run=run)
    run.finish()
    assert v == "v1+w4"
    expected = _expected_session_metrics(ds, entropy_window=4)["session_entropy"]
    rows = _read_feature_rows(ds, "session_entropy")
    written = rows.set_index(rows["entity_id"].astype(str))["value_num"].astype(float)
    for sid in expected.index:
        assert written.loc[sid] == pytest.approx(float(expected.loc[sid]))


def test_session_entropy_window_override_changes_value_and_version(
    tmp_path: Path,
):
    """entropy_window=3 must produce different values AND a different
    persisted feature_version. Two bakes at different windows coexist on
    disk (Blocker-1-shape parity for the window kwarg).
    """
    ds = _make_synthetic_dataset(tmp_path)
    sel = _all_sessions_selection(ds)

    run_a = ds.begin_run(name="se_w4", parameters={"entropy_window": 4})
    v_a = compute_session_entropy(ds, sel, run=run_a, entropy_window=4)
    run_a.finish()
    run_b = ds.begin_run(name="se_w3", parameters={"entropy_window": 3})
    v_b = compute_session_entropy(ds, sel, run=run_b, entropy_window=3)
    run_b.finish()

    assert v_a == "v1+w4"
    assert v_b == "v1+w3"

    rows = _read_feature_rows(ds, "session_entropy")
    versions = set(rows["feature_version"].astype(str))
    assert versions == {"v1+w4", "v1+w3"}

    # Different windows yield different values (the synthetic data has
    # enough variety to discriminate; if this assertion ever flips, the
    # synthetic data has changed and the test needs new picks).
    w4_vals = rows[rows["feature_version"] == "v1+w4"].set_index("entity_id")[
        "value_num"
    ].astype(float)
    w3_vals = rows[rows["feature_version"] == "v1+w3"].set_index("entity_id")[
        "value_num"
    ].astype(float)
    assert not np.allclose(
        w4_vals.sort_index().to_numpy(),
        w3_vals.sort_index().to_numpy(),
    ), "window=3 and window=4 should produce different entropies on synthetic data"


def test_session_entropy_rejects_non_positive_window(tmp_path: Path):
    ds = _make_synthetic_dataset(tmp_path)
    sel = _all_sessions_selection(ds)
    run = ds.begin_run(name="se_bad", parameters={})
    with pytest.raises(ValueError, match="positive int"):
        compute_session_entropy(ds, sel, run=run, entropy_window=0)
    with pytest.raises(ValueError, match="positive int"):
        compute_session_entropy(ds, sel, run=run, entropy_window=-1)


# ---------------------------------------------------------------------------
# Bundle behaviour — five features coexist in entity_features.parquet
# ---------------------------------------------------------------------------


def test_all_five_features_coexist_in_one_run(tmp_path: Path):
    """Baking all five session-grain features in one AnalysisRun leaves
    five distinct feature_names in entity_features, each with 2 rows
    (one per session). The run finalizes cleanly.
    """
    ds = _make_synthetic_dataset(tmp_path)
    sel = _all_sessions_selection(ds)
    run = ds.begin_run(name="sm_all", parameters={"entropy_window": 4})
    compute_session_performance(ds, sel, run=run)
    compute_session_entropy(ds, sel, run=run, entropy_window=4)
    compute_session_prob_r(ds, sel, run=run)
    compute_session_prob_win_stay(ds, sel, run=run)
    compute_session_prob_lose_switch(ds, sel, run=run)
    run.finish()

    from argus.tables import read_table

    ef = read_table(ds.root, "entity_features")
    session_features = set(
        ef[ef["entity_kind"] == "session"]["feature_name"].astype(str)
    )
    assert session_features == {
        "session_performance",
        "session_entropy",
        "session_prob_r",
        "session_prob_win_stay",
        "session_prob_lose_switch",
    }
    for fname in session_features:
        n = (ef["feature_name"] == fname).sum()
        assert n == 2, f"{fname}: expected 2 session rows, got {n}"


# ---------------------------------------------------------------------------
# Real-data parity (skipped without trials view)
# ---------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).parent.parent.parent
DATA_ROOT = PROJECT_ROOT / "data"
_REAL_DATA = pytest.mark.skipif(
    not (DATA_ROOT / "views" / "trials.parquet").is_file(),
    reason="trials view not present (run build_trials_view first)",
)


@_REAL_DATA
def test_real_data_parity_all_five_metrics(tmp_path: Path):
    """All five ARGUS-baked session metrics match add_session_metrics on
    the clonidine_pilot production data, row-for-row.

    Mirrors the isolation pattern from test_compute_lose_switch:
    copy tables + view into an iso root, wipe feature_versions_json on
    the trials manifest row so freshness checks see "no baked features",
    then run the bake and compare against the legacy reference path.
    """
    import shutil

    iso_root = tmp_path / "iso"
    iso_root.mkdir()
    (iso_root / "tables").mkdir()
    (iso_root / "views").mkdir()
    for p in (DATA_ROOT / "tables").iterdir():
        if p.is_file():
            shutil.copy(p, iso_root / "tables" / p.name)
    shutil.copy(
        DATA_ROOT / "views" / "trials.parquet",
        iso_root / "views" / "trials.parquet",
    )

    _vm_path = iso_root / "tables" / "view_manifest.parquet"
    _vm = pd.read_parquet(_vm_path)
    _trials_mask = _vm["view_name"] == "trials"
    _vm = pd.concat(
        [
            _vm[~_trials_mask],
            _vm[_trials_mask].iloc[[-1]].assign(
                view_build_id="VIEW_test_iso_session_metrics",
                feature_versions_json=None,
            ),
        ],
        ignore_index=True,
    )
    _vm.to_parquet(_vm_path, index=False)

    ds = Dataset(iso_root)
    sel = ds.select("session")
    if len(sel) == 0:
        pytest.skip("No sessions in real trials view.")

    run = ds.begin_run(
        name="session_metrics_real",
        parameters={"entropy_window": 4},
    )
    compute_session_performance(ds, sel, run=run)
    compute_session_entropy(ds, sel, run=run, entropy_window=4)
    compute_session_prob_r(ds, sel, run=run)
    compute_session_prob_win_stay(ds, sel, run=run)
    compute_session_prob_lose_switch(ds, sel, run=run)
    run.finish()

    # Reference: add_session_metrics on the SAME analysis-ready (flag-filtered)
    # view the bake now reads. The bake was corrected (2026-06) to aggregate
    # over default_view_v1 rather than the raw flag_policy=None set, so session
    # metrics match the analysis set and the original Matlab pipeline (entropy
    # and lose-switch were off by ~3.5% / ~9% over the unfiltered set). The
    # reference must use the same policy to verify the bake==leaf parity this
    # test exists to guard.
    view = ds.view("trials", assert_fresh=False, flag_policy="default_view_v1").copy()
    view = view.sort_values(
        ["session_id", "trial_number_in_session"], kind="stable"
    )
    view["well_id"] = view["choice"]
    view["error_flg"] = (~view["reward_delivered"].astype(bool)).astype(int)
    enriched = add_session_metrics(
        view, entropy_window=4, wsls_variant="all"
    )
    expected_table = enriched.groupby("session_id", sort=False)[
        [
            "session_performance",
            "session_entropy",
            "session_prob_r",
            "session_prob_win_stay",
            "session_prob_lose_switch",
        ]
    ].first()

    for fname in [
        "session_performance",
        "session_entropy",
        "session_prob_r",
        "session_prob_win_stay",
        "session_prob_lose_switch",
    ]:
        argus_df = ds.features(sel, fname)
        argus_series = argus_df.set_index("entity_id")[fname]
        legacy = expected_table[fname]
        common = argus_series.index.intersection(legacy.index)
        assert len(common) > 0, (
            f"{fname}: no overlapping session_ids between ARGUS and legacy. "
            f"ARGUS had {len(argus_series)}, legacy had {len(legacy)}."
        )
        argus_c = argus_series.loc[common].astype("object").map(
            lambda x: float(x) if pd.notna(x) else float("nan")
        )
        legacy_c = legacy.loc[common]
        mask_both_nan = argus_c.isna() & legacy_c.isna()
        mask_both_defined = argus_c.notna() & legacy_c.notna()
        matches = (
            mask_both_defined
            & np.isclose(
                argus_c.where(mask_both_defined, 0.0).astype(float),
                legacy_c.where(mask_both_defined, 0.0).astype(float),
                rtol=0, atol=1e-12,
            )
        ) | mask_both_nan
        n_disagree = int((~matches).sum())
        assert n_disagree == 0, (
            f"{fname}: ARGUS disagrees with add_session_metrics on "
            f"{n_disagree} of {len(common)} sessions."
        )
