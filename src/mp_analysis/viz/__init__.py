"""Visualization utilities for matching pennies experiment data.

All functions return matplotlib Figure objects. plt.show() is never called
internally -- callers are responsible for display or saving.

Sub-modules
-----------
_style : Shared styling constants and color utilities.
_session : Session-level diagnostic and overview plots.
_binned : Trial-binned and time-binned time-course plots, group summaries.
_iti : ITI regression and diagnostic plots.
"""

# Style — public API
# Note: CONDITION_COLORS (the underlying dict) was removed from the public
# surface in ARGUS v0.35 Phase 7.5.C (ADR-033) — it had zero external callers
# and the canonical access is via condition_color(label). The dict remains
# defined in _style.py for internal use by condition_color(); only the
# public re-export here is removed. See ADR-033 in docs/dev/ARGUS_v0.35_DECISIONS.md.
from mp_analysis.viz._style import condition_color

# Session plots
from mp_analysis.viz._session import (
    plot_session_detailed,
    plot_session_overview,
    plot_session_summary,
)

# Binned / group plots
from mp_analysis.viz._binned import (
    plot_errorbar_comparison,
    plot_group_summary,
    plot_time_binned,
    plot_trial_binned,
)

# ITI plots
from mp_analysis.viz._iti import (
    plot_iti_comparison,
    plot_iti_full,
    plot_iti_regression,
)

# Grid plots
from mp_analysis.viz._grid import plot_metric_grid

# Stats plots
from mp_analysis.viz._stats_plots import (
    plot_coefficient_scatter,
    plot_correlation,
    plot_slope_histogram,
)

# Extended ITI plots
from mp_analysis.viz._iti_extended import (
    plot_auc_comparison,
    plot_iti_effect_comparison,
    plot_iti_per_subject,
)

__all__ = [
    # Style
    "condition_color",
    # Session
    "plot_session_detailed",
    "plot_session_overview",
    "plot_session_summary",
    # Binned
    "plot_errorbar_comparison",
    "plot_group_summary",
    "plot_time_binned",
    "plot_trial_binned",
    # Grid
    "plot_metric_grid",
    # ITI
    "plot_iti_comparison",
    "plot_iti_full",
    "plot_iti_regression",
    # Stats plots
    "plot_correlation",
    "plot_slope_histogram",
    "plot_coefficient_scatter",
    # Extended ITI
    "plot_iti_per_subject",
    "plot_iti_effect_comparison",
    "plot_auc_comparison",
]
