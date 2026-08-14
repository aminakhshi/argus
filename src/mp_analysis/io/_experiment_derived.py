"""Experiment-level derived fields that span across sessions.

These fields require the full concatenated DataFrame from ``load_experiment()``
and compute quantities like consecutive trial indices, cumulative elapsed time,
and session-level probabilities.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def _compute_test_day_idx(df: pd.DataFrame) -> pd.Series:
    """Assign a test day index per animal.

    Per animal: assign dense index (1, 2, 3, ...) to unique
    ``session_date`` values **in encounter order** (the order they first
    appear in the DataFrame).  This matches Matlab's
    ``setConsecutiveTrialsAndTestDays`` which iterates through the Trial
    array in loading order — not chronological date order.

    Parameters
    ----------
    df : pd.DataFrame
        Must contain ``animal_id`` and ``session_date``.

    Returns
    -------
    pd.Series
        Integer test day index, aligned to *df*'s index.
    """
    if "animal_id" not in df.columns or "session_date" not in df.columns:
        return pd.Series(np.nan, index=df.index, dtype=float)

    result = pd.Series(np.nan, index=df.index, dtype=float)
    for animal, grp in df.groupby("animal_id", sort=False):
        # Use encounter order: unique() preserves first-seen order
        dates_ordered = grp["session_date"].unique()
        date_map = {d: i + 1 for i, d in enumerate(dates_ordered)}
        result.loc[grp.index] = grp["session_date"].map(date_map).astype(float)
    return result


def _compute_consec_trial_idx(df: pd.DataFrame) -> pd.Series:
    """Assign a consecutive trial index across all sessions per animal.

    Per animal, in **DataFrame row order** (loading order): 1, 2, 3, ...
    This matches Matlab's ``setConsecutiveTrialsAndTestDays`` which
    iterates through the Trial array in loading order, not date-sorted.

    Parameters
    ----------
    df : pd.DataFrame
        Must contain ``animal_id``, ``session_date``, ``trial_number``.

    Returns
    -------
    pd.Series
        Integer consecutive index, aligned to *df*'s index.
    """
    needed = {"animal_id", "session_date", "trial_number"}
    if not needed.issubset(df.columns):
        return pd.Series(np.nan, index=df.index, dtype=float)

    result = pd.Series(np.nan, index=df.index, dtype=float)
    for animal, grp in df.groupby("animal_id", sort=False):
        # Use row order from DataFrame (matches Matlab Trial array order)
        result.loc[grp.index] = np.arange(1, len(grp) + 1, dtype=float)
    return result


def _compute_cumulative_elapsed(df: pd.DataFrame) -> pd.Series:
    """Compute cumulative elapsed time across sessions per animal.

    Per animal: ``session_elapsed_time + sum(previous sessions' max elapsed)``.

    Parameters
    ----------
    df : pd.DataFrame
        Must contain ``animal_id``, ``session_id``, ``session_date``,
        ``session_elapsed_time``.

    Returns
    -------
    pd.Series
        Cumulative elapsed time in seconds, aligned to *df*'s index.
    """
    needed = {"animal_id", "session_id", "session_date", "session_elapsed_time"}
    if not needed.issubset(df.columns):
        return pd.Series(np.nan, index=df.index, dtype=float)

    result = pd.Series(np.nan, index=df.index, dtype=float)
    for animal, animal_grp in df.groupby("animal_id", sort=False):
        # Get sessions in date order
        session_order = (
            animal_grp.groupby("session_id", sort=False)["session_date"]
            .first()
            .sort_values()
        )
        cumulative_offset = 0.0
        for sess_id in session_order.index:
            sess_mask = animal_grp["session_id"] == sess_id
            sess_grp = animal_grp[sess_mask]
            result.loc[sess_grp.index] = sess_grp["session_elapsed_time"] + cumulative_offset
            max_elapsed = sess_grp["session_elapsed_time"].max()
            if pd.notna(max_elapsed):
                cumulative_offset += max_elapsed
    return result


def _compute_session_countdown(df: pd.DataFrame) -> pd.Series:
    """Compute session countdown: time remaining until session end.

    ``session_countdown = session_elapsed_time - max(session_elapsed_time)``
    per session.  Always negative except for the last trial (= 0).

    Parameters
    ----------
    df : pd.DataFrame
        Must contain ``session_id`` and ``session_elapsed_time``.

    Returns
    -------
    pd.Series
        Countdown in seconds (negative), aligned to *df*'s index.
    """
    if "session_id" not in df.columns or "session_elapsed_time" not in df.columns:
        return pd.Series(np.nan, index=df.index, dtype=float)

    max_time = df.groupby("session_id", sort=False)["session_elapsed_time"].transform("max")
    return df["session_elapsed_time"] - max_time


def _compute_num_rewards(df: pd.DataFrame) -> pd.Series:
    """Count rewards delivered per trial.

    Counts non-NaN, non-zero entries in ``L_reward_ts`` + ``R_reward_ts``.

    Parameters
    ----------
    df : pd.DataFrame
        Must contain ``L_reward_ts`` and ``R_reward_ts``.

    Returns
    -------
    pd.Series
        Integer reward count (0, 1, or 2), aligned to *df*'s index.
    """
    if "L_reward_ts" not in df.columns or "R_reward_ts" not in df.columns:
        return pd.Series(np.nan, index=df.index, dtype=float)

    l_valid = df["L_reward_ts"].notna() & (df["L_reward_ts"] != 0)
    r_valid = df["R_reward_ts"].notna() & (df["R_reward_ts"] != 0)
    return (l_valid.astype(float) + r_valid.astype(float))


def _compute_prob_no_resp(df: pd.DataFrame) -> pd.Series:
    """Compute per-session probability of no response.

    ``prob_no_resp = count(well_on_ts is NaN) / n_trials`` per session.

    Parameters
    ----------
    df : pd.DataFrame
        Must contain ``session_id`` and ``well_on_ts``.

    Returns
    -------
    pd.Series
        Probability [0, 1] broadcast per session, aligned to *df*'s index.
    """
    if "session_id" not in df.columns or "well_on_ts" not in df.columns:
        return pd.Series(np.nan, index=df.index, dtype=float)

    no_resp = df["well_on_ts"].isna().astype(float)
    return no_resp.groupby(df["session_id"], sort=False).transform("mean")


def _compute_prob_same(df: pd.DataFrame) -> pd.Series:
    """Compute per-session probability of choosing the same well as previous trial.

    ``prob_same = count(well_id == shift(well_id)) / (n_trials - 1)`` per session.

    Parameters
    ----------
    df : pd.DataFrame
        Must contain ``session_id`` and ``well_id``.

    Returns
    -------
    pd.Series
        Probability [0, 1] broadcast per session, aligned to *df*'s index.
    """
    if "session_id" not in df.columns or "well_id" not in df.columns:
        return pd.Series(np.nan, index=df.index, dtype=float)

    result = pd.Series(np.nan, index=df.index, dtype=float)
    for sess_id, grp in df.groupby("session_id", sort=False):
        if len(grp) < 2:
            continue
        same = (grp["well_id"] == grp["well_id"].shift(1)).iloc[1:].astype(float)
        prob = same.mean()
        result.loc[grp.index] = prob
    return result


def compute_experiment_derived(
    df: pd.DataFrame,
    skip_positional: bool = False,
) -> pd.DataFrame:
    """Compute all experiment-level derived fields.

    Adds columns: ``test_day_idx``, ``consec_trial_idx``,
    ``cumulative_elapsed_time``, ``session_countdown``, ``num_rewards``,
    ``prob_no_resp``, ``prob_same``.

    Parameters
    ----------
    df : pd.DataFrame
        Full experiment DataFrame from ``load_experiment()``.
    skip_positional : bool, optional
        If True, skip computing ``test_day_idx`` and ``consec_trial_idx``
        (they were already computed earlier, before E-trial removal).

    Returns
    -------
    pd.DataFrame
        Copy of *df* with new columns added.
    """
    df = df.copy()
    if not skip_positional:
        df["test_day_idx"] = _compute_test_day_idx(df)
        df["consec_trial_idx"] = _compute_consec_trial_idx(df)
    df["cumulative_elapsed_time"] = _compute_cumulative_elapsed(df)
    df["session_countdown"] = _compute_session_countdown(df)
    df["num_rewards"] = _compute_num_rewards(df)
    df["prob_no_resp"] = _compute_prob_no_resp(df)
    df["prob_same"] = _compute_prob_same(df)
    return df
