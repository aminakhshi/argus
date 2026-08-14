"""Load behavioral CSV files recorded alongside photometry sessions.

Wraps :func:`mp_analysis.io.load_session` and adds photometry-specific
derived columns (``outcome``, ``choice``).
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from mp_analysis.io._parsing import load_session as _mp_load_session


def load_behavioral(filepath: str | Path) -> pd.DataFrame:
    """Load a behavioral CSV for a photometry session.

    Delegates core parsing (whitespace stripping, empty-row dropping,
    filename metadata, timestamp conversion) to
    :func:`mp_analysis.io.load_session`, then adds:

    - ``outcome``: 0 = win, 1 = loss (from ``error_flg``).
    - ``choice``: ``"L"`` or ``"R"`` (from ``well_id``); empty strings
      become ``NaN``.

    Parameters
    ----------
    filepath : str or Path
        Path to a behavioral CSV, e.g.
        ``P7763_2026_03_20_15_17_59.csv``.

    Returns
    -------
    pd.DataFrame
        One row per trial with all columns from
        :func:`mp_analysis.io.load_session` plus ``outcome`` and ``choice``.

    Raises
    ------
    FileNotFoundError
        If *filepath* does not exist.
    ValueError
        If the filename does not match the expected naming convention.
    """
    df = _mp_load_session(filepath)

    # outcome: 0 = win, 1 = loss (same as error_flg, but with a
    # semantically clear name for photometry analysis)
    if "error_flg" in df.columns:
        df["outcome"] = df["error_flg"].astype(float)

    # choice: L/R from well_id, with empty strings as NaN
    if "well_id" in df.columns:
        df["choice"] = df["well_id"].replace("", np.nan)

    return df
