"""ITI (inter-trial interval) regression and diagnostic plots.

Contains functions for plotting ITI-binned scatter with regression curves,
multi-condition ITI comparisons, and the four-panel ITI diagnostic figure.
"""
from __future__ import annotations

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.figure import Figure

from mp_analysis.viz._style import condition_color

# Tick positions on the log10(ITI/s) x-axis and their display labels.
_ITI_XTICKS: list[tuple[float, str]] = [
    (np.log10(0.5),  "0.5"),
    (np.log10(1.0),  "1"),
    (np.log10(2.0),  "2"),
    (np.log10(5.0),  "5"),
    (np.log10(10.0), "10"),
]


def _iti_equation_str(coef: np.ndarray, poly_order: int) -> str:
    """Format regression coefficients as a human-readable equation string.

    Coefficients are always in numpy convention: ``[highest_power, ..., constant]``.
    For poly_order=0 and 1, coef = ``[slope, intercept]``.
    """
    if poly_order <= 1:
        # coef = [slope, intercept] for both poly_order=0 and poly_order=1
        slope, intercept = float(coef[0]), float(coef[1])
        sign = "+" if intercept >= 0 else "-"
        return f"y = {slope:.3f}\u00b7x {sign} {abs(intercept):.3f}"
    elif poly_order == 2:
        # polyfit deg-2: coef = [a, b, c]
        a, b, c = float(coef[0]), float(coef[1]), float(coef[2])
        b_sign = "+" if b >= 0 else "-"
        c_sign = "+" if c >= 0 else "-"
        return f"y = {a:.3f}\u00b7x\u00b2 {b_sign} {abs(b):.3f}\u00b7x {c_sign} {abs(c):.3f}"
    else:
        terms = []
        deg = len(coef) - 1
        for i, c in enumerate(coef):
            power = deg - i
            if power == 0:
                terms.append(f"{c:+.3f}")
            elif power == 1:
                terms.append(f"{c:+.3f}\u00b7x")
            else:
                terms.append(f"{c:+.3f}\u00b7x^{power}")
        return "y = " + " ".join(terms).lstrip("+").strip()


def plot_iti_regression(
    binned_summary: pd.DataFrame,
    regression_result: dict,
    condition_label: str | None = None,
    ax: plt.Axes | None = None,
    color: str | None = None,
    poly_order: int = 1,
    max_time_ms: float = 11000.0,
    show_bands: bool = False,
) -> plt.Axes:
    """Plot ITI-binned scatter with overlaid polynomial regression curve.

    Designed to be called once per condition and layered onto a shared
    :class:`~matplotlib.axes.Axes` --- returns the axes rather than a Figure
    so callers can overlay multiple conditions.

    .. note::
        The task specification mentions ``regression_result['prediction_x/y']``.
        Those keys are intentionally **not** added to
        :func:`~mp_analysis.iti_analysis.iti_regression` because prediction
        curves are a display concern (x resolution, axis range), not an
        analysis concern.  Instead, this function generates a smooth 200-point
        curve from ``regression_result['coef']`` over
        ``(0, log10(max_time_ms/1000))`` using ``np.polyval`` (poly_order >= 1)
        or the OLS formula (poly_order == 0).

    Parameters
    ----------
    binned_summary : pd.DataFrame
        Output of :func:`~mp_analysis.iti_analysis.iti_binned_summary`.
        Must contain columns ``x``, ``mean``, ``sem``, ``n_total``.
    regression_result : dict
        Output of :func:`~mp_analysis.iti_analysis.iti_regression`.
        Must contain ``coef``, ``r2``.
    condition_label : str or None, optional
        Legend label for this condition.
    ax : plt.Axes or None, optional
        Axes to draw on.  A new figure+axes is created if ``None``.
    color : str or None, optional
        Line/marker color.  Falls back to the first default color cycle color.
    poly_order : int, optional
        Must match the ``poly_order`` used when calling
        :func:`~mp_analysis.iti_analysis.iti_regression`.  Controls both
        curve evaluation and the equation string.  Default 1.
    max_time_ms : float, optional
        Upper bound for the regression x range in ms (strict).  Default
        11 000 ms, matching the clonidine-pilot catalog value.

    Returns
    -------
    matplotlib.axes.Axes
        The axes on which data were drawn.
    """
    if ax is None:
        _, ax = plt.subplots(figsize=(6, 4))

    coef = regression_result["coef"]
    r2 = regression_result["r2"]

    # -- Scatter: binned means with SEM error bars -------------------------
    x_pts = binned_summary["x"].to_numpy(dtype=float)
    y_pts = binned_summary["mean"].to_numpy(dtype=float)
    sem_pts = binned_summary["sem"].to_numpy(dtype=float)
    yerr = np.where(np.isnan(sem_pts), 0.0, sem_pts)

    ax.errorbar(
        x_pts,
        y_pts,
        yerr=yerr,
        fmt="o",
        color=color,
        markersize=5,
        capsize=3,
        linewidth=0,
        elinewidth=1.2,
        label=condition_label,
        zorder=3,
    )

    # -- Smooth prediction curve -------------------------------------------
    if not np.any(np.isnan(coef)):
        x_max = np.log10(max_time_ms / 1000.0)

        # Restrict curve to the regression x range (0 < x < x_max).
        # Extrapolating a polynomial outside the fitted data range produces
        # artefacts --- especially for quadratic fits with few bins (e.g.
        # win-stay clon with n_bins=4 where the data starts at x~0.26).
        x_reg = binned_summary["x"].to_numpy(dtype=float)
        x_reg = x_reg[(x_reg > 0.0) & (x_reg < x_max)]
        if len(x_reg) == 0:
            x_reg = np.array([1e-6, x_max])
        x_fine = np.linspace(float(x_reg.min()), float(x_reg.max()), 200)

        # coef is always [highest_power, ..., constant] (numpy convention)
        y_fine = np.polyval(coef, x_fine)

        ax.plot(x_fine, y_fine, color=color, linewidth=1.8, zorder=2)

        # -- Confidence bands (optional) ----------------------------------
        if show_bands:
            x_reg_pts = binned_summary["x"].to_numpy(dtype=float)
            y_reg_pts = binned_summary["mean"].to_numpy(dtype=float)
            x_mask = (x_reg_pts > 0.0) & (x_reg_pts < np.log10(max_time_ms / 1000.0))
            if np.sum(x_mask) > poly_order + 1:
                x_d = x_reg_pts[x_mask]
                y_d = y_reg_pts[x_mask]
                w = None
                if "n_total" in binned_summary.columns:
                    n_total = binned_summary["n_total"].to_numpy(dtype=float)
                    w = n_total[x_mask] / (10.0 ** x_d)
                lower, upper = _confidence_band(
                    x_fine, coef, poly_order, x_d, y_d, weights=w,
                )
                if lower is not None:
                    ax.fill_between(
                        x_fine, lower, upper,
                        color=color, alpha=0.15, zorder=1,
                    )

    # -- Annotation: R^2 and equation --------------------------------------
    if not np.isnan(r2):
        eq_str = _iti_equation_str(coef, poly_order)
        annotation = f"$R^2 = {r2:.3f}$\n{eq_str}"
        # Place per-condition annotation relative to existing text count
        n_existing = len(ax.texts)
        ax.text(
            0.97,
            0.97 - n_existing * 0.18,
            annotation,
            transform=ax.transAxes,
            fontsize=8,
            verticalalignment="top",
            horizontalalignment="right",
            color=color,
            bbox=dict(boxstyle="round,pad=0.2", facecolor="white", alpha=0.7,
                      edgecolor=color, linewidth=0.8),
        )

    return ax


def plot_iti_comparison(
    df: pd.DataFrame,
    metric_col: str,
    iti_params: dict,
    conditions: list[str] | None = None,
    title: str | None = None,
    results: dict | None = None,
    show_bands: bool = False,
) -> Figure:
    """Overlay ITI-binned scatter + regression curves for all conditions.

    This is the primary ITI figure, matching Matlab's ``logITIvsParam_v2``
    output.  All conditions are plotted on a single set of axes so their
    regression curves can be compared directly.

    Scatter points are **always** drawn for every condition.  A regression
    line is drawn only when the condition has at least ``poly_order + 2``
    bins after applying the regression x-range filter (``0 < x <
    log10(max_time_ms/1000)``).  Conditions with insufficient bins receive
    a "(no fit)" annotation in the legend.

    Calls :func:`~mp_analysis.iti_analysis.run_iti_analysis` internally
    (unless pre-computed *results* are passed), then calls
    :func:`plot_iti_regression` once per condition.

    .. note::
        **Matlab equivalent**: ``logITIvsParam_v2`` produces one set of axes
        per metric with all ``GroupingProp`` levels overlaid.  Layout and
        annotation match; axis tick labels here show ITI in seconds rather
        than raw log10 values.

    Parameters
    ----------
    df : pd.DataFrame
        Trial-level DataFrame with ``iti``, ``condition``, and *metric_col*
        columns.  Rows where ``condition`` is ``None``/``NaN`` are excluded.
    metric_col : str
        Metric to plot (e.g. ``"lose_switch"``, ``"win_stay"``).
    iti_params : dict
        ITI analysis parameters from the catalog
        (``catalog["analysis"]["iti"][metric_col]``).  Keys:
        ``bin_start_ms``, ``bin_step_ms``, ``bin_end_ms``,
        ``poly_order``, ``min_trials_per_bin``, ``regression_max_time_ms``.
    conditions : list[str] or None, optional
        Ordered list of conditions to include.  Defaults to all conditions
        present in *df* (sorted alphabetically).
    title : str or None, optional
        Figure title.  Defaults to *metric_col*.
    results : dict or None, optional
        Pre-computed output of :func:`~mp_analysis.iti_analysis.run_iti_analysis`.
        If provided, skips recomputation.  Useful when the same results are
        needed for multiple plots.

    Returns
    -------
    matplotlib.figure.Figure
    """
    if results is None:
        from mp_analysis.iti_analysis import run_iti_analysis
        work = df[df["condition"].notna()].copy()
        results = run_iti_analysis(work, metric_col, iti_params)

    all_conds = sorted(results.keys())
    conds = conditions if conditions is not None else all_conds

    poly_order = int(iti_params.get("poly_order", 1))
    max_time_ms = float(iti_params.get("regression_max_time_ms", 11000.0))
    min_bins_for_regression = poly_order + 2

    fig, ax = plt.subplots(figsize=(7, 4))

    for cond in conds:
        if cond not in results:
            continue
        color = condition_color(cond)
        reg = results[cond]["regression"]
        has_regression = not np.any(np.isnan(reg["coef"]))

        # Build label: append "(no fit)" when regression is unavailable
        n_bins = int(reg.get("n_bins", 0))
        label = cond if has_regression else f"{cond} (no fit, n={n_bins} bins)"

        plot_iti_regression(
            binned_summary=results[cond]["binned"],
            regression_result=reg,
            condition_label=label,
            ax=ax,
            color=color,
            poly_order=poly_order,
            max_time_ms=max_time_ms,
            show_bands=show_bands,
        )

    # -- X-axis: log10(ITI/s) with human-readable second labels ------------
    x_max = np.log10(max_time_ms / 1000.0)
    visible_ticks = [(xv, lbl) for xv, lbl in _ITI_XTICKS if 0 < xv <= x_max + 0.05]
    ax.set_xticks([xv for xv, _ in visible_ticks])
    ax.set_xticklabels([lbl for _, lbl in visible_ticks])
    ax.set_xlabel("ITI (s)")
    ax.set_ylabel(metric_col.replace("_", " ").title())
    ax.legend(frameon=False)
    ax.set_title(title if title is not None else metric_col.replace("_", " ").title())
    fig.tight_layout()
    return fig


def _confidence_band(x_fine, coef, poly_order, x_data, y_data, weights=None):
    """Approximate 95% simultaneous confidence intervals for regression.

    Delegates to :func:`~mp_analysis.iti_analysis.confidence_bands`.
    Returns ``(lower, upper)`` or ``(None, None)`` if computation fails.
    """
    from mp_analysis.iti_analysis import confidence_bands

    _, lower, upper = confidence_bands(
        x_fine, coef, poly_order, x_data, y_data, weights=weights, alpha=0.05,
    )
    if np.all(np.isnan(lower)):
        return None, None
    return lower, upper


def plot_iti_full(
    df: pd.DataFrame,
    metric_col: str,
    iti_params: dict,
    conditions: list[str] | None = None,
    title: str | None = None,
    results: dict | None = None,
) -> Figure:
    """Five-panel ITI diagnostic figure matching Matlab ``logITIvsParam_v2``.

    Layout (2x3 grid):

    * **[1] Top-left**: ITI histogram (step plot, log x-axis).
    * **[2] Top-right**: Cumulative CDF (step plot, log x-axis).
    * **[3] Bottom-left**: Regression scatter + curve + confidence bands.
    * **[4] Bottom-middle**: Trial counts (horizontal range + dot, log x).
    * **[5] Bottom-right**: Regression coefficient histogram + t-test.

    Parameters
    ----------
    df : pd.DataFrame
        Trial-level DataFrame.
    metric_col : str
        Behavioral metric column.
    iti_params : dict
        ITI analysis parameters from catalog.
    conditions : list[str] or None, optional
        Conditions to include.  Default: all.
    title : str or None, optional
        Figure super-title.
    results : dict or None, optional
        Pre-computed output of :func:`~mp_analysis.iti_analysis.run_iti_analysis`.
        If provided, skips recomputation.

    Returns
    -------
    matplotlib.figure.Figure
    """
    from scipy import stats as sp_stats

    from mp_analysis.iti_analysis import make_iti_bins, run_iti_analysis
    from mp_analysis.stats import ks_test

    work = df[df["condition"].notna()].copy()
    if results is None:
        results = run_iti_analysis(work, metric_col, iti_params)

    all_conds = sorted(results.keys())
    conds = conditions if conditions is not None else all_conds

    poly_order = int(iti_params.get("poly_order", 1))
    max_time_ms = float(iti_params.get("regression_max_time_ms", 11000.0))
    min_trials = int(iti_params.get("min_trials_per_bin", 60))
    bin_step_ms = int(iti_params.get("bin_step_ms", 700))
    x_max_log = np.log10(max_time_ms / 1000.0)
    bin_edges = make_iti_bins(
        iti_params["bin_start_ms"], iti_params["bin_step_ms"], iti_params["bin_end_ms"],
    )

    fig = plt.figure(figsize=(14, 9))
    ax_hist = fig.add_subplot(2, 3, 1)
    ax_cdf = fig.add_subplot(2, 3, 2)
    ax_reg = fig.add_subplot(2, 3, 4)
    ax_counts = fig.add_subplot(2, 3, 5)
    ax_slopes = fig.add_subplot(2, 3, 6)

    iti_arrays = {}
    pooled_coefs = {}

    for cond in conds:
        if cond not in results:
            continue
        color = condition_color(cond)
        binned = results[cond]["binned"]
        reg = results[cond]["regression"]

        cond_df = work[work["condition"] == cond]
        iti_sec = cond_df["iti"].dropna().values / 1000.0
        iti_arrays[cond] = iti_sec

        # [1] Histogram (step plot, log x-axis — matching Matlab stairs)
        hist_edges = bin_edges / 1000.0
        counts, _ = np.histogram(iti_sec, bins=hist_edges)
        ax_hist.step(hist_edges[:-1], counts, where="post", color=color, label=cond)

        # [2] CDF (step plot, log x-axis — matching Matlab cumulative PDF)
        cdf_bins = np.arange(0.1, 50.001, 0.1)
        cdf_counts, _ = np.histogram(iti_sec, bins=cdf_bins)
        cdf = np.cumsum(cdf_counts) / max(1, len(iti_sec))
        ax_cdf.step(cdf_bins[:-1], cdf, where="post", color=color, label=cond)

        # [3] Regression scatter + curve + confidence bands
        has_reg = not np.any(np.isnan(reg["coef"]))
        if len(binned) > 0:
            x_pts = binned["x"].to_numpy(dtype=float)
            y_pts = binned["mean"].to_numpy(dtype=float)
            sem_pts = binned["sem"].to_numpy(dtype=float)
            yerr = np.where(np.isnan(sem_pts), 0.0, sem_pts)
            ax_reg.errorbar(
                x_pts, y_pts, yerr=yerr, fmt="o", color=color,
                markersize=5, capsize=3, linewidth=0, elinewidth=1.2,
                markerfacecolor="none", markeredgecolor=color,
                label=cond if has_reg else f"{cond} (no fit)", zorder=3,
            )

        if has_reg:
            coef = reg["coef"]
            x_reg = binned["x"].to_numpy(dtype=float)
            mask_reg = (x_reg > 0) & (x_reg < x_max_log)
            x_data = x_reg[mask_reg]
            y_data = binned["mean"].to_numpy(dtype=float)[mask_reg]

            if len(x_data) > 0:
                x_fine = np.linspace(float(x_data.min()), float(x_data.max()), 200)
                # coef is always [highest_power, ..., constant] (numpy convention)
                y_fine = np.polyval(coef, x_fine)
                ax_reg.plot(x_fine, y_fine, color=color, linewidth=1.5, zorder=2)

                # Confidence bands (dotted lines — Matlab style)
                # Pass weights when poly_order > 0 (weighted fitnlm in Matlab)
                cb_weights = None
                if poly_order > 0 and "n_total" in binned.columns:
                    n_total_arr = binned["n_total"].to_numpy(dtype=float)[mask_reg]
                    cb_weights = n_total_arr / (10.0 ** x_data)
                ci_lo, ci_hi = _confidence_band(
                    x_fine, coef, max(1, poly_order), x_data, y_data,
                    weights=cb_weights,
                )
                if ci_lo is not None:
                    ax_reg.plot(x_fine, ci_lo, ":", color=color, linewidth=1, alpha=0.7)
                    ax_reg.plot(x_fine, ci_hi, ":", color=color, linewidth=1, alpha=0.7)

            pooled_coefs[cond] = coef

            # R² annotation
            r2 = reg["r2"]
            n_existing = len(ax_reg.texts)
            ax_reg.text(
                0.97, 0.97 - n_existing * 0.12, f"R²={r2:.3f}",
                transform=ax_reg.transAxes, fontsize=8,
                va="top", ha="right", color=color,
            )

        # [4] Trial counts (Matlab style: horizontal range + median dot)
        if len(iti_sec) > 0:
            p20, median, p80 = np.percentile(iti_sec, [20, 50, 80])
            ax_counts.plot([p20, p80], [len(iti_sec)] * 2,
                           "-", color=color, linewidth=1.5)
            ax_counts.plot(median, len(iti_sec), "o", color=color,
                           markersize=6, label=cond)

    # Magenta dotted regression line through trial count medians (Matlab style: 'm:')
    # FIX (issue 2.1): Matlab regresses log10(median_ITI) ~ numTrials:
    #   y = log10(median_vec), x = numTR_vec
    #   [B,...] = regress(y, [ones(n,1), x])
    #   plot: x-axis = 10^(B(1)+B(2)*numTR), y-axis = numTR
    # Previously, Python regressed numTrials ~ log10(median_ITI) (swapped).
    medians_x, counts_y = [], []
    for cond in conds:
        cond_iti = work[work["condition"] == cond]["iti"].dropna() / 1000.0
        if len(cond_iti) > 0:
            medians_x.append(float(np.median(cond_iti)))
            counts_y.append(len(cond_iti))
    if len(medians_x) >= 2:
        mx = np.array(medians_x)
        my = np.array(counts_y, dtype=float)
        # Matlab: y=log10(median), x=numTR → regress(log10(median), [ones, numTR])
        log_medians = np.log10(mx)
        X_design = np.column_stack([np.ones_like(my), my])
        B, _, _, _ = np.linalg.lstsq(X_design, log_medians, rcond=None)
        # B = [intercept, slope] so log10(median_ITI) = B[0] + B[1]*numTR
        # Plot: x-axis = 10^(B[0]+B[1]*numTR), y-axis = numTR
        numTR_range = np.linspace(min(my), max(my), 100)
        iti_pred = 10.0 ** (B[0] + B[1] * numTR_range)
        valid = iti_pred > 0
        if valid.any():
            ax_counts.plot(iti_pred[valid], numTR_range[valid], ":", color="magenta", linewidth=1)
        # Compute R² and stats for annotation
        from mp_analysis.stats import rsquare as _rsquare
        r2_res = _rsquare(log_medians, B[0] + B[1] * my)
        n_pts = len(my)
        if n_pts > 2:
            r2 = r2_res["r2"]
            f_stat = r2 / ((1 - r2) / (n_pts - 2)) if r2 < 1 else float("nan")
            from scipy.stats import f as f_dist
            p_val = float(f_dist.sf(f_stat, 1, n_pts - 2)) if not np.isnan(f_stat) else float("nan")
            ax_counts.set_title(f"R={r2:.3f}; F={f_stat:.3f}; P={p_val:.4f}", fontsize=8)
        elif n_pts == 2:
            ax_counts.text(0.5, 0.97, "R=1; F=NaN; P=NaN",
                           transform=ax_counts.transAxes, fontsize=8,
                           ha="center", va="top", color="magenta")

    # [5] Slope histogram + one-sample t-test
    # With standardized coef format [highest_power, ..., constant]:
    # - Histogram: always coef[0] (highest-order term: slope for linear,
    #   quadratic coeff for poly_order=2).
    # - t-test: Matlab tests coef[1] for poly_order>0 (linear term in
    #   quadratic), coef[0] (slope) for poly_order=0.  Since coef[0] is
    #   now the slope for poly_order=0, we use coef[0] for poly_order<=1
    #   and coef[1] for poly_order>=2.
    hist_vals = {}   # for histogram display
    ttest_vals = []  # for t-test
    for cond, coef in pooled_coefs.items():
        hist_vals[cond] = coef[0]   # highest-order term (always)
        if poly_order <= 1:
            ttest_vals.append(coef[0])  # slope
        else:
            ttest_vals.append(coef[1])  # linear term in higher-order poly

    if hist_vals:
        all_hv = np.array(list(hist_vals.values()))
        # Matlab: bins = linspace(min, max, 10), then hist per group with unfilled bars
        if len(all_hv) >= 2 and all_hv.max() > all_hv.min():
            hist_bins = np.linspace(all_hv.min(), all_hv.max(), 10)
        else:
            hist_bins = np.linspace(all_hv.min() - 0.5, all_hv.max() + 0.5, 10)
        for cond, hv in hist_vals.items():
            # Matlab: bar(x, n, 1, 'EdgeColor', color, 'FaceColor', 'none')
            ax_slopes.hist(
                [hv], bins=hist_bins, edgecolor=condition_color(cond),
                facecolor="none", linewidth=1.5, label=cond,
            )
        ax_slopes.set_xlabel("regression coefficient")
        ax_slopes.set_ylabel("slope")
        ax_slopes.set_ylim(0, 2.2)

    ttest_arr = np.array(ttest_vals)
    if len(ttest_arr) >= 2:
        t_res = sp_stats.ttest_1samp(ttest_arr, 0)
        ax_slopes.set_title(
            f"tstat: {t_res.statistic:.4f}; p: {t_res.pvalue:.7f}; df: {len(ttest_arr)-1}",
            fontsize=8,
        )

    # KS test annotation
    if len(iti_arrays) == 2:
        keys = list(iti_arrays.keys())
        ks = ks_test(iti_arrays[keys[0]], iti_arrays[keys[1]])
        ax_cdf.text(
            0.5, 0.6, f"{keys[0]}-{keys[1]}; P(ks) = {ks['p_value']:.3e}",
            transform=ax_cdf.transAxes, fontsize=8, ha="center",
        )

    # Format axes
    for ax in [ax_hist, ax_cdf, ax_counts]:
        ax.set_xscale("log")
        ax.set_xlim(1, 100)

    ax_hist.set_xlabel("ITI")
    ax_hist.set_ylabel("count")
    ax_hist.legend(fontsize=8)
    ax_hist.set_title(
        f"delta t: {bin_step_ms}  ; nSamples Threshold: {min_trials}; "
        f"Polynomial Order: {poly_order}", fontsize=9,
    )

    ax_cdf.set_xlabel("ITI")
    ax_cdf.set_ylabel("cum PDF")

    visible_ticks = [(xv, lbl) for xv, lbl in _ITI_XTICKS if 0 < xv <= x_max_log + 0.05]
    ax_reg.set_xticks([xv for xv, _ in visible_ticks])
    ax_reg.set_xticklabels([lbl for _, lbl in visible_ticks])
    ax_reg.set_xlabel("ITI")
    ax_reg.set_ylabel(metric_col)
    ax_reg.legend(frameon=False, fontsize=7)

    # Title for regression panel matching Matlab format
    for cond in conds:
        if cond in results:
            reg = results[cond]["regression"]
            if not np.isnan(reg.get("r2_adj", float("nan"))):
                n_bins = reg["n_bins"]
                df_val = n_bins - (poly_order + 1)
                ax_reg.set_title(
                    f"Polynomial fit (order={poly_order}); df={df_val}; "
                    f"R^2 adjusted={reg['r2_adj']:.5f}", fontsize=9,
                )
                break

    ax_counts.set_xlabel("ITI")
    ax_counts.set_ylabel("# trials")
    # Ensure y-axis stays positive (trial counts can't be negative)
    if counts_y:
        y_lo = min(counts_y) * 0.8
        y_hi = max(counts_y) * 1.1
        ax_counts.set_ylim(max(0, y_lo), y_hi)

    fig.suptitle(title or f"ITI Analysis: {metric_col}", fontsize=14)
    fig.tight_layout()
    return fig
