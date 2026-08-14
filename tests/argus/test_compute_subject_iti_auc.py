"""Tests for ``argus.features.compute_subject_iti_auc`` — first slice of
B1-through-ARGUS.

# SPEC: ROADMAP §5 Phase 7 line 311 — "Re-prove B1, B2, B5 entirely through
#       Dataset + Selection + registered functions"
# SPEC: ROADMAP §5 Phase 7 line 316 — "ITI-binning analysis ported as a
#       registered function emitting per-subject regression coefficients
#       as EntityFeatures"
# SPEC: src/mp_analysis/iti_analysis/_comparison.py:78-150 —
#       compute_subject_auc math (frozen, argus-migration.md hard rule #1).
# SPEC: docs/dev/ARGUS_v0.35_DECISIONS.md §ADR-032 — `iti_s` / `log_iti_s` /
#       `reinforcement_time_s` populated on the trials view; this function
#       is the first consumer.
# SPEC: docs/dev/ARGUS_v0.35_DECISIONS.md §ADR-031 — math-layer naming policy.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from argus import Dataset, Selection
from argus.features import (
    SUBJECT_ITI_AUC_REGISTRY_RECORD,
    clear_registry,
    compute_subject_iti_auc,
    is_registered,
)


@pytest.fixture(autouse=True)
def _clean_registry():
    clear_registry()
    yield
    clear_registry()


# ---------------------------------------------------------------------------
# Synthetic dataset with ITIs spanning multiple bins — designed so
# compute_subject_auc produces a non-NaN AUC for each animal/condition.
# ---------------------------------------------------------------------------


def _make_iti_dataset(tmp_path: Path) -> Dataset:
    """Two animals x two conditions x N trials with varying ITIs.

    The math layer's ``iti_regression`` enforces TWO filters: (1) bins must
    survive ``min_trials_per_bin // 3`` (set to 2 in the test
    ``_ITI_PARAMS``), and (2) at least ≥4 bins must lie in the
    ``0 < x < log10(regression_max_time_ms / 1000)`` x-range
    (``src/mp_analysis/iti_analysis/_regression.py:95``). With
    ``bin_step_ms=2000`` and ``regression_max_time_ms=11000``, bins
    [2001,4001), [4001,6001), [6001,8001), [8001,10001) all qualify
    (4 bins). We use 300 trials per (animal, condition) so each bin
    accumulates ≥6 trials with high probability under the uniform-on-log
    sampling.

    Layout: 2 animals (A, B) × 2 conditions (none, clon) × 300 trials each,
    ITIs uniform on log10([0.5s, 11s]). Each trial's lose_switch follows a
    logistic-like dependence on log10(iti_s) (slope -0.336, matching the
    real clonidine pilot's lose-switch slope) so the regression has signal.
    """
    rng = np.random.default_rng(0)
    tables_dir = tmp_path / "tables"
    views_dir = tmp_path / "views"
    tables_dir.mkdir(parents=True, exist_ok=True)
    views_dir.mkdir(parents=True, exist_ok=True)

    rows: list[dict] = []
    trial_uid = 0
    for animal in ("A", "B"):
        for condition in ("none", "clon"):
            session_id = f"{animal}_{condition}_S001"
            n_trials = 300
            # Sample log10(iti_s) uniformly on [-0.3, 1.04] (0.5s to ~11s)
            # so most trials fall under regression_max_time_ms=11000.
            log_itis = rng.uniform(-0.3, 1.04, size=n_trials)
            itis_s = 10 ** log_itis
            base = -0.336 * log_itis + 0.7
            offset = 0.0 if condition == "none" else -0.15
            probs = np.clip(base + offset, 0.05, 0.95)
            ls = (rng.uniform(size=n_trials) < probs).astype(float)
            for k in range(n_trials):
                trial_uid += 1
                rows.append({
                    "trial_id": f"T{trial_uid:05d}",
                    "session_id": session_id,
                    "block_id": f"{session_id}_B1",
                    "trial_number_in_session": k + 1,
                    "trial_number_in_block": k + 1,
                    "animal_id": animal,
                    "group_id": f"synth/{condition}",
                    "task_id": "matching_pennies",
                    "condition": condition,
                    "trial_number_in_animal": k + 1,
                    "session_number_in_animal": 1 if condition == "none" else 2,
                    "block_number_in_session": 1,
                    "trials_since_block_start": k,
                    "session_elapsed_time_s": float(k) * (itis_s[k] + 1.0),
                    "reinforcement_time_s": float(k) * (itis_s[k] + 1.0) + 0.5,
                    "iti_s": float(itis_s[k]),
                    "log_iti_s": float(log_itis[k]),
                    "np_delay_time_s": 0.5,
                    "reward_delay_time_s": 0.3,
                    "response_time_s": 1.0,
                    "reward_delivered": bool(ls[k] == 0.0),  # arbitrary
                    "choice": "L" if rng.uniform() < 0.5 else "R",
                    "sampled_both_wells": 0.0,
                    "trial_flags": tuple(),
                    "lose_switch": float(ls[k]),  # pre-baked metric column
                })

    trials = pd.DataFrame(rows)
    # Force dtypes that TrialsViewSchema expects.
    for c in (
        "trial_number_in_session", "trial_number_in_animal",
        "session_number_in_animal", "block_number_in_session",
        "trial_number_in_block", "trials_since_block_start",
    ):
        trials[c] = trials[c].astype("Int64")
    trials.to_parquet(views_dir / "trials.parquet", index=False)

    # Minimal view_manifest so Dataset.view() doesn't choke.
    manifest = pd.DataFrame([{
        "view_name": "trials",
        "view_build_id": "VIEW_synth_iti_001",
        "schema_version": "trials_view_v1",
        "source_table_hashes_json": json.dumps({}),
        "feature_versions_json": None,
        "flag_policy_id": "default_view_v1",
        "built_at": "2026-05-22T00:00:00Z",
        "built_by": "test",
        "notes": None,
    }])
    manifest.to_parquet(tables_dir / "view_manifest.parquet", index=False)

    return Dataset(tmp_path)


def _trial_selection(ds: Dataset) -> Selection:
    trials = ds.view("trials", assert_fresh=False, flag_policy=None)
    return Selection(
        kind="trial",
        ids=np.array([str(t) for t in trials["trial_id"]]),
        label="all_trials",
        _dataset=ds,
    )


# Test-only iti_params with a wider bin_step + lower min_trials_per_bin
# so the 100-trials-per-cell synthetic dataset actually fits a regression.
# (Catalog defaults: bin_step_ms=700, min_trials_per_bin=60. With 100 trials
# spread over 71 bins, no bin reaches 20 trials → all-NaN AUCs.)
_ITI_PARAMS = {
    "bin_start_ms": 1,
    "bin_step_ms": 2000,            # ~25 bins over [1ms, 50s]
    "bin_end_ms": 50000,
    "poly_order": 1,
    "min_trials_per_bin": 6,        # threshold // 3 = 2 → most bins qualify
    "regression_max_time_ms": 11000,
}


# ---------------------------------------------------------------------------
# Registry contract
# ---------------------------------------------------------------------------


def test_registers_feature_with_animal_grain(tmp_path: Path) -> None:
    ds = _make_iti_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="iti_auc_reg", parameters={})
    compute_subject_iti_auc(
        ds, sel, run=run,
        metric="lose_switch", condition="clon", iti_params=_ITI_PARAMS,
    )
    run.finish()
    assert is_registered("subject_iti_auc")
    rec = SUBJECT_ITI_AUC_REGISTRY_RECORD
    assert rec.entity_kind == "animal"
    assert rec.dtype == "float"
    assert rec.units is None
    assert rec.feature_class == "derived"


# ---------------------------------------------------------------------------
# Feature_version encodes (metric, condition)
# ---------------------------------------------------------------------------


def test_feature_version_encodes_metric_and_condition(tmp_path: Path) -> None:
    ds = _make_iti_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="iti_auc_ver", parameters={})
    resolved = compute_subject_iti_auc(
        ds, sel, run=run,
        metric="lose_switch", condition="clon", iti_params=_ITI_PARAMS,
    )
    run.finish()
    assert resolved == "v1+m:lose_switch+cond:clon"

    from argus.tables import read_table
    ef = read_table(ds.root, "entity_features")
    rows = ef[ef["feature_name"] == "subject_iti_auc"]
    assert len(rows) > 0, "expected at least one subject_iti_auc row"
    assert (rows["feature_version"] == "v1+m:lose_switch+cond:clon").all()


def test_explicit_version_override(tmp_path: Path) -> None:
    ds = _make_iti_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="iti_auc_overide", parameters={})
    resolved = compute_subject_iti_auc(
        ds, sel, run=run,
        metric="lose_switch", condition="clon", iti_params=_ITI_PARAMS,
        version="v1+m:lose_switch+cond:clon+experimental",
    )
    run.finish()
    assert resolved == "v1+m:lose_switch+cond:clon+experimental"


# ---------------------------------------------------------------------------
# Two conditions coexist (no overwrite)
# ---------------------------------------------------------------------------


def test_two_calls_one_per_condition_coexist(tmp_path: Path) -> None:
    ds = _make_iti_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="iti_auc_two", parameters={})
    v_none = compute_subject_iti_auc(
        ds, sel, run=run,
        metric="lose_switch", condition="none", iti_params=_ITI_PARAMS,
    )
    v_clon = compute_subject_iti_auc(
        ds, sel, run=run,
        metric="lose_switch", condition="clon", iti_params=_ITI_PARAMS,
    )
    run.finish()
    assert v_none != v_clon

    from argus.tables import read_table
    ef = read_table(ds.root, "entity_features")
    rows = ef[ef["feature_name"] == "subject_iti_auc"]
    versions = set(rows["feature_version"].unique())
    assert versions == {v_none, v_clon}, f"got versions: {versions}"

    # Each animal should appear under both versions.
    for animal in ("A", "B"):
        per_animal = rows[rows["entity_id"] == animal]
        per_animal_versions = set(per_animal["feature_version"].unique())
        assert per_animal_versions == {v_none, v_clon}, (
            f"animal {animal}: {per_animal_versions}"
        )


# ---------------------------------------------------------------------------
# value_num dispatch (per ADR-031 + DATA_ARCHITECTURE:484-495)
# ---------------------------------------------------------------------------


def test_value_dispatches_to_value_num(tmp_path: Path) -> None:
    ds = _make_iti_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="iti_auc_val", parameters={})
    compute_subject_iti_auc(
        ds, sel, run=run,
        metric="lose_switch", condition="clon", iti_params=_ITI_PARAMS,
    )
    run.finish()

    from argus.tables import read_table
    ef = read_table(ds.root, "entity_features")
    rows = ef[ef["feature_name"] == "subject_iti_auc"]
    assert rows["value_num"].notna().all()
    assert rows["value_bool"].isna().all()
    assert rows["value_text"].isna().all()


# ---------------------------------------------------------------------------
# Math parity: argus vs legacy compute_subject_auc on the same data
# ---------------------------------------------------------------------------


def test_math_matches_legacy_compute_subject_auc(tmp_path: Path) -> None:
    """The argus-written AUC values must equal mp_analysis.compute_subject_auc
    bit-for-bit (we pass iti_s * 1000 → ms internally to the same function)."""
    from mp_analysis.iti_analysis._comparison import (
        compute_subject_auc as _legacy,
    )

    ds = _make_iti_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="iti_auc_parity", parameters={})
    compute_subject_iti_auc(
        ds, sel, run=run,
        metric="lose_switch", condition="clon", iti_params=_ITI_PARAMS,
    )
    run.finish()

    # Reference: call legacy directly on the trials view with iti in ms.
    trials = ds.view("trials", assert_fresh=False, flag_policy=None).copy()
    trials["iti"] = trials["iti_s"] * 1000.0
    legacy_df = _legacy(
        trials[trials["condition"] == "clon"],
        metric_col="lose_switch",
        iti_params=_ITI_PARAMS,
        conditions=["clon"],
        method="trapz",
    )

    from argus.tables import read_table
    ef = read_table(ds.root, "entity_features")
    argus_rows = ef[ef["feature_name"] == "subject_iti_auc"]
    argus_per_animal = dict(zip(argus_rows["entity_id"], argus_rows["value_num"]))
    legacy_per_animal = dict(zip(legacy_df["animal_id"], legacy_df["auc"]))

    # Defined animals must match exactly; NaN animals get no row in argus.
    for animal, legacy_auc in legacy_per_animal.items():
        if pd.isna(legacy_auc):
            assert animal not in argus_per_animal, (
                f"animal {animal}: legacy AUC is NaN but argus wrote a row "
                f"({argus_per_animal[animal]})"
            )
        else:
            assert animal in argus_per_animal, (
                f"animal {animal}: legacy AUC is {legacy_auc} but argus wrote no row"
            )
            assert abs(argus_per_animal[animal] - legacy_auc) < 1e-12


# ---------------------------------------------------------------------------
# Missing-metric guard
# ---------------------------------------------------------------------------


def test_raises_if_metric_column_missing(tmp_path: Path) -> None:
    ds = _make_iti_dataset(tmp_path)
    # Strip the lose_switch column from the persisted trials view to simulate
    # a session where the prereq compute_lose_switch hasn't been run.
    views_path = tmp_path / "views" / "trials.parquet"
    v = pd.read_parquet(views_path)
    v.drop(columns=["lose_switch"]).to_parquet(views_path, index=False)
    ds = Dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="iti_auc_missing_metric", parameters={})
    with pytest.raises(ValueError, match="trials view has no 'lose_switch' column"):
        compute_subject_iti_auc(
            ds, sel, run=run,
            metric="lose_switch", condition="clon", iti_params=_ITI_PARAMS,
        )
    run.finish()


# ---------------------------------------------------------------------------
# Argument validation
# ---------------------------------------------------------------------------


def test_rejects_non_trial_selection(tmp_path: Path) -> None:
    ds = _make_iti_dataset(tmp_path)
    sel = Selection(kind="session", ids=np.array(["A_clon_S001"]),
                    label="sess", _dataset=ds)
    run = ds.begin_run(name="iti_auc_bad_kind", parameters={})
    with pytest.raises(ValueError, match="requires kind='trial'"):
        compute_subject_iti_auc(
            ds, sel, run=run,
            metric="lose_switch", condition="clon", iti_params=_ITI_PARAMS,
        )
    run.finish()


def test_rejects_invalid_auc_method(tmp_path: Path) -> None:
    ds = _make_iti_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="iti_auc_bad_method", parameters={})
    with pytest.raises(ValueError, match="auc_method"):
        compute_subject_iti_auc(
            ds, sel, run=run,
            metric="lose_switch", condition="clon", iti_params=_ITI_PARAMS,
            auc_method="invalid",
        )
    run.finish()


def test_no_rows_written_when_condition_absent(tmp_path: Path) -> None:
    """If the selection has no trials with the requested condition, the
    function warns and writes no rows."""
    ds = _make_iti_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="iti_auc_no_cond", parameters={})
    with pytest.warns(UserWarning, match="no trials in selection have condition"):
        compute_subject_iti_auc(
            ds, sel, run=run,
            metric="lose_switch", condition="placebo", iti_params=_ITI_PARAMS,
        )
    run.finish()

    from argus.tables import read_table
    try:
        ef = read_table(ds.root, "entity_features")
        rows = ef[ef["feature_name"] == "subject_iti_auc"]
        assert len(rows) == 0
    except FileNotFoundError:
        # entity_features partition wasn't even created — equivalent.
        pass
