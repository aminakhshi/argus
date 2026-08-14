"""Peri-event epoch extraction, filtering, splitting, sorting, and aggregation.

The core data unit is :class:`EpochData` — a bundle of time-locked signal
windows around behavioral events, plus trial-level metadata. All analysis
and visualization functions downstream operate on this type.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np
import pandas as pd

from photometry_analysis._deprecated import deprecated

if TYPE_CHECKING:
    from photometry_analysis.io.session import PhotometrySession


@dataclass
class EpochData:
    """Time-locked signal epochs around behavioral events.

    Attributes
    ----------
    epochs : ndarray
        2-D array of shape ``(n_trials, n_timepoints)``. Each row is one
        trial's signal window.
    time : ndarray
        1-D array of time values (seconds) relative to the alignment
        event. ``time[0]`` is the start of the window, ``0.0`` is the
        event itself.
    trial_info : DataFrame
        One row per trial. Contains ``outcome``, ``choice``,
        ``animal_id``, ``session_id``, and all event timestamps.
        Row order matches *epochs*.
    """

    epochs: np.ndarray
    time: np.ndarray
    trial_info: pd.DataFrame


# ---------------------------------------------------------------------------
# Single-session epoch extraction
# ---------------------------------------------------------------------------

@deprecated(
    name="photometry_analysis.epochs.extract_epochs",
    replacement="argus Dataset.snippets(...)",
)
def extract_epochs(
    session: PhotometrySession,
    event: str,
    channel: str,
    window: tuple[float, float] = (-5, 10),
    baseline: tuple[float, float] | None = (-5, -1),
) -> EpochData:
    """Cut processed signal into trial-aligned windows.

    Parameters
    ----------
    session : PhotometrySession
        Loaded session from :func:`~photometry_analysis.io.session.load_session`.
    event : str
        Column name in ``session.events`` for the alignment event,
        e.g. ``"tone_on_s"``, ``"well_on_s"``, ``"reward_s"``.
    channel : str
        Signal channel name, e.g. ``"green"``, ``"red_VS"``, ``"red_DS"``.
    window : tuple of (float, float)
        ``(pre_s, post_s)`` — seconds before and after the event.
        Default ``(-5, 10)``.
    baseline : tuple of (float, float), optional
        ``(start_s, end_s)`` relative to event for baseline normalization.
        Each epoch is shifted so the mean in this window is zero.
        Default ``(-5, -1)``. Set to ``None`` to skip.

    Returns
    -------
    EpochData
        Epochs array, relative time vector, and trial info.
    """
    signal = session.signals[channel].values
    time_s = session.signals["time_s"].values
    fs = session.metadata["fs"]
    dt = 1.0 / fs

    event_times = session.events[event].values

    pre_s, post_s = window
    n_pre = int(round(abs(pre_s) * fs))
    n_post = int(round(post_s * fs))
    n_timepoints = n_pre + n_post

    # Relative time vector
    rel_time = np.arange(-n_pre, n_post) * dt

    epochs_list = []
    valid_mask = []

    for t_event in event_times:
        if np.isnan(t_event):
            valid_mask.append(False)
            continue

        # Find nearest sample index
        idx = int(round((t_event - time_s[0]) * fs))
        start = idx - n_pre
        end = idx + n_post

        # Skip if window falls outside signal
        if start < 0 or end > len(signal):
            valid_mask.append(False)
            continue

        epoch = signal[start:end].copy()

        # Baseline normalize
        if baseline is not None:
            bl_start_s, bl_end_s = baseline
            bl_start_idx = int(round((bl_start_s - pre_s) * fs))
            bl_end_idx = int(round((bl_end_s - pre_s) * fs))
            bl_start_idx = max(0, bl_start_idx)
            bl_end_idx = min(n_timepoints, bl_end_idx)
            if bl_end_idx > bl_start_idx:
                bl_mean = np.nanmean(epoch[bl_start_idx:bl_end_idx])
                epoch -= bl_mean

        epochs_list.append(epoch)
        valid_mask.append(True)

    valid_mask = np.array(valid_mask)
    trial_info = session.events[valid_mask].reset_index(drop=True)
    epochs = np.array(epochs_list)

    return EpochData(epochs=epochs, time=rel_time, trial_info=trial_info)


# ---------------------------------------------------------------------------
# Epoch manipulation
# ---------------------------------------------------------------------------

def filter_epochs(
    epoch_data: EpochData,
    column: str,
    value,
) -> EpochData:
    """Select a subset of epochs by a trial attribute.

    Parameters
    ----------
    epoch_data : EpochData
        Input epochs.
    column : str
        Column name in ``trial_info`` to filter on.
    value
        Value to match (e.g. ``0`` for wins, ``"L"`` for left choice).

    Returns
    -------
    EpochData
        Filtered epochs (subset of rows).
    """
    mask = epoch_data.trial_info[column] == value
    idx = mask.values
    return EpochData(
        epochs=epoch_data.epochs[idx],
        time=epoch_data.time,
        trial_info=epoch_data.trial_info[mask].reset_index(drop=True),
    )


def split_epochs(
    epoch_data: EpochData,
    column: str,
) -> dict[str, EpochData]:
    """Split epochs into groups by a trial attribute.

    Parameters
    ----------
    epoch_data : EpochData
        Input epochs.
    column : str
        Column name to split on (e.g. ``"outcome"``, ``"choice"``).

    Returns
    -------
    dict of str -> EpochData
        One entry per unique value. Keys are string representations
        of the values.
    """
    groups = {}
    for val in epoch_data.trial_info[column].dropna().unique():
        filtered = filter_epochs(epoch_data, column, val)
        if len(filtered.epochs) > 0:
            groups[str(val)] = filtered
    return groups


def sort_epochs(
    epoch_data: EpochData,
    by: str = "trial_order",
) -> EpochData:
    """Reorder epochs for display (e.g. waterfall plots).

    Parameters
    ----------
    epoch_data : EpochData
        Input epochs.
    by : str
        Sort criterion:

        - ``"trial_order"``: original order (no-op).
        - ``"peak_amplitude"``: by maximum value in each epoch.
        - ``"peak_latency"``: by time of maximum value.
        - Any column name in ``trial_info``.

    Returns
    -------
    EpochData
        Reordered epochs.
    """
    if by == "trial_order":
        return epoch_data

    if by == "peak_amplitude":
        order = np.argsort(np.max(epoch_data.epochs, axis=1))
    elif by == "peak_latency":
        order = np.argsort(np.argmax(epoch_data.epochs, axis=1))
    else:
        # Sort by a trial_info column
        order = epoch_data.trial_info[by].argsort().values

    return EpochData(
        epochs=epoch_data.epochs[order],
        time=epoch_data.time,
        trial_info=epoch_data.trial_info.iloc[order].reset_index(drop=True),
    )


def epoch_summary(
    epoch_data: EpochData,
    window: tuple[float, float] | None = None,
) -> pd.DataFrame:
    """Compute per-trial summary metrics from epochs.

    Parameters
    ----------
    epoch_data : EpochData
        Input epochs.
    window : tuple of (float, float), optional
        ``(start_s, end_s)`` relative to event for computing metrics.
        If ``None``, the entire epoch is used.

    Returns
    -------
    DataFrame
        One row per trial with columns:

        - ``peak_amplitude``: maximum value in window.
        - ``peak_latency``: time of maximum (seconds relative to event).
        - ``mean_in_window``: mean value in window.
        - ``auc``: area under curve (trapezoidal) in window.
        - Plus all columns from ``trial_info``.
    """
    time = epoch_data.time
    epochs = epoch_data.epochs
    dt = time[1] - time[0] if len(time) > 1 else 1.0

    if window is not None:
        w_start, w_end = window
        mask = (time >= w_start) & (time <= w_end)
        time_w = time[mask]
        epochs_w = epochs[:, mask]
    else:
        time_w = time
        epochs_w = epochs

    peak_idx = np.argmax(epochs_w, axis=1)
    peak_amplitude = epochs_w[np.arange(len(epochs_w)), peak_idx]
    peak_latency = time_w[peak_idx]
    mean_in_window = np.mean(epochs_w, axis=1)
    auc = np.trapezoid(epochs_w, dx=dt, axis=1)

    summary = epoch_data.trial_info.copy()
    summary["peak_amplitude"] = peak_amplitude
    summary["peak_latency"] = peak_latency
    summary["mean_in_window"] = mean_in_window
    summary["auc"] = auc

    return summary


# ---------------------------------------------------------------------------
# Multi-session aggregation
# ---------------------------------------------------------------------------

def concat_epochs(epoch_list: list[EpochData]) -> EpochData:
    """Stack epochs from multiple sessions into a single EpochData.

    Parameters
    ----------
    epoch_list : list of EpochData
        Epochs from different sessions. Must have the same time vector.

    Returns
    -------
    EpochData
        Combined epochs with ``animal_id`` and ``session_id`` preserved
        in ``trial_info``.

    Raises
    ------
    ValueError
        If time vectors do not match across sessions.
    """
    if not epoch_list:
        raise ValueError("epoch_list is empty.")

    ref_time = epoch_list[0].time

    all_epochs = []
    all_info = []

    for ed in epoch_list:
        if len(ed.time) != len(ref_time) or not np.allclose(ed.time, ref_time, atol=1e-6):
            raise ValueError(
                "All EpochData must have the same time vector. "
                f"Expected {len(ref_time)} points, got {len(ed.time)}."
            )
        all_epochs.append(ed.epochs)
        all_info.append(ed.trial_info)

    return EpochData(
        epochs=np.concatenate(all_epochs, axis=0),
        time=ref_time,
        trial_info=pd.concat(all_info, ignore_index=True),
    )


def extract_group_epochs(
    sessions: list[PhotometrySession],
    event: str,
    channel: str,
    window: tuple[float, float] = (-5, 10),
    baseline: tuple[float, float] | None = (-5, -1),
) -> EpochData:
    """Extract and concatenate epochs from multiple sessions.

    Convenience wrapper: calls :func:`extract_epochs` for each session,
    then :func:`concat_epochs`.

    Parameters
    ----------
    sessions : list of PhotometrySession
        Sessions to process.
    event, channel, window, baseline
        Passed to :func:`extract_epochs`.

    Returns
    -------
    EpochData
        Combined epochs from all sessions.
    """
    epoch_list = [
        extract_epochs(s, event, channel, window, baseline)
        for s in sessions
    ]
    return concat_epochs(epoch_list)


def group_mean(
    epoch_data: EpochData,
    group_col: str = "animal_id",
) -> dict:
    """Compute hierarchical group mean across epochs.

    Averaging order: trial -> session -> animal (or custom group).
    This prevents sessions with more trials from dominating.

    Parameters
    ----------
    epoch_data : EpochData
        Input epochs (typically from :func:`concat_epochs`).
    group_col : str
        Column in ``trial_info`` to group by for the final average.
        Default ``"animal_id"``.

    Returns
    -------
    dict
        ``mean`` : ndarray — group mean trace.
        ``sem`` : ndarray — standard error of the mean across groups.
        ``n`` : int — number of groups (e.g. animals).
        ``time`` : ndarray — time vector.
    """
    info = epoch_data.trial_info
    epochs = epoch_data.epochs

    # Step 1: average within each session
    if "session_id" in info.columns:
        session_ids = info["session_id"].unique()
        session_means = {}
        session_groups = {}
        for sid in session_ids:
            mask = (info["session_id"] == sid).values
            session_means[sid] = np.mean(epochs[mask], axis=0)
            # Get the group identity for this session
            session_groups[sid] = info.loc[mask, group_col].iloc[0]

        # Step 2: average within each group (animal)
        group_ids = list(set(session_groups.values()))
        group_traces = []
        for gid in sorted(str(g) for g in group_ids):
            sids = [s for s, g in session_groups.items() if str(g) == gid]
            group_trace = np.mean([session_means[s] for s in sids], axis=0)
            group_traces.append(group_trace)
    else:
        # No session info — just group directly
        group_ids = info[group_col].unique()
        group_traces = []
        for gid in sorted(str(g) for g in group_ids):
            mask = (info[group_col].astype(str) == gid).values
            group_traces.append(np.mean(epochs[mask], axis=0))

    group_traces = np.array(group_traces)
    n = len(group_traces)

    return {
        "mean": np.mean(group_traces, axis=0),
        "sem": np.std(group_traces, axis=0, ddof=1) / np.sqrt(n) if n > 1 else np.zeros(group_traces.shape[1]),
        "n": n,
        "time": epoch_data.time,
    }
