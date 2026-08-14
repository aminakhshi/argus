"""ITI regression and high-level analysis entry point.

Fits linear or polynomial regressions of behavioral metrics against
log10-transformed ITI, replicating Matlab ``logITIvsParam_v2.m``.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from mp_analysis.iti_analysis._binning import iti_binned_summary, make_iti_bins


# ---------------------------------------------------------------------------
# Regression
# ---------------------------------------------------------------------------


def iti_regression(
    binned_df: pd.DataFrame,
    poly_order: int = 1,
    max_time_ms: float = 11000.0,
    weighted: bool = False,
) -> dict:
    """Regress mean metric against log10(ITI in seconds).

    Replicates the regression stage of Matlab ``logITIvsParam_v2``.

    **Filter**: only bins where ``0 < x < log10(max_time_ms / 1000)`` are
    used (strict inequalities, matching Matlab lines 175-176).

    **Linear** (``poly_order == 0``):
        OLS via ``lstsq([ones, x], y)``, matching Matlab's
        ``regress(y, [ones(n,1), x])``.
        ``coef = [slope, intercept]`` (numpy convention: highest power first).

        .. note::
            Prior to the coefficient-format standardization, poly_order=0
            returned ``[intercept, slope]``.  It now returns ``[slope,
            intercept]`` so that ``np.polyval(coef, x)`` works uniformly
            for all poly_order values.

    **Polynomial** (``poly_order > 0``):
        ``np.polyfit(x, y, poly_order)`` -- or weighted when ``weighted=True``
        using ``w = n_total / 10^x`` (matching Matlab ``fitnlm`` weight).
        ``coef = [a_n, ..., a_1, a_0]`` (highest power first).

    Requires at least 4 bins after filtering; returns NaN coefficients
    otherwise (matching Matlab's ``deal([nan;nan], ...)``).

    Parameters
    ----------
    binned_df : pd.DataFrame
        Output of :func:`~mp_analysis.iti_analysis._binning.iti_binned_summary`.
    poly_order : int, optional
        ``0`` = linear OLS; ``1`` = linear polynomial; ``2`` = quadratic, ...
    max_time_ms : float, optional
        Upper regression boundary in ms (strict ``x < log10(max_time_ms/1000)``).
    weighted : bool, optional
        For ``poly_order > 0``: use weights ``n_total / 10^x``.  Ignored for
        linear OLS (``poly_order == 0``).

    Returns
    -------
    dict
        * ``coef``    -- coefficient array (length ``poly_order + 1``),
                        highest-degree term first (``np.polyval`` convention);
                        for linear OLS this is ``[slope, intercept]``.
        * ``r2``      -- coefficient of determination (unweighted).
        * ``r2_adj``  -- adjusted R-squared (accounts for number of parameters).
        * ``n_bins``  -- number of bins used after filtering.
    """
    n_params = poly_order + 1

    def _nan_result(n_bins: int = 0) -> dict:
        return {
            "coef":   np.full(n_params, np.nan),
            "r2":     float("nan"),
            "r2_adj": float("nan"),
            "n_bins": n_bins,
        }

    if len(binned_df) == 0:
        return _nan_result()

    x_max = np.log10(max_time_ms / 1000.0)
    mask = (binned_df["x"].to_numpy() > 0.0) & (binned_df["x"].to_numpy() < x_max)
    sub = binned_df[mask]
    n = int(np.sum(mask))

    # Matlab checks ``numel(x_fit) < 4`` AFTER x-range filtering
    # (logITIvsParam_v2 / export_new_functions).  This requires at least
    # 4 data points for any regression — more conservative than the
    # mathematical minimum of poly_order+1.
    if n < 4:
        return _nan_result(n)

    x = sub["x"].to_numpy(dtype=float)
    y = sub["mean"].to_numpy(dtype=float)

    # -- linear OLS (poly_order == 0) --------------------------------------
    w = None  # track weights for R² computation
    if poly_order == 0:
        X = np.column_stack([np.ones_like(x), x])          # design matrix: [1, x]
        lstsq_coef, _, _, _ = np.linalg.lstsq(X, y, rcond=None)  # [intercept, slope]
        # Reorder to numpy convention [slope, intercept] so np.polyval works
        coef = np.array([lstsq_coef[1], lstsq_coef[0]])
        y_pred = np.polyval(coef, x)

    # -- polynomial fit (poly_order > 0) ------------------------------------
    else:
        if weighted and "n_total" in sub.columns:
            n_total = sub["n_total"].to_numpy(dtype=float)
            w = n_total / (10.0 ** x)                       # Matlab: GroupCount ./ 10.^x
            coef = np.polyfit(x, y, poly_order, w=np.sqrt(w))
        else:
            coef = np.polyfit(x, y, poly_order)
        y_pred = np.polyval(coef, x)

    # -- R-squared ----------------------------------------------------------
    # When weighted=True, use the SAME weights for R² as for fitting.
    # Matches Matlab's formula:
    #   SS_res = sum(w .* (y - yhat).^2)
    #   SS_tot = sum(w .* (y - mean(y)).^2)   ← uses UNWEIGHTED mean
    # Note: Matlab uses the unweighted mean(y) even when computing
    # weighted sums, matching the export script's formula.
    if w is not None:
        ss_res = float(np.sum(w * (y - y_pred) ** 2))
        ss_tot = float(np.sum(w * (y - np.mean(y)) ** 2))
    else:
        ss_res = float(np.sum((y - y_pred) ** 2))
        ss_tot = float(np.sum((y - np.mean(y)) ** 2))
    r2 = float(1.0 - ss_res / ss_tot) if ss_tot > 0 else float("nan")

    k = n_params - 1  # number of predictors (excludes intercept)
    r2_adj = (
        float(1.0 - (1.0 - r2) * (n - 1) / (n - k - 1))
        if n > k + 1
        else float("nan")
    )

    return {"coef": coef, "r2": r2, "r2_adj": r2_adj, "n_bins": n}


# ---------------------------------------------------------------------------
# Confidence bands
# ---------------------------------------------------------------------------


def confidence_bands(
    x_eval: np.ndarray,
    coef: np.ndarray,
    poly_order: int,
    x_data: np.ndarray,
    y_data: np.ndarray,
    weights: np.ndarray | None = None,
    alpha: float = 0.05,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Simultaneous confidence bands for polynomial regression.

    Computes approximate ``1 - alpha`` simultaneous prediction intervals
    using the Scheffé method (``sqrt(k * F(k, n-k, 1-alpha))``).

    When *weights* are provided, uses the weighted formulation matching
    Matlab's ``predict(nlm_w, x, 'Simultaneous', true)``.

    Parameters
    ----------
    x_eval : array-like
        Points at which to evaluate the bands.
    coef : array-like
        Regression coefficients in numpy convention (highest power first).
    poly_order : int
        Polynomial order (0 = linear OLS with 2 parameters).
    x_data, y_data : array-like
        Original data used for the fit.
    weights : array-like or None, optional
        Observation weights (same length as x_data).
    alpha : float, optional
        Significance level (default 0.05 → 95% bands).

    Returns
    -------
    tuple[np.ndarray, np.ndarray, np.ndarray]
        ``(y_pred, y_lower, y_upper)`` evaluated at *x_eval*.
        Returns arrays of NaN if the computation fails (e.g. singular matrix).
    """
    from scipy import stats as sp_stats

    x_eval = np.asarray(x_eval, dtype=float)
    x_data = np.asarray(x_data, dtype=float)
    y_data = np.asarray(y_data, dtype=float)
    coef = np.asarray(coef, dtype=float)

    n = len(x_data)
    k = poly_order + 1 if poly_order > 0 else 2

    nan_result = (
        np.polyval(coef, x_eval),
        np.full_like(x_eval, np.nan),
        np.full_like(x_eval, np.nan),
    )

    if n <= k:
        return nan_result

    y_pred_data = np.polyval(coef, x_data)
    y_pred_eval = np.polyval(coef, x_eval)
    residuals = y_data - y_pred_data

    # Design matrices: columns are [x^poly_order, ..., x^1, 1]
    X_data = np.column_stack([x_data**p for p in range(poly_order, -1, -1)])
    X_eval = np.column_stack([x_eval**p for p in range(poly_order, -1, -1)])

    if weights is not None:
        W = np.asarray(weights, dtype=float)
        mse = float(np.sum(W * residuals**2) / max(n - k, 1))
        try:
            XtWX_inv = np.linalg.inv(X_data.T @ np.diag(W) @ X_data)
        except np.linalg.LinAlgError:
            return nan_result
        h_eval = np.array([xi @ XtWX_inv @ xi for xi in X_eval])
    else:
        mse = float(np.sum(residuals**2) / max(n - k, 1))
        try:
            XtX_inv = np.linalg.inv(X_data.T @ X_data)
        except np.linalg.LinAlgError:
            return nan_result
        h_eval = np.array([xi @ XtX_inv @ xi for xi in X_eval])

    f_crit = sp_stats.f.ppf(1.0 - alpha, k, max(n - k, 1))
    w_band = np.sqrt(k * f_crit)
    se_pred = np.sqrt(mse * h_eval)

    return y_pred_eval, y_pred_eval - w_band * se_pred, y_pred_eval + w_band * se_pred


# ---------------------------------------------------------------------------
# High-level entry point
# ---------------------------------------------------------------------------


def run_iti_analysis(
    df: pd.DataFrame,
    metric_col: str,
    iti_params: dict,
) -> dict:
    """Run ITI regression for each condition in *df*.

    Reads all parameters from the catalog's ``analysis.iti.<metric>`` block
    (e.g. ``catalog["analysis"]["iti"]["lose_switch"]``).

    For ``poly_order > 0`` the regression is automatically weighted
    (``w = n_total / 10^x``), matching Matlab's ``fitnlm`` with ``Weight``
    in ``logITIvsParam_v2.m`` line 198.  ``poly_order == 0`` uses unweighted
    OLS, matching Matlab's ``regress()``.

    NaN metric rows are excluded from mean/sem computation but still
    counted toward bin totals (matching Matlab's ``grpstats`` where
    ``GroupCount`` includes all rows and ``nanmean`` excludes NaN).
    Pooled trial-level means are used (not hierarchical averaging),
    matching Matlab ``logITIvsParam_v2`` which calls ``makeDS`` with
    no ``avgLevel``.

    Parameters
    ----------
    df : pd.DataFrame
        Trial-level DataFrame with ``iti``, ``condition``, and *metric_col*
        columns.
    metric_col : str
        Column to regress (e.g. ``"lose_switch"``, ``"win_stay"``).
    iti_params : dict
        ITI analysis parameters from the catalog.  Required keys:
        ``bin_start_ms``, ``bin_step_ms``, ``bin_end_ms``,
        ``poly_order``, ``min_trials_per_bin``, ``regression_max_time_ms``.

    Returns
    -------
    dict
        ``{condition: {"binned": pd.DataFrame, "regression": dict}}``
    """
    _REQUIRED_KEYS = {"bin_start_ms", "bin_step_ms", "bin_end_ms"}
    missing = _REQUIRED_KEYS - set(iti_params)
    if missing:
        raise KeyError(
            f"iti_params is missing required keys: {sorted(missing)}. "
            f"Expected keys: {sorted(_REQUIRED_KEYS)}. "
            f"Check your catalog's analysis.iti.<metric> block."
        )

    bin_edges   = make_iti_bins(
        iti_params["bin_start_ms"],
        iti_params["bin_step_ms"],
        iti_params["bin_end_ms"],
    )
    poly_order  = int(iti_params.get("poly_order", 1))
    min_trials  = int(iti_params.get("min_trials_per_bin", 60))
    max_time_ms = float(iti_params.get("regression_max_time_ms", 11000))

    # Match Matlab: poly_order>0 uses weighted fitnlm(); poly_order=0 uses
    # unweighted regress().  See logITIvsParam_v2.m line 179:
    #   if(PolyOrder>0) ... nlm_w = fitnlm(x,y,modelFun,p,'Weight',w);
    weighted = poly_order > 0

    results: dict = {}
    for cond, grp in df.groupby("condition"):
        binned = iti_binned_summary(
            grp, metric_col, bin_edges, min_trials,
            hierarchical=False,       # match Matlab: pooled trial-level means
            filter_nan_metric=True,   # match Matlab: pre-filtered data
        )
        reg    = iti_regression(binned, poly_order, max_time_ms, weighted)
        results[cond] = {"binned": binned, "regression": reg}

    return results


def run_iti_analysis_per_subject(
    df: pd.DataFrame,
    metric_col: str,
    iti_params: dict,
) -> pd.DataFrame:
    """Run ITI regression separately for each (animal_id, condition) pair.

    Useful for per-subject slope histograms, coefficient scatter plots,
    and repeated-measures analyses on regression parameters.

    Parameters
    ----------
    df : pd.DataFrame
        Trial-level DataFrame with ``animal_id``, ``condition``, ``iti``,
        and *metric_col*.
    metric_col : str
        Column to regress.
    iti_params : dict
        ITI analysis parameters from catalog (same keys as
        :func:`run_iti_analysis`).

    Returns
    -------
    pd.DataFrame
        One row per (animal_id, condition) with columns:
        ``animal_id``, ``condition``, ``coef_0``, ``coef_1``, ...,
        ``r2``, ``r2_adj``, ``n_bins``.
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

    rows: list[dict] = []
    for (animal, cond), grp in df.groupby(["animal_id", "condition"]):
        # Pre-filter to trials with valid (non-NaN) metric values,
        # matching Matlab's approach of filtering to e.g. loss trials
        # before binning.  This ensures bin counts (n_total) reflect
        # only the relevant trials, not all trials including wins.
        grp_valid = grp[grp[metric_col].notna()]
        binned = iti_binned_summary(
            grp_valid, metric_col, bin_edges,
            min_trials=max(1, min_trials // 3),
            hierarchical=False,
            filter_nan_metric=False,  # already pre-filtered
        )
        reg = iti_regression(binned, poly_order, max_time_ms, weighted)

        row: dict = {"animal_id": animal, "condition": cond}
        for i, c in enumerate(reg["coef"]):
            row[f"coef_{i}"] = c
        row["r2"] = reg["r2"]
        row["r2_adj"] = reg["r2_adj"]
        row["n_bins"] = reg["n_bins"]
        rows.append(row)

    return pd.DataFrame(rows)
