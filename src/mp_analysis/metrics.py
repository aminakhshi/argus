"""
Behavioral metrics for matching pennies experiments.

Computes trial-level and session-level metrics including win-stay/lose-switch
(WSLS), response entropy, and performance (fraction correct).
"""

from __future__ import annotations

import numpy as np
import pandas as pd



# ---------------------------------------------------------------------------
# Win-Stay / Lose-Switch
# ---------------------------------------------------------------------------


def win_stay(df: pd.DataFrame, variant: str = "all") -> pd.Series:
    """Compute win-stay metric per trial.

    A trial's win_stay value is defined only when the **previous** trial was a
    win (``error_flg == 0``):

    * ``1.0`` — animal repeated its choice (stayed).
    * ``0.0`` — animal changed its choice (switched).
    * ``NaN`` — previous trial was a loss, or this is the first trial of the
      session (session boundary).

    This matches the Matlab ``*_all_flg`` and ``*_NoMultWellResp_flg``
    variants in ``Trial.computeWSLS()``, both of which initialise the property
    to NaN and only overwrite it when the applicable condition fires.

    Parameters
    ----------
    df : pd.DataFrame
        Trial-level DataFrame.  Must contain columns ``session_id``,
        ``well_id`` (choice: ``"L"`` or ``"R"``), and ``error_flg``
        (``0`` = win, ``1`` = loss).
    variant : str, optional
        ``"all"`` — all trials.
        ``"NoMultWellResp"`` — additionally set to NaN for trials where the
        animal sampled both wells (requires a ``sampled_both_wells`` column).
        ``"BasedOnOutOfTrialResp"`` — uses ``last_well_checked`` instead of
        ``well_id`` for the previous choice comparison.

    Returns
    -------
    pd.Series
        Float series aligned to ``df.index``.
    """
    result = pd.Series(float("nan"), index=df.index, dtype=float)

    use_last_well = variant == "BasedOnOutOfTrialResp"

    for _, group in df.groupby("session_id", sort=False):
        prev_error = group["error_flg"].shift(1)   # NaN for first trial

        if use_last_well and "last_well_checked" in df.columns:
            # BasedOnOutOfTrialResp: compare current well_id with current
            # trial's last_well_checked (the last well visited before this
            # trial started).  No shift — both values are from the same row.
            # Matches Matlab Trial.m lines 1058-1065.
            prev_choice = group["last_well_checked"]
        else:
            prev_choice = group["well_id"].shift(1)    # NaN for first trial

        # prev_error == 0 is False when prev_error is NaN → first trial stays NaN
        prev_was_win = prev_error == 0
        choice_same = group["well_id"] == prev_choice  # False when prev_choice is NaN

        result.loc[group.index[prev_was_win]] = (
            choice_same[prev_was_win].astype(float)
        )

        if variant == "NoMultWellResp" and "sampled_both_wells" in df.columns:
            multi = group["sampled_both_wells"].astype(bool)
            result.loc[group.index[multi]] = float("nan")

    return result


def lose_switch(df: pd.DataFrame, variant: str = "all") -> pd.Series:
    """Compute lose-switch metric per trial.

    A trial's lose_switch value is defined only when the **previous** trial was
    a loss (``error_flg == 1``):

    * ``1.0`` — animal changed its choice (switched).
    * ``0.0`` — animal repeated its choice (stayed).
    * ``NaN`` — previous trial was a win, or this is the first trial of the
      session (session boundary).

    Parameters
    ----------
    df : pd.DataFrame
        Trial-level DataFrame.  Must contain columns ``session_id``,
        ``well_id``, and ``error_flg``.
    variant : str, optional
        ``"all"``, ``"NoMultWellResp"``, or ``"BasedOnOutOfTrialResp"``
        (see :func:`win_stay`).

    Returns
    -------
    pd.Series
        Float series aligned to ``df.index``.
    """
    result = pd.Series(float("nan"), index=df.index, dtype=float)

    use_last_well = variant == "BasedOnOutOfTrialResp"

    for _, group in df.groupby("session_id", sort=False):
        prev_error = group["error_flg"].shift(1)

        if use_last_well and "last_well_checked" in df.columns:
            # BasedOnOutOfTrialResp: compare current well_id with current
            # trial's last_well_checked.  No shift — matches Matlab Trial.m
            # lines 1040-1048.
            prev_choice = group["last_well_checked"]
        else:
            prev_choice = group["well_id"].shift(1)

        prev_was_loss = prev_error == 1
        choice_changed = group["well_id"] != prev_choice  # True when prev_choice is NaN

        # Guard: the first trial has NaN prev_choice, so `!=` is True for any
        # string value.  That row is excluded because prev_was_loss is False
        # (NaN != 1) for the first trial.
        result.loc[group.index[prev_was_loss]] = (
            choice_changed[prev_was_loss].astype(float)
        )

        if variant == "NoMultWellResp" and "sampled_both_wells" in df.columns:
            multi = group["sampled_both_wells"].astype(bool)
            result.loc[group.index[multi]] = float("nan")

    return result


def add_wsls(df: pd.DataFrame, variant: str = "all") -> pd.DataFrame:
    """Add ``win_stay`` and ``lose_switch`` columns to a copy of *df*.

    Parameters
    ----------
    df : pd.DataFrame
        Trial-level DataFrame (see :func:`win_stay` for required columns).
    variant : str, optional
        Passed through to :func:`win_stay` and :func:`lose_switch`.

    Returns
    -------
    pd.DataFrame
        Copy of *df* with two new float columns: ``win_stay`` and
        ``lose_switch``.
    """
    result = df.copy()
    result["win_stay"] = win_stay(df, variant)
    result["lose_switch"] = lose_switch(df, variant)
    return result


# ---------------------------------------------------------------------------
# Performance and choice probability
# ---------------------------------------------------------------------------


def performance(outcomes: pd.Series, window: int = 10) -> pd.Series:
    """Rolling win rate (fraction correct) over a sliding window.

    Parameters
    ----------
    outcomes : pd.Series
        ``error_flg`` column (``0`` = correct, ``1`` = error).
    window : int, optional
        Number of trials in the rolling window.

    Returns
    -------
    pd.Series
        Rolling mean of ``(1 - error_flg)`` in ``[0, 1]``.  Uses
        ``min_periods=1`` so all trials have a value.
    """
    return (1 - outcomes).rolling(window, min_periods=1).mean()


def choice_probability(choices: pd.Series, window: int = 10) -> pd.Series:
    """Rolling probability of choosing right (R) over a sliding window.

    Parameters
    ----------
    choices : pd.Series
        ``well_id`` column (``"L"`` or ``"R"``).
    window : int, optional
        Number of trials in the rolling window.

    Returns
    -------
    pd.Series
        Rolling mean of the binary-encoded choice (L=0, R=1) in ``[0, 1]``.
        Uses ``min_periods=1``.
    """
    binary = choices.map({"L": 0.0, "R": 1.0})
    return binary.rolling(window, min_periods=1).mean()


# ---------------------------------------------------------------------------
# Response entropy
# ---------------------------------------------------------------------------


def response_entropy(choices: pd.Series, window: int = 4) -> float:
    """Shannon entropy of choice *patterns* over non-overlapping windows.

    This is **not** simple sliding-window binary entropy.  The algorithm
    matches the Matlab ``CompEntropyOnBinSeq`` function:

    1. Binary-encode choices: L=0, R=1.
    2. Group into non-overlapping windows of ``window`` trials (trailing
       incomplete window is discarded).
    3. Convert each window to a decimal index treating the first element as
       the most-significant bit: ``[L,R,R,L] → 0110₂ → 6``.
    4. Compute Shannon entropy: ``H = −Σ p_i × log₂(p_i)``.
    5. Apply the Miller-Madow finite-sample correction::

           H += (2^window − 1) / (1.3863 × N_trials)

       .. note::
           The correction denominator is ``N_trials`` (total choices before
           windowing), **not** ``N_windows``.  This matches Matlab
           ``CompEntropyOnBinSeq.m`` line ``(k-1)/(1.3863*length(x))``.
           ``DATA_DICTIONARY.md`` incorrectly states ``N = number of complete
           windows``; the Matlab source is authoritative here.

    Parameters
    ----------
    choices : pd.Series
        Sequence of ``"L"`` / ``"R"`` choices (other values, including NaN,
        are dropped before computation).
    window : int, optional
        Pattern length (number of consecutive choices per window).  Default
        is 4, matching the experiment convention.

    Returns
    -------
    float
        Entropy in bits.  Returns ``nan`` if there are fewer than ``window``
        valid choices.
    """
    binary = choices.map({"L": 0, "R": 1}).dropna().to_numpy(dtype=int)

    n_trials = len(binary)
    n_truncated = n_trials - (n_trials % window)

    if n_truncated == 0:
        return float("nan")

    # Reshape into (n_windows × window) matrix, one row per non-overlapping window
    windows_arr = binary[:n_truncated].reshape(-1, window)

    # Convert each row to a decimal index (first element = MSB), matching
    # Matlab's bin2dec applied to each row of xm'.
    powers = 2 ** np.arange(window - 1, -1, -1)
    decimal_indices = windows_arr @ powers

    # Shannon entropy H = -sum(p_i * log2(p_i))
    _, counts = np.unique(decimal_indices, return_counts=True)
    probs = counts / counts.sum()
    H: float = float(-np.sum(probs * np.log2(probs)))

    # Miller-Madow finite-sample correction (Matlab: (k-1)/(1.3863*length(x)))
    k = 2 ** window
    H += (k - 1) / (1.3863 * n_trials)

    return H


# ---------------------------------------------------------------------------
# Session-level metrics
# ---------------------------------------------------------------------------


def add_session_metrics(
    df: pd.DataFrame,
    entropy_window: int = 4,
    wsls_variant: str = "all",
) -> pd.DataFrame:
    """Compute session-level summary metrics and broadcast as columns.

    Replicates the Matlab session-level properties that ``makeDS`` detects
    and handles automatically (``RespEntropy``, ``PercentCorrectChoice``,
    ``ProbR``, ``ProbWinStay``, ``ProbLoseSwitch``, ``NumTrials``).

    Each metric is computed once per session, then broadcast to every trial
    in that session as a constant column.  This allows the metrics to be
    used with :func:`_hierarchical_means` and the existing plotting pipeline.

    Parameters
    ----------
    df : pd.DataFrame
        Trial-level DataFrame with ``session_id``, ``well_id``,
        ``error_flg`` columns.  Optionally ``sampled_both_wells`` for
        WSLS NoMultWellResp variant.
    entropy_window : int, optional
        Pattern length for :func:`response_entropy`.  Default 4.
    wsls_variant : str, optional
        WSLS variant (``"all"`` or ``"NoMultWellResp"``).  Default ``"all"``.

    Returns
    -------
    pd.DataFrame
        Copy of *df* with new columns:

        * ``session_entropy`` — Shannon entropy of choice patterns.
        * ``session_performance`` — fraction correct (1 - mean error_flg).
        * ``session_prob_r`` — P(R) = fraction of right choices.
        * ``session_prob_win_stay`` — P(stay | prev win).
        * ``session_prob_lose_switch`` — P(switch | prev loss).
        * ``session_num_trials`` — number of trials in the session.
    """
    result = df.copy()

    # Pre-compute WSLS if not already present
    has_ws = "win_stay" in result.columns
    has_ls = "lose_switch" in result.columns
    if not has_ws or not has_ls:
        ws = win_stay(result, variant=wsls_variant)
        ls = lose_switch(result, variant=wsls_variant)
    else:
        ws = result["win_stay"]
        ls = result["lose_switch"]

    # Compute per-session metrics
    session_entropy: dict[str, float] = {}
    session_performance: dict[str, float] = {}
    session_prob_r: dict[str, float] = {}
    session_prob_ws: dict[str, float] = {}
    session_prob_ls: dict[str, float] = {}
    session_num_trials: dict[str, int] = {}

    for sess_id, group in result.groupby("session_id", sort=False):
        session_num_trials[sess_id] = len(group)

        # Entropy
        session_entropy[sess_id] = response_entropy(
            group["well_id"], window=entropy_window
        )

        # Performance (fraction correct)
        err = group["error_flg"].to_numpy(dtype=float)
        session_performance[sess_id] = float(1.0 - np.nanmean(err))

        # P(R) — Matlab skips the first trial of each session:
        #   R = [sessArray{k}(2:end).Well_id]=='R'; PR = sum(R)/numel(R);
        binary_choice = group["well_id"].map({"L": 0.0, "R": 1.0})
        if len(binary_choice) > 1:
            session_prob_r[sess_id] = float(binary_choice.iloc[1:].mean())
        else:
            session_prob_r[sess_id] = float("nan")

        # P(win-stay) and P(lose-switch) using Matlab's formula:
        #   ProbWinStay  = sum(~err(1:end-1) & ~del_ch) / sum(~err)
        #   ProbLoseSwitch = sum(err(1:end-1) & del_ch) / sum(err)
        # Denominator = total wins (or losses) across ALL trials in the
        # session, NOT just the N-1 trials used in the numerator.
        err = group["error_flg"].to_numpy(dtype=float)
        ch = group["well_id"].to_numpy()
        if len(err) >= 2:
            # del_ch: did choice change? (N-1 elements, comparing trial i+1 to i)
            del_ch = ch[1:] != ch[:-1]
            err_prev = err[:-1]  # error_flg for trials 1..N-1

            total_wins = np.nansum(~err.astype(bool))
            total_losses = np.nansum(err.astype(bool))

            if total_wins > 0:
                session_prob_ws[sess_id] = float(
                    np.sum((~err_prev.astype(bool)) & (~del_ch)) / total_wins
                )
            else:
                session_prob_ws[sess_id] = float("nan")

            if total_losses > 0:
                session_prob_ls[sess_id] = float(
                    np.sum(err_prev.astype(bool) & del_ch) / total_losses
                )
            else:
                session_prob_ls[sess_id] = float("nan")
        else:
            session_prob_ws[sess_id] = float("nan")
            session_prob_ls[sess_id] = float("nan")

    # Broadcast to all trials
    result["session_entropy"] = result["session_id"].map(session_entropy)
    result["session_performance"] = result["session_id"].map(session_performance)
    result["session_prob_r"] = result["session_id"].map(session_prob_r)
    result["session_prob_win_stay"] = result["session_id"].map(session_prob_ws)
    result["session_prob_lose_switch"] = result["session_id"].map(session_prob_ls)
    result["session_num_trials"] = result["session_id"].map(session_num_trials)

    return result


# ---------------------------------------------------------------------------
# Trial and time binning
# ---------------------------------------------------------------------------


def add_trial_bins(df: pd.DataFrame, bin_size: int = 20) -> pd.Series:
    """Assign each trial to a bin based on its 1-indexed trial number.

    Formula (matches Matlab ``example_PM_clonidinePilot.m`` line 125)::

        bin = floor((trial_number - 1) / bin_size) + 1

    Trials 1–20 → bin 1, 21–40 → bin 2, etc.

    Parameters
    ----------
    df : pd.DataFrame
        Must contain a ``trial_number`` column (1-indexed within session,
        as produced by :func:`~mp_analysis.io.load_session`).
    bin_size : int, optional
        Number of consecutive trials per bin.  Default 20 matches the
        clonidine-pilot catalog parameter.

    Returns
    -------
    pd.Series
        Integer Series of bin labels aligned to *df*'s index.
    """
    return ((df["trial_number"] - 1) // bin_size + 1).astype(int)


def add_time_bins(df: pd.DataFrame, bin_seconds: int = 300) -> pd.Series:
    """Assign each trial to a bin based on session-elapsed time.

    Formula (matches Matlab ``example_PM_clonidinePilot.m`` line 170)::

        bin = floor((session_elapsed_time - 1) / bin_seconds) + 1

    The ``- 1`` shifts the bin boundary to match Matlab (boundary at
    ``t = n * bin_seconds + 1`` rather than ``t = n * bin_seconds``).
    Note that the task specification omitted the ``- 1``; the Matlab source
    and ``DATA_DICTIONARY.md`` are authoritative.

    The first trial of each session has ``session_elapsed_time = 0``, which
    yields a raw bin of 0 (or negative).  These are clipped to 1, reproducing
    Matlab's effective behaviour where the first trial is excluded by the
    ``SessionTime > 0`` filter before binning.

    Parameters
    ----------
    df : pd.DataFrame
        Must contain a ``session_elapsed_time`` column in seconds, as
        produced by :func:`~mp_analysis.io.load_session`.
    bin_seconds : int, optional
        Bin width in seconds.  Default 300 (5 min) matches the
        clonidine-pilot catalog parameter.

    Returns
    -------
    pd.Series
        Integer Series of bin labels (≥ 1) aligned to *df*'s index.
    """
    t = df["session_elapsed_time"]
    bins = ((t - 1) // bin_seconds + 1).astype(int).clip(lower=1)
    return bins


# ---------------------------------------------------------------------------
# Aggregation helpers
# ---------------------------------------------------------------------------


def _hierarchical_means(
    df: pd.DataFrame,
    metric_col: str,
    group_cols: list[str],
) -> pd.DataFrame:
    """Hierarchical averaging matching Matlab ``makeDS`` with ``avgLevel={'Ses_id'}``.

    Three-level hierarchy (mirrors Matlab's iterative ``grpstats`` loop):

    1. **Session level** — mean per ``(session_id × group_cols)`` if
       ``session_id`` is present.  Excludes NaN metric values (e.g. win
       trials where ``lose_switch`` is NaN).
    2. **Animal level** — mean of session means per ``(animal_id × group_cols)``
       if ``animal_id`` is present and not already in *group_cols*.
    3. **Output level** — mean ± SEM per *group_cols*, with SEM computed
       **across animals** (or across sessions when no ``animal_id`` column).

    ``count`` = number of animals (or sessions) contributing to each row,
    matching Matlab's ``GroupCount`` at the final averaging level.

    If neither ``session_id`` nor ``animal_id`` is present (e.g. minimal test
    fixtures), falls back to direct trial-level groupby.
    """
    from mp_analysis.stats import grouped_summary

    # Determine avg_levels based on available columns
    avg_levels = []
    if "session_id" in df.columns:
        avg_levels.append("session_id")

    return grouped_summary(df, metric_col, group_cols, avg_levels=avg_levels)


def compute_trial_bin_means(
    df: pd.DataFrame,
    metric_col: str,
    bin_size: int = 20,
    group_cols: list[str] | None = None,
) -> pd.DataFrame:
    """Add trial bins then compute per-bin mean, SEM, and count.

    Parameters
    ----------
    df : pd.DataFrame
        Trial-level DataFrame.  Must have ``trial_number``, ``condition``,
        and *metric_col* columns.
    metric_col : str
        Column to aggregate (e.g. ``"lose_switch"``).  NaN values are
        excluded from the mean and count.
    bin_size : int, optional
        Trials per bin.  Default 20.
    group_cols : list[str] or None, optional
        Columns to group by in addition to ``trial_bin``.  Default is
        ``["condition", "trial_bin"]``.  Pass ``["condition", "animal_id",
        "trial_bin"]`` for per-animal resolution (SEM then reflects
        variance across sessions within each animal).

    Returns
    -------
    pd.DataFrame
        Columns: ``[*group_cols, "mean", "sem", "count"]``.
        ``mean`` and ``sem`` are computed across animals (or sessions when
        no ``animal_id`` column is present), matching Matlab ``makeDS``
        with ``avgLevel={'Ses_id'}``.  ``count`` = number of animals
        (or sessions) contributing to each row.
    """
    if group_cols is None:
        group_cols = ["condition", "trial_bin"]

    work = df.copy()
    work["trial_bin"] = add_trial_bins(work, bin_size)

    # Ensure trial_bin is in group_cols (add it if the caller supplied custom cols
    # that don't include it yet)
    if "trial_bin" not in group_cols:
        group_cols = list(group_cols) + ["trial_bin"]

    return _hierarchical_means(work, metric_col, group_cols)


def compute_time_bin_means(
    df: pd.DataFrame,
    metric_col: str,
    bin_seconds: int = 300,
    group_cols: list[str] | None = None,
) -> pd.DataFrame:
    """Add time bins then compute per-bin mean, SEM, and count.

    Parameters
    ----------
    df : pd.DataFrame
        Trial-level DataFrame.  Must have ``session_elapsed_time``,
        ``condition``, and *metric_col* columns.
    metric_col : str
        Column to aggregate.
    bin_seconds : int, optional
        Bin width in seconds.  Default 300 (5 min).
    group_cols : list[str] or None, optional
        Columns to group by.  Default is ``["condition", "time_bin"]``.

    Returns
    -------
    pd.DataFrame
        Columns: ``[*group_cols, "mean", "sem", "count"]``.
    """
    if group_cols is None:
        group_cols = ["condition", "time_bin"]

    work = df.copy()
    work["time_bin"] = add_time_bins(work, bin_seconds)

    if "time_bin" not in group_cols:
        group_cols = list(group_cols) + ["time_bin"]

    return _hierarchical_means(work, metric_col, group_cols)
