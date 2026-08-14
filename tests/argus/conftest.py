"""Shared fixtures for the ``argus`` test suite (Phase 1).

The ``dataset_root`` fixture lays out a hand-crafted dataset directory
under a pytest ``tmp_path`` so tests can exercise ``Dataset(root)`` and
``read_table(...)`` without touching real lab data.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pandas as pd
import pytest


@pytest.fixture
def animals_df() -> pd.DataFrame:
    """Toy ``animals.parquet`` content valid against ``AnimalsSchema``."""
    return pd.DataFrame(
        {
            "animal_id": ["P3316", "P3317", "P3318"],
            "group_id": ["test_exp/clon", "test_exp/clon", "test_exp/ctrl"],
            "species": ["rat", "rat", "rat"],
            "sex": ["male", "male", "male"],
            "date_of_birth": ["2023-06-01", "2023-06-01", "2023-06-15"],
            "age_at_start_days": [180.0, 180.0, 165.0],
            "weight_at_start_g": [320.0, 315.0, 305.0],
            "genotype": [None, None, None],
            "surgery_date": [None, None, None],
            "notes": [None, None, None],
        }
    )


@pytest.fixture
def dataset_root(tmp_path: Path, animals_df: pd.DataFrame) -> Path:
    """A complete on-disk dataset root with ``tables/animals.parquet``."""
    tables = tmp_path / "tables"
    tables.mkdir()
    animals_df.to_parquet(tables / "animals.parquet", index=False)
    return tmp_path


@pytest.fixture(autouse=True)
def _reset_feature_registry():
    """Reset the Phase 6 in-memory feature registry between tests.

    ``argus.features._REGISTRY`` is module-level mutable state. Without a
    reset between tests, a feature registered in an earlier test (e.g.
    ``WIN_STAY_REGISTRY_RECORD`` via ``compute_win_stay``) leaks into
    later tests, potentially masking missing-registration bugs. Running
    in conftest.py ensures every argus-suite test starts with an empty
    registry regardless of file order.
    """
    from argus.features import clear_registry

    clear_registry()
    yield
    clear_registry()


# ---------------------------------------------------------------------------
# Hermeticity: never let a argus test read or write the real data root
# ---------------------------------------------------------------------------
#
# Several argus test modules point at the real materialized data root via a
# module-level ``DATA_ROOT = PROJECT_ROOT / "data"``. Some of them only READ it
# (selection / grouping / aggregate fixtures), but others WRITE it: the
# ``test_integration_*`` ingest tests call ``ingest_*`` (``_append_dedup`` ->
# ``to_parquet``), and the trials-view tests call ``build_trials_view`` /
# ``rebuild_view`` (which rewrite ``views/trials.parquet`` and bump
# ``dataset_manifest.json``'s ``last_built_at``). Under ``pytest-randomly``'s
# shuffled order a writer can run before a reader and the reader then sees
# mutated data (e.g. ``StaleViewError`` from a rewritten source table) — and
# even when it doesn't fail, the suite leaves the real ``data/`` root mutated.
#
# Fix: redirect each such module's ``DATA_ROOT`` to a per-module isolated copy.
# Derived layers (``tables``/``views``/``draft_artifacts``) are real COPIES so
# writers overwrite throwaway files; raw inputs are symlinks (never written).
# The real ``data/`` root is never touched.

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_REAL_DATA = _PROJECT_ROOT / "data"
_COPY_SUBDIRS = ("tables", "views", "draft_artifacts")          # writable -> copy
_LINK_SUBDIRS = ("raw", "photometry_sessions", "session_store")  # read-only -> symlink


@pytest.fixture(scope="module")
def _isolated_data_root(tmp_path_factory) -> Path | None:
    """A throwaway copy of the real data root, one per test module."""
    if not (_REAL_DATA / "tables").is_dir():
        return None  # not materialized; DATA_ROOT-gated tests skip anyway
    dest = tmp_path_factory.mktemp("iso_data_root")
    for sub in _COPY_SUBDIRS:
        src = _REAL_DATA / sub
        if src.is_dir():
            shutil.copytree(src, dest / sub)
    for sub in _LINK_SUBDIRS:
        src = _REAL_DATA / sub
        if src.exists():
            (dest / sub).symlink_to(src)
    return dest


@pytest.fixture(scope="module", autouse=True)
def _isolate_real_data_root(request, _isolated_data_root):
    """Redirect a module's ``DATA_ROOT`` to its isolated copy so no argus test
    reads or writes the real ``data/`` root.

    MODULE-scoped + autouse so it runs *before* the module's own module-scoped
    fixtures (e.g. ``trials_view``, which calls ``build_trials_view`` on
    ``DATA_ROOT`` at module-setup time); a function-scoped redirect would run
    after those and miss them. The patch covers the whole module, so
    module-scoped fixtures, function-scoped fixtures, and test bodies all read
    the redirected value. No-op for modules that don't define ``DATA_ROOT`` as
    the real root (they already build into their own ``tmp_path``).
    """
    mod = request.module
    real = getattr(mod, "DATA_ROOT", None)
    if (
        real is None
        or _isolated_data_root is None
        or Path(real).resolve() != _REAL_DATA.resolve()
    ):
        yield
        return
    original = mod.DATA_ROOT
    mod.DATA_ROOT = _isolated_data_root
    try:
        yield
    finally:
        mod.DATA_ROOT = original
