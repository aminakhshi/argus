"""Experiment-level loading: merge sessions, assign conditions, compute timing.

Orchestrates the full pipeline from a directory of CSV files to a single
trial-level DataFrame with all derived fields attached.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from mp_analysis.catalog import get_condition_for_date, get_excluded_animals
from mp_analysis.io._derived import (
    _compute_iti,
    _compute_iti_by_outcome,
    _compute_last_well_checked,
    _compute_lick_metrics,
    _compute_poke_before_light,
    _compute_poke_metrics,
    _compute_sampled_both_wells,
    _compute_time_in_well,
)
from mp_analysis.io._experiment_derived import compute_experiment_derived
from mp_analysis.io._parsing import load_session
from mp_analysis._deprecated import deprecated

_FILENAME_ANIMAL_RE = re.compile(r"^(P\d+)_")

# Timestamp columns that must be shifted when merging split sessions.
# Matches Matlab merge_sessions.m ``fields_to_shift``.  Only single-value
# (float64) columns are shifted; multi-value string columns (e.g.
# ``L_well_all_off_ts``) are intentionally omitted because their values are
# space-separated strings and shifting them correctly requires string parsing.
# The string-column ITI contribution is small (pre-poke exploration) and does
# not affect the primary ITI calculation which uses only the single-value cols.
_TS_COLS_TO_SHIFT: tuple[str, ...] = (
    "trial_start_ts",
    "odor_port_on_ts",
    "odor_port_off_ts",
    "tone_on_ts",
    "tone_off_ts",
    "well_on_ts",
    "well_off_ts",
    "L_reward_ts",
    "R_reward_ts",
    "L_quinine_ts",
    "R_quinine_ts",
    "house_light_on_ts",
    "house_light_off_ts",
    "odor_port_all_on_ts",
    "odor_port_all_off_ts",
)


# ---------------------------------------------------------------------------
# Session-merge helpers (Matlab mergeSessions_auto behaviour)
# ---------------------------------------------------------------------------


def _merge_session_pair(df_first: pd.DataFrame, df_second: pd.DataFrame) -> pd.DataFrame:
    """Merge two sessions from the same animal+date into one continuous session.

    Replicates Matlab ``merge_sessions.m``: timestamps in *df_second* are
    shifted so its first trial starts exactly one mean-ITI after *df_first*'s
    last trial.  The shift formula (adapted for absolute timestamps):

    .. code-block:: text

        mean_iti = mean(diff(trial_start_ts in df_first))
        shift = last_ts_of_df_first - first_ts_of_df_second + mean_iti

    All single-value ``*_ts`` columns listed in :data:`_TS_COLS_TO_SHIFT` are
    shifted.  Multi-value string columns are left as-is.

    The merged session keeps the first file's ``session_id`` (wall-clock
    suffix dropped and replaced with ``"_merged"``) and has continuous
    ``trial_number`` and ``session_elapsed_time``.

    Parameters
    ----------
    df_first, df_second : pd.DataFrame
        Sessions as returned by :func:`load_session`, already having
        ``trial_start_ts`` as float64.

    Returns
    -------
    pd.DataFrame
        Merged session with continuous trial numbering.
    """
    ts = df_first["trial_start_ts"].to_numpy(dtype=float)
    ts_valid = ts[~np.isnan(ts)]
    if len(ts_valid) >= 2:
        mean_iti = float(np.nanmean(np.diff(ts_valid)))
    elif len(ts_valid) == 1:
        mean_iti = 0.0
    else:
        mean_iti = 0.0

    last_ts_first = float(np.nanmax(ts_valid)) if len(ts_valid) else 0.0
    first_ts_second = df_second["trial_start_ts"].iloc[0]
    if pd.isna(first_ts_second):
        first_ts_second = 0.0
    else:
        first_ts_second = float(first_ts_second)

    shift = last_ts_first - first_ts_second + mean_iti

    df2_shifted = df_second.copy()
    for col in _TS_COLS_TO_SHIFT:
        if col not in df2_shifted.columns:
            continue
        # Shift any numeric column (int64, float64, etc.); skip object (multi-value strings)
        if pd.api.types.is_numeric_dtype(df2_shifted[col]):
            df2_shifted[col] = df2_shifted[col].astype(float) + shift

    # Assign merged session_id (drop the wall-clock suffix, add _merged)
    animal_id = df_first["animal_id"].iloc[0]
    session_date = df_first["session_date"].iloc[0]
    merged_id = f"{animal_id}_{session_date}_merged"
    df_first = df_first.copy()
    df_first["session_id"] = merged_id
    df2_shifted["session_id"] = merged_id

    merged = pd.concat([df_first, df2_shifted], ignore_index=True)

    # Continuous trial_number starting at 1
    merged["trial_number"] = range(1, len(merged) + 1)

    # Recompute session_elapsed_time from the (shifted) trial_start_ts
    if "trial_start_ts" in merged.columns:
        t0 = merged["trial_start_ts"].iloc[0]
        merged["session_elapsed_time"] = (merged["trial_start_ts"] - t0) / 1000.0

    return merged


def _merge_same_day_sessions(session_dfs: list[pd.DataFrame]) -> list[pd.DataFrame]:
    """Combine sessions from the same animal+date (Matlab ``mergeSessions_auto``).

    Groups loaded session DataFrames by ``(animal_id, session_date)``.  If a
    group contains more than one session (i.e. the same rat was run twice on
    the same day), the sessions are sorted chronologically by ``session_time``
    and merged pair-wise using :func:`_merge_session_pair`.

    Parameters
    ----------
    session_dfs : list of pd.DataFrame
        One DataFrame per CSV file as returned by repeated calls to
        :func:`load_session`.

    Returns
    -------
    list of pd.DataFrame
        Same list but with multi-file same-day sessions replaced by a single
        merged DataFrame.
    """
    from collections import defaultdict

    groups: dict[tuple[str, str], list[pd.DataFrame]] = defaultdict(list)
    for df in session_dfs:
        key = (str(df["animal_id"].iloc[0]), str(df["session_date"].iloc[0]))
        groups[key].append(df)

    result: list[pd.DataFrame] = []
    for _, dfs in groups.items():
        if len(dfs) == 1:
            result.append(dfs[0])
        else:
            # Sort chronologically by the session_time string (HHMMSS, so
            # lexicographic order matches chronological order)
            dfs_sorted = sorted(dfs, key=lambda d: str(d["session_time"].iloc[0]))
            merged = dfs_sorted[0]
            for subsequent in dfs_sorted[1:]:
                merged = _merge_session_pair(merged, subsequent)
            result.append(merged)

    return result


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


@deprecated(
    name="mp_analysis.io.load_experiment",
    replacement="argus.Dataset('data').view('trials', flag_policy='default_view_v1')",
)
def load_experiment(
    data_dir: str | Path,
    catalog: dict[str, Any],
    compute_extended: bool = False,
) -> pd.DataFrame:
    """Load all sessions for an experiment and return a single trial DataFrame.

    This is the main entry point for loading experiment data. It replicates
    the Matlab pipeline: load files → assign conditions → filter short
    sessions → compute timing.

    Parameters
    ----------
    data_dir : str or Path
        Root folder containing all CSV files for this experiment, searched
        recursively (e.g. ``data/clonidine_pilot/``).
    catalog : dict
        Loaded experiment catalog (from :func:`~mp_analysis.catalog.load_catalog`).
        Used for animal exclusions, condition assignment, and filter parameters.

    Returns
    -------
    pd.DataFrame
        One row per trial.  All columns from :func:`load_session` plus:

        * ``condition``          — condition label from the catalog (e.g. ``"clon"``,
          ``"none"``).
        * ``iti``               — Inter-Trial Interval in **ms** (first trial of each
          session is NaN).
        * ``sampled_both_wells`` — ``1`` if animal poked both L and R wells
          before the current trial's odor-port poke; ``0`` otherwise.
          First trial of every session is ``0``.  Used by the
          ``"NoMultWellResp"`` WSLS variant.
        * ``react_time``        — ``odor_port_off_ts − tone_on_ts`` (ms).
        * ``response_time``     — ``well_on_ts − odor_port_off_ts`` (ms).
        * ``init_time``         — ``odor_port_on_ts − trial_start_ts`` (ms).

    Notes
    -----
    **Session merging:** When two CSV files exist for the same animal on the
    same date (a split session), they are automatically merged into one
    continuous session — matching Matlab's ``mergeSessions_auto`` behaviour.
    Timestamps in the second file are shifted so the first trial of the second
    file begins one mean-ITI after the last trial of the first file.  The
    merged ``session_id`` is ``{animal_id}_{date}_merged``.

    **Unlabelled sessions** (dates not listed in the catalog's
    ``conditions`` block) receive ``condition=None`` and are *kept* in the
    returned DataFrame.  This matches Matlab, which never drops unlabelled
    sessions — they simply have ``Drug=''`` and are excluded only at the
    plotting/grouping stage by specifying ``'-GroupOrder', {'none','clon'}``.
    Callers that want only labelled sessions should filter with
    ``df = df[df["condition"].notna()]``.
    """
    data_dir = Path(data_dir)

    # ------------------------------------------------------------------
    # Step 1: find all CSV files, sorted by path (→ chronological for
    # duplicates because the filename encodes HH_MM_SS).
    # ------------------------------------------------------------------
    csv_files = sorted(data_dir.rglob("*.csv"))
    if not csv_files:
        raise FileNotFoundError(f"No CSV files found under {data_dir}")

    # ------------------------------------------------------------------
    # Step 2: exclude animals listed in catalog['exclusions']
    # ------------------------------------------------------------------
    excluded_animals: set[str] = set(get_excluded_animals(catalog))
    csv_files = [
        f for f in csv_files
        if not _FILENAME_ANIMAL_RE.match(f.stem)
        or _FILENAME_ANIMAL_RE.match(f.stem).group(1) not in excluded_animals
    ]

    # ------------------------------------------------------------------
    # Step 3: load each CSV as its own session (one DataFrame per file).
    # ------------------------------------------------------------------
    session_dfs: list[pd.DataFrame] = [load_session(f) for f in csv_files]

    # ------------------------------------------------------------------
    # Step 3b: merge split sessions (Matlab mergeSessions_auto).
    # When multiple CSV files exist for the same animal+date, they can be
    # merged into one continuous session by shifting timestamps — matching
    # Matlab's mergeSessions_auto behaviour.
    #
    # NOTE: Matlab's example_PM_clonidinePilot.m does NOT call
    # mergeSessions_auto — sessions stay separate. Merging is a separate
    # preprocessing step, not automatic. Enable via merge_sessions=True
    # in the catalog's analysis block, or by calling
    # _merge_same_day_sessions() explicitly before analysis.
    # ------------------------------------------------------------------
    if catalog.get("analysis", {}).get("merge_sessions", False):
        session_dfs = _merge_same_day_sessions(session_dfs)

    # ------------------------------------------------------------------
    # Step 4: concatenate into one DataFrame.
    # ------------------------------------------------------------------
    df = pd.concat(session_dfs, ignore_index=True)

    # ------------------------------------------------------------------
    # Step 4b: assign conditions.
    # Sessions on dates not listed in the catalog get condition=None.
    # ------------------------------------------------------------------
    df["condition"] = df["session_date"].map(
        lambda d: get_condition_for_date(catalog, d)
    )

    # ------------------------------------------------------------------
    # Step 5: apply catalog analysis filters (matching Matlab order)
    # ------------------------------------------------------------------
    params: dict[str, Any] = catalog["analysis"]
    min_trials: int = params.get("min_trials_per_session", 80)

    # 5a. Drop entire sessions below the trial-count threshold.
    #     Matlab: ``sesOK = ses([ses.NumTrials] > minNumTr)``
    #     Session.NumTrials is set during loading and is NOT decremented
    #     by removeTrialsWithEmptyField.  So the check uses the RAW
    #     trial count (before any trial-level filters).
    session_counts = df.groupby("session_id")["trial_number"].count()
    valid_sessions = session_counts[session_counts > min_trials].index
    df = df[df["session_id"].isin(valid_sessions)].copy()

    # 5b. Remove trials with empty Well_id (no response recorded).
    #     Matlab: ``ses.removeTrialsWithEmptyField('Well_id')``
    if "well_id" in df.columns:
        valid_well = df["well_id"].isin(["L", "R"])
        df = df[valid_well].copy()

    # 5b-ii. Renumber trial_number within each session after Well_id
    #     removal, BEFORE 'E' removal.
    #
    #     FIX (issue 1.2): Matlab calls setConsecutiveTrialsAndTestDays
    #     AFTER removeTrialsWithEmptyField('Well_id') but BEFORE the
    #     Rewarded_well ~= 'E' filter.  That function assigns
    #     TrialInSession_indx = 1:N on the surviving trials.  After the
    #     'E' removal, the index has gaps ONLY from the 'E' trials.
    #
    #     Previously, Python set trial_number during load_session (before
    #     any filtering), so after both empty-Well_id and 'E' removal,
    #     trial_number had gaps from BOTH removals.  This shifted trial
    #     bin boundaries: bin = floor((trial_number - 1) / 20) + 1.
    #
    #     Now we renumber here (after Well_id removal, before 'E' removal)
    #     to match Matlab exactly.
    df["trial_number"] = df.groupby("session_id", sort=False).cumcount() + 1

    # 5b-iii. Recompute session_elapsed_time from the first surviving trial
    #     after Well_id removal, BEFORE 'E' removal.
    #
    #     FIX (issue 1.1): Matlab's setConsecutiveTrialsAndTestDays runs
    #     AFTER removeTrialsWithEmptyField('Well_id') but BEFORE the
    #     Rewarded_well ~= 'E' filter.  It sets SessionTime = 0 for the
    #     first non-empty-Well_id trial, which may be an E trial.  After
    #     E removal, the first surviving non-E trial has SessionTime equal
    #     to the duration of the E trial (typically 50–150 s), NOT zero.
    #
    #     If we recompute after E removal (as was done previously), the
    #     first non-E trial gets elapsed = 0 instead of the E-trial
    #     duration.  This shifts all time-bin assignments by that amount,
    #     causing systematic discrepancies in time-binned analysis.
    if "trial_start_ts" in df.columns:
        for sess_id, grp in df.groupby("session_id", sort=False):
            t0 = grp["trial_start_ts"].iloc[0]
            df.loc[grp.index, "session_elapsed_time"] = (
                (grp["trial_start_ts"] - t0) / 1000.0
            )

    # 5b-iv. Compute test_day_idx and consec_trial_idx BEFORE E removal.
    #     Matlab's setConsecutiveTrialsAndTestDays runs on AllTR (before the
    #     Rewarded_well ~= 'E' filter).  E trials get counted in the
    #     consecutive index.  After E removal, surviving trials retain their
    #     original indices (with gaps where E trials were).
    if compute_extended:
        from mp_analysis.io._experiment_derived import (
            _compute_consec_trial_idx,
            _compute_test_day_idx,
        )
        df["test_day_idx"] = _compute_test_day_idx(df)
        df["consec_trial_idx"] = _compute_consec_trial_idx(df)

    # 5c. Remove trials with Rewarded_well='E' (every-trial-reward warm-up).
    #     Matlab: ``AllTR_l = AllTR([AllTR.Rewarded_well] ~= 'E')``
    #     Every session's first trial typically has Rewarded_well='E'.
    #     This filter must happen BEFORE computing ITI, WSLS, entropy, etc.
    #     because Matlab computes all timing/metrics AFTER this filter.
    #
    #     IMPORTANT: Do NOT renumber trial_number after this filter.
    #     Matlab's TrialInSession_indx is set BEFORE the E filter and
    #     is never renumbered.  After removing the E trial (which is
    #     typically trial 1), the first surviving trial has trial_number=2.
    #     This matters for trial binning: bin = floor((trial_number-1)/20)+1.
    #
    #     NOTE: session_elapsed_time is NOT recomputed here; it was already
    #     set in 5b-iii from the first non-empty-Well_id trial (matching
    #     Matlab's SessionTime reference point).
    if "rewarded_well" in df.columns:
        df = df[df["rewarded_well"] != "E"].copy()

    # ------------------------------------------------------------------
    # Step 7: compute ITI and other per-trial timing fields
    # (DATA_DICTIONARY.md formulas)
    # These are computed AFTER the Rewarded_well='E' filter, matching
    # Matlab's computeRespTimeAndLicks() which runs after the filter.
    # ------------------------------------------------------------------
    df["iti"] = _compute_iti(df)
    df["sampled_both_wells"] = _compute_sampled_both_wells(df)
    df["last_well_checked"] = _compute_last_well_checked(df)

    if "odor_port_off_ts" in df.columns and "tone_on_ts" in df.columns:
        df["react_time"] = df["odor_port_off_ts"] - df["tone_on_ts"]
    if "well_on_ts" in df.columns and "odor_port_off_ts" in df.columns:
        df["response_time"] = df["well_on_ts"] - df["odor_port_off_ts"]
    if "odor_port_on_ts" in df.columns and "trial_start_ts" in df.columns:
        df["init_time"] = df["odor_port_on_ts"] - df["trial_start_ts"]

    # NOTE: max_trial_in_session and max_session_time_min are intentionally
    # NOT applied here.  In the Matlab pipeline these are script-level
    # filters used only for specific plots:
    #
    #   - max_trial_in_session (180) is applied only for trial-binned plots
    #     (Matlab line 121: ``AllTR_l([AllTR_l.TrialInSession_indx]<180)``).
    #     Session-level metrics and ITI regression use ALL trials.
    #
    #   - max_session_time_min (45 min) is applied only for time-binned plots
    #     (Matlab line 166: ``AllTR_l([AllTR_l.SessionTime]/60 < 45)``).
    #
    # Callers should filter the DataFrame as needed:
    #   - Trial cap: ``df[df["trial_number"] < max_trial]``  (strict <, Matlab uses <180)
    #   - Time window: ``df[df["session_elapsed_time"] / 60 < max_time_min]``

    # ------------------------------------------------------------------
    # Step 8: extended derived fields (opt-in)
    # ------------------------------------------------------------------
    if compute_extended:
        iti_win, iti_lose = _compute_iti_by_outcome(df)
        df["iti_after_win"] = iti_win
        df["iti_after_lose"] = iti_lose

        lick_df = _compute_lick_metrics(df)
        df["licks_total"] = lick_df["licks_total"]
        df["licks_before_reward"] = lick_df["licks_before_reward"]

        poke_df = _compute_poke_metrics(df)
        df["num_pre_trial_pokes"] = poke_df["num_pre_trial_pokes"]
        df["total_pokes"] = poke_df["total_pokes"]

        df["time_in_well"] = _compute_time_in_well(df)
        df["poke_before_light"] = _compute_poke_before_light(df)

        # Compute remaining experiment-level derived fields.
        # test_day_idx and consec_trial_idx were already computed before
        # E removal (step 5b-iv), so skip_positional=True.
        df = compute_experiment_derived(df, skip_positional=True)

    # ------------------------------------------------------------------
    # Step 9: reset index
    # ------------------------------------------------------------------
    return df.reset_index(drop=True)
