"""Trial-binned and time-binned time-course plots, group summaries, and error-bar comparisons.

Contains plotting functions that aggregate data into bins (by trial number or
session time) and display condition-level means with error bars, as well as
violin/dot group summary and general-purpose error-bar comparison plots.
"""
from __future__ import annotations

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.figure import Figure

from mp_analysis.viz._style import _MARKER_CYCLE, condition_color


def plot_trial_binned(
    df: pd.DataFrame,
    metric_col: str,
    bin_size: int = 20,
    title: str | None = None,
    color_map: dict | None = None,
) -> Figure:
    """Trial-binned time-course: one line per condition with SEM error bars.

    Computes per-bin means via
    :func:`~mp_analysis.metrics.compute_trial_bin_means`, then plots one
    line per condition.  X-axis is the **bin center** in trial number
    (e.g. bin 1 -> trial 10, bin 2 -> trial 30, ...).

    .. note::
        **Matlab equivalent**: ``makeDS`` + ``ds2PlotStruct_ds`` +
        ``plot_plotStruct`` produce the same time-course line plots.  The
        main difference is that Matlab uses hierarchical averaging
        (trial->session->animal->group) while :func:`compute_trial_bin_means`
        averages at the trial level; means are numerically close but not
        identical when sessions have different trial counts.

    Parameters
    ----------
    df : pd.DataFrame
        Trial-level DataFrame with ``condition``, ``trial_number``, and
        *metric_col* columns.  Rows where ``condition`` is ``None`` /
        ``NaN`` are excluded.
    metric_col : str
        Column to plot (e.g. ``"lose_switch"``, ``"win_stay"``).
    bin_size : int, optional
        Trials per bin.  Default 20.
    title : str or None, optional
        Figure title.  Defaults to *metric_col*.
    color_map : dict or None, optional
        ``{condition_label: color}`` overrides.  Falls back to
        :data:`CONDITION_COLORS` for missing keys.

    Returns
    -------
    matplotlib.figure.Figure
    """
    from mp_analysis.metrics import compute_trial_bin_means

    work = df[df["condition"].notna()].copy()
    binned = compute_trial_bin_means(work, metric_col, bin_size)
    conditions = sorted(binned["condition"].unique())
    cmap = color_map or {}

    fig, ax = plt.subplots(figsize=(8, 4))

    for cond in conditions:
        cdata = binned[binned["condition"] == cond].sort_values("trial_bin")
        x = (cdata["trial_bin"].to_numpy() - 1) * bin_size + bin_size / 2
        y = cdata["mean"].to_numpy()
        sem = cdata["sem"].to_numpy()
        color = cmap.get(cond, condition_color(cond))

        # Use nan-safe error bars: where SEM is NaN, pass 0 so the bar just
        # shows a cap of height 0 rather than crashing.
        yerr = np.where(np.isnan(sem), 0.0, sem)

        ax.errorbar(
            x,
            y,
            yerr=yerr,
            fmt="-o",
            color=color,
            linewidth=1.5,
            markersize=4,
            capsize=3,
            label=cond,
        )

    ax.set_xlabel("Trial")
    ax.set_ylabel(metric_col.replace("_", " ").title())
    ax.legend(frameon=False)
    ax.set_title(title if title is not None else metric_col.replace("_", " ").title())
    fig.tight_layout()
    return fig


def plot_time_binned(
    df: pd.DataFrame,
    metric_col: str,
    bin_seconds: int = 300,
    title: str | None = None,
    color_map: dict | None = None,
) -> Figure:
    """Time-binned time-course: one line per condition with SEM error bars.

    Same structure as :func:`plot_trial_binned` but the x-axis is session
    time in **minutes** (bin centre).

    .. note::
        **Matlab equivalent**: the same ``makeDS`` / ``plot_plotStruct``
        pipeline, using ``SessionTime`` binned at 300 s intervals.

    Parameters
    ----------
    df : pd.DataFrame
        Trial-level DataFrame with ``condition``, ``session_elapsed_time``,
        and *metric_col* columns.
    metric_col : str
        Column to plot.
    bin_seconds : int, optional
        Bin width in seconds.  Default 300 (5 min).
    title : str or None, optional
        Figure title.  Defaults to *metric_col*.
    color_map : dict or None, optional
        ``{condition_label: color}`` overrides.

    Returns
    -------
    matplotlib.figure.Figure
    """
    from mp_analysis.metrics import compute_time_bin_means

    work = df[df["condition"].notna()].copy()
    binned = compute_time_bin_means(work, metric_col, bin_seconds)
    conditions = sorted(binned["condition"].unique())
    cmap = color_map or {}

    fig, ax = plt.subplots(figsize=(8, 4))

    for cond in conditions:
        cdata = binned[binned["condition"] == cond].sort_values("time_bin")
        # Convert bin number to minutes at bin centre
        x = ((cdata["time_bin"].to_numpy() - 1) * bin_seconds + bin_seconds / 2) / 60.0
        y = cdata["mean"].to_numpy()
        sem = cdata["sem"].to_numpy()
        color = cmap.get(cond, condition_color(cond))

        yerr = np.where(np.isnan(sem), 0.0, sem)

        ax.errorbar(
            x,
            y,
            yerr=yerr,
            fmt="-o",
            color=color,
            linewidth=1.5,
            markersize=4,
            capsize=3,
            label=cond,
        )

    ax.set_xlabel("Time (min)")
    ax.set_ylabel(metric_col.replace("_", " ").title())
    ax.legend(frameon=False)
    ax.set_title(title if title is not None else metric_col.replace("_", " ").title())
    fig.tight_layout()
    return fig


def plot_group_summary(
    df: pd.DataFrame,
    metric_col: str,
    title: str | None = None,
) -> Figure:
    """Per-condition violin plot with individual animal dots and within-subject lines.

    Aggregation pipeline (two levels, matching Matlab's hierarchical averaging):

    1. **Session mean** — average *metric_col* within each
       ``(animal_id, condition, session_id)`` triplet.
    2. **Animal mean** — average session means within each
       ``(animal_id, condition)`` pair.  These are the plotted values.

    Layout:

    * Violin per condition showing distribution of animal means.
    * One dot per animal per condition (animal mean, with small x-jitter).
    * Lines connecting the same animal across conditions (within-subject).

    .. note::
        **No direct Matlab equivalent.** Matlab's ``plot_plotStruct``
        produces group bar charts; the violin+line overlay is a Python
        addition for within-subject designs.

    Parameters
    ----------
    df : pd.DataFrame
        Trial-level DataFrame with ``condition``, ``animal_id``, ``session_id``,
        and *metric_col* columns.  Rows where ``condition`` is ``None``/``NaN``
        are excluded.
    metric_col : str
        Column to summarise (e.g. ``"lose_switch"``).
    title : str or None, optional
        Figure title.  Defaults to *metric_col*.

    Returns
    -------
    matplotlib.figure.Figure
    """
    work = df[df["condition"].notna()].copy()

    # -- Level 1: session means --------------------------------------------
    sess_means = (
        work.groupby(["animal_id", "condition", "session_id"])[metric_col]
        .mean()
        .reset_index()
        .rename(columns={metric_col: "value"})
    )

    # -- Level 2: animal means (one value per animal x condition) -----------
    animal_means = (
        sess_means.groupby(["animal_id", "condition"])["value"]
        .mean()
        .reset_index()
    )

    conditions = sorted(animal_means["condition"].unique())
    x_pos = {c: i for i, c in enumerate(conditions)}

    fig, ax = plt.subplots(figsize=(max(3, len(conditions) * 2), 5))

    # -- Violin per condition -----------------------------------------------
    for cond in conditions:
        vals = animal_means.loc[animal_means["condition"] == cond, "value"].dropna().to_numpy()
        if len(vals) < 2:
            # Too few points for a violin -- draw a horizontal line at the mean
            ax.hlines(
                vals.mean() if len(vals) else np.nan,
                x_pos[cond] - 0.3,
                x_pos[cond] + 0.3,
                colors=condition_color(cond),
                linewidth=2,
            )
            continue

        parts = ax.violinplot(
            [vals],
            positions=[x_pos[cond]],
            widths=0.5,
            showmeans=False,
            showmedians=True,
            showextrema=True,
        )
        color = condition_color(cond)
        for pc in parts["bodies"]:
            pc.set_facecolor(color)
            pc.set_alpha(0.35)
            pc.set_edgecolor(color)
        for part_name in ("cmedians", "cmins", "cmaxes", "cbars"):
            if part_name in parts:
                parts[part_name].set_color(color)
                parts[part_name].set_linewidth(1.5)

    # -- Within-subject connecting lines ------------------------------------
    rng = np.random.default_rng(0)
    for animal_id, group in animal_means.groupby("animal_id"):
        conds_present = group["condition"].tolist()
        if len(conds_present) < 2:
            continue
        xs = [x_pos[c] for c in group["condition"]]
        ys = group["value"].to_numpy()
        ax.plot(xs, ys, color="#888888", linewidth=0.8, alpha=0.6, zorder=1)

    # -- Animal dots (one per animal x condition) ---------------------------
    for cond in conditions:
        cdata = animal_means[animal_means["condition"] == cond]
        jitter = rng.uniform(-0.06, 0.06, size=len(cdata))
        ax.scatter(
            x_pos[cond] + jitter,
            cdata["value"].to_numpy(),
            color=condition_color(cond),
            s=40,
            zorder=3,
            edgecolors="white",
            linewidths=0.5,
        )

    ax.set_xticks(list(x_pos.values()))
    ax.set_xticklabels(list(x_pos.keys()))
    ax.set_ylabel(metric_col.replace("_", " ").title())
    ax.set_title(title if title is not None else metric_col.replace("_", " ").title())
    ax.set_xlim(-0.7, len(conditions) - 0.3)
    fig.tight_layout()
    return fig


def plot_errorbar_comparison(
    summary_df: pd.DataFrame,
    x_col: str,
    group_col: str | None = None,
    title: str | None = None,
    color_map: dict | None = None,
    show_individual: bool = False,
    individual_df: pd.DataFrame | None = None,
    connect_subjects: bool = True,
    group_order: list[str] | None = None,
    style: str = "errorbar",
    ax: plt.Axes | None = None,
) -> Figure:
    """General-purpose grouped comparison plot.

    Replaces Matlab's ``ds2PlotStruct_ds`` + ``plot_plotStruct`` pipeline.
    Accepts the output of :func:`~mp_analysis.stats.grouped_summary` and
    renders it in one of three styles.

    Parameters
    ----------
    summary_df : pd.DataFrame
        Output of :func:`~mp_analysis.stats.grouped_summary` with columns
        ``[x_col, "mean", "sem", "count"]`` and optionally *group_col*.
    x_col : str
        Column for the x-axis (e.g. ``"trial_bin"``, ``"condition"``).
    group_col : str or None, optional
        Column that separates groups (one colour per group).
    title : str or None, optional
        Figure title.
    color_map : dict or None, optional
        ``{group_label: color}`` overrides.
    show_individual : bool, optional
        If ``True`` and *individual_df* is provided, overlay individual
        animal markers.
    individual_df : pd.DataFrame or None, optional
        Per-animal data with columns ``[x_col, group_col, "animal_id",
        "value"]``.
    connect_subjects : bool, optional
        Draw grey lines connecting the same animal across x positions.
    group_order : list[str] or None, optional
        Display order for groups.  Default: sorted alphabetically.
    style : str, optional
        ``"errorbar"`` (Matlab-style lines with error bars, default),
        ``"bar"`` (bar chart with error bars), or ``"violin"`` (violin +
        dots, like :func:`plot_group_summary`).
    ax : plt.Axes or None, optional
        Axes to draw on.  Creates new figure+axes if ``None``.

    Returns
    -------
    matplotlib.figure.Figure
    """
    cmap = color_map or {}

    if group_col is not None and group_col in summary_df.columns:
        all_groups = sorted(summary_df[group_col].unique())
        groups = group_order if group_order else all_groups
    else:
        groups = [None]

    if ax is None:
        fig, ax = plt.subplots(figsize=(8, 4))
    else:
        fig = ax.figure

    x_values = sorted(summary_df[x_col].unique())
    n_groups = len(groups)

    # Dynamic spacing between groups (Matlab: xincr = 0.15 * exp(-numGp/6))
    if n_groups > 1:
        x_incr = 0.15 * np.exp(-n_groups / 6.0)
    else:
        x_incr = 0.0

    for gi, grp in enumerate(groups):
        if grp is not None:
            gdata = summary_df[summary_df[group_col] == grp].copy()
        else:
            gdata = summary_df.copy()

        color = cmap.get(grp, condition_color(str(grp))) if grp else "#333333"
        x_offset = -(n_groups - 1) / 2 * x_incr + gi * x_incr

        # Map x_col values to numeric positions
        gdata = gdata.sort_values(x_col)
        x_numeric = np.array([x_values.index(v) for v in gdata[x_col]])
        x_plot = x_numeric.astype(float) + x_offset

        y = gdata["mean"].to_numpy(dtype=float)
        sem = gdata["sem"].to_numpy(dtype=float)
        yerr = np.where(np.isnan(sem), 0.0, sem)

        marker = _MARKER_CYCLE[gi % len(_MARKER_CYCLE)]
        label = str(grp) if grp is not None else None

        if style == "errorbar":
            ax.errorbar(
                x_plot, y, yerr=yerr, fmt=f"-{marker}",
                color=color, linewidth=1.5, markersize=5,
                capsize=3, label=label, zorder=3,
            )
        elif style == "bar":
            bar_width = 0.8 / max(n_groups, 1)
            ax.bar(
                x_plot, y, yerr=yerr, width=bar_width,
                color=color, alpha=0.7, capsize=3,
                label=label, zorder=3,
            )

    # Individual animal overlays
    if show_individual and individual_df is not None:
        rng = np.random.default_rng(0)
        for animal, adf in individual_df.groupby("animal_id"):
            xs = [x_values.index(v) for v in adf[x_col]]
            ys = adf["value"].to_numpy()
            jitter = rng.uniform(-0.03, 0.03, size=len(xs))
            ax.scatter(
                np.array(xs, dtype=float) + jitter, ys,
                s=20, color="#888888", alpha=0.5, zorder=2,
                edgecolors="none",
            )
            if connect_subjects and len(xs) > 1:
                ax.plot(xs, ys, color="#888888", linewidth=0.5, alpha=0.4, zorder=1)

    # X-axis labels
    x_labels = [str(v) for v in x_values]
    ax.set_xticks(range(len(x_values)))
    ax.set_xticklabels(x_labels)
    ax.set_xlabel(x_col.replace("_", " ").title())
    if group_col:
        ax.legend(frameon=False)
    ax.set_title(title or "")
    fig.tight_layout()
    return fig
