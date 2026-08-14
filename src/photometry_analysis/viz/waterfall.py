"""Waterfall (heatmap) plots for trial-by-trial photometry data.

Rows = trials, columns = time, color = signal intensity.
"""

from __future__ import annotations

import numpy as np
import matplotlib.pyplot as plt
from matplotlib.figure import Figure

from photometry_analysis.epochs import EpochData, sort_epochs


def plot_waterfall(
    epoch_data: EpochData,
    sort_by: str = "trial_order",
    cmap: str = "RdBu_r",
    title: str | None = None,
    vmin: float | None = None,
    vmax: float | None = None,
    figsize: tuple[float, float] = (8, 6),
) -> Figure:
    """Plot a pseudocolor heatmap of all trials.

    Parameters
    ----------
    epoch_data : EpochData
        Epochs to display.
    sort_by : str
        Row ordering: ``"trial_order"``, ``"peak_amplitude"``,
        ``"peak_latency"``, or any ``trial_info`` column.
    cmap : str
        Colormap. Default ``"RdBu_r"`` (diverging, centered at 0).
    title : str, optional
        Figure title.
    vmin, vmax : float, optional
        Color scale limits. If ``None``, auto-set symmetrically
        around 0.
    figsize : tuple
        Figure size.

    Returns
    -------
    Figure
    """
    ed = sort_epochs(epoch_data, by=sort_by)

    if vmin is None or vmax is None:
        vlim = np.percentile(np.abs(ed.epochs), 95)
        if vmin is None:
            vmin = -vlim
        if vmax is None:
            vmax = vlim

    fig, ax = plt.subplots(figsize=figsize)

    im = ax.imshow(
        ed.epochs,
        aspect="auto",
        extent=[ed.time[0], ed.time[-1], ed.epochs.shape[0], 0],
        cmap=cmap,
        vmin=vmin,
        vmax=vmax,
        interpolation="none",
    )

    ax.axvline(0, color="white", linestyle="--", linewidth=0.8, alpha=0.8)
    ax.set_xlabel("Time from event (s)")
    ax.set_ylabel(f"Trial (sorted by {sort_by})")

    cbar = fig.colorbar(im, ax=ax, shrink=0.8, pad=0.02)
    cbar.set_label("Signal")

    if title:
        ax.set_title(title)

    fig.tight_layout()
    plt.close(fig)
    return fig


def plot_peth_with_waterfall(
    epoch_data: EpochData,
    sort_by: str = "trial_order",
    cmap: str = "RdBu_r",
    title: str | None = None,
    figsize: tuple[float, float] = (8, 8),
) -> Figure:
    """Combined waterfall + mean PETH below. The canonical photometry figure.

    Parameters
    ----------
    epoch_data : EpochData
        Epochs to display.
    sort_by : str
        Row ordering for waterfall.
    cmap : str
        Colormap for waterfall.
    title : str, optional
        Figure title.
    figsize : tuple
        Figure size.

    Returns
    -------
    Figure
    """
    ed = sort_epochs(epoch_data, by=sort_by)

    vlim = np.percentile(np.abs(ed.epochs), 95)

    fig, (ax_heat, ax_mean) = plt.subplots(
        2, 1, figsize=figsize, height_ratios=[3, 1],
        sharex=True, gridspec_kw={"hspace": 0.05},
    )

    # Waterfall
    im = ax_heat.imshow(
        ed.epochs,
        aspect="auto",
        extent=[ed.time[0], ed.time[-1], ed.epochs.shape[0], 0],
        cmap=cmap,
        vmin=-vlim,
        vmax=vlim,
        interpolation="none",
    )
    ax_heat.axvline(0, color="white", linestyle="--", linewidth=0.8, alpha=0.8)
    ax_heat.set_ylabel(f"Trial (sorted by {sort_by})")
    cbar = fig.colorbar(im, ax=ax_heat, shrink=0.8, pad=0.02)
    cbar.set_label("Signal")

    # Mean PETH
    mean = np.mean(ed.epochs, axis=0)
    sem = np.std(ed.epochs, axis=0, ddof=1) / np.sqrt(ed.epochs.shape[0])
    ax_mean.plot(ed.time, mean, color="#0072B2", linewidth=1.5)
    ax_mean.fill_between(ed.time, mean - sem, mean + sem,
                         color="#0072B2", alpha=0.2)
    ax_mean.axvline(0, color="gray", linestyle="--", linewidth=0.8, alpha=0.7)
    ax_mean.axhline(0, color="gray", linestyle="-", linewidth=0.5, alpha=0.5)
    ax_mean.set_xlabel("Time from event (s)")
    ax_mean.set_ylabel("Mean ± SEM")

    if title:
        ax_heat.set_title(title)

    fig.tight_layout()
    plt.close(fig)
    return fig


def plot_waterfall_3d(
    epoch_data: EpochData,
    sort_by: str = "trial_order",
    cmap: str = "coolwarm",
    title: str | None = None,
    figsize: tuple[float, float] = (9, 6),
    elev: float = 30,
    azim: float = -60,
    line_alpha: float = 0.9,
    fill: bool = True,
    stride: int = 1,
) -> Figure:
    """3D ridge-line waterfall: time x trial x signal amplitude.

    Each trial is drawn as its own amplitude trace, stacked with depth
    offset. Produces the classic "mountain range" waterfall figure —
    time on x-axis, trial index on y-axis, signal amplitude on z-axis.
    Line color encodes amplitude via *cmap*.

    Parameters
    ----------
    epoch_data : EpochData
        Epochs to display.
    sort_by : str
        Trial ordering: ``"trial_order"``, ``"peak_amplitude"``,
        ``"peak_latency"``, or any ``trial_info`` column.
    cmap : str
        Colormap for amplitude-based line coloring. Default ``"coolwarm"``.
    title : str, optional
        Figure title.
    figsize : tuple
        Figure size.
    elev : float
        Elevation angle of the 3D view. Default 30 degrees.
    azim : float
        Azimuth angle of the 3D view. Default -60 degrees.
    line_alpha : float
        Trace opacity. Default 0.9.
    fill : bool
        If ``True``, shade under each trace for solid ridge appearance.
    stride : int
        Plot every Nth trial (useful for dense datasets). Default 1.

    Returns
    -------
    Figure
    """
    import matplotlib as mpl
    from matplotlib import cm
    from matplotlib.colors import Normalize

    ed = sort_epochs(epoch_data, by=sort_by)
    epochs = ed.epochs[::stride]
    n_trials = epochs.shape[0]

    # Color scale by 95th percentile to ignore outliers
    vlim = np.percentile(np.abs(ed.epochs), 95)
    norm = Normalize(vmin=-vlim, vmax=vlim)
    colormap = mpl.colormaps[cmap]

    fig = plt.figure(figsize=figsize)
    ax = fig.add_subplot(111, projection="3d")

    for i in range(n_trials):
        trace = epochs[i]
        y_vals = np.full_like(ed.time, float(i))

        if fill:
            # Shade under the trace, colored by mean amplitude in window
            color = colormap(norm(float(np.mean(trace))))
            verts = [
                list(zip(ed.time, y_vals, np.zeros_like(trace))) +
                list(zip(ed.time[::-1], y_vals[::-1], trace[::-1]))
            ]
            from mpl_toolkits.mplot3d.art3d import Poly3DCollection
            poly = Poly3DCollection(verts, alpha=line_alpha * 0.5,
                                     facecolor=color, edgecolor="none")
            ax.add_collection3d(poly)

        # Line colored by peak in trace
        line_color = colormap(norm(float(np.max(np.abs(trace)) *
                                         np.sign(np.mean(trace)))))
        ax.plot(ed.time, y_vals, trace,
                color=line_color, linewidth=0.8, alpha=line_alpha)

    # Event marker line at t=0 along the full trial axis
    ax.plot([0, 0], [0, n_trials - 1], [0, 0],
            color="black", linestyle="--", linewidth=0.6, alpha=0.4)

    ax.set_xlabel("Time from event (s)")
    ax.set_ylabel(f"Trial (sorted by {sort_by})")
    ax.set_zlabel("Signal")
    ax.view_init(elev=elev, azim=azim)

    # Colorbar
    sm = cm.ScalarMappable(norm=norm, cmap=colormap)
    sm.set_array([])
    fig.colorbar(sm, ax=ax, shrink=0.6, pad=0.1, label="Amplitude")

    if title:
        ax.set_title(title)

    plt.close(fig)
    return fig


def plot_waterfall_ridgeline(
    epoch_data: EpochData,
    sort_by: str = "trial_order",
    cmap: str = "coolwarm",
    title: str | None = None,
    figsize: tuple[float, float] = (10, 8),
    offset_scale: float | None = None,
    xlim: tuple[float, float] | None = None,
    stride: int = 1,
    linewidth: float = 0.8,
) -> Figure:
    """2D ridge-line waterfall: stacked trial traces with vertical offset.

    Each trial is drawn as a horizontal trace offset vertically by its
    trial index. Fill color encodes mean amplitude per trial. This is
    the 2D projection of ``plot_waterfall_3d`` — easier to read and
    compatible with static export.

    Parameters
    ----------
    epoch_data : EpochData
        Epochs to display.
    sort_by : str
        Trial ordering: ``"trial_order"``, ``"peak_amplitude"``,
        ``"peak_latency"``, or any ``trial_info`` column.
    cmap : str
        Colormap for amplitude-based fill coloring. Default ``"coolwarm"``.
    title : str, optional
        Figure title.
    figsize : tuple
        Figure size.
    offset_scale : float, optional
        Vertical spacing between traces in signal units. If ``None``,
        auto-set to 1.5x the 95th percentile of absolute signal values.
    xlim : tuple of float, optional
        Time axis limits ``(t_start, t_end)``. If ``None``, shows full
        epoch window.
    stride : int
        Plot every Nth trial. Default 1 (all trials).
    linewidth : float
        Trace line width. Default 0.8.

    Returns
    -------
    Figure
    """
    import matplotlib as mpl
    from matplotlib.colors import Normalize
    from matplotlib import cm

    ed = sort_epochs(epoch_data, by=sort_by)
    epochs = ed.epochs[::stride]
    n_trials = epochs.shape[0]

    vlim = np.percentile(np.abs(ed.epochs), 95)
    if offset_scale is None:
        offset_scale = vlim * 1.5

    norm = Normalize(vmin=-vlim, vmax=vlim)
    colormap = mpl.colormaps[cmap]

    fig, ax = plt.subplots(figsize=figsize)

    for i in range(n_trials):
        trace = epochs[i]
        y_offset = i * offset_scale
        color = colormap(norm(float(np.mean(trace))))

        ax.fill_between(
            ed.time, y_offset, y_offset + trace,
            color=color, alpha=0.5, linewidth=0,
        )
        line_color = colormap(norm(
            float(np.max(np.abs(trace)) * np.sign(np.mean(trace)))
        ))
        ax.plot(ed.time, y_offset + trace,
                color=line_color, linewidth=linewidth, alpha=0.9)

    ax.axvline(0, color="black", linestyle="--", linewidth=0.6, alpha=0.4)

    ax.set_xlabel("Time from event (s)")
    ax.set_ylabel(f"Trial (sorted by {sort_by})")

    trial_indices = np.arange(0, n_trials, max(1, n_trials // 6))
    ax.set_yticks([i * offset_scale for i in trial_indices])
    ax.set_yticklabels(trial_indices + 1)

    if xlim is not None:
        ax.set_xlim(xlim)

    sm = cm.ScalarMappable(norm=norm, cmap=colormap)
    sm.set_array([])
    fig.colorbar(sm, ax=ax, shrink=0.7, pad=0.02, label="Amplitude")

    if title:
        ax.set_title(title)

    fig.tight_layout()
    plt.close(fig)
    return fig


def plot_waterfall_comparison(
    epoch_dict: dict[str, EpochData],
    sort_by: str = "trial_order",
    cmap: str = "RdBu_r",
    title: str | None = None,
    figsize: tuple[float, float] | None = None,
) -> Figure:
    """Side-by-side waterfall panels (e.g. win | loss).

    Parameters
    ----------
    epoch_dict : dict of str -> EpochData
        Named epoch groups for each panel.
    sort_by : str
        Row ordering within each panel.
    cmap : str
        Colormap.
    title : str, optional
        Figure title.
    figsize : tuple, optional
        Figure size. Auto-scaled if ``None``.

    Returns
    -------
    Figure
    """
    n_panels = len(epoch_dict)
    if figsize is None:
        figsize = (4 * n_panels + 1, 6)

    # Shared color scale
    all_epochs = np.concatenate([ed.epochs for ed in epoch_dict.values()])
    vlim = np.percentile(np.abs(all_epochs), 95)

    fig, axes = plt.subplots(1, n_panels, figsize=figsize, sharey=False)
    if n_panels == 1:
        axes = [axes]

    for ax, (label, ed) in zip(axes, epoch_dict.items()):
        ed = sort_epochs(ed, by=sort_by)
        im = ax.imshow(
            ed.epochs,
            aspect="auto",
            extent=[ed.time[0], ed.time[-1], ed.epochs.shape[0], 0],
            cmap=cmap,
            vmin=-vlim,
            vmax=vlim,
            interpolation="none",
        )
        ax.axvline(0, color="white", linestyle="--", linewidth=0.8, alpha=0.8)
        ax.set_xlabel("Time from event (s)")
        ax.set_title(f"{label} (n={ed.epochs.shape[0]})")

    axes[0].set_ylabel(f"Trial (sorted by {sort_by})")
    fig.colorbar(im, ax=axes, shrink=0.8, pad=0.02, label="Signal")

    if title:
        fig.suptitle(title, y=1.02)

    fig.tight_layout()
    plt.close(fig)
    return fig
