"""Tests for ``argus.features.compute_subject_iti_mediation`` — second slice
of B1-through-ARGUS (closes the frozen ``mediation_subject_data.parquet``).

# SPEC: ROADMAP §5 Phase 7 line 311 — "Re-prove B1, B2, B5 entirely through
#       Dataset + Selection + registered functions"
# SPEC: src/mp_analysis/iti_analysis/_comparison.py:236-361 —
#       iti_mediated_effect math (frozen, argus-migration.md hard rule #1).
# SPEC: docs/dev/ARGUS_Design_v0.35_MD/DATA_ARCHITECTURE_v0.35.md:489 — feature_class
#       controlled vocabulary {observed, derived, model}.
# SPEC: docs/dev/ARGUS_Design_v0.35_MD/FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md:223 —
#       write_features(..., feature_class='derived', version=None) signature.
# SPEC: docs/dev/ARGUS_Design_v0.35_MD/MIGRATION_PLAN_v0.35.md:246-266 — Stage 11
#       (Phase 10 in project numbering) is the canonical long-term home;
#       this Phase-7 form is the interim per ADR-007.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from argus import Dataset, Selection
from argus.features import (
    SUBJECT_ITI_DIRECT_EFFECT_REGISTRY_RECORD,
    SUBJECT_ITI_OBSERVED_REGISTRY_RECORD,
    SUBJECT_ITI_PREDICTED_REGISTRY_RECORD,
    clear_registry,
    compute_subject_iti_mediation,
    is_registered,
)


@pytest.fixture(autouse=True)
def _clean_registry():
    clear_registry()
    yield
    clear_registry()


# ---------------------------------------------------------------------------
# Synthetic dataset — same shape as test_compute_subject_iti_auc but extended
# to give iti_mediated_effect enough signal in BOTH conditions to fit a
# baseline regression and predict treatment values.
# ---------------------------------------------------------------------------


def _make_mediation_dataset(tmp_path: Path) -> Dataset:
    """Two animals x two conditions x 300 trials each.

    lose_switch ~ logistic on log10(iti_s) for the baseline condition; the
    treatment condition adds a small constant offset so direct_effect is
    non-zero. This matches how the real clonidine pilot's pooled baseline
    regression has slope ~-0.34 (saline trials) and is evaluated at
    clonidine-condition ITIs to produce per-animal predictions.
    """
    rng = np.random.default_rng(42)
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
            # Treatment condition: small downward shift in P(lose_switch).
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
        "view_build_id": "VIEW_synth_mediation_001",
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


# Wider bin_step + lower min_trials_per_bin than the catalog default so the
# 300-trials-per-cell synthetic dataset actually fits a regression. Mirrors
# the test fixture in test_compute_subject_iti_auc.py.
_ITI_PARAMS = {
    "bin_start_ms": 1,
    "bin_step_ms": 2000,
    "bin_end_ms": 50000,
    "poly_order": 1,
    "min_trials_per_bin": 6,
    "regression_max_time_ms": 11000,
}


# ---------------------------------------------------------------------------
# Registry contracts: three records, one is feature_class='model'
# ---------------------------------------------------------------------------


def test_registers_three_features_with_animal_grain(tmp_path: Path) -> None:
    ds = _make_mediation_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="med_reg", parameters={})
    compute_subject_iti_mediation(
        ds, sel, run=run,
        metric="lose_switch",
        baseline_condition="none",
        treatment_condition="clon",
        iti_params=_ITI_PARAMS,
    )
    run.finish()
    for name in ("subject_iti_observed", "subject_iti_predicted",
                 "subject_iti_direct_effect"):
        assert is_registered(name), f"{name} not registered"

    assert SUBJECT_ITI_OBSERVED_REGISTRY_RECORD.feature_class == "derived"
    # SPEC: DATA_ARCHITECTURE_v0.35.md:489 — predicted comes from a
    # fitted regression → feature_class='model'. First feature in the
    # codebase to use this class.
    assert SUBJECT_ITI_PREDICTED_REGISTRY_RECORD.feature_class == "model"
    assert SUBJECT_ITI_DIRECT_EFFECT_REGISTRY_RECORD.feature_class == "derived"

    for rec in (SUBJECT_ITI_OBSERVED_REGISTRY_RECORD,
                SUBJECT_ITI_PREDICTED_REGISTRY_RECORD,
                SUBJECT_ITI_DIRECT_EFFECT_REGISTRY_RECORD):
        assert rec.entity_kind == "animal"
        assert rec.dtype == "float"
        assert rec.units is None


# ---------------------------------------------------------------------------
# Feature versions: observed encodes (metric, cond); paired slots encode
# (metric, baseline, treatment)
# ---------------------------------------------------------------------------


def test_feature_versions_encode_metric_and_condition_pair(tmp_path: Path) -> None:
    ds = _make_mediation_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="med_ver", parameters={})
    versions = compute_subject_iti_mediation(
        ds, sel, run=run,
        metric="lose_switch",
        baseline_condition="none",
        treatment_condition="clon",
        iti_params=_ITI_PARAMS,
    )
    run.finish()
    # The four version keys are the canonical content. Additional keys
    # (observed_ttest_path, direct_effect_ttest_path) were added in the
    # 2026-05-23 Phase 7 (β) closeout per ROADMAP line 317 and are
    # covered by separate tests below.
    assert {
        k: versions[k]
        for k in (
            "subject_iti_observed_baseline",
            "subject_iti_observed_treatment",
            "subject_iti_predicted",
            "subject_iti_direct_effect",
        )
    } == {
        "subject_iti_observed_baseline":  "v1+m:lose_switch+cond:none",
        "subject_iti_observed_treatment": "v1+m:lose_switch+cond:clon",
        "subject_iti_predicted":          "v1+m:lose_switch+base:none+treat:clon",
        "subject_iti_direct_effect":      "v1+m:lose_switch+base:none+treat:clon",
    }


def test_explicit_version_prefix_override(tmp_path: Path) -> None:
    ds = _make_mediation_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="med_ovr", parameters={})
    versions = compute_subject_iti_mediation(
        ds, sel, run=run,
        metric="lose_switch",
        baseline_condition="none",
        treatment_condition="clon",
        iti_params=_ITI_PARAMS,
        version="v1+experimental",
    )
    run.finish()
    assert versions["subject_iti_observed_baseline"] == \
        "v1+experimental+m:lose_switch+cond:none"
    assert versions["subject_iti_predicted"] == \
        "v1+experimental+m:lose_switch+base:none+treat:clon"


# ---------------------------------------------------------------------------
# Four features round-trip through entity_features
# ---------------------------------------------------------------------------


def test_all_four_slots_persist_to_entity_features(tmp_path: Path) -> None:
    ds = _make_mediation_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="med_persist", parameters={})
    versions = compute_subject_iti_mediation(
        ds, sel, run=run,
        metric="lose_switch",
        baseline_condition="none",
        treatment_condition="clon",
        iti_params=_ITI_PARAMS,
    )
    run.finish()

    from argus.tables import read_table
    ef = read_table(ds.root, "entity_features")

    obs_rows = ef[ef["feature_name"] == "subject_iti_observed"]
    pred_rows = ef[ef["feature_name"] == "subject_iti_predicted"]
    direct_rows = ef[ef["feature_name"] == "subject_iti_direct_effect"]

    assert set(obs_rows["feature_version"].unique()) == {
        versions["subject_iti_observed_baseline"],
        versions["subject_iti_observed_treatment"],
    }
    assert (pred_rows["feature_version"] == versions["subject_iti_predicted"]).all()
    assert (direct_rows["feature_version"] == versions["subject_iti_direct_effect"]).all()

    # All four slots populate value_num (not value_text / value_bool).
    for rows in (obs_rows, pred_rows, direct_rows):
        assert rows["value_num"].notna().all()
        assert rows["value_bool"].isna().all()
        assert rows["value_text"].isna().all()


# ---------------------------------------------------------------------------
# feature_class='model' rows carry source_run_id (SPEC §6 #9)
# ---------------------------------------------------------------------------


def test_predicted_rows_carry_source_run_id(tmp_path: Path) -> None:
    """Per FUNCTIONS_AND_OBJECTS_SPEC §6 #9 + runs.py:269, model-class
    writes stamp source_run_id with the current run. The two derived
    slots leave it null."""
    ds = _make_mediation_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="med_provenance", parameters={})
    compute_subject_iti_mediation(
        ds, sel, run=run,
        metric="lose_switch",
        baseline_condition="none",
        treatment_condition="clon",
        iti_params=_ITI_PARAMS,
    )
    run.finish()

    from argus.tables import read_table
    ef = read_table(ds.root, "entity_features")

    pred_rows = ef[ef["feature_name"] == "subject_iti_predicted"]
    assert pred_rows["source_run_id"].notna().all()
    assert (pred_rows["source_run_id"] == run.run_id).all()

    obs_rows = ef[ef["feature_name"] == "subject_iti_observed"]
    direct_rows = ef[ef["feature_name"] == "subject_iti_direct_effect"]
    assert obs_rows["source_run_id"].isna().all()
    assert direct_rows["source_run_id"].isna().all()


# ---------------------------------------------------------------------------
# Math parity: each of the four slots equals the math layer's column
# ---------------------------------------------------------------------------


def test_math_matches_legacy_iti_mediated_effect(tmp_path: Path) -> None:
    """The four argus-written slots must equal mp_analysis.
    iti_mediated_effect's ``subject_data`` columns bit-for-bit. We pass
    iti_s * 1000 → ms internally to the same function."""
    from mp_analysis.iti_analysis._comparison import (
        iti_mediated_effect as _legacy,
    )

    ds = _make_mediation_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="med_parity", parameters={})
    versions = compute_subject_iti_mediation(
        ds, sel, run=run,
        metric="lose_switch",
        baseline_condition="none",
        treatment_condition="clon",
        iti_params=_ITI_PARAMS,
    )
    run.finish()

    # Reference: call legacy directly on the trials view with iti in ms.
    trials = ds.view("trials", assert_fresh=False, flag_policy=None).copy()
    trials["iti"] = np.round(trials["iti_s"] * 1000.0)
    legacy = _legacy(
        trials,
        metric_col="lose_switch",
        iti_params=_ITI_PARAMS,
        baseline_condition="none",
        treatment_condition="clon",
    )
    legacy_df: pd.DataFrame = legacy["subject_data"].set_index("animal_id")

    from argus.tables import read_table
    ef = read_table(ds.root, "entity_features")

    def _argus_dict(feature_name: str, feature_version: str) -> dict[str, float]:
        rows = ef[
            (ef["feature_name"] == feature_name)
            & (ef["feature_version"] == feature_version)
        ]
        return dict(zip(rows["entity_id"], rows["value_num"]))

    g_base_obs = _argus_dict(
        "subject_iti_observed", versions["subject_iti_observed_baseline"]
    )
    g_treat_obs = _argus_dict(
        "subject_iti_observed", versions["subject_iti_observed_treatment"]
    )
    g_pred = _argus_dict(
        "subject_iti_predicted", versions["subject_iti_predicted"]
    )
    g_direct = _argus_dict(
        "subject_iti_direct_effect", versions["subject_iti_direct_effect"]
    )

    cases = [
        ("baseline_observed", g_base_obs),
        ("treatment_observed", g_treat_obs),
        ("treatment_predicted", g_pred),
        ("direct_effect", g_direct),
    ]
    for col, argus_per_animal in cases:
        legacy_per_animal = legacy_df[col].to_dict()
        for animal, legacy_value in legacy_per_animal.items():
            if pd.isna(legacy_value):
                assert animal not in argus_per_animal, (
                    f"col={col!r} animal={animal!r}: legacy is NaN but argus "
                    f"wrote {argus_per_animal[animal]}"
                )
            else:
                assert animal in argus_per_animal, (
                    f"col={col!r} animal={animal!r}: legacy is "
                    f"{legacy_value} but argus wrote no row"
                )
                assert abs(argus_per_animal[animal] - legacy_value) < 1e-12, (
                    f"col={col!r} animal={animal!r}: legacy={legacy_value} "
                    f"argus={argus_per_animal[animal]}"
                )


# ---------------------------------------------------------------------------
# Argument validation
# ---------------------------------------------------------------------------


def test_rejects_non_trial_selection(tmp_path: Path) -> None:
    ds = _make_mediation_dataset(tmp_path)
    sel = Selection(kind="session", ids=np.array(["A_none_S001"]),
                    label="sess", _dataset=ds)
    run = ds.begin_run(name="med_bad_kind", parameters={})
    with pytest.raises(ValueError, match="requires kind='trial'"):
        compute_subject_iti_mediation(
            ds, sel, run=run,
            metric="lose_switch",
            baseline_condition="none",
            treatment_condition="clon",
            iti_params=_ITI_PARAMS,
        )
    run.finish()


def test_rejects_self_vs_self(tmp_path: Path) -> None:
    ds = _make_mediation_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="med_self_vs_self", parameters={})
    with pytest.raises(ValueError, match="must differ"):
        compute_subject_iti_mediation(
            ds, sel, run=run,
            metric="lose_switch",
            baseline_condition="none",
            treatment_condition="none",
            iti_params=_ITI_PARAMS,
        )
    run.finish()


def test_rejects_empty_metric(tmp_path: Path) -> None:
    ds = _make_mediation_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="med_empty_metric", parameters={})
    with pytest.raises(TypeError, match="'metric' must be a non-empty str"):
        compute_subject_iti_mediation(
            ds, sel, run=run,
            metric="",
            baseline_condition="none",
            treatment_condition="clon",
            iti_params=_ITI_PARAMS,
        )
    run.finish()


def test_raises_if_metric_column_missing(tmp_path: Path) -> None:
    """If the prereq compute_lose_switch hasn't baked the column, the
    function must fail loud — same precondition as compute_subject_iti_auc."""
    ds = _make_mediation_dataset(tmp_path)
    views_path = tmp_path / "views" / "trials.parquet"
    v = pd.read_parquet(views_path)
    v.drop(columns=["lose_switch"]).to_parquet(views_path, index=False)
    ds = Dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="med_missing_metric", parameters={})
    with pytest.raises(ValueError, match="trials view has no 'lose_switch' column"):
        compute_subject_iti_mediation(
            ds, sel, run=run,
            metric="lose_switch",
            baseline_condition="none",
            treatment_condition="clon",
            iti_params=_ITI_PARAMS,
        )
    run.finish()


def test_warns_when_baseline_condition_absent(tmp_path: Path) -> None:
    ds = _make_mediation_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="med_absent_base", parameters={})
    with pytest.warns(UserWarning, match="baseline_condition='placebo' not present"):
        compute_subject_iti_mediation(
            ds, sel, run=run,
            metric="lose_switch",
            baseline_condition="placebo",
            treatment_condition="clon",
            iti_params=_ITI_PARAMS,
        )
    run.finish()


def test_warns_when_treatment_condition_absent(tmp_path: Path) -> None:
    ds = _make_mediation_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="med_absent_treat", parameters={})
    with pytest.warns(UserWarning, match="treatment_condition='placebo' not present"):
        compute_subject_iti_mediation(
            ds, sel, run=run,
            metric="lose_switch",
            baseline_condition="none",
            treatment_condition="placebo",
            iti_params=_ITI_PARAMS,
        )
    run.finish()


# ---------------------------------------------------------------------------
# Two distinct (baseline, treatment) pairs coexist (no overwrite)
# ---------------------------------------------------------------------------


def test_two_calls_with_swapped_directions_coexist(tmp_path: Path) -> None:
    """compute_subject_iti_mediation(none → clon) and (clon → none) write
    distinct feature_versions for the paired slots; no overwrite."""
    ds = _make_mediation_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="med_two_dirs", parameters={})
    v_forward = compute_subject_iti_mediation(
        ds, sel, run=run,
        metric="lose_switch",
        baseline_condition="none",
        treatment_condition="clon",
        iti_params=_ITI_PARAMS,
    )
    v_reverse = compute_subject_iti_mediation(
        ds, sel, run=run,
        metric="lose_switch",
        baseline_condition="clon",
        treatment_condition="none",
        iti_params=_ITI_PARAMS,
    )
    run.finish()
    assert v_forward["subject_iti_predicted"] != v_reverse["subject_iti_predicted"]
    assert v_forward["subject_iti_direct_effect"] != v_reverse["subject_iti_direct_effect"]

    from argus.tables import read_table
    ef = read_table(ds.root, "entity_features")
    pred_versions = set(
        ef[ef["feature_name"] == "subject_iti_predicted"]["feature_version"].unique()
    )
    assert pred_versions == {
        v_forward["subject_iti_predicted"],
        v_reverse["subject_iti_predicted"],
    }
