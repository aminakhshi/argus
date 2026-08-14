"""Tests for ``argus.features.compute_subject_iti_auc_pct_change`` — third
slice of B1-through-ARGUS (closes the frozen ``pct_change.parquet``).

# SPEC: ROADMAP §5 Phase 7 line 311 — "Re-prove B1, B2, B5 entirely through
#       Dataset + Selection + registered functions"
# SPEC: src/mp_analysis/iti_analysis/_comparison.py:152-228 —
#       auc_comparison math (frozen, argus-migration.md hard rule #1).
# SPEC: docs/dev/ARGUS_Design_v0.35_MD/FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md:223 —
#       write_features signature.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from argus import Dataset, Selection
from argus.features import (
    SUBJECT_ITI_AUC_PCT_CHANGE_REGISTRY_RECORD,
    clear_registry,
    compute_subject_iti_auc_pct_change,
    is_registered,
)


@pytest.fixture(autouse=True)
def _clean_registry():
    clear_registry()
    yield
    clear_registry()


def _make_pct_change_dataset(tmp_path: Path) -> Dataset:
    """Two animals × two conditions × 300 trials each.

    Both animals defined in both conditions → 2 rows of pct_change.
    """
    rng = np.random.default_rng(7)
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
                    "reward_delivered": bool(ls[k] == 0.0),
                    "choice": "L" if rng.uniform() < 0.5 else "R",
                    "sampled_both_wells": 0.0,
                    "trial_flags": tuple(),
                    "lose_switch": float(ls[k]),
                })

    trials = pd.DataFrame(rows)
    for c in (
        "trial_number_in_session", "trial_number_in_animal",
        "session_number_in_animal", "block_number_in_session",
        "trial_number_in_block", "trials_since_block_start",
    ):
        trials[c] = trials[c].astype("Int64")
    trials.to_parquet(views_dir / "trials.parquet", index=False)

    manifest = pd.DataFrame([{
        "view_name": "trials",
        "view_build_id": "VIEW_synth_pctchange_001",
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


_ITI_PARAMS = {
    "bin_start_ms": 1,
    "bin_step_ms": 2000,
    "bin_end_ms": 50000,
    "poly_order": 1,
    "min_trials_per_bin": 6,
    "regression_max_time_ms": 11000,
}


# ---------------------------------------------------------------------------
# Registry contract
# ---------------------------------------------------------------------------


def test_registers_feature_with_animal_grain(tmp_path: Path) -> None:
    ds = _make_pct_change_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="pct_reg", parameters={})
    compute_subject_iti_auc_pct_change(
        ds, sel, run=run,
        metric="lose_switch",
        baseline_condition="none",
        treatment_condition="clon",
        iti_params=_ITI_PARAMS,
    )
    run.finish()
    assert is_registered("subject_iti_auc_pct_change")
    rec = SUBJECT_ITI_AUC_PCT_CHANGE_REGISTRY_RECORD
    assert rec.entity_kind == "animal"
    assert rec.feature_class == "derived"
    assert rec.dtype == "float"
    assert rec.units == "percent"


# ---------------------------------------------------------------------------
# Feature_version encodes (metric, base, treat)
# ---------------------------------------------------------------------------


def test_feature_version_encodes_paired_conditions(tmp_path: Path) -> None:
    ds = _make_pct_change_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="pct_ver", parameters={})
    resolved = compute_subject_iti_auc_pct_change(
        ds, sel, run=run,
        metric="lose_switch",
        baseline_condition="none",
        treatment_condition="clon",
        iti_params=_ITI_PARAMS,
    )
    run.finish()
    assert resolved == "v1+m:lose_switch+base:none+treat:clon"


# ---------------------------------------------------------------------------
# value_num dispatch
# ---------------------------------------------------------------------------


def test_persists_to_value_num_with_percent_units(tmp_path: Path) -> None:
    ds = _make_pct_change_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="pct_persist", parameters={})
    compute_subject_iti_auc_pct_change(
        ds, sel, run=run,
        metric="lose_switch",
        baseline_condition="none",
        treatment_condition="clon",
        iti_params=_ITI_PARAMS,
    )
    run.finish()

    from argus.tables import read_table
    ef = read_table(ds.root, "entity_features")
    rows = ef[ef["feature_name"] == "subject_iti_auc_pct_change"]
    assert len(rows) >= 1
    assert rows["value_num"].notna().all()
    assert rows["value_bool"].isna().all()
    assert rows["value_text"].isna().all()
    # units column carries the registry's 'percent' value.
    assert (rows["units"] == "percent").all()


# ---------------------------------------------------------------------------
# Math parity vs direct auc_comparison call
# ---------------------------------------------------------------------------


def test_math_matches_legacy_auc_comparison(tmp_path: Path) -> None:
    from mp_analysis.iti_analysis._comparison import (
        auc_comparison as _legacy,
    )

    ds = _make_pct_change_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="pct_parity", parameters={})
    compute_subject_iti_auc_pct_change(
        ds, sel, run=run,
        metric="lose_switch",
        baseline_condition="none",
        treatment_condition="clon",
        iti_params=_ITI_PARAMS,
    )
    run.finish()

    trials = ds.view("trials", assert_fresh=False, flag_policy=None).copy()
    trials["iti"] = np.round(trials["iti_s"] * 1000.0)
    legacy = _legacy(
        trials,
        metric_col="lose_switch",
        iti_params=_ITI_PARAMS,
        baseline_condition="none",
        treatment_condition="clon",
        method="trapz",
    )
    legacy_pct: pd.Series = legacy["pct_change"]

    from argus.tables import read_table
    ef = read_table(ds.root, "entity_features")
    argus_rows = ef[ef["feature_name"] == "subject_iti_auc_pct_change"]
    argus_per_animal = dict(zip(argus_rows["entity_id"], argus_rows["value_num"]))

    for animal, legacy_value in legacy_pct.items():
        if pd.isna(legacy_value):
            assert animal not in argus_per_animal, (
                f"animal {animal}: legacy pct_change is NaN but argus "
                f"wrote {argus_per_animal[animal]}"
            )
        else:
            assert animal in argus_per_animal, (
                f"animal {animal}: legacy pct_change is {legacy_value} "
                f"but argus wrote no row"
            )
            assert abs(argus_per_animal[animal] - float(legacy_value)) < 1e-12


# ---------------------------------------------------------------------------
# Argument validation
# ---------------------------------------------------------------------------


def test_rejects_non_trial_selection(tmp_path: Path) -> None:
    ds = _make_pct_change_dataset(tmp_path)
    sel = Selection(kind="session", ids=np.array(["A_none_S001"]),
                    label="sess", _dataset=ds)
    run = ds.begin_run(name="pct_bad_kind", parameters={})
    with pytest.raises(ValueError, match="requires kind='trial'"):
        compute_subject_iti_auc_pct_change(
            ds, sel, run=run,
            metric="lose_switch",
            baseline_condition="none",
            treatment_condition="clon",
            iti_params=_ITI_PARAMS,
        )
    run.finish()


def test_rejects_self_vs_self(tmp_path: Path) -> None:
    ds = _make_pct_change_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="pct_self", parameters={})
    with pytest.raises(ValueError, match="must differ"):
        compute_subject_iti_auc_pct_change(
            ds, sel, run=run,
            metric="lose_switch",
            baseline_condition="none",
            treatment_condition="none",
            iti_params=_ITI_PARAMS,
        )
    run.finish()


def test_rejects_invalid_auc_method(tmp_path: Path) -> None:
    ds = _make_pct_change_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="pct_bad_method", parameters={})
    with pytest.raises(ValueError, match="auc_method"):
        compute_subject_iti_auc_pct_change(
            ds, sel, run=run,
            metric="lose_switch",
            baseline_condition="none",
            treatment_condition="clon",
            iti_params=_ITI_PARAMS,
            auc_method="invalid",
        )
    run.finish()


def test_raises_if_metric_column_missing(tmp_path: Path) -> None:
    ds = _make_pct_change_dataset(tmp_path)
    views_path = tmp_path / "views" / "trials.parquet"
    v = pd.read_parquet(views_path)
    v.drop(columns=["lose_switch"]).to_parquet(views_path, index=False)
    ds = Dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="pct_missing", parameters={})
    with pytest.raises(ValueError, match="trials view has no 'lose_switch' column"):
        compute_subject_iti_auc_pct_change(
            ds, sel, run=run,
            metric="lose_switch",
            baseline_condition="none",
            treatment_condition="clon",
            iti_params=_ITI_PARAMS,
        )
    run.finish()


def test_no_rows_when_animals_defined_in_only_one_condition(tmp_path: Path) -> None:
    """If an animal has trials in only the baseline condition (no treatment
    trials), the math layer drops it from pct_change. The function writes
    no row for that animal."""
    ds = _make_pct_change_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="pct_one_cond", parameters={})
    # Compare against a third condition that has zero trials.
    compute_subject_iti_auc_pct_change(
        ds, sel, run=run,
        metric="lose_switch",
        baseline_condition="none",
        treatment_condition="placebo_nonexistent",
        iti_params=_ITI_PARAMS,
    )
    run.finish()

    from argus.tables import read_table
    try:
        ef = read_table(ds.root, "entity_features")
        rows = ef[ef["feature_name"] == "subject_iti_auc_pct_change"]
        assert len(rows) == 0
    except FileNotFoundError:
        pass  # No partition created — equivalent.
