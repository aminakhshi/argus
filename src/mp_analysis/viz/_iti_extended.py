"""Extended ITI visualization: per-subject, effect comparison, AUC comparison.

Items 36, 39, 40 from the conversion roadmap.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from matplotlib.figure import Figure
import matplotlib.pyplot as plt

from mp_analysis.iti_analysis import (
    iti_binned_summary,
    iti_regression,
    make_iti_bins,
)
from mp_analysis.viz._style import condition_color


def plot_iti_per_subject(
    df: pd.DataFrame,
    metric_col: str,
    iti_params: dict,
    conditions: list[str] | None = None,
    title: str | None = None,
) -> Figure:
    """Overlay each subject's ITI regression curve, colored by condition.

    Parameters
    ----------
    df : pd.DataFrame
        Trial-level data with ``animal_id``, ``condition``, ``iti``, *metric_col*.
    metric_col : str
        Behavioral metric column.
    iti_params : dict
        ITI analysis parameters from catalog.
    conditions : list[str] or None, optional
        Conditions to include.
    title : str or None, optional
        Figure title.

    Returns
    -------
    Figure
    """
    bin_edges = make_iti_bins(
        iti_params["bin_start_ms"],
        iti_params["bin_step_ms"],
        iti_params["bin_end_ms"],
    )
    poly_order = int(iti_params.get("poly_order", 1))
    min_trials = int(iti_params.get("min_trials_per_bin", 60))
    max_time_ms = float(iti_params.get("regression_max_time_ms", 11000))
    weighted = poly_order > 0

    work = df.copy()
    if conditions is not None:
        work = work[work["condition"].isin(conditions)]

    x_lo = 0.01
    x_hi = np.log10(max_time_ms / 1000.0) - 0.01
    x_grid = np.linspace(x_lo, x_hi, 100)

    fig, ax = plt.subplots(figsize=(8, 5))

    for (animal, cond), grp in work.groupby(["animal_id", "condition"]):
        binned = iti_binned_summary(
            grp, metric_col, bin_edges,
            min_trials=max(1, min_trials // 3),
            hierarchical=False, filter_nan_metric=True,
        )
        reg = iti_regression(binned, poly_order, max_time_ms, weighted)
        if np.all(np.isnan(reg["coef"])):
            continue

        y_grid = np.polyval(reg["coef"], x_grid)
        color = condition_color(str(cond))
        ax.plot(x_grid, y_grid, color=color, alpha=0.3, linewidth=0.8)

    # Add legend entries for conditions
    seen = set()
    for cond in work["condition"].unique():
        if cond not in seen:
            ax.plot([], [], color=condition_color(str(cond)), label=str(cond), linewidth=2)
            seen.add(cond)

    ax.legend(frameon=False)
    ax.set_xlabel("log10(ITI / s)")
    ax.set_ylabel(metric_col.replace("_", " ").title())
    ax.set_title(title or f"Per-Subject ITI Regression: {metric_col}")
    fig.tight_layout()
    return fig


def plot_iti_effect_comparison(
    effect_result: dict,
    title: str | None = None,
) -> Figure:
    """Two-panel figure: observed vs predicted from iti_mediated_effect().

    Parameters
    ----------
    effect_result : dict
        Output of :func:`~mp_analysis.iti_analysis.iti_mediated_effect`.
    title : str or None, optional
        Figure title.

    Returns
    -------
    Figure
    """
    sd = effect_result["subject_data"]
    fig, axes = plt.subplots(1, 2, figsize=(10, 5))

    # Panel 1: Observed vs Baseline
    ax = axes[0]
    valid = sd.dropna(subset=["baseline_observed", "treatment_observed"])
    ax.scatter(valid["baseline_observed"], valid["treatment_observed"],
               color="steelblue", alpha=0.7)
    lims = [
        min(valid["baseline_observed"].min(), valid["treatment_observed"].min()),
        max(valid["baseline_observed"].max(), valid["treatment_observed"].max()),
    ]
    ax.plot(lims, lims, "k--", linewidth=0.8, alpha=0.5)
    ax.set_xlabel("Baseline Observed")
    ax.set_ylabel("Treatment Observed")
    ax.set_title("Observed")

    # Panel 2: Predicted vs Baseline
    ax = axes[1]
    valid2 = sd.dropna(subset=["baseline_observed", "treatment_predicted"])
    ax.scatter(valid2["baseline_observed"], valid2["treatment_predicted"],
               color="coral", alpha=0.7)
    lims2 = [
        min(valid2["baseline_observed"].min(), valid2["treatment_predicted"].min()),
        max(valid2["baseline_observed"].max(), valid2["treatment_predicted"].max()),
    ]
    ax.plot(lims2, lims2, "k--", linewidth=0.8, alpha=0.5)
    ax.set_xlabel("Baseline Observed")
    ax.set_ylabel("Treatment Predicted (ITI-mediated)")
    ax.set_title("ITI-Predicted")

    fig.suptitle(title or "ITI-Mediated Effect Decomposition", fontsize=12)
    fig.tight_layout()
    return fig


def plot_auc_comparison(
    auc_result: dict,
    title: str | None = None,
) -> Figure:
    """Error bar of % AUC change with individual subject dots.

    Parameters
    ----------
    auc_result : dict
        Output of :func:`~mp_analysis.iti_analysis.auc_comparison`.
    title : str or None, optional
        Figure title.

    Returns
    -------
    Figure
    """
    fig, ax = plt.subplots(figsize=(5, 5))

    pct = auc_result["pct_change"]
    mean_pct = auc_result["mean_pct_change"]
    sem_pct = auc_result["sem_pct_change"]

    # Individual dots
    ax.scatter(np.zeros(len(pct)), pct.values, alpha=0.5, color="steelblue", s=40)

    # Mean ± SEM
    ax.errorbar(0, mean_pct, yerr=sem_pct, fmt="o", color="firebrick",
                markersize=10, capsize=5, linewidth=2)

    ax.axhline(0, color="black", linestyle="--", linewidth=0.8)
    ax.set_xlim(-0.5, 0.5)
    ax.set_xticks([0])
    ax.set_xticklabels(["% AUC Change"])
    ax.set_ylabel("Percent Change")

    # Annotate t-test
    ttest = auc_result["ttest"]
    ax.text(0.3, 0.95, f"p = {ttest['p_value']:.3g}",
            transform=ax.transAxes, fontsize=10, verticalalignment="top")

    ax.set_title(title or "AUC Comparison")
    fig.tight_layout()
    return fig
