"""Full-session continuous signal traces with event markers."""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np
import matplotlib.pyplot as plt
from matplotlib.figure import Figure

if TYPE_CHECKING:
    from photometry_analysis.io.session import PhotometrySession


_CHANNEL_COLORS = {
    "green": "#009E73",
    "red_VS": "#D55E00",
    "red_DS": "#CC79A7",
    "control": "#999999",
}

_EVENT_COLORS = {
    "tone_on_s": "#0072B2",
    "well_on_s": "#E69F00",
    "reward_s": "#009E73",
}


def plot_session_trace(
    session: PhotometrySession,
    channels: list[str] | None = None,
    events: list[str] | None = None,
    title: str | None = None,
    figsize: tuple[float, float] = (14, 4),
) -> Figure:
    """Plot full-session continuous signal with event markers.

    Parameters
    ----------
    session : PhotometrySession
        Loaded session.
    channels : list of str, optional
        Signal channels to plot. Default: all processed channels
        except control.
    events : list of str, optional
        Event columns from ``session.events`` to mark as vertical
        lines. Default: ``["tone_on_s"]``.
    title : str, optional
        Figure title.
    figsize : tuple
        Figure size.

    Returns
    -------
    Figure
    """
    time_s = session.signals["time_s"].values

    if channels is None:
        channels = [c for c in session.signals.columns
                    if c not in ("time_s", "control")]
    if events is None:
        events = ["tone_on_s"] if "tone_on_s" in session.events.columns else []

    fig, ax = plt.subplots(figsize=figsize)

    for ch in channels:
        if ch not in session.signals.columns:
            continue
        color = _CHANNEL_COLORS.get(ch, None)
        ax.plot(time_s, session.signals[ch].values,
                color=color, linewidth=0.5, alpha=0.8, label=ch)

    # Event markers
    for evt in events:
        if evt not in session.events.columns:
            continue
        evt_times = session.events[evt].dropna().values
        color = _EVENT_COLORS.get(evt, "#888888")
        for i, t in enumerate(evt_times):
            ax.axvline(t, color=color, alpha=0.3, linewidth=0.5,
                       label=evt if i == 0 else None)

    ax.set_xlabel("Time (s)")
    ax.set_ylabel("Signal")
    if title:
        ax.set_title(title)
    ax.legend(frameon=False, loc="upper right")

    fig.tight_layout()
    plt.close(fig)
    return fig


def plot_channel_comparison(
    session: PhotometrySession,
    title: str | None = None,
    figsize: tuple[float, float] = (14, 8),
) -> Figure:
    """Plot all channels in stacked subpanels for one session.

    Parameters
    ----------
    session : PhotometrySession
        Loaded session.
    title : str, optional
        Figure title.
    figsize : tuple
        Figure size.

    Returns
    -------
    Figure
    """
    channels = [c for c in session.signals.columns if c != "time_s"]
    time_s = session.signals["time_s"].values

    n_ch = len(channels)
    fig, axes = plt.subplots(n_ch, 1, figsize=figsize, sharex=True)
    if n_ch == 1:
        axes = [axes]

    for ax, ch in zip(axes, channels):
        color = _CHANNEL_COLORS.get(ch, None)
        ax.plot(time_s, session.signals[ch].values,
                color=color, linewidth=0.5)
        ax.set_ylabel(ch)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)

    axes[-1].set_xlabel("Time (s)")
    if title:
        axes[0].set_title(title)

    fig.tight_layout()
    plt.close(fig)
    return fig
