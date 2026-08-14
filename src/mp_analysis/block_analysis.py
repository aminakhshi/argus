"""Block analysis for probability and magnitude reward tasks.

Provides functions for assigning block IDs, computing within-block indices,
and classifying trials by reward structure.  Replaces Matlab
``Trial.setBlocProb()``, ``Trial.setBlockID()``, ``Trial.setBlockGoNoGo()``,
``Trial.setBlockIndex()``, and related methods.

All functions: DataFrame in → DataFrame out (with new columns), no side effects.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def set_block_by_probability(df: pd.DataFrame) -> pd.DataFrame:
    """Assign block IDs based on left/right reward probabilities.

    A new block starts whenever ``L_reward_id`` or ``R_reward_id`` changes.
    Symmetric probability pairs (e.g. L=80/R=20 and L=20/R=80) are
    collapsed into the same block type label.

    Replaces Matlab ``Trial.setBlocProb()``.

    Parameters
    ----------
    df : pd.DataFrame
        Must contain ``session_id``, ``L_reward_id``, ``R_reward_id``.

    Returns
    -------
    pd.DataFrame
        Copy of *df* with ``block_id`` and ``block_type`` columns added.
    """
    df = df.copy()
    needed = {"session_id", "L_reward_id", "R_reward_id"}
    if not needed.issubset(df.columns):
        df["block_id"] = np.nan
        df["block_type"] = np.nan
        return df

    df["block_id"] = pd.Series(np.nan, index=df.index, dtype=float)
    df["block_type"] = pd.Series(np.nan, index=df.index, dtype=object)

    for _, grp in df.groupby("session_id", sort=False):
        idx = grp.index
        block = 1
        df.loc[idx[0], "block_id"] = block

        l_id = grp["L_reward_id"]
        r_id = grp["R_reward_id"]

        def _block_label(l_val, r_val):
            pair = sorted([str(l_val), str(r_val)])
            return f"{pair[0]}_{pair[1]}"

        df.loc[idx[0], "block_type"] = _block_label(l_id.iloc[0], r_id.iloc[0])

        for i in range(1, len(idx)):
            if (l_id.iloc[i] != l_id.iloc[i - 1] or
                    r_id.iloc[i] != r_id.iloc[i - 1]):
                block += 1
            df.loc[idx[i], "block_id"] = block
            df.loc[idx[i], "block_type"] = _block_label(
                l_id.iloc[i], r_id.iloc[i]
            )

    return df


def set_block_by_magnitude(
    df: pd.DataFrame,
    min_trials: int = 1,
) -> pd.DataFrame:
    """Assign block IDs based on reward magnitude (number of boluses).

    Block type: ``"Big_R"`` if R has more boluses, ``"Big_L"`` if L has more,
    ``"N"`` (neutral) if equal.

    Replaces Matlab ``Trial.setBlockID()``.

    Parameters
    ----------
    df : pd.DataFrame
        Must contain ``session_id``, ``L_reward_num``, ``R_reward_num``.
    min_trials : int, optional
        Minimum trials in a block to keep it (default 1 = keep all).

    Returns
    -------
    pd.DataFrame
        Copy of *df* with ``block_id`` and ``block_type`` columns added.
    """
    df = df.copy()
    needed = {"session_id", "L_reward_num", "R_reward_num"}
    if not needed.issubset(df.columns):
        df["block_id"] = np.nan
        df["block_type"] = np.nan
        return df

    df["block_id"] = pd.Series(np.nan, index=df.index, dtype=float)
    df["block_type"] = pd.Series(np.nan, index=df.index, dtype=object)

    for _, grp in df.groupby("session_id", sort=False):
        idx = grp.index
        l_num = pd.to_numeric(grp["L_reward_num"], errors="coerce")
        r_num = pd.to_numeric(grp["R_reward_num"], errors="coerce")

        def _mag_label(l, r):
            if pd.isna(l) or pd.isna(r):
                return "N"
            if r > l:
                return "Big_R"
            elif l > r:
                return "Big_L"
            return "N"

        block = 1
        prev_label = _mag_label(l_num.iloc[0], r_num.iloc[0])
        df.loc[idx[0], "block_id"] = block
        df.loc[idx[0], "block_type"] = prev_label

        for i in range(1, len(idx)):
            cur_label = _mag_label(l_num.iloc[i], r_num.iloc[i])
            if cur_label != prev_label:
                block += 1
                prev_label = cur_label
            df.loc[idx[i], "block_id"] = block
            df.loc[idx[i], "block_type"] = cur_label

    # Filter small blocks
    if min_trials > 1:
        counts = df.groupby(["session_id", "block_id"], sort=False).transform("count").iloc[:, 0]
        df.loc[counts < min_trials, ["block_id", "block_type"]] = np.nan

    return df


def set_block_gonogo(
    df: pd.DataFrame,
    min_trials: int = 1,
) -> pd.DataFrame:
    """Classify trials as go or no-go based on reward availability.

    A trial is ``"go"`` if at least one side has a reward; ``"nogo"`` if neither
    side offers reward.

    Replaces Matlab ``Trial.setBlockGoNoGo()``.

    Parameters
    ----------
    df : pd.DataFrame
        Must contain ``L_reward_num``, ``R_reward_num``.
    min_trials : int, optional
        Minimum trials in a block to keep it.

    Returns
    -------
    pd.DataFrame
        Copy of *df* with ``gonogo`` column (``"go"`` or ``"nogo"``).
    """
    df = df.copy()
    needed = {"L_reward_num", "R_reward_num"}
    if not needed.issubset(df.columns):
        df["gonogo"] = np.nan
        return df

    l_num = pd.to_numeric(df["L_reward_num"], errors="coerce").fillna(0)
    r_num = pd.to_numeric(df["R_reward_num"], errors="coerce").fillna(0)
    df["gonogo"] = np.where((l_num > 0) | (r_num > 0), "go", "nogo")

    if min_trials > 1 and "session_id" in df.columns:
        # Block transitions for go/nogo. Shift within session so a go/nogo run
        # never merges across a session boundary (the first trial of each session
        # always starts a new block, since its shifted value is NaN).
        shifted = df.groupby("session_id", sort=False)["gonogo"].shift(1)
        block_start = (df["gonogo"] != shifted)
        block_id = block_start.cumsum()
        counts = block_id.map(block_id.value_counts())
        df.loc[counts < min_trials, "gonogo"] = np.nan

    return df


def add_block_trial_index(df: pd.DataFrame) -> pd.DataFrame:
    """Add within-block trial number.

    Replaces Matlab ``Trial.setBlockIndex()``.

    Parameters
    ----------
    df : pd.DataFrame
        Must contain ``session_id`` and ``block_id``.

    Returns
    -------
    pd.DataFrame
        Copy of *df* with ``block_trial_idx`` column (1-indexed).
    """
    df = df.copy()
    if "session_id" not in df.columns or "block_id" not in df.columns:
        df["block_trial_idx"] = np.nan
        return df

    df["block_trial_idx"] = (
        df.groupby(["session_id", "block_id"], sort=False).cumcount() + 1
    ).astype(float)

    # NaN where block_id is NaN
    df.loc[df["block_id"].isna(), "block_trial_idx"] = np.nan
    return df


def high_value_well(df: pd.DataFrame) -> pd.DataFrame:
    """Determine which well has higher reward value.

    Replaces Matlab ``Trial.setHighValWellBasedOnNumBolus()``.

    Parameters
    ----------
    df : pd.DataFrame
        Must contain ``L_reward_num`` and ``R_reward_num``.

    Returns
    -------
    pd.DataFrame
        Copy of *df* with ``high_value_well`` column (``"L"``, ``"R"``, or NaN).
    """
    df = df.copy()
    needed = {"L_reward_num", "R_reward_num"}
    if not needed.issubset(df.columns):
        df["high_value_well"] = np.nan
        return df

    l_num = pd.to_numeric(df["L_reward_num"], errors="coerce")
    r_num = pd.to_numeric(df["R_reward_num"], errors="coerce")

    hvw = pd.Series(np.nan, index=df.index, dtype=object)
    hvw[l_num > r_num] = "L"
    hvw[r_num > l_num] = "R"
    df["high_value_well"] = hvw
    return df


def low_effort_choice(
    df: pd.DataFrame,
    low_effort_map: dict[str, str],
) -> pd.DataFrame:
    """Flag whether the animal chose the low-effort option.

    Replaces Matlab ``Trial.setLowEffortVar()``.

    Parameters
    ----------
    df : pd.DataFrame
        Must contain ``well_id`` and ``condition``.
    low_effort_map : dict
        Maps condition label → low-effort well (``"L"`` or ``"R"``).

    Returns
    -------
    pd.DataFrame
        Copy of *df* with ``low_effort_choice`` column (0.0/1.0/NaN).
    """
    df = df.copy()
    if "well_id" not in df.columns or "condition" not in df.columns:
        df["low_effort_choice"] = np.nan
        return df

    df["low_effort_choice"] = np.nan
    for cond, low_well in low_effort_map.items():
        mask = df["condition"] == cond
        df.loc[mask, "low_effort_choice"] = (
            (df.loc[mask, "well_id"] == low_well).astype(float)
        )
    return df


def stim_previous_trial(df: pd.DataFrame, stim_col: str = "reward_on_stim") -> pd.DataFrame:
    """Shift stimulation flag to mark previous-trial stimulation.

    Replaces Matlab ``Trial.SetStimOnPrevTrial()``.

    Parameters
    ----------
    df : pd.DataFrame
        Must contain ``session_id`` and *stim_col*.
    stim_col : str, optional
        Column containing stimulation flag.

    Returns
    -------
    pd.DataFrame
        Copy of *df* with ``stim_prev_trial`` column.
    """
    df = df.copy()
    if "session_id" not in df.columns or stim_col not in df.columns:
        df["stim_prev_trial"] = np.nan
        return df

    df["stim_prev_trial"] = (
        df.groupby("session_id", sort=False)[stim_col].shift(1)
    )
    return df
