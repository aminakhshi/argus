"""Group-level summary plots for photometry data.

Hierarchical group PETH and violin/dot summary plots.
"""

from __future__ import annotations

import numpy as np
import matplotlib.pyplot as plt
from matplotlib.figure import Figure

from photometry_analysis.epochs import EpochData, group_mean, split_epochs

# Default colors (Wong colorblind-safe)
_COLORS = ["#0072B2", "#D55E00", "#009E73", "#CC79A7", "#F0E442", "#56B4E9"]


def plot_group_peth(
    group_epochs: EpochData,
    group_col: str = "condition",
    title: str | None = None,
    ylabel: str = "Signal (z-scored)",
    figsize: tuple[float, float] = (8, 4),
) -> Figure:
    """Plot hierarchical group average PETH (trial→session→animal→group).

    Parameters
    ----------
    group_epochs : EpochData
        Combined epochs from :func:`~photometry_analysis.epochs.extract_group_epochs`
        or :func:`~photometry_analysis.epochs.concat_epochs`.
    group_col : str
        Column in ``trial_info`` to group by. Default ``"condition"``.
    title : str, optional
        Figure title.
    ylabel : str
        Y-axis label.
    figsize : tuple
        Figure size.

    Returns
    -------
    Figure
    """
    fig, ax = plt.subplots(figsize=figsize)

    groups = split_epochs(group_epochs, group_col)

    for i, (label, ed) in enumerate(sorted(groups.items())):
        color = _COLORS[i % len(_COLORS)]
        gm = group_mean(ed, group_col="animal_id")
        ax.plot(gm["time"], gm["mean"], color=color,
                label=f"{label} (n={gm['n']})")
        ax.fill_between(gm["time"], gm["mean"] - gm["sem"],
                        gm["mean"] + gm["sem"], color=color, alpha=0.2)

    ax.axvline(0, color="gray", linestyle="--", linewidth=0.8, alpha=0.7)
    ax.axhline(0, color="gray", linestyle="-", linewidth=0.5, alpha=0.5)
    ax.set_xlabel("Time from event (s)")
    ax.set_ylabel(ylabel)
    if title:
        ax.set_title(title)
    if len(groups) > 1:
        ax.legend(frameon=False)

    fig.tight_layout()
    plt.close(fig)
    return fig


def plot_group_summary(
    summary_df,
    metric_col: str,
    group_col: str,
    title: str | None = None,
    ylabel: str | None = None,
    figsize: tuple[float, float] = (6, 4),
) -> Figure:
    """Violin + individual animal dots for a per-subject metric.

    Same style as ``mp_analysis.viz.plot_group_summary``.

    Parameters
    ----------
    summary_df : DataFrame
        Per-subject summary with *metric_col* and *group_col* columns.
        One row per subject (or per subject-condition).
    metric_col : str
        Column with the metric to plot.
    group_col : str
        Column defining groups on the x-axis.
    title : str, optional
        Figure title.
    ylabel : str, optional
        Y-axis label. Defaults to *metric_col*.
    figsize : tuple
        Figure size.

    Returns
    -------
    Figure
    """
    import seaborn as sns

    fig, ax = plt.subplots(figsize=figsize)

    groups = sorted(summary_df[group_col].dropna().unique(), key=str)
    palette = {g: _COLORS[i % len(_COLORS)]
               for i, g in enumerate(groups)}

    # Violin
    sns.violinplot(
        data=summary_df, x=group_col, y=metric_col, hue=group_col,
        order=groups, palette=palette, inner=None,
        alpha=0.3, legend=False, ax=ax,
    )

    # Individual dots
    sns.stripplot(
        data=summary_df, x=group_col, y=metric_col, hue=group_col,
        order=groups, palette=palette,
        size=6, jitter=0.1, alpha=0.7, legend=False, ax=ax,
    )

    ax.set_xlabel(group_col)
    ax.set_ylabel(ylabel or metric_col)
    if title:
        ax.set_title(title)

    fig.tight_layout()
    plt.close(fig)
    return fig
