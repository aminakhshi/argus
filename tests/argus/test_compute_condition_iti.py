"""Tests for ``argus.features.compute_condition_iti_binned`` and
``compute_condition_iti_regression`` — fourth + fifth slices of
B1-through-ARGUS. They share fixtures and are tested together.

# SPEC: ROADMAP §5 Phase 7 line 316 — placeholder mechanism for the binned
#       table (full artifact support in Phase 10).
# SPEC: src/mp_analysis/iti_analysis/_binning.py (frozen math).
# SPEC: src/mp_analysis/iti_analysis/_regression.py (frozen math).
# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md:205,227 — save_table.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from argus import Dataset, Selection
from argus.features import (
    clear_registry,
    compute_condition_iti_binned,
    compute_condition_iti_regression,
)


@pytest.fixture(autouse=True)
def _clean_registry():
    clear_registry()
    yield
    clear_registry()


# ---------------------------------------------------------------------------
# Synthetic fixture: two animals × two conditions × ~600 trials each with
# a known linear relationship between log10(iti_s) and the lose_switch rate.
# ---------------------------------------------------------------------------


_ITI_PARAMS_LIN = {
    "bin_start_ms": 1,
    "bin_step_ms": 1000,
    "bin_end_ms": 50000,
    "poly_order": 1,
    "min_trials_per_bin": 6,
    "regression_max_time_ms": 11000,
}


def _make_synth_dataset(tmp_path: Path) -> Dataset:
    rng = np.random.default_rng(13)
    tables_dir = tmp_path / "tables"
    views_dir = tmp_path / "views"
    tables_dir.mkdir(parents=True, exist_ok=True)
    views_dir.mkdir(parents=True, exist_ok=True)

    rows: list[dict] = []
    trial_uid = 0
    # Two animals × two conditions × 600 trials = 2400 trials.
    for animal in ("A", "B"):
        for condition in ("none", "clon"):
            session_id = f"{animal}_{condition}_S001"
            n_trials = 600
            log_itis = rng.uniform(-0.3, 1.04, size=n_trials)
            itis_s = 10 ** log_itis
            # Different slopes per condition so the regression discriminates.
            if condition == "none":
                base = -0.35 * log_itis + 0.9
            else:
                base = 0.05 * log_itis + 0.75
            probs = np.clip(base, 0.05, 0.95)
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
        "view_build_id": "VIEW_synth_condition_iti_001",
        "schema_version": "trials_view_v1",
        "source_table_hashes_json": json.dumps({}),
        "feature_versions_json": None,
        "flag_policy_id": "default_view_v1",
        "built_at": "2026-05-23T00:00:00Z",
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


# ===========================================================================
# compute_condition_iti_binned
# ===========================================================================


def test_binned_writes_parquet_under_draft_artifacts(tmp_path: Path) -> None:
    ds = _make_synth_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="binned_path_test", parameters={})
    out = compute_condition_iti_binned(
        ds, sel, run=run,
        metric="lose_switch",
        condition="none",
        iti_params=_ITI_PARAMS_LIN,
    )
    run.finish()
    expected_root = tmp_path / "draft_artifacts" / run.run_id
    expected_path = expected_root / "condition_iti_binned__lose_switch__none.parquet"
    assert out == expected_path.resolve()
    assert expected_path.exists()


def test_binned_default_rel_path_encodes_metric_and_condition(tmp_path: Path) -> None:
    ds = _make_synth_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="binned_default_rel", parameters={})
    out = compute_condition_iti_binned(
        ds, sel, run=run,
        metric="lose_switch",
        condition="clon",
        iti_params=_ITI_PARAMS_LIN,
    )
    run.finish()
    assert out.name == "condition_iti_binned__lose_switch__clon.parquet"


def test_binned_column_order_matches_b1_frozen_schema(tmp_path: Path) -> None:
    """B1 baseline has (condition, bin_idx, right_edge_ms, x, mean, sem, count, n_total)."""
    ds = _make_synth_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="binned_cols", parameters={})
    out = compute_condition_iti_binned(
        ds, sel, run=run,
        metric="lose_switch",
        condition="none",
        iti_params=_ITI_PARAMS_LIN,
    )
    run.finish()
    df = pd.read_parquet(out)
    assert list(df.columns) == [
        "condition", "bin_idx", "right_edge_ms", "x",
        "mean", "sem", "count", "n_total",
    ]
    assert (df["condition"] == "none").all()


def test_binned_math_parity_vs_legacy(tmp_path: Path) -> None:
    """The ARGUS wrapper must produce the same numeric values as the legacy
    math layer call. Bit-for-bit at atol=1e-12."""
    from mp_analysis.iti_analysis._binning import (
        iti_binned_summary as _legacy_binned,
        make_iti_bins as _legacy_make_iti_bins,
    )

    ds = _make_synth_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="binned_parity", parameters={})
    out = compute_condition_iti_binned(
        ds, sel, run=run,
        metric="lose_switch",
        condition="none",
        iti_params=_ITI_PARAMS_LIN,
    )
    run.finish()
    argus_df = pd.read_parquet(out).reset_index(drop=True)

    trials = ds.view("trials", assert_fresh=False, flag_policy=None).copy()
    trials["iti"] = np.round(trials["iti_s"] * 1000.0)
    legacy_df = _legacy_binned(
        trials[trials["condition"] == "none"],
        metric_col="lose_switch",
        bin_edges=_legacy_make_iti_bins(
            float(_ITI_PARAMS_LIN["bin_start_ms"]),
            float(_ITI_PARAMS_LIN["bin_step_ms"]),
            float(_ITI_PARAMS_LIN["bin_end_ms"]),
        ),
        min_trials=int(_ITI_PARAMS_LIN["min_trials_per_bin"]),
        hierarchical=False,
    ).reset_index(drop=True)

    # argus_df has an extra `condition` column up front.
    for col in ("bin_idx", "right_edge_ms", "x", "mean", "sem", "count", "n_total"):
        np.testing.assert_allclose(
            argus_df[col].to_numpy(dtype=float),
            legacy_df[col].to_numpy(dtype=float),
            atol=1e-12, rtol=0,
            err_msg=f"column {col!r} drifted from legacy",
        )


def test_binned_empty_selection_emits_empty_placeholder(tmp_path: Path) -> None:
    ds = _make_synth_dataset(tmp_path)
    empty_sel = Selection(
        kind="trial",
        ids=np.array([], dtype=object),
        label="empty",
        _dataset=ds,
    )
    run = ds.begin_run(name="binned_empty", parameters={})
    with pytest.warns(UserWarning, match="no trial_ids"):
        out = compute_condition_iti_binned(
            ds, empty_sel, run=run,
            metric="lose_switch",
            condition="none",
            iti_params=_ITI_PARAMS_LIN,
        )
    run.finish()
    df = pd.read_parquet(out)
    assert df.empty
    assert list(df.columns) == [
        "condition", "bin_idx", "right_edge_ms", "x",
        "mean", "sem", "count", "n_total",
    ]


def test_binned_unknown_condition_emits_empty(tmp_path: Path) -> None:
    ds = _make_synth_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="binned_unknown_cond", parameters={})
    with pytest.warns(UserWarning, match="no trials in selection have condition"):
        out = compute_condition_iti_binned(
            ds, sel, run=run,
            metric="lose_switch",
            condition="nonexistent_condition",
            iti_params=_ITI_PARAMS_LIN,
        )
    run.finish()
    df = pd.read_parquet(out)
    assert df.empty


def test_binned_missing_metric_raises(tmp_path: Path) -> None:
    ds = _make_synth_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="binned_missing", parameters={})
    with pytest.raises(ValueError, match="no 'nope' column"):
        compute_condition_iti_binned(
            ds, sel, run=run,
            metric="nope",
            condition="none",
            iti_params=_ITI_PARAMS_LIN,
        )


def test_binned_missing_iti_param_raises(tmp_path: Path) -> None:
    ds = _make_synth_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="binned_missing_param", parameters={})
    bad = dict(_ITI_PARAMS_LIN)
    bad.pop("bin_step_ms")
    with pytest.raises(KeyError, match="bin_step_ms"):
        compute_condition_iti_binned(
            ds, sel, run=run,
            metric="lose_switch",
            condition="none",
            iti_params=bad,
        )


def test_binned_wrong_selection_kind_raises(tmp_path: Path) -> None:
    ds = _make_synth_dataset(tmp_path)
    run = ds.begin_run(name="binned_kind", parameters={})
    animal_sel = Selection(
        kind="animal", ids=np.array(["A"]), label="animals", _dataset=ds,
    )
    with pytest.raises(ValueError, match="kind='trial'"):
        compute_condition_iti_binned(
            ds, animal_sel, run=run,
            metric="lose_switch",
            condition="none",
            iti_params=_ITI_PARAMS_LIN,
        )


def test_binned_manifest_records_parameters(tmp_path: Path) -> None:
    ds = _make_synth_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="binned_manifest", parameters={})
    compute_condition_iti_binned(
        ds, sel, run=run,
        metric="lose_switch",
        condition="clon",
        iti_params=_ITI_PARAMS_LIN,
    )
    run.finish()
    manifest_path = (
        tmp_path / "draft_artifacts" / run.run_id / "MANIFEST.json"
    )
    body = json.loads(manifest_path.read_text())
    entries = body["saved_tables"]
    assert len(entries) == 1
    e = entries[0]
    assert e["function_id"] == "compute_condition_iti_binned"
    assert e["parameters"]["metric"] == "lose_switch"
    assert e["parameters"]["condition"] == "clon"
    assert e["parameters"]["iti_params"]["bin_step_ms"] == 1000


# ===========================================================================
# compute_condition_iti_regression
# ===========================================================================


def test_regression_default_rel_path(tmp_path: Path) -> None:
    ds = _make_synth_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="reg_default", parameters={})
    out = compute_condition_iti_regression(
        ds, sel, run=run,
        metric="lose_switch",
        conditions=("none", "clon"),
        iti_params=_ITI_PARAMS_LIN,
    )
    run.finish()
    assert out.name == "condition_iti_regression__lose_switch.parquet"
    assert out.exists()


def test_regression_columns_and_row_order(tmp_path: Path) -> None:
    """One row per condition, in the order *conditions* was passed."""
    ds = _make_synth_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="reg_cols", parameters={})
    out = compute_condition_iti_regression(
        ds, sel, run=run,
        metric="lose_switch",
        conditions=("clon", "none"),
        iti_params=_ITI_PARAMS_LIN,
    )
    run.finish()
    df = pd.read_parquet(out)
    assert list(df.columns) == [
        "condition", "slope", "intercept", "r2", "r2_adj", "n_bins",
    ]
    assert df["condition"].tolist() == ["clon", "none"]


def test_regression_math_parity_vs_legacy(tmp_path: Path) -> None:
    """Per-condition slope/intercept/r2 must match a direct legacy call."""
    from mp_analysis.iti_analysis._binning import (
        iti_binned_summary as _legacy_binned,
        make_iti_bins as _legacy_make_iti_bins,
    )
    from mp_analysis.iti_analysis._regression import (
        iti_regression as _legacy_reg,
    )

    ds = _make_synth_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="reg_parity", parameters={})
    out = compute_condition_iti_regression(
        ds, sel, run=run,
        metric="lose_switch",
        conditions=("none", "clon"),
        iti_params=_ITI_PARAMS_LIN,
    )
    run.finish()
    argus_df = pd.read_parquet(out)

    trials = ds.view("trials", assert_fresh=False, flag_policy=None).copy()
    trials["iti"] = np.round(trials["iti_s"] * 1000.0)
    bin_edges = _legacy_make_iti_bins(
        float(_ITI_PARAMS_LIN["bin_start_ms"]),
        float(_ITI_PARAMS_LIN["bin_step_ms"]),
        float(_ITI_PARAMS_LIN["bin_end_ms"]),
    )

    for cond in ("none", "clon"):
        binned = _legacy_binned(
            trials[trials["condition"] == cond],
            metric_col="lose_switch",
            bin_edges=bin_edges,
            min_trials=int(_ITI_PARAMS_LIN["min_trials_per_bin"]),
            hierarchical=False,
        )
        legacy_reg = _legacy_reg(
            binned,
            poly_order=int(_ITI_PARAMS_LIN["poly_order"]),
            max_time_ms=float(_ITI_PARAMS_LIN["regression_max_time_ms"]),
            # ARGUS wrapper mirrors legacy run_iti_analysis convention:
            # poly_order > 0 → weighted fitnlm (Matlab logITIvsParam_v2.m:179).
            weighted=int(_ITI_PARAMS_LIN["poly_order"]) > 0,
        )
        row = argus_df[argus_df["condition"] == cond].iloc[0]
        # poly_order=1 → coef = [slope, intercept] (numpy polyfit, highest first).
        legacy_slope = float(legacy_reg["coef"][0])
        legacy_intercept = float(legacy_reg["coef"][-1])
        np.testing.assert_allclose(
            float(row["slope"]), legacy_slope, atol=1e-12, rtol=0,
            err_msg=f"slope drift for condition={cond!r}",
        )
        np.testing.assert_allclose(
            float(row["intercept"]), legacy_intercept, atol=1e-12, rtol=0,
            err_msg=f"intercept drift for condition={cond!r}",
        )
        np.testing.assert_allclose(
            float(row["r2"]), float(legacy_reg["r2"]), atol=1e-12, rtol=0,
        )
        np.testing.assert_allclose(
            float(row["r2_adj"]), float(legacy_reg["r2_adj"]), atol=1e-12, rtol=0,
        )
        assert int(row["n_bins"]) == int(legacy_reg["n_bins"])


def test_regression_unknown_condition_yields_nan_row(tmp_path: Path) -> None:
    ds = _make_synth_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="reg_unknown", parameters={})
    out = compute_condition_iti_regression(
        ds, sel, run=run,
        metric="lose_switch",
        conditions=("none", "ghost"),
        iti_params=_ITI_PARAMS_LIN,
    )
    run.finish()
    df = pd.read_parquet(out)
    ghost = df[df["condition"] == "ghost"].iloc[0]
    assert np.isnan(ghost["slope"])
    assert np.isnan(ghost["intercept"])
    assert int(ghost["n_bins"]) == 0


def test_regression_missing_iti_param_raises(tmp_path: Path) -> None:
    ds = _make_synth_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="reg_missing", parameters={})
    bad = dict(_ITI_PARAMS_LIN)
    bad.pop("poly_order")
    with pytest.raises(KeyError, match="poly_order"):
        compute_condition_iti_regression(
            ds, sel, run=run,
            metric="lose_switch",
            conditions=("none",),
            iti_params=bad,
        )


def test_regression_empty_conditions_raises(tmp_path: Path) -> None:
    ds = _make_synth_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="reg_empty_conds", parameters={})
    with pytest.raises(TypeError, match="non-empty list or tuple"):
        compute_condition_iti_regression(
            ds, sel, run=run,
            metric="lose_switch",
            conditions=(),
            iti_params=_ITI_PARAMS_LIN,
        )


def test_regression_manifest_records_parameters(tmp_path: Path) -> None:
    ds = _make_synth_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="reg_manifest", parameters={})
    compute_condition_iti_regression(
        ds, sel, run=run,
        metric="lose_switch",
        conditions=("none", "clon"),
        iti_params=_ITI_PARAMS_LIN,
    )
    run.finish()
    manifest_path = (
        tmp_path / "draft_artifacts" / run.run_id / "MANIFEST.json"
    )
    body = json.loads(manifest_path.read_text())
    entries = body["saved_tables"]
    assert len(entries) == 1
    e = entries[0]
    assert e["function_id"] == "compute_condition_iti_regression"
    assert e["parameters"]["metric"] == "lose_switch"
    assert e["parameters"]["conditions"] == ["none", "clon"]


def test_regression_with_binned_in_same_run_produces_two_manifest_entries(tmp_path: Path) -> None:
    """Both functions can share an AnalysisRun; manifest tracks both writes."""
    ds = _make_synth_dataset(tmp_path)
    sel = _trial_selection(ds)
    run = ds.begin_run(name="shared_run", parameters={})
    compute_condition_iti_binned(
        ds, sel, run=run,
        metric="lose_switch", condition="none",
        iti_params=_ITI_PARAMS_LIN,
    )
    compute_condition_iti_binned(
        ds, sel, run=run,
        metric="lose_switch", condition="clon",
        iti_params=_ITI_PARAMS_LIN,
    )
    compute_condition_iti_regression(
        ds, sel, run=run,
        metric="lose_switch", conditions=("none", "clon"),
        iti_params=_ITI_PARAMS_LIN,
    )
    run.finish()
    manifest_path = tmp_path / "draft_artifacts" / run.run_id / "MANIFEST.json"
    body = json.loads(manifest_path.read_text())
    assert len(body["saved_tables"]) == 3
    function_ids = [e["function_id"] for e in body["saved_tables"]]
    assert function_ids.count("compute_condition_iti_binned") == 2
    assert function_ids.count("compute_condition_iti_regression") == 1
