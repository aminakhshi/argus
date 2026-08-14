"""Raw-file registry — content-hash every raw data file and link to sessions.

:func:`ingest_raw_files` walks the raw data directories declared in a
catalog YAML, SHA-256 hashes every file, and appends (with deduplication)
to three provenance tables:

- ``raw_files.parquet``            — one row per file, spec-aligned columns
- ``ingest_runs.parquet``          — one row per call (ingest_run_id PK)
- ``session_source_files.parquet`` — file → session links + ingest_run_id

Column layout follows ``DATA_ARCHITECTURE_v0.35.md`` §"raw_files.parquet"
and §"session_source_files.parquet" (ADR-008).

Call :func:`~argus.ingest.metadata.ingest_catalog` first so that
``<root>/tables/sessions.parquet`` exists before calling this function.

Usage::

    from argus.ingest.raw_files import ingest_raw_files
    tables = ingest_raw_files("catalogs/clonidine_pilot.yaml", "data")
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import warnings
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import pandas as pd
import yaml

from argus.ingest._paths import data_subpath
from argus.ingest.metadata import parse_session_stem
from argus.schemas import conform_to_schema

__all__ = ["ingest_raw_files"]

# Coarse modality vocabulary — spec §raw_files.parquet.
_EXT_MODALITY: dict[str, str] = {
    ".csv": "behavior",
    ".mat": "behavior",
    ".h5": "photometry",
    ".doric": "photometry",
    ".mp4": "video",
    ".avi": "video",
    ".json": "metadata",
}

# Spec-aligned role vocabulary for session_source_files §"role".
_MODALITY_TO_ROLE: dict[str, str] = {
    "behavior": "primary_behavior",
    "photometry": "photometry",
    "video": "video",
    "metadata": "metadata",
    "unknown": "metadata",
}

# Fine-grained file_kind — lab-specific refinement stored alongside modality.
_KIND_MAP: dict[str, dict[str, str]] = {
    "behavioral": {".csv": "behavioral_csv", ".mat": "behavioral_mat"},
    "photometry": {".h5": "photometry_session", ".doric": "photometry_raw"},
    "photometry_raw": {".doric": "photometry_raw", ".csv": "photometry_csv"},
}

# Behavioral filename time component: P3316_2024_05_13_HH_MM_SS[_rest]
_RE_BEH_TIME = re.compile(
    r"^[A-Z][A-Za-z0-9]*\d+_\d{4}_\d{2}_\d{2}_(\d{2})_(\d{2})_(\d{2})"
)


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def ingest_raw_files(
    yaml_path: str | Path,
    root: str | Path,
    *,
    project_root: Optional[str | Path] = None,
) -> dict[str, pd.DataFrame]:
    """Walk raw data directories, hash every file, and append provenance tables.

    Parameters
    ----------
    yaml_path
        Path to the experiment YAML catalog.
    root
        Dataset root — same *root* passed to ``ingest_catalog``.  Reads
        ``<root>/tables/sessions.parquet``; appends to ``raw_files``,
        ``ingest_runs``, and ``session_source_files``.
    project_root
        Project root (parent of ``catalogs/``).  Defaults to
        ``yaml_path.parent.parent``.

    Returns
    -------
    dict[str, pd.DataFrame]
        New rows added in this call.
    """
    yaml_path = Path(yaml_path)
    root = Path(root)
    if project_root is None:
        project_root = yaml_path.parent.parent
    project_root = Path(project_root)

    with open(yaml_path) as fh:
        catalog: dict = yaml.safe_load(fh)

    tables_dir = root / "tables"
    tables_dir.mkdir(parents=True, exist_ok=True)

    now_iso = datetime.now(timezone.utc).isoformat()
    ingest_run_id = f"INGEST_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')}"
    code_commit = _git_commit(project_root)

    # ------------------------------------------------------------------
    # 1. Walk data directories and hash every file
    # ------------------------------------------------------------------
    dir_specs = _data_dirs(catalog, root)
    raw_file_rows: list[dict] = []
    seen_ids: set[str] = set()

    for dir_path, dir_kind in dir_specs:
        if not dir_path.is_dir():
            warnings.warn(
                f"Declared data directory does not exist: {dir_path} "
                f"(kind={dir_kind!r}). No raw files will be registered from it "
                f"— check the catalog's data.path / data.source_path.",
                stacklevel=2,
            )
            continue
        src_system = _source_system(catalog, dir_kind)
        for f in sorted(dir_path.rglob("*")):
            if not f.is_file():
                continue
            if f.name.startswith("."):  # skip OS artifacts (.DS_Store, .gitkeep, etc.)
                continue
            sha256 = _sha256(f)
            rf_id = f"RF_{sha256[:16]}"
            if rf_id in seen_ids:
                continue
            seen_ids.add(rf_id)
            stat = f.stat()

            parsed = parse_session_stem(f.stem)
            animal_id_claimed = parsed[0] if parsed else None
            session_date_claimed = parsed[1] if parsed else None
            rec_time = _parse_recording_time(f.stem)

            raw_file_rows.append(
                {
                    "raw_file_id": rf_id,
                    "animal_id_claimed": animal_id_claimed,
                    "session_date_claimed": session_date_claimed,
                    "recording_start_time_claimed": rec_time,
                    "modality": _EXT_MODALITY.get(f.suffix.lower(), "unknown"),
                    "file_kind": _file_kind(f, dir_kind),
                    "source_system": src_system,
                    "original_filename": f.name,
                    "original_path": str(f.relative_to(root)),
                    "file_size_bytes": int(stat.st_size),
                    "file_mtime": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
                    "content_hash_sha256": sha256,
                    "discovered_at": now_iso,
                    "registered_by": "argus-ingest",
                    "status": "registered",
                    "notes": None,
                }
            )

    if not raw_file_rows:
        warnings.warn(
            f"ingest_raw_files: no raw files discovered for catalog "
            f"'{catalog.get('id', yaml_path.stem)}' under "
            f"{[str(d) for d, _ in dir_specs]}. Check the catalog's "
            "`data.path` / `data.source_path` and that raw files are placed under "
            "data/raw/<experiment_id>/. This experiment will build an empty dataset.",
            stacklevel=2,
        )

    if not raw_file_rows:
        warnings.warn(
            f"No raw files were discovered for catalog {catalog.get('id')!r} "
            f"under {[str(d) for d, _ in dir_specs]}. The build will produce "
            f"empty canonical tables — check the catalog's data path and that "
            f"the raw files are present.",
            stacklevel=2,
        )
    raw_files_df = pd.DataFrame(raw_file_rows)

    # ------------------------------------------------------------------
    # 2. Load sessions → build file–session links
    # ------------------------------------------------------------------
    sessions_path = tables_dir / "sessions.parquet"
    if sessions_path.is_file():
        sessions_df = pd.read_parquet(sessions_path)
    else:
        sessions_df = pd.DataFrame(
            columns=["session_id", "primary_animal_id", "date", "recording_start_time"]
        )

    # Index sessions by (animal, date) → list of (recording_start_time, session_id)
    # so a raw file with a known recording_start_time can bind to the
    # correct session when a same-day double acquisition has been split
    # into distinct session_ids (ADR-016).
    session_index: dict[tuple[str, str], list[tuple[Optional[str], str]]] = {}
    for _, srow in sessions_df.iterrows():
        animal_id = srow.get("primary_animal_id")
        date_str = srow.get("date")
        if pd.isna(animal_id) or pd.isna(date_str):
            continue
        rec_time = srow.get("recording_start_time")
        rec_time = None if pd.isna(rec_time) else rec_time
        session_index.setdefault((animal_id, date_str), []).append(
            (rec_time, srow["session_id"])
        )

    def _resolve_session(
        animal_id: str, date_str: str, file_rec_time: Optional[str]
    ) -> Optional[str]:
        candidates = session_index.get((animal_id, date_str))
        if not candidates:
            return None
        if len(candidates) == 1:
            return candidates[0][1]
        # Multiple sessions on same day — bind by exact recording_start_time match.
        if file_rec_time is not None:
            for t, sid in candidates:
                if t == file_rec_time:
                    return sid
        # No clean match; fall back to the earliest session and warn
        # (this should not happen with current ingest discovery).
        warnings.warn(
            f"ingest_raw_files: same-day sessions for ({animal_id}, {date_str}) "
            f"could not be matched by recording_start_time ({file_rec_time!r}); "
            "binding to the earliest session. Verify the file->session link for "
            "this same-day double acquisition (ADR-016).",
            stacklevel=2,
        )
        return sorted(candidates, key=lambda p: (p[0] or ""))[0][1]

    ssf_rows: list[dict] = []
    for row in raw_file_rows:
        animal_id = row["animal_id_claimed"]
        date_str = row["session_date_claimed"]
        if animal_id is None or date_str is None:
            continue
        session_id = _resolve_session(
            animal_id, date_str, row["recording_start_time_claimed"]
        )
        if session_id is None:
            continue
        ssf_rows.append(
            {
                "session_id": session_id,
                "raw_file_id": row["raw_file_id"],
                "role": _MODALITY_TO_ROLE.get(row["modality"], "metadata"),
                "ingest_run_id": ingest_run_id,
                "time_offset_to_session_s": None,
                # Spec separates `confidence` (how-sure) from `link_method` (how-we-linked).
                # filename-based linking is *inferred*, not directly confirmed.
                "confidence": "inferred",
                "link_method": "filename_match",
                "created_at": now_iso,
            }
        )

    session_source_df = pd.DataFrame(ssf_rows)
    if not session_source_df.empty:
        session_source_df["time_offset_to_session_s"] = session_source_df[
            "time_offset_to_session_s"
        ].astype(float)

    # ------------------------------------------------------------------
    # 3. Record this ingest run
    # ------------------------------------------------------------------
    parameters = {
        "catalog": str(yaml_path),
        "directories_scanned": [
            str(d.relative_to(root))
            for d, _ in dir_specs
            if d.is_dir()
        ],
    }
    ingest_runs_df = pd.DataFrame(
        [
            {
                "ingest_run_id": ingest_run_id,
                "source_catalog": str(yaml_path),
                "started_at": now_iso,
                "finished_at": now_iso,
                "argus_version": "argus-0.35-phase-2",
                "code_commit": code_commit,
                "ingest_function": "ingest_raw_files",
                "parameters_json": json.dumps(parameters),
                "operator": "automated",
                "status": "success",
                "files_registered": len(raw_file_rows),
                "sessions_linked": len({r["session_id"] for r in ssf_rows}),
                "notes": None,
            }
        ]
    )

    # ------------------------------------------------------------------
    # 4. Append with deduplication
    # ------------------------------------------------------------------
    new_tables: dict[str, pd.DataFrame] = {
        "raw_files": raw_files_df,
        "ingest_runs": ingest_runs_df,
        "session_source_files": session_source_df,
    }
    _PKS = {
        "raw_files": "raw_file_id",
        "ingest_runs": "ingest_run_id",
        "session_source_files": ["session_id", "raw_file_id"],
    }
    table_hashes: dict[str, str] = {}
    for name, df in new_tables.items():
        path = tables_dir / f"{name}.parquet"
        pk = _PKS[name]
        df = _append_dedup(path, df, pk)
        if len(df):
            df = conform_to_schema(df, name)
            df.to_parquet(path, index=False)
            table_hashes[name] = _sha256(path)

    # Update the manifest with provenance-table hashes.
    _update_provenance_hashes(root, table_hashes)

    return new_tables


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _data_dirs(catalog: dict, data_root: Path) -> list[tuple[Path, str]]:
    # Catalog data-paths resolve under the data root per the spec File layout
    # (raw at <data_root>/raw/{experiment_id}); see argus.ingest._paths (ADR-043).
    data_block = catalog.get("data", {})
    mapping = [
        ("path", "behavioral"),
        ("sessions_path", "photometry"),
        ("source_path", "photometry_raw"),
    ]
    return [
        (data_subpath(data_root, raw), kind)
        for key, kind in mapping
        if (raw := data_block.get(key))
    ]


def _file_kind(path: Path, dir_kind: str) -> str:
    return _KIND_MAP.get(dir_kind, {}).get(path.suffix.lower(), "unknown")


def _source_system(catalog: dict, dir_kind: str) -> Optional[str]:
    """Return the acquisition system name for this directory type."""
    if dir_kind in ("photometry", "photometry_raw"):
        return catalog.get("photometry", {}).get("system") or None
    return None


def _parse_recording_time(stem: str) -> Optional[str]:
    """Extract ``HH:MM:SS`` from a behavioral filename stem, or ``None``.

    Behavioral files encode time as ``P3316_2024_05_13_13_55_04``.
    Photometry and other stems return ``None``.
    """
    m = _RE_BEH_TIME.match(stem)
    if m:
        return f"{m.group(1)}:{m.group(2)}:{m.group(3)}"
    return None


def _git_commit(project_root: Path) -> Optional[str]:
    """Return the current HEAD commit hash, or ``None`` if unavailable."""
    try:
        result = subprocess.run(
            ["git", "-C", str(project_root), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode == 0:
            return result.stdout.strip()
    except Exception:
        pass
    return None


def _update_provenance_hashes(root: Path, table_hashes: dict) -> None:
    """Add provenance-table hashes to the dataset manifest."""
    # Manifest sits at the data root (sibling of tables/) per the spec File
    # layout (ADR-011).
    manifest_path = root / "dataset_manifest.json"
    if not manifest_path.is_file() or not table_hashes:
        return
    manifest = json.loads(manifest_path.read_text())
    manifest["table_hashes"].update(table_hashes)
    manifest["last_built_at"] = datetime.now(timezone.utc).isoformat()
    manifest_path.write_text(json.dumps(manifest, indent=2))


def _append_dedup(
    path: Path,
    new_df: pd.DataFrame,
    pk: str | list[str],
) -> pd.DataFrame:
    if not path.is_file():
        return new_df
    existing = pd.read_parquet(path)
    if new_df.empty:
        return existing  # preserve existing data — do not wipe on empty new batch
    if existing.empty:
        return new_df
    if isinstance(pk, str):
        mask = existing[pk].isin(set(new_df[pk]))
    else:
        new_keys = set(zip(*(new_df[c] for c in pk)))
        mask = pd.Series(
            [tuple(r[c] for c in pk) in new_keys for _, r in existing.iterrows()],
            index=existing.index,
        )
    return pd.concat([existing[~mask], new_df], ignore_index=True)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()
