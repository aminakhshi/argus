"""Derived per-trial fields computed from raw timestamp columns.

Contains ITI computation and multi-well sampling detection, both of
which depend on within-session trial ordering and previous-trial data.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from mp_analysis.io._parsing import _parse_ts_list


def _compute_iti(df: pd.DataFrame) -> pd.Series:
    """Compute Inter-Trial Interval for every trial, respecting session boundaries.

    Formula (from ``context/DATA_DICTIONARY.md``)::

        ITI[k] = odor_port_on_ts[k]
               - max(house_light_on_ts[k-1],
                     L_reward_ts[k-1],
                     R_reward_ts[k-1])

    Rules:

    * Only computed within the same ``session_id``. First trial of every
      session → ``NaN``.
    * ``0`` and ``NaN`` in the previous reward columns are treated as ``-∞``
      so they never win the ``max()``. ``house_light_on_ts`` follows the same
      rule.
    * Result is in **milliseconds**.

    Parameters
    ----------
    df : pd.DataFrame
        Trial-level DataFrame that already contains ``session_id``,
        ``odor_port_on_ts``, ``house_light_on_ts``, ``L_reward_ts``,
        ``R_reward_ts``.  The DataFrame must be ordered so that rows within
        each ``session_id`` are in trial order (as produced by
        :func:`load_session`).

    Returns
    -------
    pd.Series
        ITI in milliseconds, aligned to *df*'s index.
    """

    def _safe_shift(col: str) -> pd.Series:
        """Shift *col* by 1 within each session; replace NaN/0 with -inf."""
        if col not in df.columns:
            return pd.Series(-np.inf, index=df.index, dtype=float)
        shifted = df.groupby("session_id", sort=False)[col].shift(1)
        # NaN or 0 → -inf so they never win the max()
        return shifted.where((shifted.notna()) & (shifted != 0), other=-np.inf)

    # Mark the first trial of every session — these always get NaN ITI
    is_first = df.groupby("session_id", sort=False).cumcount() == 0

    prev_hl = _safe_shift("house_light_on_ts")
    prev_lr = _safe_shift("L_reward_ts")
    prev_rr = _safe_shift("R_reward_ts")

    # Element-wise max of the three previous-trial end signals
    prev_end = pd.concat([prev_hl, prev_lr, prev_rr], axis=1).max(axis=1)

    iti = df["odor_port_on_ts"] - prev_end
    # Stamp first-in-session trials as NaN regardless of what prev_end computed
    iti = iti.where(~is_first, other=np.nan)
    # Clamp negative or zero values to NaN.  A negative ITI is physically
    # impossible (the animal cannot poke before the previous trial ended).
    iti = iti.where(iti.isna() | (iti > 0), other=np.nan)

    return iti


def _compute_sampled_both_wells(df: pd.DataFrame) -> pd.Series:
    """Detect trials where the animal sampled both wells before choosing.

    Implements the Matlab ``computeWSLS`` multi-well detection logic from
    ``Trial.m`` (lines 965–975).  For trial *k* (within session, *k* > 0):

    * **R_entries_pre**: R-well exits in trial *k* that occurred *before*
      ``odor_port_on_ts[k]`` (current trial's pre-poke exploration).
    * **R_entries_postLastT**: R-well exits in trial *k-1* that occurred
      *after* ``odor_port_on_ts[k-1]`` (inter-trial exploration after the
      previous trial's odor poke).
    * Same two sets for L.

    If the animal had *any* R entry (pre OR post-last) **and** any L entry
    (pre OR post-last) → ``sampled_both_wells = 1``.

    The first trial of each session is set to ``0`` (no prior context).

    Parameters
    ----------
    df : pd.DataFrame
        Must contain ``session_id``, ``odor_port_on_ts`` (float ms),
        ``L_well_all_off_ts``, and ``R_well_all_off_ts`` (object strings).

    Returns
    -------
    pd.Series
        Integer Series (0/1) aligned to *df*'s index.
    """
    required = {"odor_port_on_ts", "L_well_all_off_ts", "R_well_all_off_ts"}
    if not required.issubset(df.columns):
        # Columns absent — return all zeros and let callers fall back to "all"
        return pd.Series(0, index=df.index, dtype=int)

    # FIX (issue 1.3): Matlab's computeWSLS loops from k=2 (1-indexed),
    # leaving the first trial of each session as NaN (not 0).  Trials with
    # NaN sampled_both_wells are excluded from binned averages, matching
    # Matlab's makeDS behaviour.  Python previously initialised to 0, which
    # included the first trial and systematically lowered bin-1 means.
    result = pd.Series(np.nan, index=df.index, dtype=float)

    for _, group in df.groupby("session_id", sort=False):
        idx = group.index.tolist()
        odor_ts = group["odor_port_on_ts"]
        l_col = group["L_well_all_off_ts"]
        r_col = group["R_well_all_off_ts"]

        for i in range(1, len(idx)):
            k = idx[i]
            k_prev = idx[i - 1]

            odor_k = odor_ts[k]
            odor_prev = odor_ts[k_prev]

            if pd.isna(odor_k) or pd.isna(odor_prev):
                continue  # leave as NaN

            r_curr = _parse_ts_list(r_col[k])
            r_prev = _parse_ts_list(r_col[k_prev])
            l_curr = _parse_ts_list(l_col[k])
            l_prev = _parse_ts_list(l_col[k_prev])

            has_r = (
                any(ts < odor_k for ts in r_curr)
                or any(ts > odor_prev for ts in r_prev)
            )
            has_l = (
                any(ts < odor_k for ts in l_curr)
                or any(ts > odor_prev for ts in l_prev)
            )

            result[k] = 1.0 if (has_r and has_l) else 0.0

    return result


# ---------------------------------------------------------------------------
# Last well checked (Phase 5, Item 22)
# ---------------------------------------------------------------------------


def _compute_last_well_checked(df: pd.DataFrame) -> pd.Series:
    """Detect the last well the animal checked before each trial.

    For each trial: find the latest timestamp among ``L_well_all_off_ts``
    and ``R_well_all_off_ts`` entries that precede ``odor_port_on_ts``.
    Whichever side has the latest → ``"L"`` or ``"R"``.

    This is the *out-of-trial response* used by the ``BasedOnOutOfTrialResp``
    WSLS variant in Matlab.

    Parameters
    ----------
    df : pd.DataFrame
        Must contain ``session_id``, ``odor_port_on_ts``,
        ``L_well_all_off_ts``, ``R_well_all_off_ts``.

    Returns
    -------
    pd.Series
        ``"L"``, ``"R"``, or NaN if no well was visited before trial start.
    """
    needed = {"odor_port_on_ts", "L_well_all_off_ts", "R_well_all_off_ts"}
    if not needed.issubset(df.columns):
        return pd.Series(np.nan, index=df.index, dtype=object)

    result = pd.Series(np.nan, index=df.index, dtype=object)

    for _, group in df.groupby("session_id", sort=False):
        idx_list = group.index.tolist()
        for i in range(len(idx_list)):
            k = idx_list[i]
            odor_on = group.at[k, "odor_port_on_ts"]
            if pd.isna(odor_on):
                continue

            # Check current trial's well exits before odor poke
            l_ts = _parse_ts_list(group.at[k, "L_well_all_off_ts"])
            r_ts = _parse_ts_list(group.at[k, "R_well_all_off_ts"])

            # Also check previous trial's well exits after its odor poke
            if i > 0:
                k_prev = idx_list[i - 1]
                odor_prev = group.at[k_prev, "odor_port_on_ts"]
                if pd.notna(odor_prev):
                    l_prev = _parse_ts_list(group.at[k_prev, "L_well_all_off_ts"])
                    r_prev = _parse_ts_list(group.at[k_prev, "R_well_all_off_ts"])
                    l_ts.extend(t for t in l_prev if t > float(odor_prev))
                    r_ts.extend(t for t in r_prev if t > float(odor_prev))

            # Filter to timestamps before current odor poke
            l_before = [t for t in l_ts if t < float(odor_on)]
            r_before = [t for t in r_ts if t < float(odor_on)]

            max_l = max(l_before) if l_before else -np.inf
            max_r = max(r_before) if r_before else -np.inf

            if max_l > max_r:
                result[k] = "L"
            elif max_r > max_l:
                result[k] = "R"
            # If both -inf (no visits), stays NaN

    return result


# ---------------------------------------------------------------------------
# ITI by outcome (Phase 3, Item 10)
# ---------------------------------------------------------------------------


def _compute_iti_by_outcome(df: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    """Split ITI into after-win and after-lose columns.

    For trial k:
      - ``iti_after_win[k]  = iti[k]`` if prev trial was a win  (error_flg[k-1] == 0)
      - ``iti_after_lose[k] = iti[k]`` if prev trial was a loss (error_flg[k-1] == 1)

    Session boundaries → NaN.  Matches Matlab ``Trial.computeRespTimeAndLicks()``
    lines 691-703.

    Parameters
    ----------
    df : pd.DataFrame
        Must contain ``session_id``, ``iti``, ``error_flg``.

    Returns
    -------
    tuple[pd.Series, pd.Series]
        ``(iti_after_win, iti_after_lose)``
    """
    if "iti" not in df.columns or "error_flg" not in df.columns:
        nan_s = pd.Series(np.nan, index=df.index, dtype=float)
        return nan_s.copy(), nan_s.copy()

    prev_outcome = df.groupby("session_id", sort=False)["error_flg"].shift(1)
    iti = df["iti"]

    iti_after_win = iti.where(prev_outcome == 0.0, other=np.nan)
    iti_after_lose = iti.where(prev_outcome == 1.0, other=np.nan)

    return iti_after_win, iti_after_lose


# ---------------------------------------------------------------------------
# Lick metrics (Phase 3, Item 11)
# ---------------------------------------------------------------------------


def _compute_lick_metrics(
    df: pd.DataFrame, cap_outliers: bool = True
) -> pd.DataFrame:
    """Compute lick count metrics from lick timestamp columns.

    Produces:
      - ``licks_total``: count of all lick timestamps across L and R.
      - ``licks_before_reward``: count of licks before earliest reward delivery
        (``0`` on un-rewarded trials — there is no reward for licks to precede).

    Parameters
    ----------
    df : pd.DataFrame
        Must contain ``L_lick_ts``, ``R_lick_ts`` (space-separated strings),
        ``session_id``, and optionally ``L_reward_ts``, ``R_reward_ts``.
    cap_outliers : bool, optional
        When ``True`` (default), apply per-session outlier replacement
        (values > session mean + 4*std → session mean).  Pass ``False`` to get
        the **raw per-trial counts** — the faithful per-trial measurement,
        separated from the cleaning step.  Note: Matlab applies this cap
        *globally* (over the whole analysis set), not per-session, so callers
        reproducing Matlab should compute raw counts here (``cap_outliers=False``)
        and apply their own global cap at aggregation time.  See
        ``tests/mp_analysis/test_crossval_matlab.py::TestLickCountsValidation``.

    Returns
    -------
    pd.DataFrame
        Columns: ``["licks_total", "licks_before_reward"]``
    """
    n = len(df)
    licks_total = np.full(n, np.nan)
    licks_before = np.full(n, np.nan)

    has_lick_cols = "L_lick_ts" in df.columns and "R_lick_ts" in df.columns
    if not has_lick_cols:
        return pd.DataFrame(
            {"licks_total": licks_total, "licks_before_reward": licks_before},
            index=df.index,
        )

    for i, idx in enumerate(df.index):
        l_licks = _parse_ts_list(df.at[idx, "L_lick_ts"])
        r_licks = _parse_ts_list(df.at[idx, "R_lick_ts"])
        all_licks = l_licks + r_licks

        if len(all_licks) == 0:
            continue

        licks_total[i] = len(all_licks)

        # Reward time: earliest of L/R reward
        reward_ts = np.inf
        for col in ("L_reward_ts", "R_reward_ts"):
            if col in df.columns:
                v = df.at[idx, col]
                if pd.notna(v) and float(v) > 0:
                    reward_ts = min(reward_ts, float(v))

        if np.isfinite(reward_ts):
            licks_before[i] = sum(1 for t in all_licks if t < reward_ts)
        else:
            # No reward was delivered on this trial → there is no reward event
            # for licks to precede, so the count is 0 (matching Matlab
            # ``computeRespTimeAndLicks`` and the frozen cross-val reference
            # ``test_crossval_matlab.TestLickCountsValidation``).  Counting all
            # licks as "before" here is wrong: ~55% of matching-pennies trials
            # are losses, so it inflates per-rat licks-before-reward ~3x.
            licks_before[i] = 0.0

    result = pd.DataFrame(
        {"licks_total": licks_total, "licks_before_reward": licks_before},
        index=df.index,
    )

    # Outlier replacement: per session, values > mean+4*std → session mean.
    # Skipped when cap_outliers=False (callers reproducing Matlab's *global*
    # cap want the raw per-trial counts and cap themselves — see docstring).
    if cap_outliers and "session_id" in df.columns:
        for col in ("licks_total", "licks_before_reward"):
            for _, grp in df.groupby("session_id", sort=False):
                vals = result.loc[grp.index, col]
                valid = vals.dropna()
                if len(valid) < 2:
                    continue
                mu = valid.mean()
                sd = valid.std()
                if sd > 0:
                    outlier_mask = vals > mu + 4 * sd
                    result.loc[grp.index[outlier_mask.values], col] = mu

    return result


# ---------------------------------------------------------------------------
# Poke metrics (Phase 3, Item 12)
# ---------------------------------------------------------------------------


def _compute_poke_metrics(df: pd.DataFrame) -> pd.DataFrame:
    """Compute pre-trial poke counts.

    Produces:
      - ``num_pre_trial_pokes``: count of ``odor_port_all_on_ts`` entries
        before ``odor_port_on_ts`` (valid trial-initiating poke).
      - ``total_pokes``: total entries in ``odor_port_all_on_ts``.

    Parameters
    ----------
    df : pd.DataFrame
        Must contain ``odor_port_all_on_ts`` (string), ``odor_port_on_ts`` (float).

    Returns
    -------
    pd.DataFrame
        Columns: ``["num_pre_trial_pokes", "total_pokes"]``
    """
    n = len(df)
    pre_pokes = np.full(n, np.nan)
    total_pokes = np.full(n, np.nan)

    has_cols = "odor_port_all_on_ts" in df.columns and "odor_port_on_ts" in df.columns
    if not has_cols:
        return pd.DataFrame(
            {"num_pre_trial_pokes": pre_pokes, "total_pokes": total_pokes},
            index=df.index,
        )

    for i, idx in enumerate(df.index):
        all_pokes = _parse_ts_list(df.at[idx, "odor_port_all_on_ts"])
        total_pokes[i] = len(all_pokes)

        odor_on = df.at[idx, "odor_port_on_ts"]
        if pd.notna(odor_on) and len(all_pokes) > 0:
            pre_pokes[i] = sum(1 for t in all_pokes if t < float(odor_on))

    return pd.DataFrame(
        {"num_pre_trial_pokes": pre_pokes, "total_pokes": total_pokes},
        index=df.index,
    )


# ---------------------------------------------------------------------------
# Time in well (Phase 3, Item 13)
# ---------------------------------------------------------------------------


def _compute_time_in_well(df: pd.DataFrame) -> pd.Series:
    """Compute time spent in the chosen well.

    ``time_in_well = max(well_off_ts values) - well_on_ts``

    For trials with a single ``well_off_ts``, this is just ``well_off_ts - well_on_ts``.

    Parameters
    ----------
    df : pd.DataFrame
        Must contain ``well_on_ts`` and ``well_off_ts``.

    Returns
    -------
    pd.Series
        Time in well (ms), NaN if either timestamp is missing.
    """
    if "well_on_ts" not in df.columns or "well_off_ts" not in df.columns:
        return pd.Series(np.nan, index=df.index, dtype=float)

    well_on = pd.to_numeric(df["well_on_ts"], errors="coerce")
    well_off = pd.to_numeric(df["well_off_ts"], errors="coerce")
    return (well_off - well_on).where(lambda x: x > 0, other=np.nan)


# ---------------------------------------------------------------------------
# Poke before light (Phase 3, Item 14)
# ---------------------------------------------------------------------------


def _compute_poke_before_light(df: pd.DataFrame) -> pd.Series:
    """Detect trials where the animal poked before the light turned on.

    ``poke_before_light = 1`` if any ``odor_port_all_on_ts`` entry is less
    than ``L_light_on_ts`` (or ``R_light_on_ts``).

    Parameters
    ----------
    df : pd.DataFrame
        Must contain ``odor_port_all_on_ts``, ``L_light_on_ts``, ``R_light_on_ts``.

    Returns
    -------
    pd.Series
        Float Series (0.0/1.0), NaN if columns are missing.
    """
    needed = {"odor_port_all_on_ts", "L_light_on_ts", "R_light_on_ts"}
    if not needed.issubset(df.columns):
        return pd.Series(np.nan, index=df.index, dtype=float)

    result = pd.Series(0.0, index=df.index, dtype=float)
    for idx in df.index:
        pokes = _parse_ts_list(df.at[idx, "odor_port_all_on_ts"])
        if not pokes:
            continue

        light_ts = np.inf
        for col in ("L_light_on_ts", "R_light_on_ts"):
            v = df.at[idx, col]
            if pd.notna(v) and float(v) > 0:
                light_ts = min(light_ts, float(v))

        if np.isfinite(light_ts) and any(t < light_ts for t in pokes):
            result[idx] = 1.0

    return result
