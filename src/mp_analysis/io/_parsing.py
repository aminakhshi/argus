"""Low-level CSV parsing and timestamp conversion for session files.

Handles reading a single CSV, stripping whitespace quirks, extracting
animal/date metadata from filenames, and coercing timestamp columns.
"""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pandas as pd


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

_FILENAME_ANIMAL_RE = re.compile(r"^(P\d+)_")
_FILENAME_DATE_RE = re.compile(r"_(\d{4})_(\d{2})_(\d{2})_(\d{2})_(\d{2})_(\d{2})")


def _convert_ts_columns(df: pd.DataFrame) -> None:
    """Convert single-value ``*_ts`` columns to float64 in-place.

    Some ``*_ts`` columns contain space-separated lists of timestamps
    (e.g. ``L_lick_ts``, ``L_well_all_off_ts``). These are left as object
    dtype.  Single-value columns (e.g. ``trial_start_ts``, ``L_reward_ts``)
    are coerced to float64 so NaN represents a missing timestamp rather than
    an empty string.

    Detection: columns whose names contain ``_all_`` (e.g. ``L_well_all_off_ts``,
    ``R_well_all_on_ts``, ``L_lick_ts``) are inherently multi-value and are
    always kept as strings.  For other ``*_ts`` columns, if *any* non-null
    entry contains a space (= multiple values), the column is kept as a string.
    Otherwise it is converted to float64.
    """
    # Columns that are ALWAYS multi-value (Matlab stores arrays here)
    _ALWAYS_MULTIVALUE = {"_all_", "_lick_ts"}

    ts_cols = [c for c in df.columns if c.endswith("_ts")]
    for col in ts_cols:
        if df[col].dtype != object:
            # Already numeric (pandas inferred int64 for all-integer columns)
            continue

        stripped = df[col].str.strip().replace("", float("nan"))

        # Check 1: known multi-value columns — never convert
        if any(pattern in col for pattern in _ALWAYS_MULTIVALUE):
            df[col] = stripped
            continue

        # Check 2: if ANY non-null entry contains a space, it's multi-value
        nonnull = stripped.dropna()
        if len(nonnull) > 0 and nonnull.str.contains(r"\s").any():
            df[col] = stripped
            continue

        # Single-value column — safe to convert to float64
        df[col] = pd.to_numeric(stripped, errors="coerce")


def _parse_ts_list(val: object) -> list[float]:
    """Parse a space-separated timestamp string into a list of floats.

    The raw CSV stores multi-well exit timestamps as a single space-separated
    string per cell, e.g. ``"137290  702911  703417"``.  Empty cells and NaN
    produce an empty list.
    """
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return []
    s = str(val).strip()
    if not s:
        return []
    result: list[float] = []
    for token in s.split():
        try:
            result.append(float(token))
        except ValueError:
            pass
    return result


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def load_session(filepath: str | Path) -> pd.DataFrame:
    """Load a single session CSV file into a trial-level DataFrame.

    Handles all known CSV quirks documented in ``context/DATA_DICTIONARY.md``:

    * Leading spaces in every column name are stripped.
    * A trailing **artifact** row (the rig's config-prefix-only row, with an
      empty ``trial_start_ts``) is dropped; a real final trial is **kept**.
    * Animal ID and session date are parsed from the filename.
    * Single-value ``*_ts`` columns are coerced to float64 (ms);
      multi-value timestamp columns (e.g. ``L_well_all_off_ts``) are left as
      object strings.
    * ``session_elapsed_time`` is computed in seconds from ``trial_start_ts``.

    ITI is intentionally **not** computed here — it requires the previous
    trial's data and session-boundary logic that applies after any
    session-merging step.

    Parameters
    ----------
    filepath : str or Path
        Path to a single CSV file, e.g.
        ``data/clonidine_pilot/MP_clonidine_baseline/P3316_2024_05_13_13_55_04.csv``.
        The filename must match the pattern
        ``{AnimalID}_{YYYY}_{MM}_{DD}_{HH}_{MM}_{SS}.csv``.

    Returns
    -------
    pd.DataFrame
        One row per trial with columns:

        ``animal_id``, ``session_date``, ``session_id``, ``session_time``,
        ``trial_number``, all raw CSV columns (names stripped),
        ``session_elapsed_time``.

    Raises
    ------
    FileNotFoundError
        If *filepath* does not exist.
    ValueError
        If the filename does not match the expected naming convention.
    """
    path = Path(filepath)
    if not path.exists():
        raise FileNotFoundError(f"Session file not found: {path}")

    # ------------------------------------------------------------------
    # Load raw CSV
    # ------------------------------------------------------------------
    df = pd.read_csv(path, low_memory=False)

    # ------------------------------------------------------------------
    # Quirk 1: strip leading/trailing whitespace from ALL column names
    # and from all object-typed column VALUES (the raw CSVs have a leading
    # space on every value in every string column, e.g. " L", " 0").
    # ------------------------------------------------------------------
    df.columns = df.columns.str.strip()
    for col in df.select_dtypes(include="object").columns:
        df[col] = df[col].str.strip()

    # ------------------------------------------------------------------
    # Quirk 2: the acquisition rig usually appends a trailing ARTIFACT row —
    # the config prefix is filled but the trial fields (trial_start_ts, well_id,
    # …) are empty. Drop it. But drop ONLY when it is actually that artifact,
    # detected by an empty `trial_start_ts` (every real trial — even a
    # no-response one — has a start timestamp). Some rigs/sessions (e.g. the
    # 2017 LPS data) write a real final trial with no trailing blank; an
    # unconditional `iloc[:-1]` would silently discard that real trial
    # (cross-validated against the original Matlab pipeline, 2026-06).
    # ------------------------------------------------------------------
    if len(df) > 0 and "trial_start_ts" in df.columns:
        _last_ts = df["trial_start_ts"].iloc[-1]
        _is_artifact = pd.isna(_last_ts) or (
            isinstance(_last_ts, str) and _last_ts.strip() == ""
        )
        if _is_artifact:
            df = df.iloc[:-1].reset_index(drop=True)
    elif len(df) > 0:
        # No trial_start_ts column to test (non-standard file) — preserve the
        # historical unconditional drop.
        df = df.iloc[:-1].reset_index(drop=True)

    # ------------------------------------------------------------------
    # Parse animal_id and session_date from filename
    # ------------------------------------------------------------------
    stem = path.stem  # e.g. "P3316_2024_05_13_13_55_04"

    animal_match = _FILENAME_ANIMAL_RE.search(stem)
    if animal_match is None:
        raise ValueError(
            f"Cannot extract animal_id from filename '{path.name}'. "
            f"Expected pattern: ^(P\\d+)_"
        )

    date_match = _FILENAME_DATE_RE.search(stem)
    if date_match is None:
        raise ValueError(
            f"Cannot extract session_date from filename '{path.name}'. "
            f"Expected pattern: _(YYYY)_(MM)_(DD)_"
        )

    animal_id = animal_match.group(1)
    session_date = (
        f"{date_match.group(1)}-{date_match.group(2)}-{date_match.group(3)}"
    )
    session_time = (
        f"{date_match.group(4)}{date_match.group(5)}{date_match.group(6)}"
    )
    session_id = f"{animal_id}_{session_date}_{session_time}"

    # ------------------------------------------------------------------
    # Insert identity columns at the front
    # ------------------------------------------------------------------
    df.insert(0, "animal_id", animal_id)
    df.insert(1, "session_date", session_date)
    df.insert(2, "session_time", session_time)
    df.insert(3, "session_id", session_id)

    # trial_number: 1-indexed within this file
    df.insert(4, "trial_number", range(1, len(df) + 1))

    # ------------------------------------------------------------------
    # Parse *_ts columns as numeric where possible (single-value columns)
    # ------------------------------------------------------------------
    _convert_ts_columns(df)

    # ------------------------------------------------------------------
    # Convert known integer flag columns that arrive as strings.
    # After value-stripping, error_flg is '0'/'1' rather than 0/1.
    # pd.to_numeric with errors='coerce' handles blanks → NaN cleanly.
    # ------------------------------------------------------------------
    if "error_flg" in df.columns:
        df["error_flg"] = pd.to_numeric(df["error_flg"], errors="coerce")

    # ------------------------------------------------------------------
    # Compute session_elapsed_time in seconds from trial_start_ts
    # ------------------------------------------------------------------
    if "trial_start_ts" in df.columns:
        t0 = df["trial_start_ts"].iloc[0]
        df["session_elapsed_time"] = (df["trial_start_ts"] - t0) / 1000.0

    return df
