"""General-purpose grouped statistics for matching pennies experiments.

Provides flexible hierarchical averaging (replacing Matlab ``makeDS``),
R-squared computation (replacing Matlab ``rsquare``), OLS correlation
(replacing Matlab ``corr``), and thin wrappers around scipy hypothesis tests.
"""

from __future__ import annotations

from typing import Any, Callable

import numpy as np
import pandas as pd
from scipy import stats as sp_stats


# ---------------------------------------------------------------------------
# Grouped summary (replaces Matlab makeDS)
# ---------------------------------------------------------------------------


def grouped_summary(
    df: pd.DataFrame,
    metric_col: str,
    group_cols: list[str],
    avg_levels: list[str] | None = None,
    stat_func: str | Callable = "mean",
) -> pd.DataFrame:
    """Compute grouped summary statistics with optional hierarchical averaging.

    This is the Python equivalent of Matlab's ``makeDS``.  It supports
    arbitrary grouping columns and averaging hierarchies.

    Parameters
    ----------
    df : pd.DataFrame
        Trial-level DataFrame.
    metric_col : str
        Column to aggregate.  NaN values are excluded.
    group_cols : list[str]
        Output grouping columns (appear in the result).
    avg_levels : list[str] or None, optional
        Columns to average over *before* the final grouping, applied in order.
        Each level collapses one dimension.

        * ``None`` or ``[]`` — pool all trials directly (no hierarchy).
        * ``["session_id"]`` — average within sessions first, then within
          animals (if ``animal_id`` is present), then across animals per
          *group_cols*.  This reproduces the Matlab ``avgLevel={'Ses_id'}``
          pattern.
        * ``["session_id", "animal_id"]`` — average within sessions, then
          within animals, then pool.

        At each level, the function groups by ``[level_col] + group_cols +
        remaining_levels`` and computes the stat, removing one dimension.
        After all levels are consumed, the final aggregation produces
        mean/SEM/count per *group_cols*.
    stat_func : str or callable, optional
        ``"mean"`` (default), ``"median"``, or a callable
        ``(pd.Series) -> float``.

    Returns
    -------
    pd.DataFrame
        Columns: ``[*group_cols, "mean", "sem", "count"]`` (column is named
        ``"median"`` instead of ``"mean"`` when ``stat_func="median"``).
    """
    if avg_levels is None:
        avg_levels = []

    # Resolve stat function
    func, label = _resolve_stat_func(stat_func)

    # Determine which columns we need to keep around
    keep_cols = list(group_cols)
    for lvl in avg_levels:
        if lvl in df.columns and lvl not in keep_cols:
            keep_cols.append(lvl)
    # Also carry animal_id through if it exists and is needed for hierarchy
    if "animal_id" in df.columns and "animal_id" not in keep_cols:
        keep_cols.append("animal_id")

    work = df[keep_cols + [metric_col]].copy()

    # Apply hierarchical averaging levels in order
    remaining = list(avg_levels)
    for lvl in avg_levels:
        if lvl not in work.columns:
            remaining.remove(lvl)
            continue
        # Group by this level + all other carried columns, compute stat
        others = [c for c in remaining if c != lvl and c in work.columns]
        # Include animal_id if it's around and not in group_cols
        extra = []
        if (
            "animal_id" in work.columns
            and "animal_id" not in group_cols
            and "animal_id" != lvl
            and "animal_id" not in others
        ):
            extra = ["animal_id"]
        step_group = [lvl] + extra + others + list(group_cols)
        # Deduplicate while preserving order
        step_group = list(dict.fromkeys(step_group))
        work = (
            work.groupby(step_group, sort=True)[metric_col]
            .agg(func)
            .reset_index()
        )
        # Drop the averaged level column — it has been collapsed
        work = work.drop(columns=[lvl])
        remaining.remove(lvl)

    # If animal_id is present but not in group_cols, average across sessions
    # within each animal before the final aggregation
    if "animal_id" in work.columns and "animal_id" not in group_cols:
        animal_group = ["animal_id"] + list(group_cols)
        animal_group = list(dict.fromkeys(animal_group))
        work = (
            work.groupby(animal_group, sort=True)[metric_col]
            .agg(func)
            .reset_index()
        )

    # Final aggregation: stat + SEM + count per group_cols
    if label == "meanci":
        return _meanci_agg(work, metric_col, group_cols)

    if group_cols:
        agg = (
            work.groupby(list(group_cols), sort=True)[metric_col]
            .agg(
                **{
                    label: func,
                    "sem": lambda x: x.sem(skipna=True),
                    "count": lambda x: x.notna().sum(),
                },
            )
            .reset_index()
        )
    else:
        # No grouping — single-row result
        series = work[metric_col]
        agg = pd.DataFrame(
            {
                label: [func(series)],
                "sem": [series.sem(skipna=True)],
                "count": [series.notna().sum()],
            }
        )

    return agg


def _meanci_agg(
    work: pd.DataFrame,
    metric_col: str,
    group_cols: list[str],
) -> pd.DataFrame:
    """Aggregate with 95% mean confidence interval bounds.

    Returns DataFrame with ``[*group_cols, "ci_lower", "ci_upper", "count"]``.
    """

    def _ci(s: pd.Series) -> pd.Series:
        vals = s.dropna()
        n = len(vals)
        if n < 2:
            return pd.Series(
                {"ci_lower": float("nan"), "ci_upper": float("nan"), "count": n}
            )
        m = vals.mean()
        se = vals.sem()
        t_crit = float(sp_stats.t.ppf(0.975, n - 1))
        return pd.Series(
            {"ci_lower": m - t_crit * se, "ci_upper": m + t_crit * se, "count": n}
        )

    if group_cols:
        agg = (
            work.groupby(list(group_cols), sort=True)[metric_col]
            .apply(_ci)
            .unstack()
            .reset_index()
        )
    else:
        row = _ci(work[metric_col])
        agg = pd.DataFrame([row])

    agg["count"] = agg["count"].astype(int)
    return agg


def _resolve_stat_func(
    stat_func: str | Callable,
) -> tuple[Callable, str]:
    """Return (callable, column_label) for the given stat specification."""
    if stat_func == "mean":
        return (lambda x: x.mean(skipna=True), "mean")
    elif stat_func == "median":
        return (lambda x: x.median(skipna=True), "median")
    elif stat_func == "sem":
        return (lambda x: x.sem(skipna=True), "sem")
    elif stat_func == "meanci":
        # Special: handled separately in grouped_summary via _meanci_agg
        return (lambda x: x.mean(skipna=True), "meanci")
    elif callable(stat_func):
        return (stat_func, "mean")
    else:
        raise ValueError(
            f"stat_func must be 'mean', 'median', 'sem', 'meanci', "
            f"or a callable, got {stat_func!r}"
        )


# ---------------------------------------------------------------------------
# R-squared (replaces Matlab rsquare.m)
# ---------------------------------------------------------------------------


def rsquare(
    y_actual: np.ndarray,
    y_predicted: np.ndarray,
    with_constant: bool = True,
) -> dict[str, float]:
    """Compute coefficient of determination (R-squared) and RMSE.

    Parameters
    ----------
    y_actual : array-like
        Observed values.
    y_predicted : array-like
        Model-predicted values (same length as *y_actual*).
    with_constant : bool, optional
        If ``True`` (default), use centered R-squared:
        ``R² = 1 - SS_res / SS_tot`` where ``SS_tot = sum((y - mean(y))²)``.
        If ``False``, use uncentered:
        ``R² = 1 - SS_res / sum(y²)``.

    Returns
    -------
    dict
        ``{"r2": float, "rmse": float}``.  Returns NaN R² if the total
        sum of squares is zero.
    """
    y_actual = np.asarray(y_actual, dtype=float)
    y_predicted = np.asarray(y_predicted, dtype=float)

    # Filter NaN (matching Matlab: exclude rows where either is NaN)
    mask = ~(np.isnan(y_actual) | np.isnan(y_predicted))
    y_actual = y_actual[mask]
    y_predicted = y_predicted[mask]

    if len(y_actual) == 0:
        return {"r2": float("nan"), "rmse": float("nan")}

    ss_res = np.sum((y_actual - y_predicted) ** 2)
    rmse = float(np.sqrt(np.mean((y_actual - y_predicted) ** 2)))

    if with_constant:
        ss_tot = np.sum((y_actual - np.mean(y_actual)) ** 2)
    else:
        ss_tot = np.sum(y_actual**2)

    if ss_tot == 0:
        r2 = float("nan")
    else:
        r2 = float(1.0 - ss_res / ss_tot)

    return {"r2": r2, "rmse": rmse}


# ---------------------------------------------------------------------------
# Correlation / OLS regression (replaces Matlab corr.m)
# ---------------------------------------------------------------------------


def correlation(
    df: pd.DataFrame,
    x_col: str,
    y_col: str,
    group_col: str | None = None,
) -> pd.DataFrame:
    """OLS regression between two variables, optionally grouped.

    Parameters
    ----------
    df : pd.DataFrame
        DataFrame with at least *x_col* and *y_col*.
    x_col, y_col : str
        Column names for the independent and dependent variables.
    group_col : str or None, optional
        If provided, fit separate regressions per group.

    Returns
    -------
    pd.DataFrame
        One row per group (or one row total).  Columns:
        ``[group_col?, "slope", "intercept", "r2", "r2_adj",
        "f_stat", "p_value", "n"]``.
    """
    if group_col is not None:
        groups = df.groupby(group_col, sort=True)
    else:
        groups = [("_all_", df)]

    rows: list[dict[str, Any]] = []
    for name, grp in groups:
        row = _ols_regression(grp[x_col].values, grp[y_col].values)
        if group_col is not None:
            row[group_col] = name
        rows.append(row)

    result = pd.DataFrame(rows)
    # Reorder columns so group_col is first if present
    if group_col is not None and group_col in result.columns:
        cols = [group_col] + [c for c in result.columns if c != group_col]
        result = result[cols]
    return result


def _ols_regression(x: np.ndarray, y: np.ndarray) -> dict[str, float]:
    """Fit simple OLS y = intercept + slope * x."""
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)

    mask = ~(np.isnan(x) | np.isnan(y))
    x, y = x[mask], y[mask]
    n = len(x)

    nan_result = {
        "slope": float("nan"),
        "intercept": float("nan"),
        "r2": float("nan"),
        "r2_adj": float("nan"),
        "f_stat": float("nan"),
        "p_value": float("nan"),
        "n": n,
    }

    if n < 3:
        return nan_result

    # OLS: y = a + b*x via np.polyfit
    coef = np.polyfit(x, y, 1)
    slope, intercept = float(coef[0]), float(coef[1])
    y_pred = intercept + slope * x

    r2_result = rsquare(y, y_pred, with_constant=True)
    r2 = r2_result["r2"]

    if np.isnan(r2) or r2 == 1.0:
        return {
            "slope": slope,
            "intercept": intercept,
            "r2": r2,
            "r2_adj": r2,
            "f_stat": float("nan"),
            "p_value": float("nan"),
            "n": n,
        }

    # Adjusted R²
    r2_adj = 1.0 - (1.0 - r2) * (n - 1) / (n - 2) if n > 2 else float("nan")

    # F-statistic: F = (R² / 1) / ((1 - R²) / (n - 2))
    denom = (1.0 - r2) / (n - 2)
    f_stat = r2 / denom if denom > 0 else float("nan")
    p_value = float(sp_stats.f.sf(f_stat, 1, n - 2)) if not np.isnan(f_stat) else float("nan")

    return {
        "slope": slope,
        "intercept": intercept,
        "r2": r2,
        "r2_adj": r2_adj,
        "f_stat": f_stat,
        "p_value": p_value,
        "n": n,
    }


# ---------------------------------------------------------------------------
# Hypothesis tests
# ---------------------------------------------------------------------------


def paired_ttest(
    x: np.ndarray,
    y: np.ndarray,
    alternative: str = "two-sided",
) -> dict[str, Any]:
    """Paired t-test between two matched samples.

    Parameters
    ----------
    x, y : array-like
        Matched observations (same length).
    alternative : str, optional
        ``"two-sided"`` (default), ``"less"``, or ``"greater"``.
        ``"less"`` tests H1: mean(x - y) < 0.
        ``"greater"`` tests H1: mean(x - y) > 0.

    Returns
    -------
    dict
        ``{"t_stat", "p_value", "n", "mean_diff", "sem_diff", "ci_95"}``.
    """
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)

    mask = ~(np.isnan(x) | np.isnan(y))
    x, y = x[mask], y[mask]
    n = len(x)

    if n < 2:
        return {
            "t_stat": float("nan"),
            "p_value": float("nan"),
            "n": n,
            "mean_diff": float("nan"),
            "sem_diff": float("nan"),
            "ci_95": (float("nan"), float("nan")),
        }

    diff = x - y
    mean_diff = float(np.mean(diff))
    sem_diff = float(sp_stats.sem(diff))
    t_result = sp_stats.ttest_rel(x, y, alternative=alternative)

    ci_lo, ci_hi = _ttest_ci(mean_diff, sem_diff, n, alternative)

    return {
        "t_stat": float(t_result.statistic),
        "p_value": float(t_result.pvalue),
        "n": n,
        "mean_diff": mean_diff,
        "sem_diff": sem_diff,
        "ci_95": (ci_lo, ci_hi),
    }


def one_sample_ttest(
    x: np.ndarray,
    popmean: float = 0.0,
    alternative: str = "two-sided",
) -> dict[str, Any]:
    """One-sample t-test.

    Parameters
    ----------
    x : array-like
        Observations.
    popmean : float, optional
        Hypothesized population mean (default 0).
    alternative : str, optional
        ``"two-sided"`` (default), ``"less"``, or ``"greater"``.
        ``"less"`` tests H1: mean(x) < popmean.
        ``"greater"`` tests H1: mean(x) > popmean.

    Returns
    -------
    dict
        ``{"t_stat", "p_value", "n", "mean", "sem", "ci_95"}``.
    """
    x = np.asarray(x, dtype=float)
    x = x[~np.isnan(x)]
    n = len(x)

    if n < 2:
        return {
            "t_stat": float("nan"),
            "p_value": float("nan"),
            "n": n,
            "mean": float("nan"),
            "sem": float("nan"),
            "ci_95": (float("nan"), float("nan")),
        }

    t_result = sp_stats.ttest_1samp(x, popmean, alternative=alternative)
    mean_val = float(np.mean(x))
    sem_val = float(sp_stats.sem(x))

    ci_lo, ci_hi = _ttest_ci(mean_val, sem_val, n, alternative)

    return {
        "t_stat": float(t_result.statistic),
        "p_value": float(t_result.pvalue),
        "n": n,
        "mean": mean_val,
        "sem": sem_val,
        "ci_95": (ci_lo, ci_hi),
    }


def _ttest_ci(
    center: float,
    sem_val: float,
    n: int,
    alternative: str,
) -> tuple[float, float]:
    """Compute 95% CI adjusted for one- or two-sided test."""
    if alternative == "two-sided":
        t_crit = float(sp_stats.t.ppf(0.975, n - 1))
        return (center - t_crit * sem_val, center + t_crit * sem_val)
    elif alternative == "less":
        t_crit = float(sp_stats.t.ppf(0.95, n - 1))
        return (float("-inf"), center + t_crit * sem_val)
    else:  # greater
        t_crit = float(sp_stats.t.ppf(0.95, n - 1))
        return (center - t_crit * sem_val, float("inf"))


def ks_test(
    x: np.ndarray,
    y: np.ndarray,
) -> dict[str, float]:
    """Two-sample Kolmogorov-Smirnov test.

    Parameters
    ----------
    x, y : array-like
        Two samples to compare.

    Returns
    -------
    dict
        ``{"statistic": float, "p_value": float}``.
    """
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    x = x[~np.isnan(x)]
    y = y[~np.isnan(y)]

    if len(x) == 0 or len(y) == 0:
        return {"statistic": float("nan"), "p_value": float("nan")}

    result = sp_stats.ks_2samp(x, y)
    return {"statistic": float(result.statistic), "p_value": float(result.pvalue)}


# ---------------------------------------------------------------------------
# Cross-dataset model prediction (replaces Matlab testOfFit_nlmObjs.m)
# ---------------------------------------------------------------------------


def cross_predict(
    coef: np.ndarray,
    x_test: np.ndarray,
    y_test: np.ndarray,
) -> dict[str, Any]:
    """Evaluate polynomial fit from one dataset on another.

    Takes regression coefficients fitted on a training dataset and evaluates
    how well they predict values in a test dataset.  Replaces Matlab's
    ``testOfFit_nlmObjs.m``.

    Parameters
    ----------
    coef : array-like
        Polynomial coefficients, highest power first (``np.polyfit`` order).
    x_test : array-like
        Independent variable values from the test dataset.
    y_test : array-like
        Observed dependent variable values from the test dataset.

    Returns
    -------
    dict
        ``{"r2", "rmse", "y_pred", "residuals"}``.
    """
    coef = np.asarray(coef, dtype=float)
    x_test = np.asarray(x_test, dtype=float)
    y_test = np.asarray(y_test, dtype=float)

    y_pred = np.polyval(coef, x_test)
    residuals = y_test - y_pred

    r2_result = rsquare(y_test, y_pred, with_constant=True)
    return {
        "r2": r2_result["r2"],
        "rmse": r2_result["rmse"],
        "y_pred": y_pred,
        "residuals": residuals,
    }


# ---------------------------------------------------------------------------
# Repeated-Measures ANOVA
# ---------------------------------------------------------------------------


def rm_anova(
    df: pd.DataFrame,
    dv: str,
    within: str | list[str],
    subject: str,
    between: str | None = None,
) -> dict:
    """Repeated-measures ANOVA.

    Wraps ``pingouin.rm_anova()`` (or ``mixed_anova`` when *between* is set).
    Replaces Matlab ``fitrm`` + ``ranova`` from ``logITIvsParam_v2.m``.

    Parameters
    ----------
    df : pd.DataFrame
        Long-format DataFrame with one row per observation.
    dv : str
        Dependent variable column.
    within : str or list[str]
        Within-subject factor(s).
    subject : str
        Subject identifier column.
    between : str or None, optional
        Between-subject factor (triggers mixed ANOVA).

    Returns
    -------
    dict
        * ``table``        -- Full ANOVA table as DataFrame.
        * ``source``       -- Effect source name(s).
        * ``ddof1``        -- Numerator degrees of freedom.
        * ``ddof2``        -- Denominator degrees of freedom.
        * ``F``            -- F-statistic.
        * ``p_value``      -- p-value.
        * ``np2``          -- Partial eta-squared.
        * ``eps``          -- Greenhouse-Geisser epsilon (NaN for mixed).
        * ``sphericity_p`` -- Mauchly's sphericity test p-value (NaN for mixed).
    """
    import pingouin as pg

    if between is not None:
        aov = pg.mixed_anova(
            data=df, dv=dv, within=within, subject=subject, between=between,
        )
    else:
        aov = pg.rm_anova(data=df, dv=dv, within=within, subject=subject)

    result: dict = {"table": aov}

    if len(aov) > 0:
        # Use the first within-subject effect row
        row = aov.iloc[0]
        result["source"] = row.get("Source", "")
        result["ddof1"] = float(row.get("ddof1", row.get("DF1", np.nan)))
        result["ddof2"] = float(row.get("ddof2", row.get("DF2", np.nan)))
        result["F"] = float(row.get("F", np.nan))
        # pingouin uses 'p-unc' or 'p_unc' depending on version
        p_val = row.get("p-unc", row.get("p_unc", np.nan))
        result["p_value"] = float(p_val)
        # Effect size: np2 (partial eta²) or ng2 (generalized eta²)
        result["np2"] = float(row.get("np2", row.get("ng2", np.nan)))
        result["eps"] = float(row.get("eps", np.nan))
        result["sphericity_p"] = float(row.get("W-spher", np.nan))
    else:
        for k in ("source", "ddof1", "ddof2", "F", "p_value", "np2", "eps", "sphericity_p"):
            result[k] = float("nan")

    return result
