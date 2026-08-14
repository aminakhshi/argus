"""AUC-based condition comparisons and ITI-mediated effect decomposition.

Provides functions for computing area under the ITI regression curve,
comparing AUC between conditions, and separating ITI-mediated vs. direct
treatment effects.  Replaces Matlab ``compute_diffAUC_LogITIstruct.m``
and ``comp_DiffParamITI.m``.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from mp_analysis.iti_analysis._binning import iti_binned_summary, make_iti_bins
from mp_analysis.iti_analysis._regression import iti_regression


# ---------------------------------------------------------------------------
# AUC helpers (replaces Matlab compute_diffAUC_LogITIstruct.m)
# ---------------------------------------------------------------------------


def compute_auc(
    x: np.ndarray,
    y: np.ndarray,
    x_min: float | None = None,
    x_max: float | None = None,
    method: str = "trapz",
) -> float:
    """Area under curve using trapezoidal or sum method.

    Parameters
    ----------
    x, y : array-like
        Paired x and y values.  Will be sorted by x internally.
    x_min, x_max : float or None, optional
        Integration bounds.  Default: full range of x.
    method : str, optional
        ``"trapz"`` (default) uses trapezoidal integration.
        ``"sum"`` uses simple summation of y values, matching
        Matlab ``compute_diffAUC_LogITIstruct.m``.

    Returns
    -------
    float
        Area under curve.  NaN if fewer than 2 valid points (trapz)
        or fewer than 1 valid point (sum).
    """
    if method not in ("trapz", "sum"):
        raise ValueError(f"method must be 'trapz' or 'sum', got {method!r}")

    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)

    mask = ~(np.isnan(x) | np.isnan(y))
    x, y = x[mask], y[mask]

    if x_min is not None:
        keep = x >= x_min
        x, y = x[keep], y[keep]
    if x_max is not None:
        keep = x <= x_max
        x, y = x[keep], y[keep]

    if method == "sum":
        if len(y) < 1:
            return float("nan")
        return float(np.sum(y))

    # trapz
    if len(x) < 2:
        return float("nan")

    order = np.argsort(x)
    return float(np.trapezoid(y[order], x[order]))


def compute_subject_auc(
    df: pd.DataFrame,
    metric_col: str,
    iti_params: dict,
    conditions: list[str] | None = None,
    method: str = "trapz",
) -> pd.DataFrame:
    """Compute per-subject, per-condition AUC from ITI regression curves.

    For each ``(animal_id, condition)`` pair, fits an ITI regression and
    integrates the predicted curve to get the area under curve.

    Parameters
    ----------
    df : pd.DataFrame
        Trial-level DataFrame with ``animal_id``, ``condition``, ``iti``,
        and *metric_col*.
    metric_col : str
        Behavioral metric column.
    iti_params : dict
        ITI analysis parameters from catalog (same as :func:`~mp_analysis.iti_analysis._regression.run_iti_analysis`).
    conditions : list[str] or None, optional
        Conditions to include.  Default: all.
    method : str, optional
        AUC method: ``"trapz"`` (default) or ``"sum"``.  See :func:`compute_auc`.

    Returns
    -------
    pd.DataFrame
        Columns: ``["animal_id", "condition", "auc"]``.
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

    # Common x-grid for AUC integration (within regression bounds)
    x_lo = 0.0
    x_hi = np.log10(max_time_ms / 1000.0)
    x_grid = np.linspace(x_lo + 0.01, x_hi - 0.01, 200)

    rows: list[dict] = []
    for (animal, cond), grp in work.groupby(["animal_id", "condition"]):
        # Pre-filter to trials with valid metric values, matching Matlab's
        # approach of filtering to e.g. loss trials before binning.
        grp_valid = grp[grp[metric_col].notna()]
        binned = iti_binned_summary(
            grp_valid, metric_col, bin_edges, min_trials=max(1, min_trials // 3),
            hierarchical=False, filter_nan_metric=False,
        )
        reg = iti_regression(binned, poly_order, max_time_ms, weighted)

        if np.all(np.isnan(reg["coef"])):
            rows.append({"animal_id": animal, "condition": cond, "auc": float("nan")})
            continue

        # Evaluate regression on common grid
        # coef is always [highest_power, ..., constant] (numpy convention)
        y_grid = np.polyval(reg["coef"], x_grid)

        auc_val = compute_auc(x_grid, y_grid, method=method)
        rows.append({"animal_id": animal, "condition": cond, "auc": auc_val})

    return pd.DataFrame(rows)


def auc_comparison(
    df: pd.DataFrame,
    metric_col: str,
    iti_params: dict,
    baseline_condition: str,
    treatment_condition: str,
    method: str = "trapz",
) -> dict:
    """Compare AUC between baseline and treatment conditions.

    Replaces Matlab ``compute_diffAUC_LogITIstruct.m``.  Computes the percent
    change in AUC for each animal: ``(treatment - baseline) / |baseline| * 100``,
    then runs a one-sample t-test against zero.

    Parameters
    ----------
    df : pd.DataFrame
        Trial-level DataFrame.
    metric_col : str
        Behavioral metric column.
    iti_params : dict
        ITI analysis parameters from catalog.
    baseline_condition, treatment_condition : str
        Condition labels.

    Returns
    -------
    dict
        * ``subject_auc``      -- DataFrame from :func:`compute_subject_auc`.
        * ``pct_change``       -- Series of percent AUC change per animal.
        * ``ttest``            -- One-sample t-test result (from :func:`~mp_analysis.stats.one_sample_ttest`).
        * ``mean_pct_change``  -- float.
        * ``sem_pct_change``   -- float.
    """
    from mp_analysis.stats import one_sample_ttest

    subject_auc = compute_subject_auc(
        df, metric_col, iti_params,
        conditions=[baseline_condition, treatment_condition],
        method=method,
    )

    # Pivot to wide: one row per animal
    wide = subject_auc.pivot(
        index="animal_id", columns="condition", values="auc",
    )

    if baseline_condition not in wide.columns or treatment_condition not in wide.columns:
        return {
            "subject_auc": subject_auc,
            "pct_change": pd.Series(dtype=float),
            "ttest": one_sample_ttest(np.array([])),
            "mean_pct_change": float("nan"),
            "sem_pct_change": float("nan"),
        }

    # Drop animals missing from either condition
    valid = wide.dropna(subset=[baseline_condition, treatment_condition])
    base_auc = valid[baseline_condition].values
    treat_auc = valid[treatment_condition].values

    # FIX (issue 2.3): Match Matlab denominator — use base_auc directly,
    # not abs(base_auc).  Matlab: AUC_delt_pct = (treat - base) / base * 100
    with np.errstate(divide="ignore", invalid="ignore"):
        pct_change = (treat_auc - base_auc) / base_auc * 100.0

    pct_series = pd.Series(pct_change, index=valid.index, name="pct_change")
    ttest = one_sample_ttest(pct_change, popmean=0.0)

    return {
        "subject_auc": subject_auc,
        "pct_change": pct_series,
        "ttest": ttest,
        "mean_pct_change": float(np.nanmean(pct_change)),
        "sem_pct_change": float(np.nanstd(pct_change, ddof=1) / np.sqrt(np.sum(~np.isnan(pct_change)))) if np.sum(~np.isnan(pct_change)) > 0 else float("nan"),
    }


# ---------------------------------------------------------------------------
# ITI-mediated effect (replaces Matlab comp_DiffParamITI.m)
# ---------------------------------------------------------------------------


def iti_mediated_effect(
    df: pd.DataFrame,
    metric_col: str,
    iti_params: dict,
    baseline_condition: str,
    treatment_condition: str,
    model_func: "Callable | None" = None,
) -> dict:
    """Separate ITI-mediated vs. direct treatment effects.

    Replaces Matlab ``comp_DiffParamITI.m``.  Fits a regression on pooled
    baseline data, then predicts what the treatment metric *would be* if only
    ITI changed (using the baseline model evaluated at treatment ITIs).
    The direct effect is the residual: observed treatment - predicted.

    Parameters
    ----------
    df : pd.DataFrame
        Trial-level DataFrame with ``animal_id``, ``condition``, ``iti``,
        and *metric_col*.
    metric_col : str
        Behavioral metric column.
    iti_params : dict
        ITI analysis parameters from catalog.
    baseline_condition, treatment_condition : str
        Condition labels.
    model_func : callable or None, optional
        Custom prediction function ``f(iti_ms_array) -> predicted_metric``.
        When provided, replaces the default polynomial prediction from the
        baseline regression.  Matches Matlab ``comp_DiffParamITI -nlm`` option.

    Returns
    -------
    dict
        * ``subject_data``          -- DataFrame with per-animal observed and
                                      predicted values.
        * ``observed_ttest``        -- Paired t-test: treatment vs baseline metric.
        * ``predicted_ttest``       -- Paired t-test: predicted vs baseline metric.
        * ``direct_effect_ttest``   -- One-sample t-test: (observed - predicted) vs 0.
    """
    from mp_analysis.stats import one_sample_ttest, paired_ttest

    bin_edges = make_iti_bins(
        iti_params["bin_start_ms"],
        iti_params["bin_step_ms"],
        iti_params["bin_end_ms"],
    )
    poly_order = int(iti_params.get("poly_order", 1))
    min_trials = int(iti_params.get("min_trials_per_bin", 60))
    max_time_ms = float(iti_params.get("regression_max_time_ms", 11000))
    weighted = poly_order > 0

    # Step 1: Fit ITI regression on pooled baseline data
    # Pre-filter to valid metric trials, matching Matlab's pre-filtering.
    baseline_df = df[df["condition"] == baseline_condition]
    baseline_valid = baseline_df[baseline_df[metric_col].notna()]
    baseline_binned = iti_binned_summary(
        baseline_valid, metric_col, bin_edges, min_trials,
        hierarchical=False, filter_nan_metric=False,
    )
    baseline_reg = iti_regression(
        baseline_binned, poly_order, max_time_ms, weighted,
    )

    if model_func is not None:
        _predict = model_func
    else:
        def _predict(iti_ms: np.ndarray) -> np.ndarray:
            """Predict metric from ITI using baseline model."""
            x = np.log10(np.maximum(iti_ms, 1.0) / 1000.0)
            # coef is always [highest_power, ..., constant] (numpy convention)
            return np.polyval(baseline_reg["coef"], x)

    # Step 2: Per-animal summaries
    rows: list[dict] = []
    animals = sorted(set(df["animal_id"]))
    for animal in animals:
        animal_df = df[df["animal_id"] == animal]

        # Baseline observed mean
        base_trials = animal_df[animal_df["condition"] == baseline_condition]
        base_metric = base_trials[metric_col].dropna()
        base_mean = float(base_metric.mean()) if len(base_metric) > 0 else float("nan")

        # Treatment observed mean (only valid metric trials, matching Matlab)
        treat_trials = animal_df[animal_df["condition"] == treatment_condition]
        treat_valid = treat_trials[treat_trials[metric_col].notna()]
        treat_metric = treat_valid[metric_col]
        treat_mean = float(treat_metric.mean()) if len(treat_metric) > 0 else float("nan")

        # Predicted treatment metric: baseline model evaluated at treatment ITIs
        # Use only ITIs from trials with valid metric values (matching Matlab
        # which pre-filters to e.g. loss trials before extracting ITIs).
        treat_iti = treat_valid["iti"].dropna()
        can_predict = model_func is not None or not np.all(np.isnan(baseline_reg["coef"]))
        if len(treat_iti) > 0 and can_predict:
            predicted = _predict(treat_iti.values)
            predicted_mean = float(np.nanmean(predicted))
        else:
            predicted_mean = float("nan")

        rows.append({
            "animal_id": animal,
            "baseline_observed": base_mean,
            "treatment_observed": treat_mean,
            "treatment_predicted": predicted_mean,
            "direct_effect": treat_mean - predicted_mean if not (np.isnan(treat_mean) or np.isnan(predicted_mean)) else float("nan"),
        })

    subject_data = pd.DataFrame(rows)

    # Step 3: Statistical tests
    valid = subject_data.dropna(
        subset=["baseline_observed", "treatment_observed", "treatment_predicted"]
    )
    base_obs = valid["baseline_observed"].values
    treat_obs = valid["treatment_observed"].values
    treat_pred = valid["treatment_predicted"].values
    direct = valid["direct_effect"].values

    return {
        "subject_data": subject_data,
        "observed_ttest": paired_ttest(treat_obs, base_obs),
        "predicted_ttest": paired_ttest(treat_pred, base_obs),
        "direct_effect_ttest": one_sample_ttest(direct, popmean=0.0),
    }
