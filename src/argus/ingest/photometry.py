"""Photometry session-store writer (Phase 8 step B).

# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"View and ingestion functions" line 1065
# SPEC: CODE_EXAMPLES_v0.35.md §"Ingesting photometry and alignment" lines 718-733
# SPEC: DATA_ARCHITECTURE_v0.35.md §"Session store" lines 665-707

Services every ``streams.parquet`` row whose ``session_id`` belongs to
the given catalog: opens the corresponding ``.doric`` file once per
session, extracts each named channel column, and writes one
``/streams/{stream_id}`` group into
``<root>/session_store/{animal_id}/{session_id}.h5`` via the private
:func:`argus.store._writer._write_dense_uniform_stream` helper.

Hard rule #1 compliance: wraps ``photometry_analysis.io.doric.load_doric``
end-to-end (signals + metadata). No signal-level math is reimplemented;
the channel column is passed straight to the writer.

Phase-8 subtract-pass (2026-05-28 Block 1 contract):

- Dense-uniform photometry channels only. One row per (session,
  catalog-channel); ``n_channels=1`` for every emitted stream.
- Re-ingest replaces the per-session ``.h5`` (the writer is not
  idempotent at stream level, so we delete and rewrite at file level —
  same "re-ingest replaces" stance the table ingests take at table
  level via ``_append_dedup``).
- ``ds=None`` is the smoke path. When ``ds`` is provided, one
  ``ingest_photometry_session_store_v1`` ``AnalysisRun`` is opened per
  session (rule #5 — every persisted derived value goes through a run).
- ``t0_session_time_s`` is read as the *device-local* time of sample
  index 0 (``signals["time_s"].iloc[0]``). This is **not** session
  time; the clock-transform conversion lands when `Dataset.snippets`
  reads the file and composes the session_alignment offset.

Deviations from canonical (no new ADR — continuation of the existing
``argus.ingest.*`` module-level convention deviation):

- Signature is ``ingest_photometry(catalog_yaml, root, project_root,
  ds)`` rather than the spec's
  ``ingest_photometry(ds, raw_file_id, parser, run)``. Matches
  ``ingest_streams`` / ``ingest_clock_alignment``. Handle-side spec form
  deferred alongside ``DEFERRED #19``.
- ``streams`` are read from ``streams.parquet`` rather than passed in,
  since ``streams.parquet`` is the registry this function services.
"""

from __future__ import annotations

import shutil
import warnings
from pathlib import Path
from typing import TYPE_CHECKING, Optional

import yaml

from argus.ingest._paths import data_relative, data_subpath
from argus.store._writer import _write_dense_uniform_stream
from argus.tables import read_table

if TYPE_CHECKING:
    from argus.dataset import Dataset

__all__ = ["ingest_photometry"]


_RUN_NAME = "ingest_photometry_session_store_v1"


def ingest_photometry(
    catalog_yaml: str | Path,
    root: str | Path,
    project_root: Optional[str | Path] = None,
    ds: Optional["Dataset"] = None,
) -> dict[str, int]:
    """Write one HDF5 session store file per photometry session.

    For every ``streams.parquet`` row whose ``session_id`` belongs to
    this catalog, the named .doric channel is read and written as one
    ``/streams/{stream_id}`` group inside
    ``<root>/session_store/{animal_id}/{session_id}.h5``.

    Parameters
    ----------
    catalog_yaml
        Path to the experiment catalog YAML. Behavioral-only catalogs
        (no ``photometry:`` section) return ``{}`` and do not touch the
        session store directory.
    root
        Canonical tables root. Reads ``<root>/tables/streams.parquet``,
        ``sessions.parquet``, ``raw_files.parquet``,
        ``session_source_files.parquet``, and
        ``session_alignment.parquet``. Writes
        ``<root>/session_store/{animal_id}/{session_id}.h5`` files. When
        *ds* is provided, also appends one row per session to
        ``<root>/tables/analysis_runs.parquet`` via
        :class:`~argus.runs.AnalysisRunHandle`.
    project_root
        Root used to resolve ``original_path`` strings in
        ``raw_files.parquet`` (stored relative to the project root by
        :func:`argus.ingest.raw_files.ingest_raw_files`). Defaults to
        ``<catalog_yaml>.parent.parent`` — matching the Phase 2
        convention.
    ds
        Optional :class:`~argus.dataset.Dataset`. When provided, opens
        one ``ingest_photometry_session_store_v1`` ``AnalysisRun`` per
        session (hard rule #5). When ``None`` (default), no run rows
        are written.

    Returns
    -------
    dict[str, int]
        ``{session_id: n_streams_written}`` for sessions that produced
        at least one stream. Empty for behavioral-only catalogs.
    """
    yaml_path = Path(catalog_yaml)
    catalog = yaml.safe_load(yaml_path.read_text())
    root = Path(root)
    if project_root is None:
        project_root = yaml_path.parent.parent
    project_root = Path(project_root)

    # Behavioral-only catalogs: no session store work to do.
    if "photometry" not in catalog:
        return {}

    source_path = catalog["data"]["source_path"]

    # streams.parquet may be absent if ingest_streams was never run for
    # this catalog. In that case there's nothing to materialize.
    try:
        streams = read_table(root, "streams")
    except FileNotFoundError:
        warnings.warn(
            f"streams.parquet not found under {root}/tables/; "
            "run ingest_streams first. No session store files written.",
            stacklevel=2,
        )
        return {}

    if streams.empty:
        return {}

    raw_files = read_table(root, "raw_files")
    session_source_files = read_table(root, "session_source_files")
    sessions = read_table(root, "sessions")

    # Scope streams to this catalog: only sessions whose .doric raw file
    # sits under this catalog's source_path. Compare in the data-root-relative
    # form so it works regardless of how original_path was stored (ADR-043).
    in_catalog = (
        raw_files["original_path"].fillna("").map(data_relative)
        .str.startswith(data_relative(source_path))
    )
    rf = raw_files[in_catalog]
    doric_files = rf[rf["file_kind"] == "photometry_raw"][
        ["raw_file_id", "original_path"]
    ]
    doric_links = session_source_files[["session_id", "raw_file_id"]].merge(
        doric_files, on="raw_file_id"
    )

    catalog_session_ids = set(doric_links["session_id"].unique())
    streams_in_scope = streams[streams["session_id"].isin(catalog_session_ids)]

    if streams_in_scope.empty:
        return {}

    # Build lookups once.
    animal_lookup = dict(
        zip(sessions["session_id"], sessions["primary_animal_id"])
    )
    doric_path_lookup = {
        sid: data_subpath(
            root,
            doric_links.loc[
                doric_links["session_id"] == sid, "original_path"
            ].iloc[0],
        )
        for sid in catalog_session_ids
    }

    # Optional alignment attrs for /session/alignment group.
    alignment_attrs_by_session = _build_alignment_attrs(root)

    # Lazy import — keeps photometry_analysis off the import path for
    # unit tests that monkeypatch load_doric, and matches the streams
    # ingest's pattern.
    from photometry_analysis.io.doric import load_doric

    result: dict[str, int] = {}

    for session_id, session_streams in streams_in_scope.groupby("session_id"):
        animal_id = animal_lookup.get(session_id)
        if animal_id is None:
            warnings.warn(
                f"No sessions.parquet row for {session_id}; skipping "
                "session-store write for this session.",
                stacklevel=2,
            )
            continue

        doric_path = doric_path_lookup[session_id]
        try:
            doric = load_doric(doric_path)
        except (FileNotFoundError, KeyError) as exc:
            warnings.warn(
                f"load_doric failed for {doric_path.name}: {exc}; "
                f"skipping session-store write for {session_id}.",
                stacklevel=2,
            )
            continue

        signals = doric["signals"]
        fs = float(doric["metadata"]["fs"])
        # Device-local time of sample 0 — see module docstring.
        t0 = float(signals["time_s"].iloc[0])

        h5_path = root / "session_store" / animal_id / f"{session_id}.h5"
        # Re-ingest replaces the file rather than appending.
        if h5_path.is_file():
            h5_path.unlink()

        session_attrs = {
            "session_id": session_id,
            "animal_id": animal_id,
            "doric_source_file": str(doric_path),
        }
        alignment_attrs = alignment_attrs_by_session.get(session_id, {})

        # Optional AnalysisRun for hard rule #5.
        handle = None
        if ds is not None:
            handle = ds.begin_run(
                name=_RUN_NAME,
                parameters={
                    "session_id": session_id,
                    "wraps": "photometry_analysis.io.doric.load_doric",
                    "writer": (
                        "argus.store._writer._write_dense_uniform_stream"
                    ),
                    "sample_rate_hz": fs,
                },
            )

        n_written = 0
        for _, row in session_streams.iterrows():
            stream_name = row["stream_name"]
            stream_id = row["stream_id"]
            if stream_name not in signals.columns:
                warnings.warn(
                    f"Channel {stream_name!r} not found in {doric_path.name} "
                    f"(have {sorted(c for c in signals.columns if c != 'time_s')}); "
                    f"skipping stream {stream_id}.",
                    stacklevel=2,
                )
                continue

            data = signals[stream_name].to_numpy()
            _write_dense_uniform_stream(
                h5_path,
                stream_id=stream_id,
                data=data,
                sample_rate_hz=fs,
                t0_session_time_s=t0,
                channel_labels=(stream_name,),
                units=row["units"],
                session_attrs=session_attrs,
                alignment_attrs=alignment_attrs,
            )
            n_written += 1

        if handle is not None:
            handle.finish(notes=f"session_store write for {session_id}")

        if n_written:
            result[session_id] = n_written

    return result


# ---------------------------------------------------------------------------
# Internals
# ---------------------------------------------------------------------------


def _build_alignment_attrs(root: Path) -> dict[str, dict[str, object]]:
    """Return ``{session_id: alignment_attrs_dict}`` for HDF5 attrs.

    Empty dict if ``session_alignment.parquet`` is absent (the writer
    will still produce the file; downstream callers can detect the
    missing attrs).
    """
    try:
        sa = read_table(root, "session_alignment")
    except FileNotFoundError:
        return {}

    keep = ("alignment_id", "method", "transform_model", "status")
    out: dict[str, dict[str, object]] = {}
    for _, row in sa.iterrows():
        out[row["session_id"]] = {
            k: row[k] for k in keep if k in sa.columns and row[k] is not None
        }
    return out
