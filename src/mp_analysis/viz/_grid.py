"""Multi-metric grid plots.

Provides :func:`plot_metric_grid` which replicates the Matlab pattern of
displaying many metrics in a single subplot figure.  Used for:

* **Session-level summaries** (Figure 1 in the Gruber Lab Matlab script):
  per-animal lines connecting condition means.
* **Trial-binned time-courses** (Figure 3): mean±SEM vs trial number.
* **Time-binned time-courses** (Figure 4): mean±SEM vs elapsed time.
"""
from __future__ import annotations

import math
import warnings

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.figure import Figure

from mp_analysis.viz._style import condition_color

# Modes supported by plot_metric_grid
_VALID_MODES = ("trial_binned", "time_binned", "session")


# ---------------------------------------------------------------------------
# Private axis-level helpers
# ---------------------------------------------------------------------------


def _plot_binned_lines_on_ax(
    ax: plt.Axes,
    binned: pd.DataFrame,
    x_col: str,
    x_vals: np.ndarray,
    conditions: list[str],
    cmap: dict,
    show_legend: bool,
) -> None:
    """Plot mean±SEM errorbar lines per condition on *ax*.

    Parameters
    ----------
    ax : plt.Axes
        Target axes.
    binned : pd.DataFrame
        Output of ``compute_trial_bin_means`` / ``compute_time_bin_means``.
        Must contain ``condition``, *x_col*, ``mean``, ``sem``.
    x_col : str
        Column that identifies the bin (``"trial_bin"`` or ``"time_bin"``).
    x_vals : np.ndarray
        Pre-computed x-axis values (bin centre in trials or minutes).
        Length = number of bins present in *binned* for the first condition.
    conditions : list[str]
        Ordered condition labels.
    cmap : dict
        ``{condition: hex_color}`` overrides.
    show_legend : bool
        Whether to attach condition labels for the legend.
    """
    for cond in conditions:
        cdata = binned[binned["condition"] == cond].sort_values(x_col)
        if cdata.empty:
            continue
        x = x_vals[: len(cdata)]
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
            linewidth=1.2,
            markersize=4,
            capsize=3,
            label=cond if show_legend else None,
        )


def _plot_session_lines_on_ax(
    ax: plt.Axes,
    summary: pd.DataFrame,
    conditions: list[str],
    show_legend: bool,
) -> None:
    """Plot per-animal connecting lines by condition on *ax*.

    Replicates Matlab Figure 1 style: each animal is one line whose x-ticks
    are condition labels and y values are the animal's condition mean ± SEM.

    Parameters
    ----------
    ax : plt.Axes
        Target axes.
    summary : pd.DataFrame
        Output of ``grouped_summary(df, col, ["condition","animal_id"],
        avg_levels=["session_id"])``.  Must have ``condition``,
        ``animal_id``, ``mean``, ``sem``.
    conditions : list[str]
        Ordered condition labels → x-tick positions.
    show_legend : bool
        Whether to attach animal labels for the legend.
    """
    x_pos = {c: i for i, c in enumerate(conditions)}
    animals = sorted(summary["animal_id"].unique()) if "animal_id" in summary.columns else []

    for ai, animal in enumerate(animals):
        adata = (
            summary[summary["animal_id"] == animal]
            .loc[summary["condition"].isin(x_pos)]
            .sort_values("condition", key=lambda s: s.map(x_pos))
        )
        if adata.empty:
            continue
        xs = [x_pos[c] for c in adata["condition"]]
        ys = adata["mean"].to_numpy()
        errs = np.where(np.isnan(adata["sem"].to_numpy()), 0.0, adata["sem"].to_numpy())
        ax.errorbar(
            xs,
            ys,
            yerr=errs,
            fmt="-o",
            color=f"C{ai % 10}",
            linewidth=1.0,
            markersize=5,
            capsize=2,
            label=animal if show_legend else None,
        )

    ax.set_xticks(range(len(conditions)))
    ax.set_xticklabels(conditions, fontsize=8)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def plot_metric_grid(
    df: pd.DataFrame,
    metric_cols: list[str],
    mode: str = "trial_binned",
    bin_size: int = 20,
    bin_seconds: int = 300,
    group_cols: list[str] | None = None,
    avg_levels: list[str] | None = None,
    ncols: int = 3,
    figsize: tuple[float, float] | None = None,
    title: str | None = None,
    color_map: dict | None = None,
) -> Figure:
    """Multi-metric subplot grid.

    Produces a figure with one panel per metric in *metric_cols*, arranged
    in a grid of *ncols* columns.  Three display modes are supported:

    * ``"trial_binned"`` — mean±SEM vs trial-number bin, one line per
      condition.  Replicates Matlab Figure 3 (``pltVar`` loop over
      ``makeDS`` + ``plot_plotStruct``).
    * ``"time_binned"``  — mean±SEM vs session-time bin in minutes.
      Replicates Matlab Figure 4.
    * ``"session"``      — per-animal connecting lines across conditions
      (x = condition label, y = animal's session-averaged metric).
      Replicates Matlab Figure 1.

    .. note::
        Missing metric columns (columns not present in *df*) are skipped
        with a :class:`UserWarning`; the figure will simply have fewer
        panels.

    Parameters
    ----------
    df : pd.DataFrame
        Trial-level DataFrame.  Must contain ``condition`` and
        ``trial_number`` / ``session_elapsed_time`` (depending on *mode*).
        Rows where ``condition`` is ``None``/``NaN`` are excluded.
    metric_cols : list[str]
        Ordered list of column names to plot.  One panel per column.
    mode : str, optional
        ``"trial_binned"`` (default), ``"time_binned"``, or ``"session"``.
    bin_size : int, optional
        Trials per bin for ``"trial_binned"`` mode.  Default 20.
    bin_seconds : int, optional
        Seconds per bin for ``"time_binned"`` mode.  Default 300.
    group_cols : list[str] or None, optional
        Grouping columns for ``"session"`` mode.
        Default ``["condition", "animal_id"]``.
    avg_levels : list[str] or None, optional
        Averaging levels for ``"session"`` mode.  Default ``["session_id"]``.
    ncols : int, optional
        Number of columns in the subplot grid.  Default 3.
    figsize : (float, float) or None, optional
        Figure size ``(width, height)`` in inches.  Auto-computed if
        ``None``: ``(ncols × 4.5, nrows × 3.5)``.
    title : str or None, optional
        Figure ``suptitle``.  No title if ``None``.
    color_map : dict or None, optional
        ``{condition_label: hex_color}`` overrides for ``"trial_binned"``
        and ``"time_binned"`` modes.

    Returns
    -------
    matplotlib.figure.Figure

    Raises
    ------
    ValueError
        If *mode* is not one of the valid mode strings.

    Examples
    --------
    Trial-binned grid (matches script Figure 3)::

        defaults = get_analysis_defaults(catalog)
        df_trial = df_wsls[df_wsls["trial_number"] < defaults["max_trial_in_session"]]
        fig = plot_metric_grid(
            df_trial,
            ["win_stay", "lose_switch", "iti", "response_time"],
            mode="trial_binned",
            bin_size=defaults["trial_bin_size"],
            title="Trial-Binned Metrics",
        )

    Session-level summary grid (matches script Figure 1)::

        fig = plot_metric_grid(
            df_wsls,
            ["session_performance", "session_entropy",
             "session_prob_win_stay", "session_prob_lose_switch"],
            mode="session",
            title="Session Summary",
        )
    """
    if mode not in _VALID_MODES:
        raise ValueError(f"mode must be one of {_VALID_MODES!r}; got {mode!r}")

    # -- Filter condition-labelled rows only --------------------------------
    work = df[df["condition"].notna()].copy()
    if work.empty:
        raise ValueError("No rows with a non-null condition found in df.")

    conditions = sorted(work["condition"].dropna().unique())
    cmap = color_map or {}

    # -- Drop metric columns not present in df (warn) -----------------------
    available: list[str] = []
    for col in metric_cols:
        if col in work.columns:
            available.append(col)
        else:
            warnings.warn(
                f"plot_metric_grid: column {col!r} not found in df — skipping.",
                UserWarning,
                stacklevel=2,
            )

    if not available:
        raise ValueError("None of the requested metric_cols are present in df.")

    # -- Grid layout --------------------------------------------------------
    n = len(available)
    actual_ncols = min(n, ncols)
    nrows = math.ceil(n / actual_ncols)

    if figsize is None:
        figsize = (actual_ncols * 4.5, nrows * 3.5)

    fig, axes = plt.subplots(nrows, actual_ncols, figsize=figsize, squeeze=False)

    # -- Lazy imports -------------------------------------------------------
    if mode == "trial_binned":
        from mp_analysis.metrics import compute_trial_bin_means
    elif mode == "time_binned":
        from mp_analysis.metrics import compute_time_bin_means
    else:  # session
        from mp_analysis.stats import grouped_summary

    _group_cols = group_cols or ["condition", "animal_id"]
    _avg_levels = avg_levels or ["session_id"]

    # -- One panel per metric -----------------------------------------------
    for idx, col in enumerate(available):
        row_i, col_i = divmod(idx, actual_ncols)
        ax = axes[row_i][col_i]
        show_legend = idx == 0

        if mode == "trial_binned":
            binned = compute_trial_bin_means(work, col, bin_size)
            # x = bin centre in trial numbers
            max_bin = int(binned["trial_bin"].max()) if not binned.empty else 1
            all_bins = np.arange(1, max_bin + 1)
            x_vals = (all_bins - 1) * bin_size + bin_size / 2
            _plot_binned_lines_on_ax(ax, binned, "trial_bin", x_vals, conditions, cmap, show_legend)
            ax.set_xlabel("Trial", fontsize=8)

        elif mode == "time_binned":
            binned = compute_time_bin_means(work, col, bin_seconds)
            max_bin = int(binned["time_bin"].max()) if not binned.empty else 1
            all_bins = np.arange(1, max_bin + 1)
            x_vals = ((all_bins - 1) * bin_seconds + bin_seconds / 2) / 60.0
            _plot_binned_lines_on_ax(ax, binned, "time_bin", x_vals, conditions, cmap, show_legend)
            ax.set_xlabel("Time (min)", fontsize=8)

        else:  # session
            summary = grouped_summary(work, col, group_cols=_group_cols, avg_levels=_avg_levels)
            _plot_session_lines_on_ax(ax, summary, conditions, show_legend)
            ax.set_xlabel("Condition", fontsize=8)

        ax.set_title(col.replace("_", " ").title(), fontsize=9)
        ax.set_ylabel("mean ± sem", fontsize=8)
        ax.tick_params(labelsize=8)

    # -- Legend on first panel, hide unused axes ----------------------------
    axes[0][0].legend(frameon=False, fontsize=8)

    for idx in range(n, nrows * actual_ncols):
        row_i, col_i = divmod(idx, actual_ncols)
        axes[row_i][col_i].set_visible(False)

    if title:
        fig.suptitle(title, fontsize=13, y=1.01)

    fig.tight_layout()
    return fig
