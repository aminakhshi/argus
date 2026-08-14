"""
Clonidine Pilot Analysis — Python equivalent of example_PM_clonidinePilot.m

═════════════════════════════════════════════════════════════════════════════
RETIRED — 2026-05-26 (Phase 7.5.C-finish)

This script bypasses ARGUS (`mp_io.load_experiment(...)` reads raw CSVs
directly, violating hard rule #4). Per ARGUS v0.35 design, all production
analysis data access goes through the canonical `Dataset` loaders.

Use `notebooks/examples/clonidine_pilot_argus.py` for the canonical ARGUS path,
together with `docs/guides/HOW_TO_ANALYZE_VIA_ARGUS.md`.

This file is preserved (not deleted) for historical reference; the
`DATA_DIR` constant below also points at the pre-Phase-2 raw path which
no longer exists after the ingest reorganization, so the script will fail
at the first `load_experiment` call.

`mp_io.load_experiment` remains exported by mp_analysis (DEPRECATE-tier
per ADR-033) but emits DeprecationWarning on every call. Deletion is
deferred to Phase 9 — the tests/mp_analysis/test_crossval_*.py family
still uses it legitimately to verify the math layer against Matlab.
═════════════════════════════════════════════════════════════════════════════

Reproduces all four figure sets from the Matlab script:
  Figure 1 — Session-level summary (12 subplots, per-rat lines by Drug)
  Figure 2 — ITI regression: lose_switch and win_stay (4-panel each)
  Figure 3 — Trial-binned time-course (6 subplots by Drug × trial bin)
  Figure 4 — Time-binned time-course (7 subplots by Drug × time bin)
"""

from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from mp_analysis.catalog import load_catalog, get_analysis_defaults
from mp_analysis.io import load_experiment, parse_ts_list
from mp_analysis.metrics import (
    add_wsls,
    add_session_metrics,
    compute_trial_bin_means,
    compute_time_bin_means,
)
from mp_analysis.stats import grouped_summary
from mp_analysis.viz import condition_color, plot_iti_full

# ─────────────────────────────────────────────────────────────────────────────
# Paths
# ─────────────────────────────────────────────────────────────────────────────
PROJECT_ROOT = Path(__file__).resolve().parent.parent
CATALOG_PATH = PROJECT_ROOT / "catalogs" / "clonidine_pilot.yaml"
DATA_DIR = PROJECT_ROOT / "data" / "clonidine_pilot"
OUTPUT_DIR = Path(__file__).resolve().parent / "output"
OUTPUT_DIR.mkdir(exist_ok=True)

# ─────────────────────────────────────────────────────────────────────────────
# Load data and catalog
# ─────────────────────────────────────────────────────────────────────────────
print("Loading catalog and data...")
catalog = load_catalog(CATALOG_PATH)
params = get_analysis_defaults(catalog)

df = load_experiment(DATA_DIR, catalog)
print(f"  Loaded {len(df)} trials across {df['session_id'].nunique()} sessions")
print(f"  Animals: {sorted(df['animal_id'].unique())}")
print(f"  Conditions: {sorted(c for c in df['condition'].dropna().unique())}")

# ─────────────────────────────────────────────────────────────────────────────
# Compute metrics
# Matlab: computeSessPerformance, computeRespTimeAndLicks, computeWSLS,
#         computeResponseEntropy, computeProbR
# ─────────────────────────────────────────────────────────────────────────────
print("Computing WSLS and session metrics...")
variant = params["wsls_variant"]
entropy_window = params["entropy_window"]

df = add_wsls(df, variant=variant)
df = add_session_metrics(df, entropy_window=entropy_window, wsls_variant=variant)

# ─────────────────────────────────────────────────────────────────────────────
# Compute lick counts and cumulative sums (Matlab: computeRespTimeAndLicks,
# computeNumRewards). These are per-trial derived fields not in the core
# library because they are experiment-specific (not all rigs record licks).
# ─────────────────────────────────────────────────────────────────────────────
print("Computing lick counts and cumulative rewards...")


def _count_licks(lick_ts_str):
    """Count lick timestamps from a space-separated string."""
    return len(parse_ts_list(lick_ts_str))


def _licks_before_reward(row):
    """Count licks before first reward, matching Matlab logic.

    FIX (issue 1.3): Matlab does NOT check error_flg.  Error trials with
    licks but no reward get LicksBeforeRew = 0 (since lick_ts < NaN = false).
    Error trials without licks get NaN (LicksTotal was 0 → NaN).
    """
    all_licks = parse_ts_list(row["L_lick_ts"]) + parse_ts_list(row["R_lick_ts"])
    if not all_licks:
        return np.nan  # no licks → NaN (matches Matlab: LicksTotal==0 case)
    rew_times = [t for t in [row.get("L_reward_ts", np.nan), row.get("R_reward_ts", np.nan)]
                 if not pd.isna(t) and t > 0]
    if not rew_times:
        return 0  # licks but no reward → 0 (Matlab: sum(lick_ts < NaN) = 0)
    first_rew = min(rew_times)
    return sum(1 for t in all_licks if t < first_rew)


# Matlab: LicksTotal = sum(~isnan([L_lick_ts, R_lick_ts])); if 0 → NaN
df["licks_l"] = df["L_lick_ts"].apply(_count_licks)
df["licks_r"] = df["R_lick_ts"].apply(_count_licks)
df["licks_total"] = df["licks_l"] + df["licks_r"]
df.loc[df["licks_total"] == 0, "licks_total"] = np.nan

# Matlab: LicksBeforeRew = sum(lick_ts < min(L_reward_ts, R_reward_ts))
# Vectorized via apply instead of row-level iterrows() (10x+ faster).
df["licks_before_rew"] = df.apply(_licks_before_reward, axis=1)

# Outlier capping (Matlab: replace values > mean + 4*std with mean)
for col in ["licks_before_rew", "licks_total"]:
    vals = df[col].dropna()
    if len(vals) > 0:
        m, s = vals.mean(), vals.std()
        df.loc[df[col] > m + 4 * s, col] = m

# Cumulative sums within each session
# Matlab: DidNPandWellResp_cumsum = cumsum(~isnan(Well_on_ts))
# FIX (issue 1.4): Previously used simple ordinal position (cumcount+1).
# Matlab counts trials where the animal actually entered a well
# (Well_on_ts is not NaN).  After filtering out empty Well_id trials,
# most surviving trials have valid Well_on_ts, but we match the exact
# Matlab logic for correctness.
if "well_on_ts" in df.columns:
    df["did_np_well_resp_cumsum"] = df.groupby("session_id", sort=False)[
        "well_on_ts"
    ].transform(lambda x: x.notna().astype(int).cumsum())
else:
    # Fallback: if well_on_ts not available, all surviving trials have valid wells
    df["did_np_well_resp_cumsum"] = df.groupby("session_id").cumcount() + 1
# Matlab: NumRewTrials_cumsum = cumsum of rewarded trials
df["num_rew_trials_cumsum"] = df.groupby("session_id")["error_flg"].transform(
    lambda x: (1 - x).cumsum()
)

# Keep only trials with a condition label (drop remote monitoring days)
df_cond = df[df["condition"].notna()].copy()
conditions = sorted(df_cond["condition"].dropna().unique())
print(f"  Trials with condition label: {len(df_cond)}")


# ─────────────────────────────────────────────────────────────────────────────
# Helper: plot one condition-level mean±SEM line per condition on given axes
# Matches Matlab: makeDS + ds2PlotStruct_ds + plot_plotStruct with '-PlotLine'
# ─────────────────────────────────────────────────────────────────────────────
def _plot_binned_on_ax(ax, binned_df, x_col, conditions, show_legend=False):
    """Plot mean±SEM errorbar lines, one per condition."""
    for cond in conditions:
        color = condition_color(cond)
        cdata = binned_df[binned_df["condition"] == cond].sort_values(x_col)
        if cdata.empty:
            continue
        x = cdata[x_col].to_numpy()
        y = cdata["mean"].to_numpy()
        sem = cdata["sem"].to_numpy()
        yerr = np.where(np.isnan(sem), 0.0, sem)
        ax.errorbar(x, y, yerr=yerr, fmt="-o", color=color, linewidth=1.2,
                    markersize=4, capsize=3, label=cond if show_legend else None)


# =============================================================================
# FIGURE 1 — Session-level summary by Drug × Rat
#
# Matlab: makeDS(var, AllTR_l, {'Drug','Rat_id'}, {'Ses_id'})
#       → ds2PlotStruct_ds(ds, {'Rat_id','Drug'}, var)
#       → plot_plotStruct(ax, s, '-PlotLine')
# =============================================================================
print("\nFigure 1: Session-level summary...")

# Matlab vars (line 69-70):
# {'NumTrials','PercentCorrectChoice','ReactTime','ResponseTime',
#  'RespEntropy','ProbR','ProbLoseSwitch','LoseSwitch_NoMultWellResp_flg',
#  'InterTrialInterval','ProbWinStay','WinStay_NoMultWellResp_flg',
#  'SampledBothWellsBeforeTrial_flg'}
session_vars = [
    "session_num_trials",
    "session_performance",
    "react_time",
    "response_time",
    "session_entropy",
    "session_prob_r",
    "session_prob_lose_switch",
    "lose_switch",
    "iti",
    "session_prob_win_stay",
    "win_stay",
    "sampled_both_wells",
]

fig1, axes1 = plt.subplots(4, 3, figsize=(14, 14))
axes1 = axes1.flatten()

for idx, col in enumerate(session_vars):
    ax = axes1[idx]
    summary = grouped_summary(
        df_cond, col,
        group_cols=["condition", "animal_id"],
        avg_levels=["session_id"],
    )
    # Matlab colors: P3317=black, P3318=red, P3319=green, P3316=magenta, P3332=cyan
    _ANIMAL_COLORS = {
        "P3316": "#CC00CC", "P3317": "#000000", "P3318": "#FF0000",
        "P3319": "#00AA00", "P3332": "#00CCCC",
    }
    _ANIMAL_MARKERS = {
        "P3316": "D", "P3317": "o", "P3318": "+",
        "P3319": "^", "P3332": "d",
    }
    animals = sorted(summary["animal_id"].unique())
    for ai, animal in enumerate(animals):
        adata = summary[summary["animal_id"] == animal].sort_values("condition")
        color = _ANIMAL_COLORS.get(animal, f"C{ai}")
        marker = _ANIMAL_MARKERS.get(animal, "o")
        xs = [conditions.index(c) for c in adata["condition"]]
        ys = adata["mean"].to_numpy()
        sem = adata["sem"].to_numpy()
        yerr = np.where(np.isnan(sem), 0.0, sem)
        ax.errorbar(xs, ys, yerr=yerr, fmt=f"-{marker}", color=color, linewidth=1,
                    markersize=5, capsize=2,
                    label=animal if idx == 0 else None)

    ax.set_xticks(range(len(conditions)))
    ax.set_xticklabels(conditions)
    ax.set_xlabel("Drug")
    ax.set_ylabel("mean ± sem", fontsize=7)
    ax.set_title(col, fontsize=9)

axes1[0].legend(fontsize=7, loc="best")
fig1.suptitle("Session-Level Summary by Drug × Rat", fontsize=14, y=0.98)
fig1.tight_layout(rect=[0, 0, 1, 0.96])
fig1.savefig(OUTPUT_DIR / "fig1_session_summary.png", dpi=200)
print(f"  Saved to {OUTPUT_DIR / 'fig1_session_summary.png'}")


# =============================================================================
# FIGURE 2 — ITI regression (4-panel per metric)
# =============================================================================
print("\nFigure 2: ITI regression...")

one_well = df_cond[df_cond["sampled_both_wells"] == 0].copy()
loss_trials = one_well[one_well["lose_switch"].notna()].copy()
win_trials = one_well[one_well["lose_switch"].isna()].copy()

print("  Lose-switch (linear fit):")
fig2a = plot_iti_full(
    loss_trials, "lose_switch", params["iti"]["lose_switch"],
    conditions=conditions, title="ITI Analysis: Lose-Switch",
)
fig2a.savefig(OUTPUT_DIR / "fig2a_iti_lose_switch.png", dpi=200)
print(f"  Saved to {OUTPUT_DIR / 'fig2a_iti_lose_switch.png'}")

print("  Win-stay (quadratic fit):")
fig2b = plot_iti_full(
    win_trials, "win_stay", params["iti"]["win_stay"],
    conditions=conditions, title="ITI Analysis: Win-Stay",
)
fig2b.savefig(OUTPUT_DIR / "fig2b_iti_win_stay.png", dpi=200)
print(f"  Saved to {OUTPUT_DIR / 'fig2b_iti_win_stay.png'}")


# =============================================================================
# FIGURE 3 — Trial-binned time-course
#
# Matlab (line 132-134):
#   pltVar = {'ResponseTime','LicksBeforeRew','LicksTotal',
#             'SampledBothWellsBeforeTrial_flg','InterTrialInterval',
#             'WinStay_NoMultWellResp_flg'}
#   groups = {'Drug','Grouped_trial_indx','Rat_id'}, avgLevel = {'Ses_id'}
# =============================================================================
print("\nFigure 3: Trial-binned time-course...")

bin_size = params["trial_bin_size"]
max_trial = params.get("max_trial_in_session", 180)
df_trial = df_cond[df_cond["trial_number"] < max_trial].copy()

# Match exact Matlab variable list
trial_vars = [
    "response_time",       # ResponseTime
    "licks_before_rew",    # LicksBeforeRew
    "licks_total",         # LicksTotal
    "sampled_both_wells",  # SampledBothWellsBeforeTrial_flg
    "iti",                 # InterTrialInterval
    "win_stay",            # WinStay_NoMultWellResp_flg
]

fig3, axes3 = plt.subplots(2, 3, figsize=(14, 8))
axes3 = axes3.flatten()

for idx, col in enumerate(trial_vars):
    ax = axes3[idx]
    binned = compute_trial_bin_means(df_trial, col, bin_size=bin_size)
    _plot_binned_on_ax(ax, binned, "trial_bin", conditions, show_legend=(idx == 0))
    ax.set_title(col, fontsize=10)
    ax.set_xlabel("Grouped_trial_indx")
    ax.set_ylabel("mean ± sem", fontsize=7)

axes3[0].legend(frameon=False, fontsize=8)
fig3.suptitle(f"Trial-Binned Time-Course (bin={bin_size}, max trial={max_trial})",
              fontsize=14, y=0.98)
fig3.tight_layout(rect=[0, 0, 1, 0.96])
fig3.savefig(OUTPUT_DIR / "fig3_trial_binned.png", dpi=200)
print(f"  Saved to {OUTPUT_DIR / 'fig3_trial_binned.png'}")


# =============================================================================
# FIGURE 4 — Time-binned time-course
#
# NOTE: The Matlab script (line 179) uses Group_id for grouping, but
# Group_id is NEVER SET in this script (setGroupLabels on lines 34-35 are
# commented out). The -GroupOrder uses {'Control','Stress'} / {'Ctll','DSS'}
# which are leftovers from a different experiment. This is a bug in the
# Matlab script. We use Drug/condition (correctly set) instead.
#
# Matlab (line 177):
#   pltVar = {'DidNPandWellResp_cumsum','NumRewTrials_cumsum',
#             'InterTrialInterval','ResponseTime','LicksBeforeRew',
#             'LicksTotal','SampledBothWellsBeforeTrial_flg'}
# =============================================================================
print("\nFigure 4: Time-binned time-course...")

bin_seconds = params["time_bin_seconds"]
max_time_min = params["max_session_time_min"]

df_time = df_cond[
    (df_cond["session_elapsed_time"] / 60 > 0)
    & (df_cond["session_elapsed_time"] / 60 < max_time_min)
].copy()

# Match Matlab variable list as closely as possible
time_vars = [
    "did_np_well_resp_cumsum",  # DidNPandWellResp_cumsum
    "num_rew_trials_cumsum",    # NumRewTrials_cumsum
    "iti",                      # InterTrialInterval
    "response_time",            # ResponseTime
    "licks_before_rew",         # LicksBeforeRew
    "licks_total",              # LicksTotal
    "sampled_both_wells",       # SampledBothWellsBeforeTrial_flg
]

fig4, axes4 = plt.subplots(3, 3, figsize=(14, 12))
axes4 = axes4.flatten()

for idx, col in enumerate(time_vars):
    ax = axes4[idx]
    binned = compute_time_bin_means(df_time, col, bin_seconds=bin_seconds)
    _plot_binned_on_ax(ax, binned, "time_bin", conditions, show_legend=(idx == 0))
    ax.set_title(col, fontsize=10)
    ax.set_xlabel(f"time bins in session (s): {bin_seconds}")
    ax.set_ylabel("mean ± sem", fontsize=7)

# Hide unused subplots
for i in range(len(time_vars), len(axes4)):
    axes4[i].set_visible(False)

axes4[0].legend(frameon=False, fontsize=8)
fig4.suptitle(f"Time-Binned Time-Course (bin={bin_seconds}s, first {max_time_min} min)",
              fontsize=14, y=0.98)
fig4.tight_layout(rect=[0, 0, 1, 0.96])
fig4.savefig(OUTPUT_DIR / "fig4_time_binned.png", dpi=200)
print(f"  Saved to {OUTPUT_DIR / 'fig4_time_binned.png'}")


# =============================================================================
# Done
# =============================================================================
print(f"\nAll figures saved to {OUTPUT_DIR}/")
print("Done.")
