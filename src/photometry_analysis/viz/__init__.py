"""Visualization module: PETH, waterfall, session traces, and summary plots.

Public API
----------
plot_peth, plot_peth_comparison
    Mean trace + shaded SEM line plots.
plot_waterfall, plot_peth_with_waterfall, plot_waterfall_comparison
    Trial-by-trial pseudocolor heatmaps.
plot_waterfall_3d
    3D ridge-line waterfall (time x trial x amplitude).
plot_waterfall_ridgeline
    2D ridge-line waterfall with stacked offset traces.
plot_group_peth, plot_group_summary
    Group-level hierarchical averages and violin plots.
plot_session_trace, plot_channel_comparison
    Full-session continuous signal traces.
plot_signal_quality, plot_preprocessing_comparison
    Signal quality diagnostics.
"""

from photometry_analysis.viz.peth import plot_peth, plot_peth_comparison
from photometry_analysis.viz.waterfall import (
    plot_peth_with_waterfall,
    plot_waterfall,
    plot_waterfall_3d,
    plot_waterfall_comparison,
    plot_waterfall_ridgeline,
)
from photometry_analysis.viz.summary import plot_group_peth, plot_group_summary
from photometry_analysis.viz.session import (
    plot_channel_comparison,
    plot_session_trace,
)
from photometry_analysis.viz.quality import (
    plot_preprocessing_comparison,
    plot_signal_quality,
)

__all__ = [
    "plot_peth",
    "plot_peth_comparison",
    "plot_waterfall",
    "plot_peth_with_waterfall",
    "plot_waterfall_3d",
    "plot_waterfall_comparison",
    "plot_waterfall_ridgeline",
    "plot_group_peth",
    "plot_group_summary",
    "plot_session_trace",
    "plot_channel_comparison",
    "plot_signal_quality",
    "plot_preprocessing_comparison",
]
