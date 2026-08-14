"""Composable preprocessing pipelines for photometry signals.

Named pipelines are convenience wrappers around the individual functions
in ``detrend``, ``isosbestic``, and ``normalize``. All individual
functions are also available as public API for custom pipelines.

Available methods
-----------------
``"isosbestic_dff"`` (recommended when control channel exists):
    lowpass_filter -> correct_isosbestic(irls) -> dff_isosbestic -> zscore

``"moving_avg_zscore"`` (fallback when no control channel):
    moving_average_detrend -> zscore -> minmax_scale

``"detrend_isosbestic_dff"``:
    moving_average_detrend -> correct_isosbestic(irls) -> dff -> zscore
"""

from __future__ import annotations

import numpy as np

from photometry_analysis.preprocessing.detrend import (
    lowpass_filter,
    moving_average_detrend,
)
from photometry_analysis.preprocessing.isosbestic import (
    correct_isosbestic,
    fit_isosbestic,
)
from photometry_analysis.preprocessing.normalize import (
    dff,
    dff_isosbestic,
    minmax_scale,
    zscore,
)


# Registry of available methods
METHODS = {
    "isosbestic_dff",
    "moving_avg_zscore",
    "detrend_isosbestic_dff",
    "identity",
}


def preprocess(
    signal: np.ndarray,
    control: np.ndarray | None = None,
    time: np.ndarray | None = None,
    fs: float | None = None,
    method: str = "isosbestic_dff",
    **kwargs,
) -> np.ndarray:
    """Apply a named preprocessing pipeline to a signal.

    Parameters
    ----------
    signal : ndarray
        1-D raw fluorescence signal.
    control : ndarray, optional
        1-D isosbestic control signal. Required for methods that use
        isosbestic correction.
    time : ndarray, optional
        1-D time vector in seconds. Required for some detrending methods.
    fs : float, optional
        Sampling rate in Hz. Required for filtering/detrending methods.
    method : str
        Pipeline name. See module docstring for available methods.
    **kwargs
        Override default parameters for any pipeline step:

        - ``lowpass_cutoff_hz`` (float): cutoff for lowpass filter (default 2.0)
        - ``isosbestic_method`` (str): ``"ols"`` or ``"irls"`` (default ``"irls"``)
        - ``detrend_cutoff_hz`` (float): cutoff for moving average (default 0.5)
        - ``scalemax`` (float): max value for minmax_scale (default 5.0)

    Returns
    -------
    ndarray
        Processed signal.

    Raises
    ------
    ValueError
        If *method* is unknown or required inputs are missing.
    """
    if method == "identity":
        return signal.copy()

    if method == "isosbestic_dff":
        return _pipeline_isosbestic_dff(signal, control, fs, **kwargs)

    if method == "moving_avg_zscore":
        return _pipeline_moving_avg_zscore(signal, fs, **kwargs)

    if method == "detrend_isosbestic_dff":
        return _pipeline_detrend_isosbestic_dff(signal, control, fs, **kwargs)

    raise ValueError(
        f"Unknown method '{method}'. Available: {sorted(METHODS)}"
    )


def preprocess_detailed(
    signal: np.ndarray,
    control: np.ndarray | None = None,
    time: np.ndarray | None = None,
    fs: float | None = None,
    method: str = "isosbestic_dff",
    **kwargs,
) -> dict:
    """Apply preprocessing and return all intermediate results.

    Same parameters as :func:`preprocess`. Returns a dict with keys
    for each pipeline step, useful for diagnostic visualization.

    Returns
    -------
    dict
        Keys depend on method. Always includes ``"result"`` (final
        output). Other keys are step-specific intermediates.
    """
    if method == "identity":
        return {"result": signal.copy()}

    if method == "isosbestic_dff":
        return _detailed_isosbestic_dff(signal, control, fs, **kwargs)

    if method == "moving_avg_zscore":
        return _detailed_moving_avg_zscore(signal, fs, **kwargs)

    if method == "detrend_isosbestic_dff":
        return _detailed_detrend_isosbestic_dff(signal, control, fs, **kwargs)

    raise ValueError(
        f"Unknown method '{method}'. Available: {sorted(METHODS)}"
    )


# ---------------------------------------------------------------------------
# Pipeline implementations
# ---------------------------------------------------------------------------

def _pipeline_isosbestic_dff(
    signal: np.ndarray,
    control: np.ndarray | None,
    fs: float | None,
    **kwargs,
) -> np.ndarray:
    """lowpass -> isosbestic correction (IRLS) -> dF/F -> z-score."""
    _require(control=control, fs=fs)

    cutoff = kwargs.get("lowpass_cutoff_hz", 2.0)
    iso_method = kwargs.get("isosbestic_method", "irls")

    sig_filt = lowpass_filter(signal, fs, cutoff_hz=cutoff)
    ctrl_filt = lowpass_filter(control, fs, cutoff_hz=cutoff)

    fitted = fit_isosbestic(ctrl_filt, sig_filt, method=iso_method)
    dff_signal = dff_isosbestic(sig_filt, fitted)
    return zscore(dff_signal)


def _pipeline_moving_avg_zscore(
    signal: np.ndarray,
    fs: float | None,
    **kwargs,
) -> np.ndarray:
    """moving_average_detrend -> z-score -> minmax_scale."""
    _require(fs=fs)

    cutoff = kwargs.get("detrend_cutoff_hz", 0.5)
    scale = kwargs.get("scalemax", 5.0)

    detrended = moving_average_detrend(signal, fs, cutoff_hz=cutoff)
    z = zscore(detrended)
    return minmax_scale(z, scalemax=scale)


def _pipeline_detrend_isosbestic_dff(
    signal: np.ndarray,
    control: np.ndarray | None,
    fs: float | None,
    **kwargs,
) -> np.ndarray:
    """moving_average_detrend -> isosbestic correction -> dF/F -> z-score."""
    _require(control=control, fs=fs)

    cutoff = kwargs.get("detrend_cutoff_hz", 0.5)
    iso_method = kwargs.get("isosbestic_method", "irls")

    sig_det = moving_average_detrend(signal, fs, cutoff_hz=cutoff)
    ctrl_det = moving_average_detrend(control, fs, cutoff_hz=cutoff)

    corrected = correct_isosbestic(sig_det, ctrl_det, method=iso_method)
    return zscore(corrected)


# ---------------------------------------------------------------------------
# Detailed (diagnostic) versions
# ---------------------------------------------------------------------------

def _detailed_isosbestic_dff(signal, control, fs, **kwargs):
    _require(control=control, fs=fs)
    cutoff = kwargs.get("lowpass_cutoff_hz", 2.0)
    iso_method = kwargs.get("isosbestic_method", "irls")

    sig_filt = lowpass_filter(signal, fs, cutoff_hz=cutoff)
    ctrl_filt = lowpass_filter(control, fs, cutoff_hz=cutoff)
    fitted = fit_isosbestic(ctrl_filt, sig_filt, method=iso_method)
    dff_signal = dff_isosbestic(sig_filt, fitted)
    result = zscore(dff_signal)

    return {
        "signal_filtered": sig_filt,
        "control_filtered": ctrl_filt,
        "fitted_control": fitted,
        "dff": dff_signal,
        "result": result,
    }


def _detailed_moving_avg_zscore(signal, fs, **kwargs):
    _require(fs=fs)
    cutoff = kwargs.get("detrend_cutoff_hz", 0.5)
    scale = kwargs.get("scalemax", 5.0)

    detrended = moving_average_detrend(signal, fs, cutoff_hz=cutoff)
    z = zscore(detrended)
    result = minmax_scale(z, scalemax=scale)

    return {
        "detrended": detrended,
        "zscored": z,
        "result": result,
    }


def _detailed_detrend_isosbestic_dff(signal, control, fs, **kwargs):
    _require(control=control, fs=fs)
    cutoff = kwargs.get("detrend_cutoff_hz", 0.5)
    iso_method = kwargs.get("isosbestic_method", "irls")

    sig_det = moving_average_detrend(signal, fs, cutoff_hz=cutoff)
    ctrl_det = moving_average_detrend(control, fs, cutoff_hz=cutoff)
    corrected = correct_isosbestic(sig_det, ctrl_det, method=iso_method)
    result = zscore(corrected)

    return {
        "signal_detrended": sig_det,
        "control_detrended": ctrl_det,
        "corrected": corrected,
        "result": result,
    }


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def _require(**kwargs):
    """Check that required inputs are not None."""
    for name, value in kwargs.items():
        if value is None:
            raise ValueError(
                f"'{name}' is required for this preprocessing method "
                f"but was not provided."
            )
