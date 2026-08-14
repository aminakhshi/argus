"""Normalization methods for photometry signals.

All functions take and return 1-D ndarrays. No side effects.
"""

from __future__ import annotations

import numpy as np


def dff(
    signal: np.ndarray,
    baseline: np.ndarray | None = None,
) -> np.ndarray:
    """Compute dF/F (fractional change in fluorescence).

    ``(F - F0) / F0`` where F0 is the mean of the baseline period,
    or the mean of the entire signal if no baseline is provided.

    Parameters
    ----------
    signal : ndarray
        1-D fluorescence signal.
    baseline : ndarray, optional
        1-D array of baseline values (e.g. a time slice of *signal*).
        If ``None``, the mean of the entire signal is used as F0.

    Returns
    -------
    ndarray
        dF/F values.
    """
    if baseline is not None:
        f0 = np.mean(baseline)
    else:
        f0 = np.mean(signal)

    if abs(f0) < 1e-12:
        return np.zeros_like(signal)

    return (signal - f0) / f0


def dff_isosbestic(
    signal: np.ndarray,
    fitted_control: np.ndarray,
) -> np.ndarray:
    """Compute dF/F using the fitted isosbestic control as F0.

    ``(F - Fc) / Fc`` where Fc is the fitted control signal from
    isosbestic regression. This is the recommended dF/F method when
    a control channel is available.

    Parameters
    ----------
    signal : ndarray
        1-D fluorescence signal.
    fitted_control : ndarray
        1-D fitted control signal (output of
        :func:`~photometry_analysis.preprocessing.isosbestic.fit_isosbestic`).

    Returns
    -------
    ndarray
        dF/F values.
    """
    # Avoid division by zero
    safe_control = fitted_control.copy()
    safe_control[np.abs(safe_control) < 1e-12] = 1e-12
    return (signal - fitted_control) / safe_control


def zscore(
    signal: np.ndarray,
    baseline_mask: np.ndarray | None = None,
) -> np.ndarray:
    """Z-score normalize a signal.

    Parameters
    ----------
    signal : ndarray
        1-D input signal.
    baseline_mask : ndarray, optional
        Boolean mask selecting baseline samples. If provided, mean and
        std are computed from baseline samples only. Otherwise computed
        from the full signal.

    Returns
    -------
    ndarray
        Z-scored signal.
    """
    if baseline_mask is not None:
        baseline = signal[baseline_mask]
    else:
        baseline = signal

    mu = np.mean(baseline)
    sigma = np.std(baseline)

    if sigma < 1e-12:
        return np.zeros_like(signal)

    return (signal - mu) / sigma


def minmax_scale(
    signal: np.ndarray,
    scalemax: float = 5.0,
) -> np.ndarray:
    """Z-score, shift to positive, then scale to [0, scalemax].

    Port of the original ``zscorescale`` function from
    ``preprocess_signals.py``.

    Parameters
    ----------
    signal : ndarray
        1-D input signal.
    scalemax : float
        Maximum value after scaling. Default 5.0.

    Returns
    -------
    ndarray
        Scaled signal in [0, scalemax].
    """
    sigma = np.std(signal)
    if sigma < 1e-12:
        return np.zeros_like(signal)

    z = (signal - np.mean(signal)) / sigma
    shifted = z - np.min(z)

    peak = np.max(shifted)
    if peak < 1e-12:
        return np.zeros_like(signal)

    return (shifted / peak) * scalemax
