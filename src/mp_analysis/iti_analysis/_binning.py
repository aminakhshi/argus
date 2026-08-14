"""ITI bin construction and binned summary statistics.

Provides functions for creating ITI bin edges (uniform or quantile-based)
and computing per-bin summary statistics for behavioral metrics.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


# ---------------------------------------------------------------------------
# Bin-edge construction
# ---------------------------------------------------------------------------


def make_iti_bins(start_ms: float, step_ms: float, end_ms: float) -> np.ndarray:
    """Create evenly-spaced ITI bin edges in milliseconds.

    Mirrors Matlab's ``bins_RealT = start:step:end`` vector.

    Parameters
    ----------
    start_ms : float
        First edge (ms).
    step_ms : float
        Step size (ms).
    end_ms : float
        Last edge (ms), inclusive if it falls on the grid.

    Returns
    -------
    np.ndarray
        1-D float array of bin edges, equivalent to
        ``np.arange(start_ms, end_ms + 1, step_ms)``.
    """
    return np.arange(start_ms, end_ms + 1, step_ms, dtype=float)


# ---------------------------------------------------------------------------
# Quantile-based ITI bins (Matlab -QuantBins option)
# ---------------------------------------------------------------------------


def make_quantile_iti_bins(
    iti_values: np.ndarray,
    n_bins: int = 10,
) -> np.ndarray:
    """Create ITI bin edges from quantiles of the observed distribution.

    Replaces Matlab's ``-QuantBins`` option in ``logITIvsParam_v2``, which
    divides the ITI distribution into *n_bins* quantiles so each bin contains
    approximately the same number of trials.

    Parameters
    ----------
    iti_values : array-like
        Raw ITI values in milliseconds.  NaN values are dropped.
    n_bins : int, optional
        Number of quantile bins (default 10).

    Returns
    -------
    np.ndarray
        Array of ``n_bins + 1`` bin edges (quantile boundaries).
    """
    arr = np.asarray(iti_values, dtype=float)
    arr = arr[~np.isnan(arr)]
    if len(arr) == 0:
        return np.array([], dtype=float)
    edges = np.quantile(arr, np.linspace(0, 1, n_bins + 1))
    return edges


# ---------------------------------------------------------------------------
# Binned summary
# ---------------------------------------------------------------------------


def iti_binned_summary(
    df: pd.DataFrame,
    metric_col: str,
    bin_edges: np.ndarray,
    min_trials: int = 60,
    hierarchical: bool = False,
    filter_nan_metric: bool = True,
) -> pd.DataFrame:
    """Bin trials by ITI and compute per-bin summary statistics.

    Replicates the Matlab ``logITIvsParam_v2`` binning stage.

    1. Assign each trial to a bin using ``histc``-equivalent logic:
       bin ``j`` (1-indexed) spans ``[edges[j-1], edges[j])``.
    2. The x-axis value is the **right edge**: ``x = log10(edges[j] / 1000)``.
    3. Bins with fewer than ``min_trials`` total trials are discarded,
       matching Matlab's ``GroupCount > n_thresh`` filter.

    **Averaging mode** (controlled by *hierarchical*):

    * ``hierarchical=False`` (default, matches Matlab): pooled trial-level
      mean and SEM across individual trials.  This matches Matlab's
      ``makeDS(param, TR, {'Grouped_trial_indx'})`` with **no avgLevel**,
      which is how ``logITIvsParam_v2`` calls it.

    * ``hierarchical=True``: session->animal->bin averaging, matching
      ``makeDS`` with ``avgLevel={'Ses_id'}``.  Use this for trial-bin
      and time-bin plots (not ITI regression).

    Parameters
    ----------
    df : pd.DataFrame
        Trial-level DataFrame.  Must contain ``iti`` and *metric_col* columns.
        Should also contain ``session_id`` and ``animal_id`` for hierarchical
        averaging (both are present in data returned by
        :func:`~mp_analysis.io.load_experiment`).
    metric_col : str
        Column to aggregate (NaN values excluded from mean/sem/count).
    bin_edges : np.ndarray
        Bin edges in ms (from :func:`make_iti_bins`).
    min_trials : int, optional
        Minimum number of total trials required to keep a bin.  Matches
        Matlab's ``n_thresh`` parameter.
    hierarchical : bool, optional
        If ``True``, use session->animal->bin hierarchical averaging.
        If ``False`` (default), use pooled trial-level means matching
        Matlab ``logITIvsParam_v2``.
    filter_nan_metric : bool, optional
        If ``True`` (default), NaN metric rows are excluded from the
        mean/sem/count computation but are still **counted** toward
        ``n_total`` (used for the ``min_trials`` threshold and
        regression weighting).  This matches Matlab's ``grpstats``
        behavior in ``logITIvsParam_v2``: ``GroupCount`` includes all
        rows in the bin, while ``nanmean`` ignores NaN values.
        If ``False``, NaN metric rows are included in ``n_total`` and
        excluded from mean/sem/count (identical to ``True`` in
        practice).

    Returns
    -------
    pd.DataFrame
        One row per bin that passes the threshold.  Columns:

        * ``bin_idx``       -- 1-indexed bin number (left edge index + 1).
        * ``right_edge_ms`` -- right boundary of the bin in ms.
        * ``x``             -- ``log10(right_edge_ms / 1000)``.
        * ``mean``          -- mean of the metric in the bin.
        * ``sem``           -- SEM (across trials or animals, depending on mode).
        * ``count``         -- number of observations contributing.
        * ``n_total``       -- total trial count in bin (for weighting and the
                              ``min_trials`` threshold).
    """
    # Drop rows with NaN ITI -- cannot assign to any bin
    valid = df[df["iti"].notna()].copy()

    if len(valid) == 0:
        return pd.DataFrame(
            columns=["bin_idx", "right_edge_ms", "x", "mean", "sem", "count", "n_total"]
        )

    iti_arr = valid["iti"].to_numpy(dtype=float)

    # np.digitize with right=False:
    #   returns j where bin_edges[j-1] <= iti < bin_edges[j]  (1-indexed)
    #   j=0  -> iti < bin_edges[0]  (below range, ignored)
    #   j=len(bin_edges) -> iti >= bin_edges[-1]  (above range, ignored)
    bin_idx_arr = np.digitize(iti_arr, bin_edges, right=False)
    valid = valid.copy()
    valid["_bin"] = bin_idx_arr

    has_session = "session_id" in valid.columns
    has_animal  = "animal_id"  in valid.columns

    rows: list[dict] = []
    for j in range(1, len(bin_edges)):          # valid bins: 1 .. n_edges-1
        bin_df = valid[valid["_bin"] == j]
        # n_total counts ALL trials in the bin (including NaN metric).
        # This matches Matlab's grpstats GroupCount which counts every row.
        n_total = len(bin_df)
        if n_total <= min_trials:
            continue

        # For mean/sem, use only rows with valid (non-NaN) metric values.
        if filter_nan_metric:
            bin_df = bin_df[bin_df[metric_col].notna()]

        right_edge = float(bin_edges[j])        # right boundary (Matlab: bins(j+1))
        x = float(np.log10(right_edge / 1000.0))

        if hierarchical:
            # -- Hierarchical averaging: session -> animal -> bin ------------
            # Matches Matlab makeDS(avgLevel={'Ses_id'}).
            if has_session and has_animal:
                sess_means = (
                    bin_df.groupby(["animal_id", "session_id"])[metric_col]
                    .mean()
                    .reset_index()
                )
                animal_means = (
                    sess_means.groupby("animal_id")[metric_col]
                    .mean()
                    .dropna()
                )
                if len(animal_means) == 0:
                    continue
                mean_val  = float(animal_means.mean())
                count_val = int(len(animal_means))
                sem_val   = float(animal_means.sem()) if len(animal_means) > 1 else float("nan")

            elif has_session:
                sess_means = (
                    bin_df.groupby("session_id")[metric_col]
                    .mean()
                    .dropna()
                )
                if len(sess_means) == 0:
                    continue
                mean_val  = float(sess_means.mean())
                count_val = int(len(sess_means))
                sem_val   = float(sess_means.sem()) if len(sess_means) > 1 else float("nan")

            else:
                # Fallback to pooled
                m_vals  = bin_df[metric_col].to_numpy(dtype=float)
                valid_m = m_vals[~np.isnan(m_vals)]
                if len(valid_m) == 0:
                    continue
                mean_val  = float(np.mean(valid_m))
                count_val = int(len(valid_m))
                sem_val   = (
                    float(np.std(valid_m, ddof=1) / np.sqrt(len(valid_m)))
                    if len(valid_m) > 1 else float("nan")
                )
        else:
            # -- Pooled trial-level means (matches Matlab logITIvsParam_v2) --
            # Matlab calls makeDS with NO avgLevel, which does a simple
            # grpstats pooling all trials per bin.
            m_vals  = bin_df[metric_col].to_numpy(dtype=float)
            valid_m = m_vals[~np.isnan(m_vals)]
            if len(valid_m) == 0:
                continue
            mean_val  = float(np.mean(valid_m))
            count_val = int(len(valid_m))
            sem_val   = (
                float(np.std(valid_m, ddof=1) / np.sqrt(len(valid_m)))
                if len(valid_m) > 1 else float("nan")
            )

        rows.append(
            {
                "bin_idx":       j,
                "right_edge_ms": right_edge,
                "x":             x,
                "mean":          mean_val,
                "sem":           sem_val,
                "count":         count_val,
                "n_total":       n_total,
            }
        )

    return pd.DataFrame(rows)
