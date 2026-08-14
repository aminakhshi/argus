"""Photometry signal conditioning → derived dF/F streams (Phase 8).

# ADR-036: dF/F is signal *conditioning*, not a projection. This step
#          produces provenance-tracked derived streams; the projection
#          (resampling) layer is deferred (DEFERRED.md #25).
# Math entry point (hard rule #1 — call, never reimplement):
#   photometry_analysis.preprocessing.preprocess(signal, control, time, fs,
#       method='isosbestic_dff', **params)   — pipeline.py line 48
#   (the exact call the validated B3 path makes via Session.get_signals).

For every photometry session in a catalog, read the raw signal + 425 nm
isosbestic ``control`` streams back from the session store, apply
``isosbestic_dff`` per non-control signal channel, and write each result
as a derived stream ``{channel}_dff`` into the *same* session-store .h5
file plus a ``streams.parquet`` row. The whole pass runs under one
``condition_photometry_dff_v1`` ``AnalysisRun`` (hard rule #5 — a dF/F
signal is a persisted derived value).

Why a derived stream and not a projection: dF/F changes what the signal
*means* (raw fluorescence → motion-corrected fractional change) at the
same time base, using a second (control) channel. That is conditioning,
orthogonal to the projection layer's job of changing the *time base*
(resampling). The pilot is native 100 Hz and B3/B4 do no resampling, so
a dF/F stream at 100 Hz flows through the existing grid +
``Dataset.snippets(grid=...)`` exact-slice path (ADR-035):

    ds.snippets(rewarded, streams=['red_VS_dff'], anchor='reward',
                grid='reward_photometry_100hz_v1')

Phase-8 subtract-pass (2026-05-29 Block 1 contract):

- ``isosbestic_dff`` only (the catalog's method). Other methods
  (``photometry_zscore_v1`` etc.) raise ``NotImplementedError`` — deferred
  per ADR-036 until a consumer exists.
- Derived-stream rows use the existing ``StreamsSchema`` unchanged; the
  source-raw-streams + ``run_id`` linkage lives in the run's parameters
  and the row's ``notes`` (no first-class ``derived_from`` column yet).
- Re-run replaces derived streams in place (``_delete_stream`` then write;
  ``_append_dedup`` on the table) under a fresh ``run_id``.
"""

from __future__ import annotations

import warnings
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd
import yaml

from argus.dataset import Dataset
from argus.store._writer import _delete_stream, _write_dense_uniform_stream
from argus.ingest._paths import data_relative
from argus.schemas import conform_to_schema
from argus.store.session_store import SessionStoreReader
from argus.tables import read_table

__all__ = ["condition_photometry"]


_RUN_NAME = "condition_photometry_dff_v1"
_DFF_UNITS = "dF/F"
_SUPPORTED_METHOD = "isosbestic_dff"

# streams.parquet column order (mirrors argus.ingest.streams._STREAMS_COLS).
_STREAMS_COLS = [
    "stream_id",
    "session_id",
    "stream_name",
    "modality",
    "sampling_kind",
    "n_channels",
    "sample_rate_hz",
    "units",
    "alignment_id",
    "backend_path",
    "quality_status",
    "notes",
]


def condition_photometry(
    catalog_yaml: str | Path,
    root: str | Path,
) -> pd.DataFrame:
    """Write derived ``{channel}_dff`` streams for a catalog's photometry sessions.

    Parameters
    ----------
    catalog_yaml
        Experiment catalog YAML. Behavioral-only catalogs (no
        ``photometry:`` section) return an empty frame. The catalog's
        ``analysis.preprocessing`` block supplies the method + params;
        the ``photometry.channels`` block identifies the isosbestic
        control channel (the one with ``type: isosbestic``).
    root
        Canonical tables root. Reads ``streams.parquet``, ``sessions``,
        ``raw_files``, ``session_source_files``; reads raw stream arrays
        from ``<root>/session_store/{animal_id}/{session_id}.h5`` and
        writes derived ``_dff`` streams back into the *same* files;
        appends derived rows to ``streams.parquet`` and one row to
        ``analysis_runs.parquet``. (Unlike ``ingest_photometry``, no
        ``project_root`` is needed — conditioning reads aligned arrays
        from the session store, not raw ``.doric`` paths, and scopes via
        the project-relative ``raw_files.original_path``.)

    Returns
    -------
    pd.DataFrame
        The newly-written derived-stream rows (the ``streams.parquet``
        rows for the ``_dff`` streams). Empty for behavioral-only
        catalogs or when no raw photometry streams are present.

    Raises
    ------
    NotImplementedError
        If the catalog's ``analysis.preprocessing.method`` is not
        ``'isosbestic_dff'`` (other methods deferred per ADR-036).
    """
    catalog = yaml.safe_load(Path(catalog_yaml).read_text())
    root = Path(root)

    if "photometry" not in catalog:
        return _empty_streams()

    channels = catalog["photometry"].get("channels", {})
    control_name = _resolve_control_channel(channels)
    signal_names = [c for c in sorted(channels) if c != control_name]
    if control_name is None or not signal_names:
        warnings.warn(
            f"Catalog {Path(catalog_yaml).name}: need an isosbestic control channel "
            f"(type: isosbestic) and at least one signal channel; "
            f"found control={control_name!r}, signals={signal_names}. "
            "No conditioning performed.",
            stacklevel=2,
        )
        return _empty_streams()

    preproc = catalog.get("analysis", {}).get("preprocessing", {})
    method = preproc.get("method", _SUPPORTED_METHOD)
    if method != _SUPPORTED_METHOD:
        raise NotImplementedError(
            f"condition_photometry supports method='{_SUPPORTED_METHOD}' only; "
            f"catalog declares {method!r}. Other conditioning methods "
            "(e.g. zscore) are deferred per ADR-036 / DEFERRED.md."
        )
    # Only the kwargs photometry_analysis.preprocess accepts for this method.
    kwargs = {
        k: preproc[k]
        for k in ("lowpass_cutoff_hz", "isosbestic_method")
        if k in preproc and preproc[k] is not None
    }

    # Scope to this catalog's sessions (same join as ingest_photometry).
    try:
        streams = read_table(root, "streams")
    except FileNotFoundError:
        warnings.warn(
            f"streams.parquet not found under {root}/tables/; run "
            "ingest_streams + ingest_photometry first. Nothing conditioned.",
            stacklevel=2,
        )
        return _empty_streams()
    if streams.empty:
        return _empty_streams()

    sessions = read_table(root, "sessions")
    raw_files = read_table(root, "raw_files")
    ssf = read_table(root, "session_source_files")

    source_path = catalog["data"]["source_path"]
    in_catalog = (
        raw_files["original_path"].fillna("").map(data_relative)
        .str.startswith(data_relative(source_path))
    )
    doric = raw_files[in_catalog]
    doric = doric[doric["file_kind"] == "photometry_raw"][["raw_file_id"]]
    catalog_sessions = set(
        ssf[["session_id", "raw_file_id"]].merge(doric, on="raw_file_id")[
            "session_id"
        ].unique()
    )
    if not catalog_sessions:
        return _empty_streams()

    animal_lookup = dict(zip(sessions["session_id"], sessions["primary_animal_id"]))

    # Raw signal+control streams already in the registry, scoped to this catalog.
    wanted = set(signal_names) | {control_name}
    raw = streams[
        streams["session_id"].isin(catalog_sessions)
        & streams["stream_name"].isin(wanted)
    ]
    if raw.empty:
        return _empty_streams()

    ds = Dataset(root)
    handle = ds.begin_run(
        name=_RUN_NAME,
        parameters={
            "wraps": "photometry_analysis.preprocessing.preprocess",
            "method": method,
            "params": kwargs,
            "control_channel": control_name,
            "signal_channels": signal_names,
            "sessions": sorted(catalog_sessions),
        },
    )

    new_rows: list[dict] = []
    try:
        for session_id, sdf in raw.groupby("session_id"):
            animal_id = animal_lookup.get(session_id)
            if animal_id is None:
                warnings.warn(
                    f"No sessions.parquet row for {session_id}; skipping.",
                    stacklevel=2,
                )
                continue
            new_rows.extend(
                _condition_session(
                    root=root,
                    session_id=session_id,
                    animal_id=animal_id,
                    session_streams=sdf,
                    signal_names=signal_names,
                    control_name=control_name,
                    method=method,
                    kwargs=kwargs,
                    run_id=handle.run_id,
                )
            )
    finally:
        handle.finish(notes=f"conditioned {len(new_rows)} dF/F streams ({method})")

    if not new_rows:
        return _empty_streams()

    new_df = pd.DataFrame(new_rows, columns=_STREAMS_COLS).astype(
        {"n_channels": "Int64", "sample_rate_hz": "float64"}
    )
    streams_path = root / "tables" / "streams.parquet"
    full = _append_dedup(streams_path, new_df, pk="stream_id")
    full = conform_to_schema(full, "streams")
    full.to_parquet(streams_path, index=False)
    return new_df


# ---------------------------------------------------------------------------
# Internals
# ---------------------------------------------------------------------------


def _condition_session(
    *,
    root: Path,
    session_id: str,
    animal_id: str,
    session_streams: pd.DataFrame,
    signal_names: list[str],
    control_name: str,
    method: str,
    kwargs: dict,
    run_id: str,
) -> list[dict]:
    """Condition one session; return the derived streams' table rows."""
    from photometry_analysis.preprocessing import preprocess

    by_name = {row["stream_name"]: row for _, row in session_streams.iterrows()}
    if control_name not in by_name:
        warnings.warn(
            f"Session {session_id}: isosbestic control stream "
            f"{control_name!r} absent from streams.parquet; skipping "
            "(isosbestic_dff needs the control channel).",
            stacklevel=2,
        )
        return []

    h5_path = root / "session_store" / animal_id / f"{session_id}.h5"

    # Phase 1 — read raw arrays into memory, then close the reader. HDF5
    # forbids opening the same file for append (the writes below) while a
    # read handle is open, so reads and writes must not overlap.
    with SessionStoreReader(h5_path) as reader:
        control_payload = reader.read_stream(by_name[control_name]["stream_id"])
        control = np.asarray(control_payload.data, dtype=np.float64)
        fs = control_payload.sample_rate_hz
        t0 = control_payload.t0_session_time_s
        raw_signals: dict[str, np.ndarray] = {}
        for ch in signal_names:
            if ch not in by_name:
                warnings.warn(
                    f"Session {session_id}: signal channel {ch!r} absent "
                    "from streams.parquet; skipping that channel.",
                    stacklevel=2,
                )
                continue
            raw_signals[ch] = np.asarray(
                reader.read_stream(by_name[ch]["stream_id"]).data, dtype=np.float64
            )

    # Phase 2 — condition + write derived streams (file no longer open).
    params_note = ", ".join(f"{k}={v}" for k, v in kwargs.items())
    rows: list[dict] = []
    for ch, signal in raw_signals.items():
        if signal.shape != control.shape:
            warnings.warn(
                f"Session {session_id}: {ch!r} length {signal.shape} != "
                f"control {control.shape}; skipping channel.",
                stacklevel=2,
            )
            continue

        dff = preprocess(signal, control=control, fs=fs, method=method, **kwargs)

        derived_name = f"{ch}_dff"
        derived_id = f"{session_id}__S_{derived_name}"
        # Re-run replace: drop a prior derived group before writing.
        _delete_stream(h5_path, derived_id)
        _write_dense_uniform_stream(
            h5_path,
            stream_id=derived_id,
            data=np.asarray(dff, dtype=np.float64),
            sample_rate_hz=fs,
            t0_session_time_s=t0,
            channel_labels=(derived_name,),
            units=_DFF_UNITS,
        )
        rows.append(
            {
                "stream_id": derived_id,
                "session_id": session_id,
                "stream_name": derived_name,
                "modality": "photometry",
                "sampling_kind": "dense_uniform",
                "n_channels": 1,
                "sample_rate_hz": fs,
                "units": _DFF_UNITS,
                "alignment_id": by_name[ch]["alignment_id"],
                "backend_path": f"streams/{derived_id}",
                "quality_status": "ok",
                "notes": (
                    f"{method} of {ch} (control={control_name}); run={run_id}"
                    + (f"; {params_note}" if params_note else "")
                ),
            }
        )

    return rows


def _resolve_control_channel(channels: dict) -> Optional[str]:
    """Return the channel name whose ``type`` is ``isosbestic``, else None.

    Falls back to a channel literally named ``control`` if no channel
    declares ``type: isosbestic`` (the pilot names it both ways).
    """
    for name, spec in channels.items():
        if isinstance(spec, dict) and spec.get("type") == "isosbestic":
            return name
    return "control" if "control" in channels else None


def _append_dedup(path: Path, new_df: pd.DataFrame, pk: str) -> pd.DataFrame:
    """Append-or-replace rows by primary key (mirrors ingest/streams.py)."""
    if not path.is_file():
        return new_df
    existing = pd.read_parquet(path)
    if new_df.empty:
        return existing
    if existing.empty:
        return new_df
    mask = existing[pk].isin(set(new_df[pk]))
    return pd.concat([existing[~mask], new_df], ignore_index=True)


def _empty_streams() -> pd.DataFrame:
    return pd.DataFrame(columns=_STREAMS_COLS).astype(
        {"n_channels": "Int64", "sample_rate_hz": "float64"}
    )
