"""Session-level visualization functions.

Contains plots for inspecting individual sessions (trial-by-trial diagnostics)
and experiment-wide session overviews (metric timelines across dates).
"""
from __future__ import annotations

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.figure import Figure

from mp_analysis.viz._style import _LOSE_COLOR, _WIN_COLOR, condition_color


def plot_session_summary(
    df: pd.DataFrame,
    session_id: str,
    window: int = 10,
) -> Figure:
    """Three-panel within-session diagnostic plot.

    All three panels share the x-axis (trial number within the session):

    * **Top** — choice scatter: each trial is a dot at y=0 (L) or y=1 (R),
      coloured green (win) or red (loss).
    * **Middle** — rolling performance: fraction of wins over a sliding
      window of *window* trials.
    * **Bottom** — rolling choice probability: P(R) over the same window.

    .. note::
        **No direct Matlab equivalent.** The Matlab pipeline
        (``computeSessPerformance``) produces session-level aggregate
        statistics only (``PercentCorrectChoice``, ``ProbR``).  This
        trial-by-trial rolling view is a Python-side diagnostic addition.

    Parameters
    ----------
    df : pd.DataFrame
        Trial-level DataFrame as returned by
        :func:`~mp_analysis.io.load_experiment`.  Must contain
        ``session_id``, ``trial_number``, ``well_id`` (``"L"``/``"R"``),
        and ``error_flg`` (0=win, 1=loss) columns.
    session_id : str
        Which session to plot.  Rows where
        ``df["session_id"] != session_id`` are ignored.
    window : int, optional
        Rolling window size in trials for panels 2 and 3.  Default 10.

    Returns
    -------
    matplotlib.figure.Figure
        The completed figure.  Callers are responsible for saving or
        displaying; this function never calls ``plt.show()``.

    Raises
    ------
    ValueError
        If no rows in *df* match *session_id*.
    """
    from mp_analysis.metrics import choice_probability, performance

    sess = df[df["session_id"] == session_id].copy()
    if sess.empty:
        raise ValueError(f"No trials found for session_id='{session_id}'")

    sess = sess.sort_values("trial_number").reset_index(drop=True)

    trials = sess["trial_number"].to_numpy()
    choices_bin = sess["well_id"].map({"L": 0.0, "R": 1.0}).to_numpy()
    wins = (sess["error_flg"] == 0).to_numpy()

    perf = performance(sess["error_flg"], window=window).to_numpy()
    prob_r = choice_probability(sess["well_id"], window=window).to_numpy()

    # -- Build figure ------------------------------------------------------
    fig, axes = plt.subplots(
        3,
        1,
        figsize=(10, 6),
        sharex=True,
        gridspec_kw={"height_ratios": [1.2, 1, 1]},
    )

    # -- Panel 1: choice dots ----------------------------------------------
    ax0 = axes[0]
    dot_colors = np.where(wins, _WIN_COLOR, _LOSE_COLOR)
    ax0.scatter(trials, choices_bin, c=dot_colors, s=12, linewidths=0, zorder=2)
    ax0.set_yticks([0, 1])
    ax0.set_yticklabels(["L", "R"])
    ax0.set_ylabel("Choice")
    ax0.set_ylim(-0.4, 1.4)

    # -- Panel 2: rolling performance --------------------------------------
    ax1 = axes[1]
    ax1.plot(trials, perf, color="#333333", linewidth=1.5)
    ax1.axhline(0.5, color="#999999", linewidth=0.8, linestyle="--")
    ax1.set_ylim(0, 1)
    ax1.set_ylabel(f"Performance\n(w={window})")

    # -- Panel 3: rolling choice probability --------------------------------
    ax2 = axes[2]
    ax2.plot(trials, prob_r, color="#333333", linewidth=1.5)
    ax2.axhline(0.5, color="#999999", linewidth=0.8, linestyle="--")
    ax2.set_ylim(0, 1)
    ax2.set_ylabel(f"P(R)\n(w={window})")
    ax2.set_xlabel("Trial number")

    fig.suptitle(session_id, fontsize=14)
    fig.tight_layout()

    return fig


def plot_session_overview(
    df: pd.DataFrame,
    catalog: dict | None = None,
    metrics: list[str] | None = None,
) -> Figure:
    """Multi-panel session-level overview across experiment timeline.

    Each panel shows one metric as a function of session date, with points
    coloured by condition and lines connecting the same animal across days.

    Parameters
    ----------
    df : pd.DataFrame
        Trial-level DataFrame.  Should contain ``session_id``, ``animal_id``,
        ``condition``, ``session_date``, and the metric columns.
    catalog : dict or None, optional
        Experiment catalog (currently unused, reserved for future metadata).
    metrics : list[str] or None, optional
        Session-level metric columns to plot.  Default:
        ``["session_performance", "session_entropy",
        "session_prob_win_stay", "session_prob_lose_switch",
        "session_num_trials"]``.

    Returns
    -------
    matplotlib.figure.Figure
    """
    from mp_analysis.metrics import add_session_metrics

    # Ensure session metrics are computed
    if "session_performance" not in df.columns:
        work = add_session_metrics(df)
    else:
        work = df.copy()

    if metrics is None:
        metrics = [
            "session_performance",
            "session_entropy",
            "session_prob_win_stay",
            "session_prob_lose_switch",
            "session_num_trials",
        ]
    # Filter to metrics that exist
    metrics = [m for m in metrics if m in work.columns]
    if not metrics:
        metrics = ["session_performance"]  # fallback

    n_metrics = len(metrics)
    fig, axes = plt.subplots(n_metrics, 1, figsize=(10, 3 * n_metrics), sharex=True)
    if n_metrics == 1:
        axes = [axes]

    # Get one row per session (session-level values are constant within session)
    session_df = (
        work.groupby(["session_id", "animal_id", "session_date", "condition"])
        .first()
        .reset_index()
    )

    # Convert dates to sorted positions
    dates = sorted(session_df["session_date"].unique())
    date_pos = {d: i for i, d in enumerate(dates)}

    for mi, metric in enumerate(metrics):
        ax = axes[mi]

        # Draw lines connecting same animal across sessions
        for animal, adf in session_df.groupby("animal_id"):
            adf = adf.sort_values("session_date")
            xs = [date_pos[d] for d in adf["session_date"]]
            ys = adf[metric].values
            ax.plot(xs, ys, color="#CCCCCC", linewidth=0.8, zorder=1)

        # Draw dots coloured by condition
        for _, row in session_df.iterrows():
            x = date_pos[row["session_date"]]
            y = row[metric]
            color = condition_color(str(row["condition"])) if pd.notna(row["condition"]) else "#999999"
            ax.scatter(x, y, color=color, s=40, zorder=3, edgecolors="white", linewidths=0.5)

        ax.set_ylabel(metric.replace("session_", "").replace("_", " ").title())
        if mi == 0:
            # Add condition legend from first panel
            legend_conds = session_df["condition"].dropna().unique()
            for cond in sorted(legend_conds):
                ax.scatter([], [], color=condition_color(str(cond)), label=str(cond), s=40)
            ax.legend(frameon=False, loc="upper right")

    # X-axis on bottom panel
    axes[-1].set_xticks(range(len(dates)))
    axes[-1].set_xticklabels(dates, rotation=45, ha="right")
    axes[-1].set_xlabel("Session Date")

    fig.suptitle("Session Overview", fontsize=14)
    fig.tight_layout()
    return fig


def plot_session_detailed(
    df: pd.DataFrame,
    session_id: str,
    panels: list[str] | None = None,
    window: int = 10,
) -> Figure:
    """Multi-panel detailed session plot with selectable panels.

    Parameters
    ----------
    df : pd.DataFrame
        Trial-level DataFrame.
    session_id : str
        Session to plot.
    panels : list[str] or None, optional
        Which panels to include.  Default: all available.
        Options: ``"choice"``, ``"performance"``, ``"prob_r"``,
        ``"response_time"``, ``"licks"``, ``"lr_summary"``.
    window : int, optional
        Rolling window size.

    Returns
    -------
    Figure
    """
    import warnings
    from mp_analysis.metrics import choice_probability, performance

    sess = df[df["session_id"] == session_id].copy()
    if sess.empty:
        fig, ax = plt.subplots()
        ax.text(0.5, 0.5, f"No data for session {session_id}",
                transform=ax.transAxes, ha="center")
        return fig

    _ALL_PANELS = ["choice", "performance", "prob_r", "response_time", "licks", "lr_summary"]
    if panels is None:
        panels = _ALL_PANELS

    # Filter to available panels
    available = []
    for p in panels:
        if p in ("choice",):
            if "well_id" in sess.columns and "error_flg" in sess.columns:
                available.append(p)
            else:
                warnings.warn(f"Skipping panel '{p}': missing columns", stacklevel=2)
        elif p == "performance":
            if "error_flg" in sess.columns:
                available.append(p)
        elif p == "prob_r":
            if "well_id" in sess.columns:
                available.append(p)
        elif p == "response_time":
            if "response_time" in sess.columns:
                available.append(p)
            else:
                warnings.warn(f"Skipping panel '{p}': missing 'response_time'", stacklevel=2)
        elif p == "licks":
            if "licks_total" in sess.columns:
                available.append(p)
            else:
                warnings.warn(f"Skipping panel '{p}': missing 'licks_total'", stacklevel=2)
        elif p == "lr_summary":
            if "well_id" in sess.columns:
                available.append(p)

    if not available:
        fig, ax = plt.subplots()
        ax.text(0.5, 0.5, "No panels available", transform=ax.transAxes, ha="center")
        return fig

    n_panels = len(available)
    fig, axes = plt.subplots(n_panels, 1, figsize=(10, 2.5 * n_panels), sharex=False)
    if n_panels == 1:
        axes = [axes]

    trial_nums = sess["trial_number"].values

    for ax, panel in zip(axes, available):
        if panel == "choice":
            choice_num = (sess["well_id"] == "R").astype(float)
            wins = sess["error_flg"] == 0
            ax.scatter(trial_nums[wins], choice_num.values[wins],
                       c=_WIN_COLOR, s=15, alpha=0.6, label="Win")
            ax.scatter(trial_nums[~wins], choice_num.values[~wins],
                       c=_LOSE_COLOR, s=15, alpha=0.6, label="Loss")
            ax.set_yticks([0, 1])
            ax.set_yticklabels(["L", "R"])
            ax.set_ylabel("Choice")
            ax.legend(frameon=False, fontsize=7)

        elif panel == "performance":
            # `performance` already computes the win rate as (1 - error_flg)
            # rolling-averaged, so pass error_flg directly. Passing
            # `1 - error_flg` here double-inverted it into the LOSS rate while
            # still labelling the panel "Performance" (the sibling plot_session
            # at the top of this module gets this right).
            perf = performance(sess["error_flg"], window=window)
            ax.plot(trial_nums, perf.values, color="steelblue", linewidth=1)
            ax.axhline(0.5, color="gray", linestyle="--", linewidth=0.8)
            ax.set_ylabel("Performance")
            ax.set_ylim(0, 1)

        elif panel == "prob_r":
            pr = choice_probability(
                (sess["well_id"] == "R").astype(float), window=window,
            )
            ax.plot(trial_nums, pr.values, color="orange", linewidth=1)
            ax.axhline(0.5, color="gray", linestyle="--", linewidth=0.8)
            ax.set_ylabel("P(R)")
            ax.set_ylim(0, 1)

        elif panel == "response_time":
            rt = sess["response_time"].values
            ax.bar(trial_nums, rt, width=0.8, color="goldenrod", alpha=0.7)
            ax.set_ylabel("Response Time (ms)")

        elif panel == "licks":
            licks = sess["licks_total"].values
            ax.bar(trial_nums, licks, width=0.8, color="mediumpurple", alpha=0.7)
            ax.set_ylabel("Lick Count")

        elif panel == "lr_summary":
            l_count = (sess["well_id"] == "L").sum()
            r_count = (sess["well_id"] == "R").sum()
            l_wins = ((sess["well_id"] == "L") & (sess["error_flg"] == 0)).sum()
            r_wins = ((sess["well_id"] == "R") & (sess["error_flg"] == 0)).sum()
            x = [0, 1, 2, 3]
            heights = [l_count, r_count, l_wins, r_wins]
            colors = ["#4477AA", "#EE6677", "#228833", "#CCBB44"]
            ax.bar(x, heights, color=colors, alpha=0.8)
            ax.set_xticks(x)
            ax.set_xticklabels(["L choices", "R choices", "L wins", "R wins"])
            ax.set_ylabel("Count")

    axes[-1].set_xlabel("Trial Number")
    fig.suptitle(f"Session: {session_id}", fontsize=12)
    fig.tight_layout()
    return fig
