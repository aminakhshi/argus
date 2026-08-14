#!/usr/bin/env python3
"""Regenerate the validation reference file.

Run this after an INTENTIONAL algorithm change to update the frozen values:
    python tests/golden/make_validation_reference.py

The output is written to tests/golden/validation_reference.json.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

CATALOG_PATH = PROJECT_ROOT / "catalogs" / "clonidine_pilot.yaml"
DATA_DIR = PROJECT_ROOT / "data" / "raw" / "clonidine_pilot"
OUT_PATH = Path(__file__).resolve().parent / "validation_reference.json"


def main():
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

    if not DATA_DIR.exists():
        print(f"ERROR: Data directory not found: {DATA_DIR}")
        sys.exit(1)

    catalog = load_catalog(CATALOG_PATH)
    params = get_analysis_defaults(catalog)
    df = load_experiment(DATA_DIR, catalog)
    df = add_wsls(df, variant=params.get("wsls_variant", "all"))
    df = add_session_metrics(
        df,
        entropy_window=params.get("entropy_window", 4),
        wsls_variant=params.get("wsls_variant", "all"),
    )

    ref: dict[str, float | int] = {}

    # Data counts
    ref["n_trials"] = len(df)
    ref["n_sessions"] = int(df["session_id"].nunique())
    ref["n_animals"] = int(df["animal_id"].nunique())
    ref["n_trials_clon"] = int((df["condition"] == "clon").sum())
    ref["n_trials_none"] = int((df["condition"] == "none").sum())

    # Session-level metrics
    sess = df.drop_duplicates(subset=["session_id"])
    for metric in [
        "session_performance", "session_entropy",
        "session_prob_win_stay", "session_prob_lose_switch",
    ]:
        for cond in ["clon", "none"]:
            vals = sess[sess["condition"] == cond][metric].dropna()
            ref[f"{metric}_{cond}_mean"] = float(vals.mean())
            ref[f"{metric}_{cond}_sem"] = float(vals.sem())

    # ITI regression (pooled)
    for metric_name in ["lose_switch", "win_stay"]:
        iti_params = params["iti"][metric_name]
        analysis = run_iti_analysis(df, metric_name, iti_params)
        for cond, res in analysis.items():
            reg = res["regression"]
            ref[f"iti_{metric_name}_{cond}_r2"] = float(reg["r2"])
            ref[f"iti_{metric_name}_{cond}_n_bins"] = int(reg["n_bins"])
            for i, c in enumerate(reg["coef"]):
                ref[f"iti_{metric_name}_{cond}_coef_{i}"] = float(c)

    # AUC comparison
    iti_params_ls = params["iti"]["lose_switch"]
    auc_result = auc_comparison(
        df, "lose_switch", iti_params_ls, "none", "clon",
    )
    ref["auc_mean_pct_change"] = float(auc_result["mean_pct_change"])

    # ITI-mediated effect
    med = iti_mediated_effect(
        df, "lose_switch", iti_params_ls, "none", "clon",
    )
    ref["mediated_observed_t"] = float(med["observed_ttest"]["t_stat"])
    ref["mediated_observed_p"] = float(med["observed_ttest"]["p_value"])
    ref["mediated_predicted_t"] = float(med["predicted_ttest"]["t_stat"])
    ref["mediated_direct_t"] = float(med["direct_effect_ttest"]["t_stat"])

    # Cross-prediction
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
    ref["cross_predict_r2"] = float(xpred["r2"])
    ref["cross_predict_rmse"] = float(xpred["rmse"])

    # Trial-binned (first 3 bins)
    bin_size = params.get("trial_bin_size", 20)
    for metric in ["lose_switch", "win_stay"]:
        binned = compute_trial_bin_means(df, metric, bin_size=bin_size)
        for cond in ["clon", "none"]:
            cond_df = binned[binned["condition"] == cond].sort_values("trial_bin")
            for i, (_, row) in enumerate(cond_df.head(3).iterrows()):
                ref[f"trial_bin_{metric}_{cond}_bin{i+1}_mean"] = float(row["mean"])

    with open(OUT_PATH, "w") as f:
        json.dump(ref, f, indent=2)
        f.write("\n")

    print(f"Wrote {len(ref)} reference values to {OUT_PATH}")


if __name__ == "__main__":
    main()
