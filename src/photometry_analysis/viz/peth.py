"""Peri-event time histogram (PETH) plots.

Mean trace + shaded SEM for one or more groups of epochs.
"""

from __future__ import annotations

import numpy as np
import matplotlib.pyplot as plt
from matplotlib.figure import Figure

from photometry_analysis.epochs import EpochData


# Default colors for up to 6 groups (Wong colorblind-safe)
_COLORS = ["#0072B2", "#D55E00", "#009E73", "#CC79A7", "#F0E442", "#56B4E9"]


def plot_peth(
    epoch_data: EpochData,
    groups: dict[str, EpochData] | None = None,
    ci: str = "sem",
    title: str | None = None,
    ylabel: str = "Signal (z-scored)",
    figsize: tuple[float, float] = (8, 4),
) -> Figure:
    """Plot mean trace + shaded SEM for epoch data.

    Parameters
    ----------
    epoch_data : EpochData
        Epochs to plot if *groups* is ``None``. Ignored if *groups*
        is provided.
    groups : dict of str -> EpochData, optional
        Named groups to overlay (e.g. output of
        :func:`~photometry_analysis.epochs.split_epochs`).
        If ``None``, plots *epoch_data* as a single trace.
    ci : str
        Confidence interval type. Currently only ``"sem"`` supported.
    title : str, optional
        Figure title.
    ylabel : str
        Y-axis label. Default ``"Signal (z-scored)"``.
    figsize : tuple
        Figure size in inches.

    Returns
    -------
    Figure
    """
    fig, ax = plt.subplots(figsize=figsize)

    if groups is None:
        groups = {"all": epoch_data}

    for i, (label, ed) in enumerate(groups.items()):
        color = _COLORS[i % len(_COLORS)]
        mean = np.mean(ed.epochs, axis=0)
        sem = np.std(ed.epochs, axis=0, ddof=1) / np.sqrt(ed.epochs.shape[0])

        ax.plot(ed.time, mean, color=color, label=f"{label} (n={ed.epochs.shape[0]})")
        ax.fill_between(ed.time, mean - sem, mean + sem, color=color, alpha=0.2)

    ax.axvline(0, color="gray", linestyle="--", linewidth=0.8, alpha=0.7)
    ax.axhline(0, color="gray", linestyle="-", linewidth=0.5, alpha=0.5)

    ax.set_xlabel("Time from event (s)")
    ax.set_ylabel(ylabel)
    if title:
        ax.set_title(title)
    if len(groups) > 1:
        ax.legend(frameon=False)

    fig.tight_layout()
    plt.close(fig)
    return fig


def plot_peth_comparison(
    epoch_dict: dict[str, EpochData],
    title: str | None = None,
    ylabel: str = "Signal (z-scored)",
    figsize: tuple[float, float] = (8, 4),
) -> Figure:
    """Overlay multiple epoch datasets on a single plot.

    Convenience wrapper for comparing conditions, preprocessing methods,
    or alignment events.

    Parameters
    ----------
    epoch_dict : dict of str -> EpochData
        Named epoch datasets to overlay.
    title, ylabel, figsize
        Passed to :func:`plot_peth`.

    Returns
    -------
    Figure
    """
    # Use first entry as dummy epoch_data (ignored when groups provided)
    first = next(iter(epoch_dict.values()))
    return plot_peth(first, groups=epoch_dict, title=title, ylabel=ylabel,
                     figsize=figsize)
