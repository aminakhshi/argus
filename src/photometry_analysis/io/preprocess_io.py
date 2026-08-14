"""Step 2: Apply preprocessing to extracted signals and save to HDF5.

Takes an extracted .h5 (or a previously preprocessed .h5 — both contain
raw signals) and produces a preprocessed .h5 with both raw and processed
signal groups, plus full preprocessing parameters in HDF5 attributes.
"""

from __future__ import annotations

import warnings
from datetime import datetime, timezone
from pathlib import Path

import h5py
import numpy as np


# Signal channels to preprocess (control is kept as-is)
_PROCESS_CHANNELS = ["green", "red_VS", "red_DS"]
_CONTROL_CHANNEL = "control"


def preprocess_session(
    input_path: str | Path,
    output_path: str | Path,
    method: str = "identity",
    **params,
) -> Path:
    """Apply preprocessing to an extracted session and save.

    Parameters
    ----------
    input_path : str or Path
        Path to an extracted .h5 (or a previously preprocessed .h5 —
        raw signals are read from ``signals/`` or ``raw/``).
    output_path : str or Path
        Where to save the preprocessed .h5 file.
    method : str
        Preprocessing method name. Currently supported:

        - ``"identity"``: no-op (copies raw signals as-is). Useful for
          testing the I/O pipeline before Phase 2 is implemented.

        Phase 2 will add: ``"isosbestic_dff"``, ``"moving_avg_zscore"``,
        ``"detrend_isosbestic_dff"``.
    **params
        Method-specific parameters (stored in the output file for
        reproducibility).

    Returns
    -------
    Path
        Path to the saved preprocessed .h5 file.
    """
    input_path = Path(input_path)
    output_path = Path(output_path)

    if not input_path.exists():
        raise FileNotFoundError(f"Input file not found: {input_path}")

    output_path.parent.mkdir(parents=True, exist_ok=True)

    with h5py.File(input_path, "r") as fin, \
         h5py.File(output_path, "w") as fout:

        # --- Locate raw signals ---
        # Extracted files have signals/ at top level.
        # Previously preprocessed files have raw/.
        if "raw" in fin:
            raw_grp = fin["raw"]
        elif "signals" in fin:
            raw_grp = fin["signals"]
        else:
            raise KeyError(
                "Input HDF5 has neither 'raw/' nor 'signals/' group."
            )

        # --- Copy raw signals ---
        raw_out = fout.create_group("raw")
        for name in raw_grp:
            raw_out.create_dataset(
                name, data=raw_grp[name][:], compression="gzip"
            )

        # --- Read data for preprocessing ---
        time_s = raw_grp["time_s"][:]
        control = raw_grp[_CONTROL_CHANNEL][:] if _CONTROL_CHANNEL in raw_grp else None

        # Infer fs from time vector
        fs = float(np.round(1.0 / np.median(np.diff(time_s)))) if len(time_s) > 1 else 0.0

        # --- Apply preprocessing ---
        proc_out = fout.create_group("processed")

        for ch in _PROCESS_CHANNELS:
            if ch not in raw_grp:
                continue
            raw_signal = raw_grp[ch][:]
            processed = _apply_method(
                raw_signal, control, time_s, fs, method, **params
            )
            proc_out.create_dataset(ch, data=processed, compression="gzip")

        # Control channel: copy raw (never preprocessed)
        if control is not None:
            proc_out.create_dataset(
                _CONTROL_CHANNEL, data=control, compression="gzip"
            )

        # --- Copy events ---
        if "events" in fin:
            fin.copy("events", fout)

        # --- Copy and extend metadata ---
        for key, val in fin.attrs.items():
            fout.attrs[key] = val

        # --- Store preprocessing parameters ---
        preproc_grp = fout.create_group("preprocessing")
        preproc_grp.attrs["method"] = method
        preproc_grp.attrs["timestamp"] = datetime.now(timezone.utc).isoformat()
        for k, v in params.items():
            preproc_grp.attrs[k] = v

    return output_path


def preprocess_all(
    input_dir: str | Path,
    output_dir: str | Path,
    method: str = "identity",
    force: bool = False,
    **params,
) -> list[dict]:
    """Apply preprocessing to all extracted sessions in a directory.

    Parameters
    ----------
    input_dir : str or Path
        Directory containing extracted .h5 files.
    output_dir : str or Path
        Where to save preprocessed .h5 files. Output filenames are
        ``{stem}__{method}.h5``.
    method : str
        Preprocessing method name.
    force : bool
        If ``True``, overwrite existing output files.
    **params
        Passed to :func:`preprocess_session`.

    Returns
    -------
    list of dict
        One entry per input file. Each dict has keys:
        ``input``, ``output``, ``status`` ("processed", "skipped",
        "failed"), and optionally ``error``.
    """
    input_dir = Path(input_dir)
    output_dir = Path(output_dir)

    results = []
    for h5_path in sorted(input_dir.glob("*.h5")):
        out_name = f"{h5_path.stem}__{method}.h5"
        out_path = output_dir / out_name

        if out_path.exists() and not force:
            results.append({
                "input": h5_path, "output": out_path,
                "status": "skipped",
            })
            continue

        try:
            preprocess_session(h5_path, out_path, method=method, **params)
            results.append({
                "input": h5_path, "output": out_path,
                "status": "processed",
            })
        except Exception as e:
            results.append({
                "input": h5_path, "output": out_path,
                "status": "failed", "error": str(e),
            })

    n_proc = sum(1 for r in results if r["status"] == "processed")
    n_skip = sum(1 for r in results if r["status"] == "skipped")
    n_fail = sum(1 for r in results if r["status"] == "failed")
    if results:
        warnings.warn(
            f"preprocess_all: {n_proc} processed, {n_skip} skipped, "
            f"{n_fail} failed out of {len(results)} files.",
            stacklevel=2,
        )

    return results


# ---------------------------------------------------------------------------
# Method dispatch
# ---------------------------------------------------------------------------

def _apply_method(
    signal: np.ndarray,
    control: np.ndarray | None,
    time_s: np.ndarray,
    fs: float,
    method: str,
    **params,
) -> np.ndarray:
    """Apply a named preprocessing method to a signal.

    Parameters
    ----------
    signal : ndarray
        Raw fluorescence signal.
    control : ndarray or None
        Isosbestic control signal (may be ``None``).
    time_s : ndarray
        Time vector in seconds.
    fs : float
        Sampling rate in Hz.
    method : str
        Method name.
    **params
        Method-specific parameters.

    Returns
    -------
    ndarray
        Processed signal.
    """
    from photometry_analysis.preprocessing.pipeline import preprocess
    return preprocess(signal, control, time_s, fs, method, **params)
