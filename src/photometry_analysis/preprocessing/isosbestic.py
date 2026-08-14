"""Isosbestic control-channel correction for fiber photometry.

The isosbestic (425 nm) control channel captures motion artifacts and
photobleaching but not calcium/dopamine transients. Regressing it out
of the signal channel removes shared artifacts while preserving neural
activity.

IRLS (iteratively reweighted least squares) is recommended over OLS
because it downweights neural transients so the fit focuses on shared
artifacts (Keevers & Jean-Richard-dit-Bressel, 2025, Neurophotonics).
"""

from __future__ import annotations

import numpy as np


def fit_isosbestic(
    control: np.ndarray,
    signal: np.ndarray,
    method: str = "irls",
    tuning_constant: float = 4.685,
    max_iter: int = 50,
    tol: float = 1e-6,
) -> np.ndarray:
    """Fit the control channel to the signal channel.

    Parameters
    ----------
    control : ndarray
        1-D isosbestic control signal.
    signal : ndarray
        1-D signal channel to be corrected.
    method : str
        ``"ols"`` for ordinary least squares, ``"irls"`` for iteratively
        reweighted least squares (recommended). Default ``"irls"``.
    tuning_constant : float
        Tuning constant for the Huber weight function in IRLS. Larger
        values make IRLS behave more like OLS. Default 4.685 (Huber's
        standard for 95% efficiency).
    max_iter : int
        Maximum IRLS iterations. Default 50.
    tol : float
        Convergence tolerance on coefficient change. Default 1e-6.

    Returns
    -------
    ndarray
        Fitted control signal (predicted signal component due to
        shared artifacts). Same length as input.

    Raises
    ------
    ValueError
        If *method* is not ``"ols"`` or ``"irls"``, or if inputs
        have different lengths.
    """
    if len(control) != len(signal):
        raise ValueError(
            f"control and signal must have same length, "
            f"got {len(control)} and {len(signal)}."
        )

    if method == "ols":
        return _fit_ols(control, signal)
    elif method == "irls":
        return _fit_irls(control, signal, tuning_constant, max_iter, tol)
    else:
        raise ValueError(
            f"Unknown method '{method}'. Use 'ols' or 'irls'."
        )


def correct_isosbestic(
    signal: np.ndarray,
    control: np.ndarray,
    method: str = "irls",
    **kwargs,
) -> np.ndarray:
    """Remove shared artifacts from signal using the control channel.

    Convenience wrapper: fits the control to the signal, then subtracts.

    Parameters
    ----------
    signal : ndarray
        1-D signal channel to be corrected.
    control : ndarray
        1-D isosbestic control signal.
    method : str
        Regression method (``"ols"`` or ``"irls"``). Default ``"irls"``.
    **kwargs
        Passed to :func:`fit_isosbestic` (tuning_constant, max_iter, tol).

    Returns
    -------
    ndarray
        Corrected signal (signal - fitted_control).
    """
    fitted = fit_isosbestic(control, signal, method=method, **kwargs)
    return signal - fitted


# ---------------------------------------------------------------------------
# Internal implementations
# ---------------------------------------------------------------------------

def _fit_ols(control: np.ndarray, signal: np.ndarray) -> np.ndarray:
    """Ordinary least squares: signal = a * control + b."""
    # Design matrix: [control, 1]
    X = np.column_stack([control, np.ones(len(control))])
    # Normal equations: (X'X)^-1 X'y
    coeffs, _, _, _ = np.linalg.lstsq(X, signal, rcond=None)
    return X @ coeffs


def _fit_irls(
    control: np.ndarray,
    signal: np.ndarray,
    tuning_constant: float,
    max_iter: int,
    tol: float,
) -> np.ndarray:
    """Iteratively reweighted least squares with Huber weights.

    Neural transients in the signal create positive residuals.
    Huber weights downweight these large residuals so the fit
    captures only the shared motion/bleaching component.
    """
    X = np.column_stack([control, np.ones(len(control))])

    # Initialize with OLS
    coeffs, _, _, _ = np.linalg.lstsq(X, signal, rcond=None)

    for _ in range(max_iter):
        fitted = X @ coeffs
        residuals = signal - fitted

        # Robust scale estimate (MAD)
        mad = np.median(np.abs(residuals - np.median(residuals)))
        sigma = mad / 0.6745  # scale to match std for normal dist

        if sigma < 1e-12:
            break

        # Huber weights
        u = residuals / sigma
        weights = np.where(
            np.abs(u) <= tuning_constant,
            1.0,
            tuning_constant / np.abs(u),
        )

        # Weighted least squares via element-wise weighting (O(n) memory).
        # Equivalent to (X'WX)^-1 X'Wy with W = diag(weights), but avoids
        # allocating an n×n dense matrix.
        WX = X * weights[:, None]
        new_coeffs = np.linalg.solve(WX.T @ X, WX.T @ signal)

        # Check convergence
        if np.max(np.abs(new_coeffs - coeffs)) < tol:
            coeffs = new_coeffs
            break

        coeffs = new_coeffs

    return X @ coeffs
