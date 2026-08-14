"""Detrending methods for removing slow drift from photometry signals.

All functions take and return 1-D ndarrays. No side effects.
"""

from __future__ import annotations

import numpy as np
from scipy.ndimage import uniform_filter1d
from scipy.signal import butter, sosfiltfilt
from scipy.optimize import curve_fit
from scipy import sparse


def lowpass_filter(
    signal: np.ndarray,
    fs: float,
    cutoff_hz: float = 2.0,
    order: int = 3,
) -> np.ndarray:
    """Apply a zero-phase Butterworth low-pass filter.

    Recommended before isosbestic regression to remove high-frequency
    noise while preserving slow dynamics shared between signal and
    control channels (Keevers & Jean-Richard-dit-Bressel, 2025).

    Parameters
    ----------
    signal : ndarray
        1-D input signal.
    fs : float
        Sampling rate in Hz.
    cutoff_hz : float
        Cutoff frequency in Hz. Default 2.0.
    order : int
        Filter order. Default 3.

    Returns
    -------
    ndarray
        Low-pass filtered signal (same length as input).
    """
    nyquist = fs / 2.0
    if cutoff_hz >= nyquist:
        return signal.copy()

    sos = butter(order, cutoff_hz / nyquist, btype="low", output="sos")
    return sosfiltfilt(sos, signal)


def moving_average_detrend(
    signal: np.ndarray,
    fs: float,
    cutoff_hz: float = 0.5,
) -> np.ndarray:
    """Remove slow drift via moving-average subtraction.

    Port of the original ``preprocess_signals.py`` detrending step.
    Window size = ``int(2 * fs / cutoff_hz)``.

    Parameters
    ----------
    signal : ndarray
        1-D input signal.
    fs : float
        Sampling rate in Hz.
    cutoff_hz : float
        Approximate cutoff frequency. Default 0.5 Hz (4 s window
        at 100 Hz).

    Returns
    -------
    ndarray
        Signal with slow trend removed.
    """
    window_size = int(2 * fs / cutoff_hz)
    if window_size < 1:
        window_size = 1
    trend = uniform_filter1d(signal, size=window_size, mode="nearest")
    return signal - trend


def polynomial_detrend(
    signal: np.ndarray,
    time: np.ndarray,
    order: int = 2,
) -> np.ndarray:
    """Remove slow drift by subtracting a low-order polynomial fit.

    Parameters
    ----------
    signal : ndarray
        1-D input signal.
    time : ndarray
        1-D time vector (seconds).
    order : int
        Polynomial order. Default 2 (quadratic).

    Returns
    -------
    ndarray
        Detrended signal.
    """
    coeffs = np.polyfit(time, signal, order)
    trend = np.polyval(coeffs, time)
    return signal - trend


def exponential_detrend(
    signal: np.ndarray,
    time: np.ndarray,
) -> np.ndarray:
    """Remove photobleaching drift by subtracting a biexponential fit.

    Fits ``a * exp(-b * t) + c * exp(-d * t) + e`` and subtracts it.
    Falls back to single exponential if biexponential fails to converge.

    Parameters
    ----------
    signal : ndarray
        1-D input signal.
    time : ndarray
        1-D time vector (seconds).

    Returns
    -------
    ndarray
        Detrended signal.
    """
    # Normalize time to improve optimizer convergence
    t_norm = time - time[0]

    try:
        trend = _fit_biexponential(signal, t_norm)
    except RuntimeError:
        trend = _fit_single_exponential(signal, t_norm)

    return signal - trend


def airpls_detrend(
    signal: np.ndarray,
    lambda_: float = 1e7,
    n_iter: int = 10,
) -> np.ndarray:
    """Remove baseline using airPLS (adaptive iteratively reweighted
    penalized least squares).

    Reference: Zhang, Chen & Liang (2010), Analyst 135:1138-1146.

    Parameters
    ----------
    signal : ndarray
        1-D input signal.
    lambda_ : float
        Smoothness penalty. Larger = smoother baseline. Default 1e7.
    n_iter : int
        Maximum iterations. Default 10.

    Returns
    -------
    ndarray
        Signal with baseline removed.
    """
    baseline = _airpls(signal, lambda_=lambda_, n_iter=n_iter)
    return signal - baseline


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _fit_biexponential(signal: np.ndarray, time: np.ndarray) -> np.ndarray:
    """Fit a biexponential: a*exp(-b*t) + c*exp(-d*t) + e."""
    def model(t, a, b, c, d, e):
        return a * np.exp(-b * t) + c * np.exp(-d * t) + e

    # Initial guesses from signal characteristics
    amp = signal[0] - signal[-1]
    offset = signal[-1]
    duration = time[-1] - time[0]

    p0 = [amp * 0.6, 2.0 / duration, amp * 0.4, 0.2 / duration, offset]
    bounds = (
        [0, 0, 0, 0, -np.inf],
        [np.inf, np.inf, np.inf, np.inf, np.inf],
    )

    popt, _ = curve_fit(
        model, time, signal, p0=p0, bounds=bounds,
        maxfev=10000,
    )
    return model(time, *popt)


def _fit_single_exponential(signal: np.ndarray, time: np.ndarray) -> np.ndarray:
    """Fallback: fit a*exp(-b*t) + c."""
    def model(t, a, b, c):
        return a * np.exp(-b * t) + c

    amp = signal[0] - signal[-1]
    offset = signal[-1]
    duration = time[-1] - time[0]

    p0 = [amp, 1.0 / duration, offset]
    bounds = ([0, 0, -np.inf], [np.inf, np.inf, np.inf])

    popt, _ = curve_fit(
        model, time, signal, p0=p0, bounds=bounds,
        maxfev=10000,
    )
    return model(time, *popt)


def _airpls(signal: np.ndarray, lambda_: float, n_iter: int) -> np.ndarray:
    """Compute airPLS baseline estimate.

    Uses a second-difference penalty matrix and iteratively reweights
    to fit only below the signal (adaptive baseline).
    """
    n = len(signal)
    # Second-difference matrix D
    diags = np.array([1, -2, 1])
    offsets = np.array([0, 1, 2])
    D = sparse.diags(diags, offsets, shape=(n - 2, n), format="csc")
    H = lambda_ * D.T.dot(D)

    w = np.ones(n)
    for _ in range(n_iter):
        W = sparse.diags(w, 0, format="csc")
        Z = W + H
        z = sparse.linalg.spsolve(Z, w * signal)

        # Update weights: points above baseline get low weight
        d = signal - z
        d_neg = d[d < 0]
        if len(d_neg) == 0:
            break
        m = np.mean(d_neg)
        s = np.std(d_neg)
        if s == 0:
            break
        w = 1.0 / (1.0 + np.exp(2.0 * (d - (2 * s - m)) / s))

    return z
