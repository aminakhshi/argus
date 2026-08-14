"""Resolve catalog data-paths and ``raw_files.original_path`` under the data root.

Per the spec File layout (``DATA_ARCHITECTURE_v0.35.md`` §"File layout",
lines 836-883), all data lives under the **data root** (= ``ARGUS_DATA_ROOT``):
raw at ``<data_root>/raw/{experiment_id}``, the session store at
``<data_root>/session_store/…``, tables/views/etc. beside them.

The catalog files themselves and ``catalogs/task_schemas/`` are *recipe*, not
data — they live beside ``data/`` under ``project_root`` and are NOT resolved
here. This module resolves only the *data-path fields* a catalog points at
(``source_path``/``sessions_path``/``path``) and ``original_path`` strings.

Catalog data-paths (``source_path``/``sessions_path``/``path``) are authored
with a leading ``data/`` — the historical project-root-relative form (ADR-009).
Since the data root *is* the ``data`` directory, we strip a leading ``data``
segment and resolve under the data root. ``original_path`` strings are stored
data-root-relative (e.g. ``raw/{experiment_id}/file``) and resolve the same way
(``data_relative`` is idempotent for already-relative paths). ADR-043.
"""

from __future__ import annotations

from pathlib import Path


def data_relative(catalog_path: "str | Path") -> str:
    """Return *catalog_path* relative to the data root (drop a leading ``data``)."""
    parts = Path(catalog_path).parts
    rel = parts[1:] if parts and parts[0] == "data" else parts
    return str(Path(*rel)) if rel else "."


def data_subpath(data_root: "str | Path", catalog_path: "str | Path") -> Path:
    """Resolve a catalog data-path (or an ``original_path``) under *data_root*."""
    return Path(data_root) / data_relative(catalog_path)
