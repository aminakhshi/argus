"""Load raw photometry data from Doric .doric (HDF5) files."""

from pathlib import Path

import h5py
import numpy as np
import pandas as pd


# Default Doric NC500 channel mapping.
# Keys = standardized names, values = (LockIn group, dataset name).
_DEFAULT_SIGNAL_MAP = {
    "control": ("LockInAOUT01", "AIN01"),
    "green": ("LockInAOUT02", "AIN01"),
    "red_VS": ("LockInAOUT03", "AIN02"),
    "red_DS": ("LockInAOUT03", "AIN06"),
}

_DEFAULT_DIGITAL_MAP = {
    "audts_signal": ("DigitalIO", "DIO02"),
    "ts_signal": ("DigitalIO", "DIO08"),
}

_SERIES_PATH = "DataAcquisition/NC500/Signals/Series0001"


def load_doric(
    filepath: str | Path,
    signal_map: dict[str, tuple[str, str]] | None = None,
    digital_map: dict[str, tuple[str, str]] | None = None,
    series_path: str = _SERIES_PATH,
) -> dict:
    """Load raw signals from a Doric NC500 .doric HDF5 file.

    Parameters
    ----------
    filepath : str or Path
        Path to the .doric file.
    signal_map : dict, optional
        Mapping of channel names to (group, dataset) tuples within the series.
        Defaults to the standard 4-channel NC500 layout (control, green,
        red_VS, red_DS).
    digital_map : dict, optional
        Mapping of digital channel names to (group, dataset) tuples.
        Defaults to audts_signal (DIO02) and ts_signal (DIO08).
    series_path : str, optional
        HDF5 path to the Series group. Defaults to
        ``DataAcquisition/NC500/Signals/Series0001``.

    Returns
    -------
    dict
        ``signals`` : DataFrame
            Columns: ``time_s`` plus one column per signal channel.
            Rows: one per photometry sample.
        ``digital`` : DataFrame
            Columns: ``time_s`` plus one column per digital channel.
            Rows: one per digital sample (may differ in length/rate).
        ``metadata`` : dict
            ``fs`` (float): photometry sampling rate in Hz.
            ``fs_digital`` (float): digital I/O sampling rate in Hz.
            ``n_samples`` (int): number of photometry samples.
            ``n_digital_samples`` (int): number of digital samples.
            ``source_file`` (str): absolute path to the source file.

    Raises
    ------
    FileNotFoundError
        If *filepath* does not exist.
    KeyError
        If the expected HDF5 structure is not found.
    """
    filepath = Path(filepath)
    if not filepath.exists():
        raise FileNotFoundError(f"Doric file not found: {filepath}")

    if signal_map is None:
        signal_map = _DEFAULT_SIGNAL_MAP
    if digital_map is None:
        digital_map = _DEFAULT_DIGITAL_MAP

    signals_data: dict[str, np.ndarray] = {}
    digital_data: dict[str, np.ndarray] = {}

    with h5py.File(filepath, "r") as f:
        if series_path not in f:
            # Try to auto-detect series path
            series_path = _find_series_path(f)

        base = f[series_path]

        # --- Load signal channels ---
        time_s = _read_time(base, signal_map)
        signals_data["time_s"] = time_s

        for name, (group, dataset) in signal_map.items():
            signals_data[name] = base[group][dataset][:]

        # --- Load digital channels ---
        digital_time = _read_digital_time(base, digital_map)
        digital_data["time_s"] = digital_time

        for name, (group, dataset) in digital_map.items():
            digital_data[name] = base[group][dataset][:]

    # Compute sampling rates
    fs = _compute_fs(signals_data["time_s"])
    fs_digital = _compute_fs(digital_data["time_s"])

    signals_df = pd.DataFrame(signals_data)
    digital_df = pd.DataFrame(digital_data)

    metadata = {
        "fs": fs,
        "fs_digital": fs_digital,
        "n_samples": len(signals_df),
        "n_digital_samples": len(digital_df),
        "source_file": str(filepath.resolve()),
    }

    return {"signals": signals_df, "digital": digital_df, "metadata": metadata}


def _find_series_path(f: h5py.File) -> str:
    """Auto-detect the Series path inside a Doric HDF5 file.

    Parameters
    ----------
    f : h5py.File
        Open HDF5 file handle.

    Returns
    -------
    str
        HDF5 path to the series group.

    Raises
    ------
    KeyError
        If no recognizable series path is found.
    """
    # Walk common patterns
    if "DataAcquisition" not in f:
        raise KeyError(
            "HDF5 file does not contain 'DataAcquisition' group. "
            "Not a recognized Doric file."
        )

    da = f["DataAcquisition"]
    for device_name in da:
        device = da[device_name]
        if "Signals" in device:
            signals = device["Signals"]
            for series_name in signals:
                candidate = f"DataAcquisition/{device_name}/Signals/{series_name}"
                # Verify it has at least one LockIn group
                series = signals[series_name]
                if any(k.startswith("LockIn") for k in series):
                    return candidate

    raise KeyError(
        "Could not find a Series group with LockIn channels in the HDF5 file."
    )


def _read_time(
    base: h5py.Group, signal_map: dict[str, tuple[str, str]]
) -> np.ndarray:
    """Read the shared time axis from the first signal group."""
    first_group = next(iter(signal_map.values()))[0]
    return base[first_group]["Time"][:]


def _read_digital_time(
    base: h5py.Group, digital_map: dict[str, tuple[str, str]]
) -> np.ndarray:
    """Read the time axis from the first digital group."""
    first_group = next(iter(digital_map.values()))[0]
    return base[first_group]["Time"][:]


def _compute_fs(time_s: np.ndarray) -> float:
    """Compute sampling rate from a time vector."""
    if len(time_s) < 2:
        return 0.0
    return float(np.round(1.0 / np.median(np.diff(time_s))))
