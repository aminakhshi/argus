"""End-to-end validation: full pipeline output pinned to frozen reference values.

Runs the complete analysis pipeline on clonidine_pilot and asserts every key
number matches the frozen reference in ``tests/golden/validation_reference.json``.

This catches regressions that unit tests might miss — e.g., a change in
load_experiment() that subtly shifts ITI values, which flows through to
different regression coefficients, AUC, and cross-prediction.

Regenerate reference after an intentional algorithm change:
    python tests/golden/make_validation_reference.py

Run:
    pytest tests/test_validation_reference.py -v
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
CATALOG_PATH = PROJECT_ROOT / "catalogs" / "clonidine_pilot.yaml"
DATA_DIR = PROJECT_ROOT / "data" / "raw" / "clonidine_pilot"
REF_PATH = Path(__file__).resolve().parent / "golden" / "validation_reference.json"

pytestmark = pytest.mark.skipif(
    not DATA_DIR.exists() or not REF_PATH.exists(),
    reason="Real experiment data or reference file not available",
)

# Tolerances
TIGHT = 1e-9   # counts, session metrics (exact computation)
MEDIUM = 1e-6  # regression coefficients, R² (floating-point accumulation)
LOOSE = 1e-4   # AUC, t-statistics (multi-step derived values)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def ref():
    """Load frozen reference values."""
    with open(REF_PATH) as f:
        return json.load(f)


@pytest.fixture(scope="module")
def pipeline():
    """Run full analysis pipeline, return all computed values."""
    from mp_analysis.catalog import get_analysis_defaults, load_catalog
    from mp_analysis.io import load_experiment
    from mp_analysis.iti_analysis import (
        iti_binned_summary,
        iti_regression,
        make_iti_bins,
        run_iti_analysis,
    )
    from mp_analysis.iti_analysis._comparison import (
        auc_comparison,
        iti_mediated_effect,
    )
    from mp_analysis.metrics import add_session_metrics, add_wsls, compute_trial_bin_means
    from mp_analysis.stats import cross_predict

    catalog = load_catalog(CATALOG_PATH)
    params = get_analysis_defaults(catalog)
    df = load_experiment(DATA_DIR, catalog)
    df = add_wsls(df, variant=params.get("wsls_variant", "all"))
    df = add_session_metrics(
        df,
        entropy_window=params.get("entropy_window", 4),
        wsls_variant=params.get("wsls_variant", "all"),
    )

    result = {}

    # --- Data counts ---
    result["n_trials"] = len(df)
    result["n_sessions"] = int(df["session_id"].nunique())
    result["n_animals"] = int(df["animal_id"].nunique())
    result["n_trials_clon"] = int((df["condition"] == "clon").sum())
    result["n_trials_none"] = int((df["condition"] == "none").sum())

    # --- Session-level metrics ---
    sess = df.drop_duplicates(subset=["session_id"])
    for metric in [
        "session_performance", "session_entropy",
        "session_prob_win_stay", "session_prob_lose_switch",
    ]:
        for cond in ["clon", "none"]:
            vals = sess[sess["condition"] == cond][metric].dropna()
            result[f"{metric}_{cond}_mean"] = float(vals.mean())
            result[f"{metric}_{cond}_sem"] = float(vals.sem())

    # --- ITI regression (pooled) ---
    for metric_name in ["lose_switch", "win_stay"]:
        iti_params = params["iti"][metric_name]
        analysis = run_iti_analysis(df, metric_name, iti_params)
        for cond, res in analysis.items():
            reg = res["regression"]
            result[f"iti_{metric_name}_{cond}_r2"] = float(reg["r2"])
            result[f"iti_{metric_name}_{cond}_n_bins"] = int(reg["n_bins"])
            for i, c in enumerate(reg["coef"]):
                result[f"iti_{metric_name}_{cond}_coef_{i}"] = float(c)

    # --- AUC comparison ---
    iti_params_ls = params["iti"]["lose_switch"]
    auc_result = auc_comparison(
        df, "lose_switch", iti_params_ls, "none", "clon",
    )
    result["auc_mean_pct_change"] = float(auc_result["mean_pct_change"])

    # --- ITI-mediated effect ---
    med = iti_mediated_effect(
        df, "lose_switch", iti_params_ls, "none", "clon",
    )
    result["mediated_observed_t"] = float(med["observed_ttest"]["t_stat"])
    result["mediated_observed_p"] = float(med["observed_ttest"]["p_value"])
    result["mediated_predicted_t"] = float(med["predicted_ttest"]["t_stat"])
    result["mediated_direct_t"] = float(med["direct_effect_ttest"]["t_stat"])

    # --- Cross-prediction ---
    bin_edges = make_iti_bins(
        iti_params_ls["bin_start_ms"],
        iti_params_ls["bin_step_ms"],
        iti_params_ls["bin_end_ms"],
    )
    min_trials = int(iti_params_ls["min_trials_per_bin"])
    max_time_ms = float(iti_params_ls.get("regression_max_time_ms", 11000))
    x_max = np.log10(max_time_ms / 1000)

    base_loss = df[(df["condition"] == "none") & df["lose_switch"].notna()]
    base_binned = iti_binned_summary(
        base_loss, "lose_switch", bin_edges,
        min_trials=min_trials, hierarchical=False, filter_nan_metric=False,
    )
    base_reg = iti_regression(base_binned, poly_order=0, max_time_ms=max_time_ms)

    clon_loss = df[(df["condition"] == "clon") & df["lose_switch"].notna()]
    clon_binned = iti_binned_summary(
        clon_loss, "lose_switch", bin_edges,
        min_trials=min_trials, hierarchical=False, filter_nan_metric=False,
    )
    clon_ok = clon_binned[(clon_binned["x"] > 0) & (clon_binned["x"] < x_max)]
    xpred = cross_predict(
        base_reg["coef"], clon_ok["x"].values, clon_ok["mean"].values,
    )
    result["cross_predict_r2"] = float(xpred["r2"])
    result["cross_predict_rmse"] = float(xpred["rmse"])

    # --- Trial-binned (first 3 bins) ---
    bin_size = params.get("trial_bin_size", 20)
    for metric in ["lose_switch", "win_stay"]:
        binned = compute_trial_bin_means(df, metric, bin_size=bin_size)
        for cond in ["clon", "none"]:
            cond_df = binned[binned["condition"] == cond].sort_values("trial_bin")
            for i, (_, row) in enumerate(cond_df.head(3).iterrows()):
                result[f"trial_bin_{metric}_{cond}_bin{i+1}_mean"] = float(row["mean"])

    return result


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestDataCounts:
    """Pipeline loads the expected number of trials/sessions/animals."""

    @pytest.mark.parametrize("key", [
        "n_trials", "n_sessions", "n_animals",
        "n_trials_clon", "n_trials_none",
    ])
    def test_count(self, pipeline, ref, key):
        assert pipeline[key] == ref[key], f"{key}: {pipeline[key]} != {ref[key]}"


class TestSessionMetrics:
    """Session-level metrics match frozen reference."""

    @pytest.mark.parametrize("metric", [
        "session_performance", "session_entropy",
        "session_prob_win_stay", "session_prob_lose_switch",
    ])
    @pytest.mark.parametrize("cond", ["clon", "none"])
    def test_mean(self, pipeline, ref, metric, cond):
        key = f"{metric}_{cond}_mean"
        assert pipeline[key] == pytest.approx(ref[key], abs=TIGHT), key

    @pytest.mark.parametrize("metric", [
        "session_performance", "session_entropy",
        "session_prob_win_stay", "session_prob_lose_switch",
    ])
    @pytest.mark.parametrize("cond", ["clon", "none"])
    def test_sem(self, pipeline, ref, metric, cond):
        key = f"{metric}_{cond}_sem"
        assert pipeline[key] == pytest.approx(ref[key], abs=TIGHT), key


class TestITIRegression:
    """Pooled ITI regression coefficients and R² match reference."""

    @pytest.mark.parametrize("metric", ["lose_switch", "win_stay"])
    @pytest.mark.parametrize("cond", ["clon", "none"])
    def test_r2(self, pipeline, ref, metric, cond):
        key = f"iti_{metric}_{cond}_r2"
        if key in ref:
            assert pipeline[key] == pytest.approx(ref[key], abs=MEDIUM), key

    @pytest.mark.parametrize("metric", ["lose_switch", "win_stay"])
    @pytest.mark.parametrize("cond", ["clon", "none"])
    def test_n_bins(self, pipeline, ref, metric, cond):
        key = f"iti_{metric}_{cond}_n_bins"
        if key in ref:
            assert pipeline[key] == ref[key], key

    @pytest.mark.parametrize("metric", ["lose_switch", "win_stay"])
    @pytest.mark.parametrize("cond", ["clon", "none"])
    def test_coefficients(self, pipeline, ref, metric, cond):
        i = 0
        while True:
            key = f"iti_{metric}_{cond}_coef_{i}"
            if key not in ref:
                break
            assert pipeline[key] == pytest.approx(ref[key], abs=MEDIUM), key
            i += 1
        assert i > 0, f"No coefficients found for {metric}/{cond}"


class TestAUCAndMediatedEffect:
    """AUC comparison and ITI-mediated effect match reference."""

    def test_auc_pct_change(self, pipeline, ref):
        assert pipeline["auc_mean_pct_change"] == pytest.approx(
            ref["auc_mean_pct_change"], abs=LOOSE,
        )

    @pytest.mark.parametrize("key", [
        "mediated_observed_t", "mediated_observed_p",
        "mediated_predicted_t", "mediated_direct_t",
    ])
    def test_mediated_effect(self, pipeline, ref, key):
        assert pipeline[key] == pytest.approx(ref[key], abs=LOOSE), key


class TestCrossPrediction:
    """Cross-prediction R² and RMSE match reference."""

    def test_r2(self, pipeline, ref):
        assert pipeline["cross_predict_r2"] == pytest.approx(
            ref["cross_predict_r2"], abs=MEDIUM,
        )

    def test_rmse(self, pipeline, ref):
        assert pipeline["cross_predict_rmse"] == pytest.approx(
            ref["cross_predict_rmse"], abs=MEDIUM,
        )


class TestTrialBinnedMeans:
    """First 3 trial-binned means match reference."""

    @pytest.mark.parametrize("metric", ["lose_switch", "win_stay"])
    @pytest.mark.parametrize("cond", ["clon", "none"])
    @pytest.mark.parametrize("bin_num", [1, 2, 3])
    def test_bin_mean(self, pipeline, ref, metric, cond, bin_num):
        key = f"trial_bin_{metric}_{cond}_bin{bin_num}_mean"
        assert pipeline[key] == pytest.approx(ref[key], abs=TIGHT), key
