"""Time alignment between photometry and behavioral recording systems.

The photometry system (Doric) and behavioral system run on independent
clocks. A TTL sync signal (DIO02) encodes trial onsets as bursts of
alternating pulses. This module detects those bursts, matches them to
behavioral trial timestamps, and computes a linear clock mapping.
"""

from __future__ import annotations

import warnings

import numpy as np
import pandas as pd


# ---------------------------------------------------------------------------
# Trial event detection from digital signal
# ---------------------------------------------------------------------------

def detect_trial_events(
    digital_signal: np.ndarray,
    time_vector: np.ndarray,
    fs: float,
    gap_threshold: float | None = None,
    min_edges: int = 1,
) -> np.ndarray:
    """Detect trial onset times from a TTL sync signal.

    Each trial produces a burst of alternating high/low pulses on the
    digital channel. Bursts are separated by gaps longer than
    *gap_threshold*. The first falling edge of each burst marks the
    trial sync point.

    Parameters
    ----------
    digital_signal : ndarray
        1-D array of the digital TTL signal (0/1 values).
    time_vector : ndarray
        1-D array of timestamps (seconds) corresponding to
        *digital_signal*.
    fs : float
        Sampling rate of the digital signal in Hz.
    gap_threshold : float, optional
        Minimum gap (seconds) between bursts. If ``None``, auto-detected
        from *fs*: 0.01 s for fs >= 1000 Hz, 0.3 s for fs < 1000 Hz.
    min_edges : int, optional
        Minimum number of falling edges per burst to count as a valid
        trial. Default is 1 (appropriate for 100 Hz where bursts may
        contain only 1-2 edges). Set higher (e.g. 5) to filter spurious
        single-pulse noise at high sampling rates.

    Returns
    -------
    ndarray
        1-D array of trial onset times in seconds (photometry clock).

    Raises
    ------
    ValueError
        If no falling edges are found in the signal.
    """
    # Find falling edges (1 -> 0 transitions)
    edges = np.where(np.diff(digital_signal) < 0)[0]
    if len(edges) == 0:
        raise ValueError("No falling edges found in digital signal.")

    edge_times = time_vector[edges]

    if gap_threshold is None:
        gap_threshold = 0.01 if fs >= 1000 else 0.3

    # Group edges into bursts by finding large gaps
    gaps = np.diff(edge_times)
    burst_breaks = np.where(gaps > gap_threshold)[0]

    # First edge index of each burst
    burst_start_idx = np.concatenate([[0], burst_breaks + 1])
    # Compute edges per burst for filtering
    burst_end_idx = np.concatenate([burst_breaks, [len(edge_times) - 1]])
    burst_sizes = burst_end_idx - burst_start_idx + 1

    # Filter by minimum edges
    valid = burst_sizes >= min_edges
    trial_times = edge_times[burst_start_idx[valid]]

    return trial_times


# ---------------------------------------------------------------------------
# Clock mapping
# ---------------------------------------------------------------------------

def compute_time_mapping(
    phot_times: np.ndarray,
    beh_times_ms: np.ndarray,
    max_residual_ms: float = 50.0,
) -> dict:
    """Compute a linear mapping from behavioral to photometry time.

    Fits: ``phot_time = scale * (beh_time_ms / 1000) + offset``

    Parameters
    ----------
    phot_times : ndarray
        Trial onset times in photometry clock (seconds), from
        :func:`detect_trial_events`.
    beh_times_ms : ndarray
        Corresponding trial timestamps from the behavioral CSV
        (milliseconds), e.g. ``tone_on_ts``.
    max_residual_ms : float, optional
        Warn if the maximum absolute residual exceeds this value.
        Default 50 ms.

    Returns
    -------
    dict
        ``scale`` : float
            Slope of the linear fit (~1.0006 for typical clock drift).
        ``offset`` : float
            Intercept in seconds.
        ``residual_ms`` : float
            Standard deviation of fit residuals in milliseconds.
        ``max_residual_ms`` : float
            Maximum absolute residual in milliseconds.
        ``n_matched`` : int
            Number of matched trials used for the fit.

    Raises
    ------
    ValueError
        If trial counts differ by more than 1, or if fewer than 2 trials.
    """
    n_phot = len(phot_times)
    n_beh = len(beh_times_ms)

    if abs(n_phot - n_beh) > 1:
        raise ValueError(
            f"Trial count mismatch: {n_phot} photometry events vs "
            f"{n_beh} behavioral trials (difference > 1)."
        )

    # If off by exactly 1, trim the longer array (usually photometry has
    # an extra spurious event at the start or end)
    n_match = min(n_phot, n_beh)
    if n_match < 2:
        raise ValueError(
            f"Need at least 2 matched trials for alignment, got {n_match}."
        )

    if n_phot > n_beh:
        warnings.warn(
            f"Photometry has {n_phot - n_beh} extra event(s). "
            "Trimming from the end.",
            stacklevel=2,
        )
        phot_times = phot_times[:n_match]
    elif n_beh > n_phot:
        warnings.warn(
            f"Behavioral data has {n_beh - n_phot} extra trial(s). "
            "Trimming from the end.",
            stacklevel=2,
        )
        beh_times_ms = beh_times_ms[:n_match]

    beh_times_s = beh_times_ms / 1000.0

    # Linear fit: phot = scale * beh_s + offset
    coeffs = np.polyfit(beh_times_s, phot_times, 1)
    scale, offset = coeffs

    predicted = scale * beh_times_s + offset
    residuals = phot_times - predicted
    residual_std_ms = float(np.std(residuals) * 1000)
    max_res_ms = float(np.max(np.abs(residuals)) * 1000)

    if max_res_ms > max_residual_ms:
        warnings.warn(
            f"Alignment residual ({max_res_ms:.1f} ms) exceeds threshold "
            f"({max_residual_ms} ms). Check sync signal quality.",
            stacklevel=2,
        )

    return {
        "scale": float(scale),
        "offset": float(offset),
        "residual_ms": residual_std_ms,
        "max_residual_ms": max_res_ms,
        "n_matched": n_match,
    }


# ---------------------------------------------------------------------------
# Time conversion
# ---------------------------------------------------------------------------

def beh_to_phot_time(
    beh_ts_ms: float | np.ndarray,
    mapping: dict,
) -> float | np.ndarray:
    """Convert behavioral timestamps (ms) to photometry time (seconds).

    Parameters
    ----------
    beh_ts_ms : float or ndarray
        Timestamp(s) in behavioral clock, milliseconds.
    mapping : dict
        Output of :func:`compute_time_mapping`.

    Returns
    -------
    float or ndarray
        Corresponding time(s) in photometry clock, seconds.
    """
    return mapping["scale"] * (np.asarray(beh_ts_ms) / 1000.0) + mapping["offset"]


# ---------------------------------------------------------------------------
# Event table construction
# ---------------------------------------------------------------------------

def build_event_table(
    beh_df: pd.DataFrame,
    mapping: dict,
) -> pd.DataFrame:
    """Convert behavioral trial data to photometry-time event table.

    Every single-value ``*_ts`` column (float64) is converted from
    behavioral milliseconds to photometry seconds, with the suffix
    changed from ``_ts`` to ``_s``.

    Parameters
    ----------
    beh_df : pd.DataFrame
        Output of :func:`~photometry_analysis.io.behavioral.load_behavioral`.
    mapping : dict
        Output of :func:`compute_time_mapping`.

    Returns
    -------
    pd.DataFrame
        One row per trial. Columns include:
        - ``trial_number``, ``animal_id``, ``session_id``, ``session_date``
        - ``outcome`` (0=win, 1=loss), ``choice`` (L/R)
        - All ``*_ts`` columns converted to ``*_s`` (photometry seconds)
        - Original non-timestamp columns preserved
    """
    events = beh_df.copy()

    # Convert single-value _ts columns (numeric) to photometry seconds
    ts_cols = [c for c in events.columns
               if c.endswith("_ts") and events[c].dtype != object]

    for col in ts_cols:
        new_col = col[:-3] + "_s"  # trial_start_ts -> trial_start_s
        events[new_col] = beh_to_phot_time(events[col].values, mapping)

    # Drop original _ts columns (both numeric and multi-value)
    all_ts_cols = [c for c in events.columns if c.endswith("_ts")]
    events = events.drop(columns=all_ts_cols)

    # Drop columns that are not useful for photometry analysis
    drop_if_present = ["session_time", "session_elapsed_time"]
    events = events.drop(
        columns=[c for c in drop_if_present if c in events.columns]
    )

    return events.reset_index(drop=True)
