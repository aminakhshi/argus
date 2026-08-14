"""Preprocessing module: detrending, isosbestic correction, normalization.

Public API
----------
preprocess, preprocess_detailed
    Named preprocessing pipelines (recommended entry point).
lowpass_filter, moving_average_detrend, polynomial_detrend,
exponential_detrend, airpls_detrend
    Individual detrending functions.
fit_isosbestic, correct_isosbestic
    Isosbestic control-channel correction.
dff, dff_isosbestic, zscore, minmax_scale
    Normalization functions.
"""

from photometry_analysis.preprocessing.detrend import (
    airpls_detrend,
    exponential_detrend,
    lowpass_filter,
    moving_average_detrend,
    polynomial_detrend,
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
from photometry_analysis.preprocessing.pipeline import (
    METHODS,
    preprocess,
    preprocess_detailed,
)

__all__ = [
    "preprocess",
    "preprocess_detailed",
    "METHODS",
    "lowpass_filter",
    "moving_average_detrend",
    "polynomial_detrend",
    "exponential_detrend",
    "airpls_detrend",
    "fit_isosbestic",
    "correct_isosbestic",
    "dff",
    "dff_isosbestic",
    "zscore",
    "minmax_scale",
]
