"""Provenance helpers for ``AnalysisRunHandle`` (Phase 6).

# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"AnalysisRunHandle" lines 218-230
# SPEC: DATA_ARCHITECTURE_v0.35.md §"analysis_runs.parquet" line 619
#       (input_hash = "Hash of source IDs + feature versions + flag policy + schema versions")
# SPEC: ROADMAP §5 Phase 6 line 303 ("AnalysisRun captures git commit + dirty flag + package versions")

Three classes of work live here:

1. **Environment capture** — :func:`capture_environment` returns the git
   commit, dirty flag, ``argus`` package version, and Python version that
   :class:`argus.runs.AnalysisRunHandle.finish` writes into
   ``analysis_runs.code_version`` and related fields.
2. **Hashing** — :func:`hash_input_ids` and :func:`hash_parameters` produce
   deterministic SHA-256 digests over canonicalized inputs so the same
   call always yields the same digest.
3. **Composite ``input_hash``** — :func:`compute_input_hash` combines
   source-ID, feature-version, flag-policy, and schema-version digests
   into the single ``analysis_runs.input_hash`` value the spec requires.

This module deliberately stays pure (no I/O beyond reading git state and
Python's own metadata). Disk writes live in :mod:`argus.runs`.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from collections.abc import Iterable, Mapping
from typing import Any

__all__ = [
    "capture_environment",
    "hash_input_ids",
    "hash_parameters",
    "compute_input_hash",
]


# ---------------------------------------------------------------------------
# Environment capture
# ---------------------------------------------------------------------------


def capture_environment(repo_root: str | None = None) -> dict[str, Any]:
    """Capture git commit, dirty flag, package version, and Python version.

    Required by ROADMAP §5 Phase 6 test #5 (line 303): "AnalysisRun
    captures git commit + dirty flag + package versions."

    Parameters
    ----------
    repo_root
        Optional path to the git repository root. When ``None``, git
        commands run in the current working directory (which is the
        project root in normal ARGUS workflows).

    Returns
    -------
    dict
        Four keys: ``git_commit`` (str, empty if not a git repo),
        ``git_dirty`` (bool), ``argus_version`` (str), ``python_version``
        (str, e.g. ``"3.13.9"``).
    """
    return {
        "git_commit": _git_commit(repo_root),
        "git_dirty": _git_dirty(repo_root),
        "argus_version": _argus_version(),
        "python_version": _python_version(),
    }


def _git_commit(repo_root: str | None) -> str:
    """Return the current git HEAD commit hash, or empty string on failure."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode == 0:
            return result.stdout.strip()
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
    return ""


def _git_dirty(repo_root: str | None) -> bool:
    """Return True if the working tree has uncommitted changes."""
    try:
        result = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode == 0:
            return bool(result.stdout.strip())
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
    return False


def _argus_version() -> str:
    """Return the installed ``argus`` package version, or ``'unknown'``."""
    try:
        from importlib.metadata import PackageNotFoundError, version

        try:
            return version("argus")
        except PackageNotFoundError:
            return "unknown"
    except ImportError:
        return "unknown"


def _python_version() -> str:
    """Return Python version as ``'major.minor.micro'``."""
    return f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"


# ---------------------------------------------------------------------------
# Hashing
# ---------------------------------------------------------------------------


def hash_input_ids(entity_kind: str, entity_ids: Iterable[str]) -> str:
    """Deterministic SHA-256 over (entity_kind, sorted entity_ids).

    IDs are sorted before hashing so input order doesn't affect the digest.
    The digest is prefixed with ``"sha256:"`` to match the convention used
    elsewhere in DATA_ARCHITECTURE for stored hashes.
    """
    sorted_ids = sorted(entity_ids)
    blob = json.dumps(
        {"entity_kind": entity_kind, "entity_ids": sorted_ids},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(blob).hexdigest()


def hash_parameters(params: Mapping[str, Any]) -> str:
    """Deterministic SHA-256 over a parameters mapping.

    Uses canonical JSON (sorted keys, compact separators) so logically
    equal parameter sets produce identical digests regardless of dict
    insertion order.
    """
    blob = json.dumps(dict(params), sort_keys=True, separators=(",", ":"), default=str).encode(
        "utf-8"
    )
    return "sha256:" + hashlib.sha256(blob).hexdigest()


def compute_input_hash(
    *,
    source_ids: Mapping[str, Iterable[str]],
    feature_versions: Mapping[str, str],
    flag_policy_id: str,
    schema_versions: Mapping[str, str],
) -> str:
    """Composite ``analysis_runs.input_hash`` per DATA_ARCHITECTURE:619.

    Parameters
    ----------
    source_ids
        Map of ``entity_kind`` -> iterable of entity IDs the run consumed.
    feature_versions
        Map of ``feature_name`` -> resolved ``feature_version`` used.
    flag_policy_id
        The ``policy_id`` (e.g. ``'default_view_v1'``) under which entities
        were filtered.
    schema_versions
        Map of ``table_name`` -> ``schema_version`` for every canonical
        table the run read from.

    Returns
    -------
    str
        ``'sha256:<hex>'`` digest stable under any input-order shuffling.
    """
    # Canonicalize each component first so the composite is order-stable.
    canonical_source_ids = {kind: sorted(ids) for kind, ids in source_ids.items()}
    blob = json.dumps(
        {
            "source_ids": canonical_source_ids,
            "feature_versions": dict(feature_versions),
            "flag_policy_id": flag_policy_id,
            "schema_versions": dict(schema_versions),
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(blob).hexdigest()
