"""Stream registry ingest (Phase 8).

# SPEC: DATA_ARCHITECTURE_v0.35.md §"streams.parquet" lines 323-340
# SPEC: DATA_ARCHITECTURE_v0.35.md §"file layout" line 853

For each photometry session in a catalog, opens the .doric file to read
the sampling rate and emits one ``streams`` row per catalog channel.
``alignment_id`` is looked up from the existing ``session_alignment``
table — sessions without an alignment row are skipped with a warning
rather than synthesised (FK integrity > completeness).

Hard rule #1 compliance: wraps ``photometry_analysis.io.doric.load_doric``
to read ``fs``; does not reimplement any signal-level math.

Subtract-pass (Phase 8 mid-cut, 2026-05-28):

- 12 canonical columns only. Roadmap-line-333 extras
  (``t0_session_time_s``, ``indicator``, ``region``) deferred —
  ``t0_session_time_s`` is a session-store HDF5 attribute per
  DATA_ARCHITECTURE line 694; indicator + region are conveyed via
  ``stream_name``.
- Sessions whose ``session_alignment.status='failed'`` still get
  ``streams`` rows (the recording is real; the load-time enforcement
  of failed-alignment is the loader's job, not the registry's).
- One row per (session, catalog-channel). Multi-channel streams
  (``n_channels > 1``) are not produced by this ingest yet — every
  emitted row carries ``n_channels=1``.
- ``units='V'`` for all photometry streams (Doric NC500 analog
  voltage; .doric attribute verification deferred to Block 4).
- ``quality_status='ok'`` at ingest; QC re-evaluation lands later.
- ``backend_path = f"streams/{stream_id}"`` — forward-compatible
  placeholder for the session-store HDF5 layout that the next Phase 8
  sub-step will land.
"""

from __future__ import annotations

import subprocess
import warnings
from pathlib import Path
from typing import Optional

import pandas as pd
import yaml

from argus.ingest._paths import data_relative, data_subpath
from argus.schemas import conform_to_schema
from argus.tables import read_table

__all__ = ["ingest_streams"]


# Spec-required columns (order matches DATA_ARCHITECTURE_v0.35.md §streams).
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

# Doric NC500 raw analog output is voltage. The .doric file does not
# carry an explicit `units` attribute — this is convention, verified
# against the photometry_analysis.io.doric docstring ("raw signals from
# a Doric NC500"). If a future loader exposes a richer units attribute,
# refine here.
_PHOTOMETRY_UNITS = "V"


def ingest_streams(
    catalog_yaml: str | Path,
    root: str | Path,
    project_root: Optional[str | Path] = None,
) -> pd.DataFrame:
    """Append ``streams`` rows for every photometry session in a catalog.

    Parameters
    ----------
    catalog_yaml
        Path to the experiment catalog YAML. Must declare a top-level
        ``photometry:`` section with a ``channels:`` map (the catalog's
        list of stream names). Behavioral-only catalogs return an empty
        DataFrame without touching ``streams.parquet``.
    root
        Canonical tables root. Reads
        ``<root>/tables/sessions.parquet``,
        ``<root>/tables/raw_files.parquet``,
        ``<root>/tables/session_source_files.parquet``, and
        ``<root>/tables/session_alignment.parquet``; writes
        ``<root>/tables/streams.parquet``.
    project_root
        Root used to resolve ``original_path`` strings in
        ``raw_files.parquet``. Defaults to ``<catalog_yaml>.parent.parent``
        (parent of ``catalogs/``), matching the Phase 2 convention.

    Returns
    -------
    pd.DataFrame
        The newly-appended rows (not the full table). Empty for
        behavioral-only catalogs.

    Notes
    -----
    Sessions for which ``session_alignment.parquet`` has no row are
    skipped with a warning. The streams registry requires an
    ``alignment_id`` FK at all times — see DATA_ARCHITECTURE line 335.
    Sessions whose alignment exists but has ``status='failed'`` still
    get a streams row (the recording is real; failed-alignment
    enforcement is downstream of the registry).
    """
    yaml_path = Path(catalog_yaml)
    catalog = yaml.safe_load(yaml_path.read_text())
    root = Path(root)
    if project_root is None:
        project_root = yaml_path.parent.parent
    project_root = Path(project_root)

    # Behavioral-only catalogs: no rows.
    if "photometry" not in catalog:
        return _empty_streams()

    channels = catalog["photometry"].get("channels", {})
    if not channels:
        warnings.warn(
            f"Catalog {yaml_path.name} has no photometry.channels; "
            "no streams rows emitted.",
            stacklevel=2,
        )
        return _empty_streams()
    channel_names = sorted(channels.keys())

    source_path = catalog["data"]["source_path"]

    raw_files = read_table(root, "raw_files")
    session_source_files = read_table(root, "session_source_files")
    session_alignment = read_table(root, "session_alignment")

    # Scope to this catalog's raw files. Compare in the data-root-relative form
    # so it works regardless of how original_path was stored (ADR-043).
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

    # Warn for catalog sessions that have behavioral data but no photometry
    # .doric — otherwise they get no streams, silently. Common on a fresh clone
    # where a large .doric is gitignored and kept in the lab data store (CAT-4).
    _catalog_session_ids = set(
        session_source_files.merge(rf[["raw_file_id"]], on="raw_file_id")["session_id"]
    )
    _missing_doric = sorted(_catalog_session_ids - set(doric_links["session_id"].unique()))
    if _missing_doric:
        warnings.warn(
            f"{len(_missing_doric)} session(s) in catalog {yaml_path.name} have "
            f"behavioral data but no photometry .doric, so no streams were built "
            f"for them: {', '.join(_missing_doric)}. If unexpected, the .doric "
            f"may be gitignored/absent from the data root (lab store).",
            stacklevel=2,
        )

    # Build a session_id -> alignment_id lookup once.
    alignment_lookup = dict(
        zip(session_alignment["session_id"], session_alignment["alignment_id"])
    )

    git_sha = _git_short_sha(project_root)
    software_version = f"argus@{git_sha}" if git_sha else "argus@unknown"
    _ = software_version  # not a column today; reserved for a later note field

    rows: list[dict] = []

    for session_id in sorted(doric_links["session_id"].unique()):
        alignment_id = alignment_lookup.get(session_id)
        if alignment_id is None:
            warnings.warn(
                f"No session_alignment row for {session_id}; "
                "skipping streams ingest for this session.",
                stacklevel=2,
            )
            continue

        doric_rel = doric_links.loc[
            doric_links["session_id"] == session_id, "original_path"
        ].iloc[0]
        doric_path = data_subpath(root, doric_rel)

        fs = _read_fs(doric_path)
        if fs is None:
            warnings.warn(
                f"Could not read fs from {doric_path.name}; "
                "skipping streams ingest for this session.",
                stacklevel=2,
            )
            continue

        for ch in channel_names:
            rows.append(
                _build_stream_row(
                    session_id=session_id,
                    stream_name=ch,
                    sample_rate_hz=fs,
                    alignment_id=alignment_id,
                )
            )

    if rows:
        new_df = pd.DataFrame(rows, columns=_STREAMS_COLS).astype(
            {
                "n_channels": "Int64",
                "sample_rate_hz": "float64",
            }
        )
    else:
        new_df = _empty_streams()

    tables_dir = root / "tables"
    tables_dir.mkdir(parents=True, exist_ok=True)
    streams_path = tables_dir / "streams.parquet"

    full = _append_dedup(streams_path, new_df, pk="stream_id")
    full = conform_to_schema(full, "streams")
    full.to_parquet(streams_path, index=False)

    return new_df


# ---------------------------------------------------------------------------
# Internals
# ---------------------------------------------------------------------------


def _read_fs(doric_path: Path) -> Optional[float]:
    """Read sampling rate from a .doric file. Returns None on failure."""
    # Lazy import so unit tests can monkeypatch load_doric without
    # importing the photometry stack at collection time.
    from photometry_analysis.io.doric import load_doric

    try:
        doric = load_doric(doric_path)
    except (FileNotFoundError, KeyError) as exc:
        warnings.warn(
            f"load_doric failed for {doric_path.name}: {exc}",
            stacklevel=2,
        )
        return None
    return float(doric["metadata"]["fs"])


def _build_stream_row(
    *,
    session_id: str,
    stream_name: str,
    sample_rate_hz: float,
    alignment_id: str,
) -> dict:
    stream_id = f"{session_id}__S_{stream_name}"
    return {
        "stream_id": stream_id,
        "session_id": session_id,
        "stream_name": stream_name,
        "modality": "photometry",
        "sampling_kind": "dense_uniform",
        "n_channels": 1,
        "sample_rate_hz": sample_rate_hz,
        "units": _PHOTOMETRY_UNITS,
        "alignment_id": alignment_id,
        "backend_path": f"streams/{stream_id}",
        "quality_status": "ok",
        "notes": None,
    }


def _empty_streams() -> pd.DataFrame:
    return pd.DataFrame(columns=_STREAMS_COLS).astype(
        {
            "stream_id": "object",
            "session_id": "object",
            "stream_name": "object",
            "modality": "object",
            "sampling_kind": "object",
            "n_channels": "Int64",
            "sample_rate_hz": "float64",
            "units": "object",
            "alignment_id": "object",
            "backend_path": "object",
            "quality_status": "object",
            "notes": "object",
        }
    )


def _append_dedup(path: Path, new_df: pd.DataFrame, pk: str) -> pd.DataFrame:
    if not path.is_file():
        return new_df
    existing = pd.read_parquet(path)
    if new_df.empty:
        return existing
    if existing.empty:
        return new_df
    mask = existing[pk].isin(set(new_df[pk]))
    kept = existing[~mask]
    return pd.concat([kept, new_df], ignore_index=True)


def _git_short_sha(project_root: Path) -> Optional[str]:
    try:
        out = subprocess.run(
            ["git", "-C", str(project_root), "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
        return out.stdout.strip() or None
    except (subprocess.SubprocessError, FileNotFoundError):
        return None
