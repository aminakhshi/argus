"""Load legacy preprocessed CSV files from the original pipeline.

These CSVs have a specific format:
- Row 0: column headers
- Row 1: sampling rate annotations (e.g. ``fs=100.0Hz``)
- Rows 2+: data, with two independent time axes (signal vs digital)
  padded with NaN where the shorter axis ends.

This loader is for backward compatibility only. New analysis should use
the HDF5 pipeline (extract -> preprocess -> load).
"""

from pathlib import Path

import numpy as np
import pandas as pd


# Expected column layout in preprocessed CSVs.
_SIGNAL_COLS = ["time_photometry", "green_signal", "red_signalVS",
                "red_signalDS", "control_signal"]
_DIGITAL_COLS = ["time_digital", "ts_signal", "audts_signal"]

# Standardized channel names matching load_doric output.
_SIGNAL_RENAME = {
    "time_photometry": "time_s",
    "green_signal": "green",
    "red_signalVS": "red_VS",
    "red_signalDS": "red_DS",
    "control_signal": "control",
}
_DIGITAL_RENAME = {
    "time_digital": "time_s",
}


def load_preprocessed_csv(filepath: str | Path) -> dict:
    """Load a legacy preprocessed CSV into the standard format.

    Parameters
    ----------
    filepath : str or Path
        Path to the ``*_preprocessed.csv`` file.

    Returns
    -------
    dict
        Same structure as :func:`~photometry_analysis.io.doric.load_doric`:

        ``signals`` : DataFrame
            Columns: ``time_s``, ``control``, ``green``, ``red_VS``,
            ``red_DS``. NaN-padded rows removed.
        ``digital`` : DataFrame
            Columns: ``time_s``, ``audts_signal``, ``ts_signal``.
            NaN-padded rows removed.
        ``metadata`` : dict
            ``fs``, ``fs_digital``, ``n_samples``, ``n_digital_samples``,
            ``source_file``.

    Raises
    ------
    FileNotFoundError
        If *filepath* does not exist.
    ValueError
        If the CSV does not have the expected column layout or fs row.
    """
    filepath = Path(filepath)
    if not filepath.exists():
        raise FileNotFoundError(f"Preprocessed CSV not found: {filepath}")

    # Read data, skipping the fs row
    df = pd.read_csv(filepath, skiprows=[1])

    _validate_columns(df)

    # Parse sampling rates from row 1
    fs, fs_digital = _parse_fs_row(filepath)

    # Split into signal and digital, drop NaN-padded rows
    signals_df = (
        df[_SIGNAL_COLS]
        .dropna(subset=["time_photometry"])
        .rename(columns=_SIGNAL_RENAME)
        .reset_index(drop=True)
    )
    # Reorder to match load_doric output
    signals_df = signals_df[["time_s", "control", "green", "red_VS", "red_DS"]]

    digital_df = (
        df[_DIGITAL_COLS]
        .dropna(subset=["time_digital"])
        .rename(columns=_DIGITAL_RENAME)
        .reset_index(drop=True)
    )
    # Reorder to match load_doric output
    digital_df = digital_df[["time_s", "audts_signal", "ts_signal"]]

    metadata = {
        "fs": fs,
        "fs_digital": fs_digital,
        "n_samples": len(signals_df),
        "n_digital_samples": len(digital_df),
        "source_file": str(filepath.resolve()),
    }

    return {"signals": signals_df, "digital": digital_df, "metadata": metadata}


def _parse_fs_row(filepath: Path) -> tuple[float, float]:
    """Extract signal and digital sampling rates from the fs row.

    Parameters
    ----------
    filepath : Path
        Path to the CSV file.

    Returns
    -------
    tuple of (float, float)
        ``(fs_signal, fs_digital)``.

    Raises
    ------
    ValueError
        If the fs row cannot be parsed.
    """
    with open(filepath) as f:
        _header = f.readline()  # skip header
        fs_line = f.readline().strip()

    fields = fs_line.split(",")
    fs_signal = _extract_hz(fields[0], "signal")
    fs_digital = _extract_hz(fields[5], "digital")
    return fs_signal, fs_digital


def _extract_hz(field: str, label: str) -> float:
    """Parse a field like ``fs=100.0Hz`` into a float.

    Parameters
    ----------
    field : str
        String of the form ``fs=<number>Hz``.
    label : str
        Human-readable label for error messages.

    Returns
    -------
    float
        The sampling rate in Hz.
    """
    field = field.strip()
    if not field.startswith("fs=") or not field.endswith("Hz"):
        raise ValueError(
            f"Cannot parse {label} sampling rate from '{field}'. "
            "Expected format: 'fs=<number>Hz'."
        )
    return float(field[3:-2])


def _validate_columns(df: pd.DataFrame) -> None:
    """Check that the CSV has the expected columns."""
    expected = set(_SIGNAL_COLS + _DIGITAL_COLS)
    actual = set(df.columns)
    missing = expected - actual
    if missing:
        raise ValueError(
            f"Preprocessed CSV missing expected columns: {sorted(missing)}. "
            f"Found: {sorted(actual)}"
        )
