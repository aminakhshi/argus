"""Signal quality diagnostic plots."""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np
import matplotlib.pyplot as plt
from matplotlib.figure import Figure

if TYPE_CHECKING:
    from photometry_analysis.io.session import PhotometrySession


def plot_signal_quality(
    session: PhotometrySession,
    title: str | None = None,
    figsize: tuple[float, float] = (14, 10),
) -> Figure:
    """Multi-panel signal quality diagnostics.

    Panels:
    1. Raw vs processed signal (green channel)
    2. Control channel (raw)
    3. Signal-control correlation scatter
    4. Power spectral density (processed)

    Parameters
    ----------
    session : PhotometrySession
        Loaded session (must have both raw and processed signals).
    title : str, optional
        Figure title.
    figsize : tuple
        Figure size.

    Returns
    -------
    Figure
    """
    fig, axes = plt.subplots(2, 2, figsize=figsize)
    time_s = session.signals["time_s"].values
    fs = session.metadata["fs"]

    # Pick the first available signal channel
    sig_channels = [c for c in session.signals.columns
                    if c not in ("time_s", "control")]
    ch = sig_channels[0] if sig_channels else "green"

    # --- Panel 1: Raw vs Processed ---
    ax = axes[0, 0]
    if ch in session.raw.columns:
        ax.plot(time_s, session.raw[ch].values,
                color="#AAAAAA", linewidth=0.3, alpha=0.7, label="Raw")
    if ch in session.signals.columns:
        ax.plot(time_s, session.signals[ch].values,
                color="#0072B2", linewidth=0.3, alpha=0.8, label="Processed")
    ax.set_xlabel("Time (s)")
    ax.set_ylabel(ch)
    ax.set_title(f"Raw vs Processed ({ch})")
    ax.legend(frameon=False, fontsize=8)

    # --- Panel 2: Control channel ---
    ax = axes[0, 1]
    if "control" in session.raw.columns:
        ax.plot(time_s, session.raw["control"].values,
                color="#999999", linewidth=0.3)
    ax.set_xlabel("Time (s)")
    ax.set_ylabel("Control")
    ax.set_title("Isosbestic control (raw)")

    # --- Panel 3: Signal-control correlation ---
    ax = axes[1, 0]
    if ch in session.raw.columns and "control" in session.raw.columns:
        raw_sig = session.raw[ch].values
        raw_ctrl = session.raw["control"].values
        # Subsample for scatter plot
        step = max(1, len(raw_sig) // 5000)
        ax.scatter(raw_ctrl[::step], raw_sig[::step],
                   s=1, alpha=0.3, color="#0072B2")
        r = np.corrcoef(raw_sig, raw_ctrl)[0, 1]
        ax.set_xlabel("Control (raw)")
        ax.set_ylabel(f"{ch} (raw)")
        ax.set_title(f"Signal-Control r={r:.3f}")

    # --- Panel 4: PSD ---
    ax = axes[1, 1]
    if ch in session.signals.columns:
        sig = session.signals[ch].values
        n = len(sig)
        freqs = np.fft.rfftfreq(n, d=1.0 / fs)
        psd = np.abs(np.fft.rfft(sig)) ** 2 / n
        # Plot up to 20 Hz
        mask = freqs <= 20
        ax.semilogy(freqs[mask], psd[mask], color="#0072B2", linewidth=0.5)
        ax.set_xlabel("Frequency (Hz)")
        ax.set_ylabel("Power")
        ax.set_title(f"PSD ({ch}, processed)")

    if title:
        fig.suptitle(title, y=1.02, fontsize=14)

    fig.tight_layout()
    plt.close(fig)
    return fig


def plot_preprocessing_comparison(
    sessions: dict[str, PhotometrySession],
    event: str,
    channel: str,
    window: tuple[float, float] = (-5, 10),
    baseline: tuple[float, float] | None = (-5, -1),
    title: str | None = None,
    figsize: tuple[float, float] = (10, 4),
) -> Figure:
    """Compare PETH from different preprocessing methods on same raw data.

    Parameters
    ----------
    sessions : dict of str -> PhotometrySession
        Sessions preprocessed with different methods, keyed by method
        name (e.g. ``{"isosbestic_dff": session1, "moving_avg_zscore": session2}``).
    event : str
        Alignment event column.
    channel : str
        Signal channel.
    window : tuple
        PETH window.
    baseline : tuple, optional
        Baseline window.
    title : str, optional
        Figure title.
    figsize : tuple
        Figure size.

    Returns
    -------
    Figure
    """
    from photometry_analysis.epochs import extract_epochs
    from photometry_analysis.viz.peth import _COLORS

    fig, ax = plt.subplots(figsize=figsize)

    for i, (label, session) in enumerate(sessions.items()):
        color = _COLORS[i % len(_COLORS)]
        epochs = extract_epochs(session, event, channel, window, baseline)
        mean = np.mean(epochs.epochs, axis=0)
        sem = np.std(epochs.epochs, axis=0, ddof=1) / np.sqrt(epochs.epochs.shape[0])

        ax.plot(epochs.time, mean, color=color, label=label)
        ax.fill_between(epochs.time, mean - sem, mean + sem,
                        color=color, alpha=0.15)

    ax.axvline(0, color="gray", linestyle="--", linewidth=0.8, alpha=0.7)
    ax.axhline(0, color="gray", linestyle="-", linewidth=0.5, alpha=0.5)
    ax.set_xlabel("Time from event (s)")
    ax.set_ylabel("Signal")
    ax.legend(frameon=False)
    if title:
        ax.set_title(title)

    fig.tight_layout()
    plt.close(fig)
    return fig
