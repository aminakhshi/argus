"""Load a ARGUS canonical session into the viewer's ``PhotometrySession`` shape.

The session viewer historically read the legacy ``photometry_analysis``
extracted ``.h5`` files (``photometry_analysis.io.load_session``). Those are
gone; ARGUS now writes a canonical **session store** (``<root>/session_store/
{animal}/{session}.h5``: raw + baked-dF/F streams) plus canonical **tables**
(the trials view, with per-trial cue/reward times already on session time and
canonical ``choice`` / ``reward_delivered`` / ``sampled_both_wells``).

This module bridges the two without touching ``argus`` or ``photometry_analysis``:
it reads the session store via :class:`argus.store.SessionStoreReader`, reads the
trial-wide behavioral table via :class:`argus.Dataset`, and assembles a
:class:`photometry_analysis.io.session.PhotometrySession`. Because that container
recomputes preprocessing variants from ``raw`` via the validated
``photometry_analysis`` leaf, the viewer's signal-variant switcher keeps working
unchanged — no math is reimplemented here.

Public entry point: :func:`load_viewer_session`.
"""

from __future__ import annotations

from pathlib import Path

import h5py
import numpy as np
import pandas as pd

# Raw analog channels the viewer plots (everything else in the store is a
# baked dF/F variant, recomputed on demand from these by get_signals).
_RAW_CHANNELS = ("control", "green", "red_VS", "red_DS")
_DFF_SUFFIX = "_dff"


def load_viewer_session(path: str | Path):
    """Load a photometry session for the viewer, detecting the on-disk layout.

    Parameters
    ----------
    path : str or Path
        A ARGUS session-store ``.h5`` (``<root>/session_store/{animal}/{id}.h5``).

    Returns
    -------
    photometry_analysis.io.session.PhotometrySession
        ``raw`` (time_s + raw channels), baked ``signals`` (isosbestic dF/F),
        trial-wide ``events``, and ``metadata`` — the exact shape the viewer
        widgets already consume.

    Raises
    ------
    FileNotFoundError
        If *path* does not exist.
    ValueError
        If *path* is not a ARGUS session store (e.g. a legacy extracted file).
    """
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Session file not found: {path}")

    with h5py.File(path, "r") as f:
        top_keys = set(f.keys())
    if "streams" not in top_keys:
        raise ValueError(
            f"{path.name}: not a ARGUS session store (expected a 'streams' "
            f"group; found {sorted(top_keys)}). The viewer now reads the "
            "canonical session_store written by `python scripts/build_dataset.py`."
        )

    return _load_from_session_store(path)


def _load_from_session_store(h5_path: Path):
    """Assemble a PhotometrySession from a ARGUS session store + trials view."""
    from argus import Dataset
    from argus.store import SessionStoreReader
    from photometry_analysis.io.session import PhotometrySession

    # Path convention: <root>/session_store/{animal}/{session}.h5
    session_id = h5_path.stem
    animal_id = h5_path.parent.name
    root = h5_path.parent.parent.parent

    raw_df, signals_df, fs = _read_streams(h5_path, session_id)

    ds = Dataset(root)
    events_df, session_date = _trial_wide_events(ds, session_id)

    metadata = {
        "animal_id": animal_id,
        "session_id": session_id,
        "session_date": session_date or "",
        "fs": float(fs or 0.0),
        "source_behavioral": _source_behavioral(h5_path),
    }

    return PhotometrySession(
        signals=signals_df,
        raw=raw_df,
        events=events_df,
        metadata=metadata,
        preprocessing={"method": "isosbestic_dff", "source": "argus_session_store"},
    )


def _read_streams(
    h5_path: Path, session_id: str
) -> tuple[pd.DataFrame, pd.DataFrame | None, float | None]:
    """Read raw + baked-dF/F streams into (raw_df, signals_df, fs).

    ``raw_df`` has ``time_s`` + each raw channel. ``signals_df`` (the baked
    default the viewer shows first) has ``time_s`` + the dF/F channels renamed
    to their base channel name (``green_dff`` -> ``green``). The session-time
    axis is reconstructed from each stream's ``t0_session_time_s`` + index/fs.
    """
    from argus.store import SessionStoreReader

    raw: dict[str, np.ndarray] = {}
    dff: dict[str, np.ndarray] = {}
    time_s: np.ndarray | None = None
    fs: float | None = None

    reader = SessionStoreReader(h5_path)
    with reader:
        for stream_id in reader.list_streams():
            # stream_id == f"{session_id}__S_{channel}"
            channel = stream_id.split("__S_", 1)[-1]
            payload = reader.read_stream(stream_id)
            data = np.asarray(payload.data)
            if data.ndim > 1:  # multi-channel; viewer expects 1-D per channel
                data = data[:, 0]
            if time_s is None and payload.sample_rate_hz:
                fs = float(payload.sample_rate_hz)
                time_s = (
                    payload.t0_session_time_s
                    + np.arange(data.shape[0]) / fs
                )
            if channel.endswith(_DFF_SUFFIX):
                dff[channel[: -len(_DFF_SUFFIX)]] = data
            elif channel in _RAW_CHANNELS:
                raw[channel] = data

    if time_s is None:
        raise ValueError(
            f"{h5_path.name}: no dense-uniform stream with a sample rate found."
        )

    raw_df = pd.DataFrame({"time_s": time_s, **raw})
    signals_df = (
        pd.DataFrame({"time_s": time_s, **dff}) if dff else None
    )
    return raw_df, signals_df, fs


def _trial_wide_events(ds, session_id: str) -> tuple[pd.DataFrame, str | None]:
    """Build the legacy trial-wide ``events`` table from the trials view.

    The viewer widgets read ``trial_number``, ``tone_on_s``, ``trial_start_s``,
    ``choice`` ("L"/"R"), ``outcome`` (0=win/1=loss), ``sampled_both_wells``,
    and (for the trace's trial-end marker) ``reinforcement_s`` / ``reward_s``.
    ARGUS's trials view already carries all of these on session time with
    canonical encodings, so this is a scoped rename — no behavioral math here.
    """
    tv = ds.view("trials", flag_policy="default_view_v1")
    sub = tv[tv["session_id"] == session_id].copy()
    sub = sub.sort_values("trial_number_in_session", kind="stable")

    tone_on = sub["cue_time_s"].astype(float)
    # Fall back to trial start where the cue time is missing (keeps the strip's
    # searchsorted monotonic).
    tone_on = tone_on.fillna(sub["start_time_s"].astype(float))

    # outcome semantics match the widgets: 0.0 -> win (rewarded), 1.0 -> loss.
    outcome = (~sub["reward_delivered"].astype(bool)).astype(float)

    events = pd.DataFrame(
        {
            "trial_number": sub["trial_number_in_session"].astype("Int64"),
            "tone_on_s": tone_on.to_numpy(),
            "trial_start_s": sub["start_time_s"].astype(float).to_numpy(),
            "choice": sub["choice"].astype("object").to_numpy(),
            "outcome": outcome.to_numpy(),
            "reinforcement_s": sub["reinforcement_time_s"].astype(float).to_numpy(),
            "reward_s": sub["reward_time_s"].astype(float).to_numpy(),
        }
    )
    if "sampled_both_wells" in sub.columns:
        events["sampled_both_wells"] = pd.to_numeric(
            sub["sampled_both_wells"], errors="coerce"
        ).to_numpy()

    session_date = None
    try:
        sessions = ds.table("sessions")
        row = sessions[sessions["session_id"] == session_id]
        for col in ("session_date", "date"):
            if col in row.columns and len(row):
                session_date = str(row[col].iloc[0])
                break
    except Exception:
        pass

    return events.reset_index(drop=True), session_date


def _source_behavioral(h5_path: Path) -> str | None:
    """Best-effort path to the session's BEH.csv (for EFS backfill fallback).

    EFS (``sampled_both_wells``) already comes baked in the trials view, so this
    is only a fallback; return the doric's sibling ``*_BEH.csv`` if recorded.
    """
    try:
        with h5py.File(h5_path, "r") as f:
            doric = f["/session/metadata"].attrs.get("doric_source_file")
    except Exception:
        return None
    if not doric:
        return None
    doric_path = Path(doric)
    beh = doric_path.with_name(
        doric_path.name.replace("_Photometry.doric", "_BEH.csv")
    )
    return str(beh) if beh != doric_path else None
