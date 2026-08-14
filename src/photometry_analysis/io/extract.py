"""Step 1: Extract raw photometry + aligned events into lightweight HDF5.

Takes a .doric (or preprocessed CSV) + behavioral CSV pair, runs alignment,
and saves a compact extracted .h5 file (~8 MB vs ~900 MB source).
"""

from __future__ import annotations

import re
import warnings
from pathlib import Path

import h5py
import numpy as np
import pandas as pd

from photometry_analysis.io.alignment import (
    beh_to_phot_time,
    build_event_table,
    compute_time_mapping,
    detect_trial_events,
)
from photometry_analysis.io.behavioral import load_behavioral
from photometry_analysis.io.doric import load_doric
from photometry_analysis.io.preprocessed_csv import load_preprocessed_csv


# Filename patterns for matching files by (animal_id, date)
_DORIC_RE = re.compile(r"NC500_Acq_(\d{8})_\w+_(P\d+)_")
_PREPROC_CSV_RE = re.compile(r"photometry_signals_(\d{8})_\w+_(P\d+)_")
_BEH_RE = re.compile(r"^(P\d+)_(\d{4})_(\d{2})_(\d{2})_")

# Standard signal channel names in extracted .h5
_SIGNAL_CHANNELS = ["green", "red_VS", "red_DS", "control"]


def extract_session(
    phot_path: str | Path,
    beh_path: str | Path,
    output_path: str | Path,
    source: str = "auto",
    sync_channel: str = "audts_signal",
    sync_event: str = "tone_on_ts",
    min_edges: int | None = None,
    gap_threshold: float | None = None,
) -> Path:
    """Extract one session into a compact .h5 file.

    Parameters
    ----------
    phot_path : str or Path
        Path to photometry source file (.doric or _preprocessed.csv).
    beh_path : str or Path
        Path to behavioral CSV file.
    output_path : str or Path
        Where to save the extracted .h5 file.
    source : str
        Source type: ``"doric"``, ``"csv"``, or ``"auto"`` (detect from
        extension).
    sync_channel : str
        Name of the digital channel used for trial sync.
        Default ``"audts_signal"`` (DIO02).
    sync_event : str
        Name of the behavioral timestamp column to align against.
        Default ``"tone_on_ts"``.
    min_edges : int, optional
        Minimum edges per burst for trial detection. If ``None``,
        auto-set: 2 for fs >= 1000 Hz, 1 for fs < 1000 Hz.
    gap_threshold : float, optional
        Gap threshold for burst detection. ``None`` = auto-detect.

    Returns
    -------
    Path
        Path to the saved .h5 file.
    """
    phot_path = Path(phot_path)
    beh_path = Path(beh_path)
    output_path = Path(output_path)

    # --- Load source data ---
    if source == "auto":
        source = "doric" if phot_path.suffix == ".doric" else "csv"

    if source == "doric":
        phot_data = load_doric(phot_path)
    else:
        phot_data = load_preprocessed_csv(phot_path)

    beh_df = load_behavioral(beh_path)

    signals_df = phot_data["signals"]
    digital_df = phot_data["digital"]
    fs = phot_data["metadata"]["fs"]
    fs_digital = phot_data["metadata"]["fs_digital"]

    # --- Detect trial events from digital sync ---
    if min_edges is None:
        min_edges = 2 if fs_digital >= 1000 else 1

    trial_times = detect_trial_events(
        digital_df[sync_channel].values,
        digital_df["time_s"].values,
        fs=fs_digital,
        gap_threshold=gap_threshold,
        min_edges=min_edges,
    )

    # --- Compute time mapping ---
    beh_sync_ts = beh_df[sync_event].values
    mapping = compute_time_mapping(trial_times, beh_sync_ts)

    # --- Build event table ---
    events_df = build_event_table(beh_df, mapping)

    # --- Extract metadata ---
    animal_id = beh_df["animal_id"].iloc[0]
    session_date = beh_df["session_date"].iloc[0]
    session_id = f"{animal_id}_{session_date}"

    # --- Save to HDF5 ---
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with h5py.File(output_path, "w") as f:
        # Signals group
        sig_grp = f.create_group("signals")
        sig_grp.create_dataset(
            "time_s", data=signals_df["time_s"].values, compression="gzip"
        )
        for ch in _SIGNAL_CHANNELS:
            if ch in signals_df.columns:
                sig_grp.create_dataset(
                    ch, data=signals_df[ch].values, compression="gzip"
                )

        # Events group
        evt_grp = f.create_group("events")
        for col in events_df.columns:
            vals = events_df[col].values
            if vals.dtype == object:
                # String columns: encode as variable-length UTF-8
                str_vals = np.array(
                    [str(v) if v is not None else "" for v in vals],
                    dtype=object,
                )
                dt = h5py.string_dtype(encoding="utf-8")
                evt_grp.create_dataset(col, data=str_vals, dtype=dt)
            else:
                evt_grp.create_dataset(col, data=vals, compression="gzip")

        # Metadata as HDF5 attributes
        f.attrs["animal_id"] = animal_id
        f.attrs["session_date"] = session_date
        f.attrs["session_id"] = session_id
        f.attrs["fs"] = fs
        f.attrs["alignment_scale"] = mapping["scale"]
        f.attrs["alignment_offset"] = mapping["offset"]
        f.attrs["alignment_residual_ms"] = mapping["residual_ms"]
        f.attrs["alignment_event"] = sync_event
        f.attrs["source_photometry"] = str(phot_path.resolve())
        f.attrs["source_behavioral"] = str(beh_path.resolve())
        f.attrs["source_type"] = source

    return output_path


def extract_all(
    data_dir: str | Path,
    output_dir: str | Path,
    force: bool = False,
    **kwargs,
) -> list[dict]:
    """Extract all matched photometry+behavioral pairs in a directory.

    Walks *data_dir* recursively, matches photometry and behavioral files
    by ``(animal_id, date)``, and runs :func:`extract_session` for each
    pair.

    Parameters
    ----------
    data_dir : str or Path
        Root directory containing source files.
    output_dir : str or Path
        Where to save extracted .h5 files.
    force : bool
        If ``True``, re-extract even if output already exists.
    **kwargs
        Passed to :func:`extract_session` (sync_channel, sync_event,
        min_edges, gap_threshold).

    Returns
    -------
    list of dict
        One entry per file pair found. Each dict has keys:
        ``animal_id``, ``date``, ``status`` ("extracted", "skipped",
        or "failed"), ``output_path``, and optionally ``error``.
    """
    data_dir = Path(data_dir)
    output_dir = Path(output_dir)

    # Inventory: find all photometry and behavioral files
    phot_files = _inventory_photometry(data_dir)
    beh_files = _inventory_behavioral(data_dir)

    # Match by (animal_id, date)
    matched_keys = set(phot_files.keys()) & set(beh_files.keys())

    results = []
    for key in sorted(matched_keys):
        animal_id, date_str = key
        out_path = output_dir / f"{animal_id}_{date_str}.h5"

        if out_path.exists() and not force:
            results.append({
                "animal_id": animal_id, "date": date_str,
                "status": "skipped", "output_path": out_path,
            })
            continue

        try:
            extract_session(
                phot_files[key], beh_files[key], out_path, **kwargs
            )
            results.append({
                "animal_id": animal_id, "date": date_str,
                "status": "extracted", "output_path": out_path,
            })
        except Exception as e:
            results.append({
                "animal_id": animal_id, "date": date_str,
                "status": "failed", "output_path": out_path,
                "error": str(e),
            })

    # Report
    n_ext = sum(1 for r in results if r["status"] == "extracted")
    n_skip = sum(1 for r in results if r["status"] == "skipped")
    n_fail = sum(1 for r in results if r["status"] == "failed")
    if results:
        warnings.warn(
            f"extract_all: {n_ext} extracted, {n_skip} skipped, "
            f"{n_fail} failed out of {len(results)} matched pairs.",
            stacklevel=2,
        )

    return results


# ---------------------------------------------------------------------------
# File inventory helpers
# ---------------------------------------------------------------------------

def _parse_phot_filename(name: str) -> tuple[str, str] | None:
    """Extract (animal_id, YYYYMMDD) from a photometry filename."""
    m = _DORIC_RE.search(name)
    if m:
        return (m.group(2), m.group(1))
    m = _PREPROC_CSV_RE.search(name)
    if m:
        return (m.group(2), m.group(1))
    return None


def _parse_beh_filename(name: str) -> tuple[str, str] | None:
    """Extract (animal_id, YYYYMMDD) from a behavioral filename."""
    m = _BEH_RE.search(name)
    if m:
        date_str = m.group(2) + m.group(3) + m.group(4)
        return (m.group(1), date_str)
    return None


def _inventory_photometry(data_dir: Path) -> dict[tuple[str, str], Path]:
    """Find all photometry source files, keyed by (animal_id, date).

    Prefers .doric over preprocessed CSV if both exist for same session.
    """
    inventory: dict[tuple[str, str], Path] = {}

    for path in sorted(data_dir.rglob("*")):
        if not path.is_file():
            continue
        key = _parse_phot_filename(path.name)
        if key is None:
            continue
        # Prefer .doric over CSV
        if key in inventory and path.suffix != ".doric":
            continue
        inventory[key] = path

    return inventory


def _inventory_behavioral(data_dir: Path) -> dict[tuple[str, str], Path]:
    """Find all behavioral CSV files, keyed by (animal_id, date)."""
    inventory: dict[tuple[str, str], Path] = {}

    for path in sorted(data_dir.rglob("*.csv")):
        if "preprocessed" in path.name:
            continue
        key = _parse_beh_filename(path.name)
        if key is None:
            continue
        inventory[key] = path

    return inventory
