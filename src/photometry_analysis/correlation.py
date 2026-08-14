"""Multi-signal and signal-behavior correlation analysis.

Two categories:

**Signal-signal** (supervisor step 7):
    Correlate two photometry channels (e.g. VS vs DS dopamine) using
    continuous signals, peri-event epochs, or per-trial summaries.

**Signal-behavior**:
    Correlate photometry epoch metrics (peak amplitude, AUC) with
    behavioral metrics (response time, WSLS, ITI) from mp_analysis.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import signal as sp_signal
from scipy import stats as sp_stats

from photometry_analysis._deprecated import deprecated


# ---------------------------------------------------------------------------
# Signal-signal correlation
# ---------------------------------------------------------------------------

def cross_correlation(
    signal_a: np.ndarray,
    signal_b: np.ndarray,
    fs: float,
    max_lag_s: float = 5.0,
) -> dict:
    """Cross-correlation between two continuous signals.

    Parameters
    ----------
    signal_a, signal_b : ndarray
        1-D signals of equal length.
    fs : float
        Sampling rate in Hz.
    max_lag_s : float
        Maximum lag in seconds to compute. Default 5.0.

    Returns
    -------
    dict
        ``lags`` : ndarray — lag values in seconds.
        ``correlation`` : ndarray — normalized cross-correlation.
        ``peak_lag`` : float — lag (seconds) of maximum correlation.
        ``peak_r`` : float — correlation at peak lag.
    """
    if len(signal_a) != len(signal_b):
        raise ValueError(
            f"Signals must have equal length: {len(signal_a)} vs {len(signal_b)}"
        )
    n = len(signal_a)
    max_lag_samples = int(max_lag_s * fs)

    # Normalize
    a = (signal_a - np.mean(signal_a)) / (np.std(signal_a) * n)
    b = (signal_b - np.mean(signal_b)) / np.std(signal_b)

    full_corr = np.correlate(a, b, mode="full")
    mid = n - 1
    corr = full_corr[mid - max_lag_samples : mid + max_lag_samples + 1]
    lags = np.arange(-max_lag_samples, max_lag_samples + 1) / fs

    peak_idx = np.argmax(np.abs(corr))
    peak_lag = lags[peak_idx]
    peak_r = corr[peak_idx]

    return {
        "lags": lags,
        "correlation": corr,
        "peak_lag": float(peak_lag),
        "peak_r": float(peak_r),
    }


def sliding_correlation(
    signal_a: np.ndarray,
    signal_b: np.ndarray,
    fs: float,
    window_s: float = 60.0,
    step_s: float = 10.0,
) -> pd.DataFrame:
    """Sliding-window Pearson correlation between two signals.

    Parameters
    ----------
    signal_a, signal_b : ndarray
        1-D signals of equal length.
    fs : float
        Sampling rate in Hz.
    window_s : float
        Window size in seconds. Default 60.
    step_s : float
        Step size in seconds. Default 10.

    Returns
    -------
    DataFrame
        Columns: ``time`` (window center, seconds), ``r``, ``p_value``.
    """
    if len(signal_a) != len(signal_b):
        raise ValueError(
            f"Signals must have equal length: {len(signal_a)} vs {len(signal_b)}"
        )
    win = int(window_s * fs)
    step = int(step_s * fs)
    n = len(signal_a)

    rows = []
    for start in range(0, n - win + 1, step):
        end = start + win
        chunk_a = signal_a[start:end]
        chunk_b = signal_b[start:end]
        r, p = sp_stats.pearsonr(chunk_a, chunk_b)
        center_s = (start + win / 2) / fs
        rows.append({"time": center_s, "r": r, "p_value": p})

    return pd.DataFrame(rows)


def epoch_correlation(
    epochs_a: np.ndarray,
    epochs_b: np.ndarray,
) -> dict:
    """Per-timepoint correlation between two sets of epochs.

    Computes Pearson r at each timepoint across matched trials.
    E.g. does VS dopamine correlate with DS dopamine at reward time?

    Parameters
    ----------
    epochs_a, epochs_b : ndarray
        2-D arrays of shape ``(n_trials, n_timepoints)``. Must have
        same shape (matched trials).

    Returns
    -------
    dict
        ``r`` : ndarray — correlation coefficient at each timepoint.
        ``p_value`` : ndarray — p-value at each timepoint.
    """
    if epochs_a.shape != epochs_b.shape:
        raise ValueError(
            f"Epoch shapes must match: {epochs_a.shape} vs {epochs_b.shape}"
        )

    n_time = epochs_a.shape[1]
    r_vals = np.zeros(n_time)
    p_vals = np.ones(n_time)

    for t in range(n_time):
        r, p = sp_stats.pearsonr(epochs_a[:, t], epochs_b[:, t])
        r_vals[t] = r
        p_vals[t] = p

    return {"r": r_vals, "p_value": p_vals}


def trial_correlation(
    summary_a: pd.DataFrame,
    summary_b: pd.DataFrame,
    metric_col: str,
    merge_on: str = "trial_number",
) -> dict:
    """Correlate per-trial summary metrics between two channels.

    E.g. does VS dopamine peak correlate with DS dopamine peak
    trial-by-trial?

    Parameters
    ----------
    summary_a, summary_b : DataFrame
        Per-trial epoch summaries from
        :func:`~photometry_analysis.epochs.epoch_summary`.
    metric_col : str
        Metric column to correlate (e.g. ``"peak_amplitude"``).
    merge_on : str
        Column to match trials. Default ``"trial_number"``.

    Returns
    -------
    dict
        ``r`` : float — Pearson correlation.
        ``p_value`` : float
        ``slope`` : float — OLS slope.
        ``intercept`` : float — OLS intercept.
        ``n`` : int — number of matched trials.
    """
    merged = summary_a[[merge_on, metric_col]].merge(
        summary_b[[merge_on, metric_col]],
        on=merge_on, suffixes=("_a", "_b"),
    )

    col_a = f"{metric_col}_a"
    col_b = f"{metric_col}_b"

    valid = merged.dropna(subset=[col_a, col_b])
    n = len(valid)

    if n < 3:
        return {"r": np.nan, "p_value": np.nan, "slope": np.nan,
                "intercept": np.nan, "n": n}

    vals_a = valid[col_a].values
    vals_b = valid[col_b].values

    r, p = sp_stats.pearsonr(vals_a, vals_b)
    slope, intercept, _, _, _ = sp_stats.linregress(vals_a, vals_b)

    return {
        "r": float(r),
        "p_value": float(p),
        "slope": float(slope),
        "intercept": float(intercept),
        "n": n,
    }


# ---------------------------------------------------------------------------
# Signal-behavior correlation
# ---------------------------------------------------------------------------

@deprecated(
    name="photometry_analysis.correlation.signal_behavior_correlation",
    replacement="argus ds.relate(...) to join epoch + trial features, then correlate",
    note=(
        "Replaced by ARGUS's typed-ID relate join (no trial_number joins); "
        "kept only for back-compat with direct photometry_analysis use."
    ),
)
def signal_behavior_correlation(
    epoch_summary_df: pd.DataFrame,
    behavioral_df: pd.DataFrame,
    signal_metric: str,
    behavior_metric: str,
    merge_on: str = "trial_number",
) -> dict:
    """Correlate a photometry epoch metric with a behavioral metric.

    E.g. does dopamine peak amplitude correlate with response_time?

    Parameters
    ----------
    epoch_summary_df : DataFrame
        Per-trial photometry summary (from :func:`~photometry_analysis.epochs.epoch_summary`).
    behavioral_df : DataFrame
        Per-trial behavioral data (from mp_analysis).
    signal_metric : str
        Column in *epoch_summary_df* (e.g. ``"peak_amplitude"``).
    behavior_metric : str
        Column in *behavioral_df* (e.g. ``"win_stay"``, ``"iti"``).
    merge_on : str
        Column to match trials.

    Returns
    -------
    dict
        ``r`` : float — Pearson correlation.
        ``p_value`` : float
        ``slope`` : float
        ``intercept`` : float
        ``n`` : int — number of valid trial pairs.
        ``merged_df`` : DataFrame — the merged data used for analysis.
    """
    # If behavior_metric already exists in epoch_summary_df (e.g. from
    # enriched events), use it directly instead of merging.
    if behavior_metric in epoch_summary_df.columns:
        merged = epoch_summary_df
    else:
        merged = epoch_summary_df.merge(
            behavioral_df[[merge_on, behavior_metric]].drop_duplicates(),
            on=merge_on, how="inner",
        )

    valid = merged.dropna(subset=[signal_metric, behavior_metric])
    n = len(valid)

    if n < 3:
        return {"r": np.nan, "p_value": np.nan, "slope": np.nan,
                "intercept": np.nan, "n": n, "merged_df": valid}

    x = valid[signal_metric].values
    y = valid[behavior_metric].values

    r, p = sp_stats.pearsonr(x, y)
    slope, intercept, _, _, _ = sp_stats.linregress(x, y)

    return {
        "r": float(r),
        "p_value": float(p),
        "slope": float(slope),
        "intercept": float(intercept),
        "n": n,
        "merged_df": valid,
    }


@deprecated(
    name="photometry_analysis.correlation.signal_behavior_by_group",
    replacement="argus ds.relate(...) + ds.aggregate(...) by group",
    note=(
        "Replaced by ARGUS's typed-ID relate join (no trial_number joins); "
        "kept only for back-compat with direct photometry_analysis use."
    ),
)
def signal_behavior_by_group(
    epoch_summary_df: pd.DataFrame,
    behavioral_df: pd.DataFrame,
    signal_metric: str,
    behavior_metric: str,
    group_col: str = "condition",
    merge_on: str = "trial_number",
) -> pd.DataFrame:
    """Correlate signal and behavior metrics per group/condition.

    Parameters
    ----------
    epoch_summary_df : DataFrame
        Per-trial photometry summary.
    behavioral_df : DataFrame
        Per-trial behavioral data.
    signal_metric : str
        Photometry metric column.
    behavior_metric : str
        Behavioral metric column.
    group_col : str
        Column to group by (e.g. ``"condition"``).
    merge_on : str
        Column to match trials.

    Returns
    -------
    DataFrame
        One row per group: ``group``, ``r``, ``p_value``, ``slope``, ``n``.
    """
    merged = epoch_summary_df.merge(
        behavioral_df[[merge_on, behavior_metric, group_col]].drop_duplicates(),
        on=merge_on, how="inner",
    )

    rows = []
    for group_val, group_df in merged.groupby(group_col):
        valid = group_df.dropna(subset=[signal_metric, behavior_metric])
        n = len(valid)

        if n < 3:
            rows.append({"group": group_val, "r": np.nan,
                         "p_value": np.nan, "slope": np.nan, "n": n})
            continue

        x = valid[signal_metric].values
        y = valid[behavior_metric].values
        r, p = sp_stats.pearsonr(x, y)
        slope, _, _, _, _ = sp_stats.linregress(x, y)

        rows.append({
            "group": group_val, "r": float(r), "p_value": float(p),
            "slope": float(slope), "n": n,
        })

    return pd.DataFrame(rows)
