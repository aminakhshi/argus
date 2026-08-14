"""Inter-trial interval (ITI) regression analysis for matching pennies experiments.

Models how a behavioral metric (e.g. lose_switch, win_stay) varies as a
function of the log10-transformed ITI, replicating the Matlab function
``logITIvsParam_v2.m`` (Gruber Lab).

This package re-exports all public functions from its sub-modules so that
existing imports like ``from mp_analysis.iti_analysis import run_iti_analysis``
continue to work unchanged.
"""

from mp_analysis.iti_analysis._binning import (
    iti_binned_summary,
    make_iti_bins,
    make_quantile_iti_bins,
)
from mp_analysis.iti_analysis._comparison import (
    auc_comparison,
    compute_auc,
    compute_subject_auc,
    iti_mediated_effect,
)
from mp_analysis.iti_analysis._regression import (
    confidence_bands,
    iti_regression,
    run_iti_analysis,
    run_iti_analysis_per_subject,
)

__all__ = [
    "make_iti_bins",
    "make_quantile_iti_bins",
    "iti_binned_summary",
    "iti_regression",
    "run_iti_analysis",
    "run_iti_analysis_per_subject",
    "confidence_bands",
    "compute_auc",
    "compute_subject_auc",
    "auc_comparison",
    "iti_mediated_effect",
]
