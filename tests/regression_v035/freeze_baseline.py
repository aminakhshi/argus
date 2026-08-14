"""
freeze_baseline.py — Stage 0 of the ARGUS v0.35 migration.

Runs each of the 5 representative analyses on the current codebase and
freezes the result as Parquet + JSON + (optional) PNG under
tests/regression_v035/_baselines/.

Read tests/regression_v035/README.md before touching this.

Usage:
    python tests/regression_v035/freeze_baseline.py B1           # one baseline
    python tests/regression_v035/freeze_baseline.py --all        # all five
    python tests/regression_v035/freeze_baseline.py B3 --force   # overwrite

This file is **partially scaffolded**. The framework (CLI, output writing,
hashing, env capture) is done. The analysis-specific bodies of B1-B5 each
have a TODO block where you fill in the actual call into mp_analysis /
photometry_analysis. Each TODO points at the exact functions to use,
based on the existing scripts in scripts/.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import importlib.metadata as ilm
import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np
import pandas as pd

# ─────────────────────────────────────────────────────────────────────────────
# Paths
# ─────────────────────────────────────────────────────────────────────────────
HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parent.parent
BASELINES_DIR = HERE / "_baselines"
BASELINES_DIR.mkdir(exist_ok=True)

# Determinism. Always set seeds before any baseline runs.
SEED = 0


# ─────────────────────────────────────────────────────────────────────────────
# Baseline registry
# ─────────────────────────────────────────────────────────────────────────────
@dataclass
class Baseline:
    id: str
    name: str
    runner: Callable[[], "BaselineResult"]
    has_figure: bool = False


@dataclass
class BaselineResult:
    """What every baseline returns. Validated before being written to disk."""
    # The headline DataFrame(s). Use a dict if you have several pieces.
    # Keys become Parquet filenames inside the baseline directory.
    tables: dict[str, pd.DataFrame]
    # Human-readable scalar summaries. End up in meta.json.key_statistics.
    key_statistics: dict[str, float | int | str]
    # Optional: a matplotlib Figure if the baseline has a canonical figure.
    figure: object | None = None  # matplotlib.figure.Figure
    # Source provenance — record what data and catalog this baseline was run on.
    source_catalog: str = ""
    source_data_dir: str = ""


# ─────────────────────────────────────────────────────────────────────────────
# B1 — Clonidine lose-switch ITI mediation
# ─────────────────────────────────────────────────────────────────────────────
def run_B1_clonidine_iti_mediation() -> BaselineResult:
    """
    Freezes the clonidine ITI mediation result — the core behavioral
    finding the project was built around.

    What this captures:
      - subject-level AUC of the lose-switch vs log-ITI curve, per condition
      - the percent-AUC change baseline -> clonidine, per subject
      - the one-sample t-test against zero on the percent change
      - (optional) the predicted-vs-observed mediation decomposition

    Reference for the call sequence: scripts/_legacy/clonidine_pilot_analysis.py
    plus mp_analysis.iti_analysis.auc_comparison and
    mp_analysis.iti_analysis.iti_mediated_effect.
    """
    np.random.seed(SEED)

    from mp_analysis.catalog import load_catalog, get_analysis_defaults
    from mp_analysis.io import load_experiment
    from mp_analysis.metrics import add_wsls
    from mp_analysis.iti_analysis import (
        auc_comparison,
        iti_mediated_effect,
        run_iti_analysis,
    )

    catalog = load_catalog(PROJECT_ROOT / "catalogs/clonidine_pilot.yaml")
    params = get_analysis_defaults(catalog)
    df = load_experiment(PROJECT_ROOT / "data/raw/clonidine_pilot", catalog)
    df = add_wsls(df, variant=params["wsls_variant"])

    iti_params = params["iti"]["lose_switch"]
    # Condition labels match catalog keys (catalogs/clonidine_pilot.yaml).
    auc_result = auc_comparison(
        df, "lose_switch", iti_params,
        baseline_condition="none",
        treatment_condition="clon",
    )
    mediation = iti_mediated_effect(
        df, "lose_switch", iti_params,
        baseline_condition="none",
        treatment_condition="clon",
    )

    # Condition-level ITI regression — same call path that plot_iti_full
    # uses for Figure 2 in scripts/_legacy/clonidine_pilot_analysis.py. Pooling
    # across animals clears the per-bin trial threshold and produces
    # high-precision drift detectors on the actual scientific finding.
    condition_results = run_iti_analysis(df, "lose_switch", iti_params)

    binned_frames = []
    regression_rows = []
    for cond_label in ("none", "clon"):
        r = condition_results[cond_label]
        bdf = r["binned"].copy()
        bdf.insert(0, "condition", cond_label)
        binned_frames.append(bdf)
        # poly_order=1 → coef is [slope, intercept] (numpy convention,
        # highest-power first).
        coef = r["regression"]["coef"]
        regression_rows.append({
            "condition": cond_label,
            "slope": float(coef[0]),
            "intercept": float(coef[1]),
            "r2": float(r["regression"]["r2"]),
            "r2_adj": float(r["regression"]["r2_adj"]),
            "n_bins": int(r["regression"]["n_bins"]),
        })
    condition_iti_binned = pd.concat(binned_frames, ignore_index=True)
    condition_iti_regression = pd.DataFrame(regression_rows)

    none_reg = condition_results["none"]["regression"]
    clon_reg = condition_results["clon"]["regression"]

    return BaselineResult(
        tables={
            "subject_auc": auc_result["subject_auc"],
            # reset_index() lifts animal_id out of the Series index into a
            # column so it survives the framework's `to_parquet(index=False)`.
            "pct_change": auc_result["pct_change"].reset_index(),
            "mediation_subject_data": mediation["subject_data"],
            "condition_iti_binned": condition_iti_binned,
            "condition_iti_regression": condition_iti_regression,
        },
        key_statistics={
            "n_trials": int(len(df)),
            "n_sessions": int(df["session_id"].nunique()),
            "n_animals": int(df["animal_id"].nunique()),
            "auc_ttest_t": float(auc_result["ttest"]["t_stat"]),
            "auc_ttest_p": float(auc_result["ttest"]["p_value"]),
            "auc_mean_pct_change": float(auc_result["mean_pct_change"]),
            "mediation_observed_t": float(mediation["observed_ttest"]["t_stat"]),
            "mediation_observed_p": float(mediation["observed_ttest"]["p_value"]),
            "mediation_direct_effect_t": float(mediation["direct_effect_ttest"]["t_stat"]),
            "mediation_direct_effect_p": float(mediation["direct_effect_ttest"]["p_value"]),
            "condition_none_slope":     float(none_reg["coef"][0]),
            "condition_none_intercept": float(none_reg["coef"][1]),
            "condition_none_r2":        float(none_reg["r2"]),
            "condition_none_n_bins":    int(none_reg["n_bins"]),
            "condition_clon_slope":     float(clon_reg["coef"][0]),
            "condition_clon_intercept": float(clon_reg["coef"][1]),
            "condition_clon_r2":        float(clon_reg["r2"]),
            "condition_clon_n_bins":    int(clon_reg["n_bins"]),
        },
        source_catalog="catalogs/clonidine_pilot.yaml",
        source_data_dir="data/raw/clonidine_pilot",
    )


# ─────────────────────────────────────────────────────────────────────────────
# B2 — Clonidine trial-binned WSLS by condition
# ─────────────────────────────────────────────────────────────────────────────
def run_B2_clonidine_trial_binned_wsls() -> BaselineResult:
    """
    Freezes the simplest hierarchical aggregate: per-condition mean of
    win_stay across 20-trial bins, with hierarchical averaging
    trial -> session -> animal.

    Pass 7 (2026-05-13): this runner sources trials from
    ``ds.view('trials', flag_policy='default_view_v1')`` per ADR-018(B),
    so the warmup, no-response, and low-trial-count exclusions are
    resolved through the canonical ``entity_flags`` policy at view-load
    time — not via inline filters in the runner. The catalog-active
    animal filter is still applied explicitly here because animal-scope
    is an experiment-membership concept, not a ``flag_type='exclude'``
    concept (animals from other catalogs may share the dataset root).

    Re-freeze rationale (Pass 6 journal, 2026-05-13): the previous
    baseline was frozen against ``load_experiment`` pre-ADR-026/-028/-029.
    The new canonical pipeline produces materially different numbers in
    the ``clon`` condition because ADR-026 merges P3319's same-day double
    into one session — adding trials to P3319's bins that legacy split
    across two "sessions". The ``none`` condition is essentially
    unchanged. See docs/dev/migration_horizon1/ARGUS_v0.35_PROGRESS.md journal entry for the
    cell-by-cell diff.
    """
    np.random.seed(SEED)

    from mp_analysis.catalog import load_catalog, get_analysis_defaults
    from mp_analysis.metrics import add_wsls, compute_trial_bin_means
    from argus.dataset import Dataset

    catalog = load_catalog(PROJECT_ROOT / "catalogs/clonidine_pilot.yaml")
    params = get_analysis_defaults(catalog)

    ds = Dataset(PROJECT_ROOT / "data")
    # ADR-018(B): policy-resolved view; warmup / no-response / low-trial-
    # count trials are dropped via entity_flags + default_view_v1.
    df = ds.view("trials", assert_fresh=False, flag_policy="default_view_v1")

    # Restrict to catalog-active animals (the shared dataset root also holds
    # the photometry catalog; that's a separate experiment). Catalog's
    # animals live under groups.* — read directly from the catalog dict.
    enrolled = sorted({
        a for g in catalog["groups"].values() for a in g.get("animals", [])
    })
    df = df[df["animal_id"].isin(enrolled)].copy()

    # Map trials-view columns to what mp_analysis.metrics expects.
    df["well_id"] = df["choice"]
    df["error_flg"] = (~df["reward_delivered"].astype(bool)).astype(int)
    df["trial_number"] = df["trial_number_in_session"]

    df = add_wsls(df, variant=params["wsls_variant"])

    # Catalog-driven filters for trial-binned analysis. max_trial_in_session
    # is a script-level filter for trial-binned plots only, matching Matlab.
    # Drop NaN-condition rows (excluded sessions per catalog).
    df_cond = df[df["condition"].notna()].copy()
    max_trial = int(params["max_trial_in_session"])
    bin_size = int(params["trial_bin_size"])
    df_trial = df_cond[df_cond["trial_number"] < max_trial].copy()

    binned = compute_trial_bin_means(
        df_trial, metric_col="win_stay", bin_size=bin_size,
        group_cols=["condition", "trial_bin"],
    )

    def _bin_mean(cond: str, trial_bin: int) -> float:
        rows = binned.query("condition == @cond and trial_bin == @trial_bin")
        return float(rows["mean"].iloc[0]) if len(rows) else float("nan")

    last_bin = int(binned["trial_bin"].max())

    return BaselineResult(
        tables={"binned_win_stay": binned},
        key_statistics={
            "n_trials": int(len(df_trial)),
            "n_sessions": int(df_trial["session_id"].nunique()),
            "n_animals": int(df_trial["animal_id"].nunique()),
            "n_bins": int(binned["trial_bin"].nunique()),
            "bin_size": bin_size,
            "max_trial_in_session_filter": max_trial,
            "last_bin": last_bin,
            "first_bin_mean_none": _bin_mean("none", 1),
            "first_bin_mean_clon": _bin_mean("clon", 1),
            "last_bin_mean_none":  _bin_mean("none", last_bin),
            "last_bin_mean_clon":  _bin_mean("clon", last_bin),
        },
        source_catalog="catalogs/clonidine_pilot.yaml",
        source_data_dir="data/raw/clonidine_pilot",
    )


# ─────────────────────────────────────────────────────────────────────────────
# B3 — Photometry reward-aligned PETH (one rat, one channel)
# ─────────────────────────────────────────────────────────────────────────────
def run_B3_photometry_peth() -> BaselineResult:
    """
    Freezes a tone-aligned PETH for ONE animal in the photometry pilot,
    on the catalog's default channel (green). This is the canonical
    photometry figure — extract_epochs -> concat_epochs -> group_mean.

    The event is the catalog's ``default_event`` (``tone_on_s``) — start of
    trial, fires on every trial with no NaN. The catalog's research question
    (win vs loss dopamine) is for downstream analyses; B3's purpose is a
    smoke test of the epoch-extraction + hierarchical-averaging pipeline.

    Chosen animal: P7763 — has both a medium-hallway (10 kHz digital,
    2026-03-20) and a long-hallway (100 Hz digital, 2026-03-21) session,
    which exercises both alignment regimes inside ``load_session``.

    Reference: scripts/_legacy/setup_photometry_data.py for path conventions,
    photometry_analysis.io.load_session, .epochs.extract_epochs, .epochs.group_mean
    """
    np.random.seed(SEED)

    # The legacy photometry_sessions/ extracted store was retired (2026-06-22).
    # B3's frozen goldens (peth.parquet / epoch_summary.parquet) stay committed;
    # the ARGUS-path coverage that reproduces them lives in test_argus_parity.py
    # (test_B3_* vs the committed goldens). Raising FileNotFoundError makes the
    # test_baselines re-run skip cleanly instead of erroring.
    _legacy = PROJECT_ROOT / "data" / "photometry_sessions"
    if not _legacy.is_dir():
        raise FileNotFoundError(
            f"legacy photometry_sessions/ store retired; cannot regenerate B3 "
            f"from it ({_legacy} absent). ARGUS-path coverage: test_argus_parity.py."
        )

    from photometry_analysis.io import load_experiment
    from photometry_analysis.epochs import (
        extract_epochs, concat_epochs, group_mean, epoch_summary,
    )
    from photometry_analysis.catalog import (
        load_photometry_catalog, get_analysis_defaults,
        get_preprocessing_params, get_data_paths,
    )
    from photometry_analysis.viz import plot_peth_with_waterfall

    catalog = load_photometry_catalog(
        PROJECT_ROOT / "catalogs/photometry_mp_pilot.yaml"
    )
    defaults = get_analysis_defaults(catalog)
    preproc = get_preprocessing_params(catalog)
    paths = get_data_paths(catalog)

    # P7763 has both a medium-hallway (2026-03-20, 10 kHz digital) and a
    # long-hallway (2026-03-21, 100 Hz digital) session — exercises both
    # alignment paths in load_session.
    sessions = [
        s for s in load_experiment(PROJECT_ROOT / paths["sessions_path"])
        if s.metadata["animal_id"] == "P7763"
    ]

    # On-demand preprocessing per the photometry-code-generation rule:
    # session files in sessions_path are extracted-only; preprocessing is
    # applied here using the catalog's analysis.preprocessing block.
    for s in sessions:
        if not s.has_baked_signals():
            s.signals = s.get_signals(preproc["method"])

    # Catalog-driven event/channel/window. Note: the function docstring
    # mentions "reward-aligned" but the catalog's default_event is
    # tone_on_s (start of trial) — using the catalog. Tone-on is the
    # cleanest event to align to (fires on every trial, no NaN), and
    # B3's purpose is a smoke test of extract_epochs -> concat_epochs ->
    # group_mean, not the win/loss split (that's a downstream analysis).
    epochs_per_session = [
        extract_epochs(
            s,
            event=defaults["default_event"],
            channel=defaults["default_channel"],
            window=tuple(defaults["peth_window"]),
            baseline=tuple(defaults["baseline_window"]),
        )
        for s in sessions
    ]
    combined = concat_epochs(epochs_per_session)

    # Hierarchical averaging: trial -> session, SEM across sessions.
    gm = group_mean(combined, group_col="session_id")

    peth_df = pd.DataFrame({
        "time_s": gm["time"],
        "mean":   gm["mean"],
        "sem":    gm["sem"],
    })

    # Curated per-trial summary: the four derived photometry metrics plus
    # ID columns. Avoids freezing the ~125 cols of trial_info (mostly
    # task-config constants and object-dtype columns with NaN that don't
    # round-trip cleanly under (a == e).all() comparison).
    es_curated = epoch_summary(combined)[
        ["trial_number", "animal_id", "session_id",
         "peak_amplitude", "peak_latency", "mean_in_window", "auc"]
    ].reset_index(drop=True)

    # Baseline-window mean of the PETH curve. Since extract_epochs
    # baseline-normalizes each epoch over this window, this should be
    # numerically zero to machine precision — drift here means baseline
    # normalization is broken.
    t_lo, t_hi = defaults["baseline_window"]
    baseline_mask = (gm["time"] >= t_lo) & (gm["time"] <= t_hi)
    baseline_window_mean_signal = float(gm["mean"][baseline_mask].mean())

    peak_idx = int(gm["mean"].argmax())

    fig = plot_peth_with_waterfall(
        combined,
        sort_by=defaults.get("waterfall_sort", "trial_order"),
        title="B3 — P7763 tone-aligned green PETH (catalog defaults)",
    )

    return BaselineResult(
        tables={
            "peth": peth_df,
            "epoch_summary": es_curated,
        },
        key_statistics={
            "n_trials":      int(combined.epochs.shape[0]),
            "n_sessions":    int(len(sessions)),
            "n_timepoints":  int(len(gm["time"])),
            "event":         str(defaults["default_event"]),
            "channel":       str(defaults["default_channel"]),
            "preprocessing_method": str(preproc["method"]),
            "peak_mean":     float(gm["mean"][peak_idx]),
            "peak_time_s":   float(gm["time"][peak_idx]),
            "baseline_window_mean_signal": baseline_window_mean_signal,
            "mean_peak_amplitude": float(es_curated["peak_amplitude"].mean()),
        },
        figure=fig,
        source_catalog="catalogs/photometry_mp_pilot.yaml",
        source_data_dir="data/photometry_sessions",
    )


# ─────────────────────────────────────────────────────────────────────────────
# B4 — Photometry epoch summary metrics for one session
# ─────────────────────────────────────────────────────────────────────────────
def run_B4_photometry_epoch_summary() -> BaselineResult:
    """
    Freezes per-trial peak_amplitude, peak_latency, mean_in_window, AUC
    for one session. This is the smoke test for extract_epochs + epoch_summary —
    it catches changes in baseline normalization, time-axis alignment, and
    integration windows.

    Reference: photometry_analysis.epochs.epoch_summary
    """
    np.random.seed(SEED)

    # The legacy photometry_sessions/ extracted store was retired (2026-06-22).
    # B4's frozen golden (epoch_summary.parquet) stays committed; the ARGUS-path
    # coverage that reproduces it lives in test_argus_parity.py (test_B4_*).
    # Raising FileNotFoundError makes the test_baselines re-run skip cleanly.
    _legacy = PROJECT_ROOT / "data" / "photometry_sessions"
    if not _legacy.is_dir():
        raise FileNotFoundError(
            f"legacy photometry_sessions/ store retired; cannot regenerate B4 "
            f"from it ({_legacy} absent). ARGUS-path coverage: test_argus_parity.py."
        )

    from photometry_analysis.io import load_session
    from photometry_analysis.epochs import extract_epochs, epoch_summary
    from photometry_analysis.catalog import (
        load_photometry_catalog, get_analysis_defaults, get_preprocessing_params,
    )

    catalog = load_photometry_catalog(
        PROJECT_ROOT / "catalogs/photometry_mp_pilot.yaml"
    )
    defaults = get_analysis_defaults(catalog)
    preproc = get_preprocessing_params(catalog)

    # P7763 medium-hallway, 10 kHz digital — the only session of this kind in
    # the pilot. Exercises the min_edges=2 branch of detect_trial_events that
    # no 100 Hz session reaches, and isolates the per-session math from B3's
    # concat + group_mean pipeline (same animal, half the data).
    session_path = PROJECT_ROOT / "data/photometry_sessions/P7763_20260320.h5"
    session = load_session(session_path)
    if not session.has_baked_signals():
        session.signals = session.get_signals(preproc["method"])

    ed = extract_epochs(
        session,
        event=defaults["default_event"],
        channel=defaults["default_channel"],
        window=tuple(defaults["peth_window"]),
        baseline=tuple(defaults["baseline_window"]),
    )

    # Curated per-trial summary — same 7-col schema as B3.
    es_curated = epoch_summary(ed)[
        ["trial_number", "animal_id", "session_id",
         "peak_amplitude", "peak_latency", "mean_in_window", "auc"]
    ].reset_index(drop=True)

    # Sanity sentinel: trial-averaged signal in the baseline window. Since
    # extract_epochs baseline-normalizes each epoch over this window, this
    # should be numerically zero — drift means baseline normalization broke.
    mean_over_trials = ed.epochs.mean(axis=0)
    t_lo, t_hi = defaults["baseline_window"]
    baseline_mask = (ed.time >= t_lo) & (ed.time <= t_hi)
    baseline_window_mean_signal = float(mean_over_trials[baseline_mask].mean())

    return BaselineResult(
        tables={"epoch_summary": es_curated},
        key_statistics={
            "n_trials":             int(len(es_curated)),
            "n_timepoints":         int(len(ed.time)),
            "event":                str(defaults["default_event"]),
            "channel":              str(defaults["default_channel"]),
            "preprocessing_method": str(preproc["method"]),
            "session_filename":     session_path.name,
            "mean_peak_amplitude":  float(es_curated["peak_amplitude"].mean()),
            "std_peak_amplitude":   float(es_curated["peak_amplitude"].std()),
            "mean_peak_latency_s":  float(es_curated["peak_latency"].mean()),
            "mean_mean_in_window":  float(es_curated["mean_in_window"].mean()),
            "mean_auc":             float(es_curated["auc"].mean()),
            "baseline_window_mean_signal": baseline_window_mean_signal,
        },
        source_catalog="catalogs/photometry_mp_pilot.yaml",
        source_data_dir="data/photometry_sessions",
    )


# ─────────────────────────────────────────────────────────────────────────────
# B5 — Matlab cross-validation reference
# ─────────────────────────────────────────────────────────────────────────────
def run_B5_matlab_crossval() -> BaselineResult:
    """
    Freezes one of the existing Matlab cross-validation snapshots in a
    ARGUS-readable form. The Matlab values themselves were already frozen
    in tests/mp_analysis/test_matlab_crossval*.py — this baseline just
    re-exposes them so the ARGUS v0.35 migration has a single regression
    suite covering Matlab parity too.

    Pick the highest-value cross-val test (typically the WSLS-by-condition
    one, which exercises the most code paths) and copy its expected values
    here. Do NOT re-derive the values from Matlab; we trust the existing
    test suite.

    Reference: tests/mp_analysis/test_matlab_crossval_*.py
    """
    np.random.seed(SEED)

    from mp_analysis.catalog import load_catalog, get_analysis_defaults
    from mp_analysis.io import load_experiment
    from mp_analysis.metrics import add_wsls
    from mp_analysis.iti_analysis import iti_mediated_effect

    catalog = load_catalog(PROJECT_ROOT / "catalogs/clonidine_pilot.yaml")
    params = get_analysis_defaults(catalog)
    df = load_experiment(PROJECT_ROOT / "data/raw/clonidine_pilot", catalog)
    df = add_wsls(df, variant=params["wsls_variant"])

    # poly_order=0 to match Matlab's regress() (OLS), per the existing
    # test_crossval_new.py:378. The catalog default for lose_switch is
    # poly_order=1 (which is what B1 freezes); B5 specifically anchors the
    # poly_order=0 regime so the two baselines together pin two separate
    # regression code paths to the same data.
    iti_params = {**params["iti"]["lose_switch"], "poly_order": 0}

    py = iti_mediated_effect(
        df, "lose_switch", iti_params,
        baseline_condition="none", treatment_condition="clon",
    )["subject_data"].sort_values("animal_id").reset_index(drop=True)

    matlab_csv_path = PROJECT_ROOT / "tests/mp_analysis/matlab_output/iti_mediated_effect_ls.csv"
    ml = (
        pd.read_csv(matlab_csv_path)
          .rename(columns={"rat_id": "animal_id"})
          .sort_values("animal_id")
          .reset_index(drop=True)
    )

    metrics = ["baseline_observed", "treatment_observed",
               "treatment_predicted", "direct_effect"]
    comparison_rows = []
    for m in metrics:
        comparison_rows.append(pd.DataFrame({
            "animal_id": py["animal_id"].values,
            "metric":    m,
            "python":    py[m].values.astype(float),
            "matlab":    ml[m].values.astype(float),
            "abs_diff":  np.abs(py[m].values.astype(float) - ml[m].values.astype(float)),
        }))
    comparison = pd.concat(comparison_rows, ignore_index=True)

    finite_mask = np.isfinite(comparison["abs_diff"])
    finite_diffs = comparison.loc[finite_mask, "abs_diff"].values

    return BaselineResult(
        tables={
            "python_output":    py,
            "matlab_reference": ml,
            "comparison":       comparison,
        },
        key_statistics={
            "n_animals":              int(len(py)),
            "n_compared_diffs":       int(finite_mask.sum()),
            "max_abs_diff":           float(np.max(finite_diffs)),
            "mean_abs_diff":          float(np.mean(finite_diffs)),
            "tolerance_in_existing_test": 1e-6,
            "poly_order_used":        0,
            "poly_order_in_catalog":  int(params["iti"]["lose_switch"]["poly_order"]),
            "metric":                 "lose_switch",
            "baseline_condition":     "none",
            "treatment_condition":    "clon",
            "matlab_csv_filename":    matlab_csv_path.name,
        },
        source_catalog="tests/mp_analysis/matlab_output/iti_mediated_effect_ls.csv",
        source_data_dir="data/raw/clonidine_pilot",
    )


# ─────────────────────────────────────────────────────────────────────────────
# Registry
# ─────────────────────────────────────────────────────────────────────────────
BASELINES: dict[str, Baseline] = {
    "B1": Baseline("B1", "clonidine_iti_mediation",     run_B1_clonidine_iti_mediation,     has_figure=False),
    "B2": Baseline("B2", "clonidine_trial_binned_wsls", run_B2_clonidine_trial_binned_wsls, has_figure=False),
    "B3": Baseline("B3", "photometry_peth_one_rat",     run_B3_photometry_peth,             has_figure=True),
    "B4": Baseline("B4", "photometry_epoch_summary",    run_B4_photometry_epoch_summary,    has_figure=False),
    "B5": Baseline("B5", "matlab_crossval_reference",   run_B5_matlab_crossval,             has_figure=False),
}


# ─────────────────────────────────────────────────────────────────────────────
# Output framework — DO NOT MODIFY without a journal entry
# ─────────────────────────────────────────────────────────────────────────────
def _hash_file(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def _git_commit() -> str:
    try:
        return subprocess.check_output(
            ["git", "-C", str(PROJECT_ROOT), "rev-parse", "HEAD"],
            stderr=subprocess.DEVNULL,
        ).decode().strip()
    except Exception:
        return "unknown"


def _git_dirty() -> bool:
    try:
        out = subprocess.check_output(
            ["git", "-C", str(PROJECT_ROOT), "status", "--porcelain"],
            stderr=subprocess.DEVNULL,
        ).decode().strip()
        return bool(out)
    except Exception:
        return True  # assume dirty if we can't tell


def _package_versions() -> dict[str, str]:
    pkgs = ["argus", "numpy", "pandas", "scipy", "matplotlib", "h5py"]
    out = {}
    for p in pkgs:
        try:
            out[p] = ilm.version(p)
        except ilm.PackageNotFoundError:
            out[p] = "not_installed"
    return out


def _write_baseline(baseline: Baseline, result: BaselineResult, force: bool) -> Path:
    out_dir = BASELINES_DIR / f"{baseline.id}_{baseline.name}"
    if out_dir.exists() and not force:
        raise SystemExit(
            f"\nBaseline {baseline.id} already exists at {out_dir}.\n"
            "Pass --force to overwrite. ALSO: write a journal entry in "
            "docs/dev/migration_horizon1/ARGUS_v0.35_PROGRESS.md explaining why the baseline drifted.\n"
        )
    out_dir.mkdir(parents=True, exist_ok=True)

    # Write tables
    table_hashes = {}
    for table_name, df in result.tables.items():
        table_path = out_dir / f"{table_name}.parquet"
        df.to_parquet(table_path, index=False)
        table_hashes[table_name] = _hash_file(table_path)

    # Write figure if any
    figure_hash = None
    if result.figure is not None and baseline.has_figure:
        fig_path = out_dir / "figure.png"
        result.figure.savefig(fig_path, dpi=150, bbox_inches="tight")
        figure_hash = _hash_file(fig_path)

    # Write meta.json
    meta = {
        "baseline_id": baseline.id,
        "name": baseline.name,
        "frozen_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "source_catalog": result.source_catalog,
        "source_data_dir": result.source_data_dir,
        "package_versions": _package_versions(),
        "git_commit": _git_commit(),
        "git_dirty": _git_dirty(),
        "key_statistics": result.key_statistics,
        "table_sha256": table_hashes,
        "figure_sha256": figure_hash,
        "seed": SEED,
    }
    (out_dir / "meta.json").write_text(json.dumps(meta, indent=2, default=str))

    return out_dir


# ─────────────────────────────────────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────────────────────────────────────
def main() -> int:
    parser = argparse.ArgumentParser(description="Freeze ARGUS v0.35 regression baselines.")
    parser.add_argument(
        "baseline", nargs="?", default=None,
        help=f"baseline id ({', '.join(BASELINES.keys())}) or omit with --all",
    )
    parser.add_argument("--all", action="store_true", help="freeze every baseline")
    parser.add_argument("--force", action="store_true", help="overwrite existing baselines")
    args = parser.parse_args()

    if args.all:
        targets = list(BASELINES.values())
    elif args.baseline:
        if args.baseline not in BASELINES:
            print(f"Unknown baseline: {args.baseline}. Available: {', '.join(BASELINES.keys())}")
            return 2
        targets = [BASELINES[args.baseline]]
    else:
        parser.print_help()
        return 2

    if _git_dirty():
        print("\nWARNING: git worktree is dirty. The frozen baseline will record this fact,")
        print("but you should commit before freezing for clean provenance.\n")

    for b in targets:
        print(f"\n[{b.id}] {b.name} — running...")
        try:
            result = b.runner()
        except NotImplementedError as e:
            print(f"[{b.id}] not yet implemented: {e}")
            print(f"[{b.id}] skipping.")
            continue
        out_dir = _write_baseline(b, result, force=args.force)
        print(f"[{b.id}] frozen at {out_dir.relative_to(PROJECT_ROOT)}")

    print("\nDone. Update docs/dev/migration_horizon1/ARGUS_v0.35_PROGRESS.md with what you froze.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
