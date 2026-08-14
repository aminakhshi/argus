"""ARGUS photometry quality-control accessor (Phase 9.5 S6 / gap G4).

Feeds canonical ARGUS data (the session store + ``session_alignment``) to the
*frozen* photometry QC math (``photometry_analysis.quality.*`` — hard rule #1,
never rewritten) and returns a per-session report. This is the ARGUS-native
replacement for the legacy ``quality_report(PhotometrySession)`` path: per
``ARGUS_BOUNDARY.md`` §QC the QC *math* stays in the leaf; ARGUS owns only the
canonical-data plumbing that feeds it (and reads it through the sanctioned
``SessionStoreReader`` / ``read_table`` surfaces, never ``h5py`` directly).

SPEC: docs/ARGUS_BOUNDARY.md §QC (ARGUS-native QC accessor; gap G4).
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING

import numpy as np
import pandas as pd

from .store import SessionStoreReader
from .tables import read_table

if TYPE_CHECKING:
    from .dataset import Dataset

# The ingest's own alignment-residual threshold (clock_alignment.py:464),
# surfaced here so the >50 ms max-residual signal reaches the scientist
# through ARGUS (the readiness audit's live 61-72 ms finding).
_ALIGNMENT_MAX_RESIDUAL_WARN_MS = 50.0

_DFF_SUFFIX = "_dff"


def session_quality_report(ds: "Dataset", session_id: str) -> dict:
    """Photometry quality report for one session, through ARGUS (S6 / gap G4).

    Assembles the canonical session signals + alignment into the shape the
    frozen ``photometry_analysis.quality.quality_report`` expects, calls it
    (math unchanged — hard rule #1), then augments the alignment block with
    ARGUS's *real* canonical residuals/status (the frozen function only
    estimates the max from the rms) and appends a warning when the canonical
    max alignment residual exceeds the ingest threshold.

    Parameters
    ----------
    ds
        Open :class:`~argus.dataset.Dataset`.
    session_id
        Canonical ``session_id`` (e.g. ``'P7763_S001'``).

    Returns
    -------
    dict
        The frozen ``quality_report`` dict — ``signal_quality`` (per raw
        channel: ``snr`` / ``bleaching_pct`` / ``saturation_frac`` / ...),
        ``alignment_quality`` (quality grade + residuals), ``warnings``,
        ``n_trials``, ``duration_s`` — with ``alignment_quality`` augmented by
        the canonical ``rms_residual_error_ms`` / ``max_residual_error_ms`` /
        ``status`` / ``alignment_id``.

    Raises
    ------
    KeyError
        If *session_id* has no ``sessions`` row or no photometry streams.
    FileNotFoundError
        If the session store ``.h5`` has not been built for this session.
    """
    from photometry_analysis.quality import quality_report as _frozen_quality_report

    root = ds.root

    # --- session row (animal_id, date) ---
    sessions = read_table(root, "sessions")
    srow = sessions[sessions["session_id"] == session_id]
    if srow.empty:
        raise KeyError(
            f"session_quality_report: session_id {session_id!r} not in the "
            f"canonical sessions table. Known (first 10): "
            f"{sessions['session_id'].tolist()[:10]}"
        )
    srow = srow.iloc[0]
    # sessions.parquet uses 'primary_animal_id' + 'date' (DATA_ARCHITECTURE
    # §sessions); the session store lays out <root>/session_store/<animal>/<sid>.h5.
    animal_id = str(srow["primary_animal_id"])
    session_date = str(srow.get("date", "unknown"))

    # --- photometry stream rows for this session ---
    streams = read_table(root, "streams")
    sstreams = streams[
        (streams["session_id"] == session_id)
        & (streams["modality"] == "photometry")
    ]
    if sstreams.empty:
        raise KeyError(
            f"session_quality_report: no photometry streams for {session_id!r}."
        )
    fs = float(sstreams["sample_rate_hz"].iloc[0])
    raw_rows = sstreams[~sstreams["stream_name"].str.endswith(_DFF_SUFFIX)]
    dff_rows = sstreams[sstreams["stream_name"].str.endswith(_DFF_SUFFIX)]

    # --- read raw + conditioned signals through the sanctioned reader ---
    raw_arrays: dict[str, np.ndarray] = {}
    proc_arrays: dict[str, np.ndarray] = {}
    t0 = 0.0
    with SessionStoreReader.open(
        root, animal_id=animal_id, session_id=session_id
    ) as reader:
        for _, r in raw_rows.iterrows():
            payload = reader.read_stream(str(r["stream_id"]))
            raw_arrays[str(r["stream_name"])] = np.asarray(payload.data).reshape(-1)
            t0 = float(payload.t0_session_time_s)
        for _, r in dff_rows.iterrows():
            payload = reader.read_stream(str(r["stream_id"]))
            base = str(r["stream_name"])[: -len(_DFF_SUFFIX)]
            proc_arrays[base] = np.asarray(payload.data).reshape(-1)

    if not raw_arrays:
        raise KeyError(
            f"session_quality_report: no raw photometry channels in the store "
            f"for {session_id!r} (only conditioned streams present?)."
        )

    # Equal-length guard (same session + 100 Hz grid → equal; truncate to the
    # shortest defensively so the DataFrame build never raises).
    n = min(len(a) for a in raw_arrays.values())
    raw_df = pd.DataFrame({ch: a[:n] for ch, a in raw_arrays.items()})
    time_s = t0 + np.arange(n) / fs
    sig_cols = {ch: a[:n] for ch, a in proc_arrays.items() if len(a) >= n}
    signals_df = pd.DataFrame({**sig_cols, "time_s": time_s})

    # --- canonical alignment row (truth) ---
    align = read_table(root, "session_alignment")
    arow = align[align["session_id"] == session_id]
    if not arow.empty:
        arow = arow.iloc[0]
        scale = float(arow["scale"])
        rms_ms = float(arow["rms_residual_error_ms"])
        max_ms = float(arow["max_residual_error_ms"])
        status = str(arow["status"])
        alignment_id = str(arow["alignment_id"])
        method = str(arow["method"])
    else:
        scale, rms_ms, max_ms = 1.0, np.nan, np.nan
        status, alignment_id, method = "unknown", "none", "unknown"

    # --- n events (n_trials / n_matched fallback) ---
    try:
        events = read_table(root, "events")
        n_events = int((events["session_id"] == session_id).sum())
    except Exception:
        n_events = 0

    # --- legacy-PhotometrySession-shaped shim (no math here) ---
    shim = SimpleNamespace(
        raw=raw_df,
        signals=signals_df,
        metadata={
            "fs": fs,
            # The frozen check_alignment_quality reads 'alignment_residual_ms'
            # and documents it as the *std* of residuals -> map the canonical
            # rms here. The real max is surfaced by augmentation below.
            "alignment_scale": scale,
            "alignment_residual_ms": rms_ms,
            "alignment_event": method,
            "animal_id": animal_id,
            "session_date": session_date,
            "session_id": session_id,
        },
        preprocessing={"method": "isosbestic_dff"},
        events=[None] * n_events,
    )

    report = _frozen_quality_report(shim)

    # --- augment alignment block with canonical truth ---
    aq = report["alignment_quality"]
    aq["rms_residual_error_ms"] = rms_ms
    aq["max_residual_error_ms"] = max_ms
    aq["status"] = status
    aq["alignment_id"] = alignment_id
    if np.isfinite(max_ms) and max_ms > _ALIGNMENT_MAX_RESIDUAL_WARN_MS:
        report["warnings"].append(
            f"Alignment max residual {max_ms:.1f} ms exceeds the "
            f"{_ALIGNMENT_MAX_RESIDUAL_WARN_MS:.0f} ms threshold "
            f"(rms {rms_ms:.1f} ms, status={status})."
        )
    return report
