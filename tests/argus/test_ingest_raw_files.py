"""Tests for argus.ingest.raw_files — Phase 2 raw-file registry.

Structure:
  - Unit tests using synthetic tmp_path fixtures (always run, no real data).
  - Integration tests using the real project data directories (skipped when
    data is absent — e.g. fresh clone or CI without lab data).

Expected counts when real data is present (full lab data = .csv + .mat):
  clonidine_pilot:
    raw_files      : 82   (41 .csv + 41 .mat; 41 on a fresh clone — the .mat are
                           gitignored, so expectations below gate on _CLON_HAS_MAT)
    session_source : 60   (5 animals × 6 active dates × 2 formats; 30 csv-only)
    ingest_runs    : 1
  photometry_mp_pilot (counts DERIVED from the files present, not hardcoded —
  P7761's Long .doric + the 861 MB Medium .doric are gitignored/lab-store, so a
  fresh clone has fewer files than the full lab set; see DATA-2):
    raw_files      : every non-dot file under the catalog's data dirs
    session_source : == raw_files (all pilot files parse + link to a session)
    ingest_runs    : 1
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pandas as pd
import pytest

from argus.ingest.metadata import ingest_catalog, parse_session_stem
from argus.ingest.raw_files import ingest_raw_files

# ---------------------------------------------------------------------------
# Project paths
# ---------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).parent.parent.parent
CLON_CATALOG = PROJECT_ROOT / "catalogs" / "clonidine_pilot.yaml"
PHOT_CATALOG = PROJECT_ROOT / "catalogs" / "photometry_mp_pilot.yaml"
CLON_DATA = PROJECT_ROOT / "data" / "raw" / "clonidine_pilot"
PHOT_DATA = PROJECT_ROOT / "data" / "photometry_sessions"

# The behavioral .mat are gitignored (kept in the lab store), so a fresh clone
# has the .csv but not the .mat. The integration-test expectations below derive
# from whether the .mat are actually present, so the suite stays honest on a
# clean clone instead of asserting counts that need lab-only files (DATA-1).
_CLON_HAS_MAT = CLON_DATA.is_dir() and any(CLON_DATA.rglob("*.mat"))

# Photometry raw-file counts likewise depend on which raw files are physically
# present: P7761's Long .doric and the 861 MB Medium .doric live in the lab store
# (gitignored), not git, so a fresh clone has fewer files than the full lab set.
# ingest_raw_files registers every non-dot file under the catalog's data dirs
# (raw_files.py), so we derive the expected count from the files actually on disk
# instead of hardcoding the full-lab total (which made these FAIL, not skip, on a
# clean clone — DATA-2). Assumes the pilot files are content-distinct (true here),
# so a path count matches ingest's content-hash dedup.
_PHOT_RAW_DIR = PROJECT_ROOT / "data" / "raw" / "photometry_mp_pilot"


def _discovered_phot_raw_files() -> list[Path]:
    """Files ingest_raw_files will register: every non-dot file under the
    catalog's two data dirs (raw experiment dir + the legacy session store)."""
    files: list[Path] = []
    for _d in (_PHOT_RAW_DIR, PHOT_DATA):
        if _d.is_dir():
            files += [f for f in _d.rglob("*") if f.is_file() and not f.name.startswith(".")]
    return files


# ---------------------------------------------------------------------------
# Unit tests — parse_session_stem
# ---------------------------------------------------------------------------


class TestParseSessionStem:
    def test_behavioral_pattern(self):
        result = parse_session_stem("P3316_2024_05_13_13_55_04")
        assert result == ("P3316", "2024-05-13")

    def test_photometry_pattern(self):
        result = parse_session_stem("P7763_20260320")
        assert result == ("P7763", "2026-03-20")

    def test_unknown_pattern_returns_none(self):
        assert parse_session_stem("clonidine_pilot_notes") is None
        assert parse_session_stem("README") is None
        assert parse_session_stem("") is None

    def test_behavioral_with_mat_stem(self):
        # stem only (no extension)
        result = parse_session_stem("P3332_2024_05_17_14_12_10")
        assert result == ("P3332", "2024-05-17")


# ---------------------------------------------------------------------------
# Unit tests — synthetic fixture
# ---------------------------------------------------------------------------


@pytest.fixture
def synthetic_root(tmp_path: Path) -> tuple[Path, Path]:
    """Build a minimal synthetic project with 2 sessions and 4 files."""
    project = tmp_path / "project"
    data_dir = project / "data" / "exp01"
    data_dir.mkdir(parents=True)

    # Two animals, two dates, two formats each → 4 files
    files = [
        "P0001_2025_01_10_09_00_00.csv",
        "P0001_2025_01_10_09_00_00.mat",
        "P0002_2025_01_11_10_00_00.csv",
        "P0002_2025_01_11_10_00_00.mat",
    ]
    for fname in files:
        (data_dir / fname).write_bytes(fname.encode())  # deterministic content

    # Minimal catalog YAML
    catalog_dir = project / "catalogs"
    catalog_dir.mkdir()
    catalog_text = """
id: exp01
name: Synthetic experiment
year: 2025
pi: Test
species: rat
sex: male
task: matching_pennies
groups:
  all:
    description: All animals
    animals: [P0001, P0002]
conditions:
  what_varies: Drug
  values:
    drug:
      description: Drug day
      dates: ["2025-01-10"]
    none:
      description: No drug
      dates: ["2025-01-11"]
data:
  path: data/exp01
  format: csv
exclusions:
  animals: []
analysis:
  min_trials_per_session: 80
  max_trial_in_session: 180
  wsls_variant: all
  entropy_window: 4
  trial_bin_size: 20
  time_bin_seconds: 300
  iti:
    lose_switch:
      bin_start_ms: 1
      bin_step_ms: 700
      bin_end_ms: 50000
      poly_order: 1
      min_trials_per_bin: 60
      regression_max_time_ms: 11000
"""
    catalog_path = catalog_dir / "exp01.yaml"
    catalog_path.write_text(catalog_text)

    # ADR-043: the data root IS the data dir; raw resolves under it
    # (data_subpath(root, "data/exp01") -> root/exp01 == the data_dir built above).
    root = project / "data"
    root.mkdir(exist_ok=True)
    return catalog_path, root, project


def test_raw_files_columns(synthetic_root):
    catalog_path, root, project = synthetic_root
    ingest_catalog(catalog_path, root, project_root=project)
    result = ingest_raw_files(catalog_path, root, project_root=project)
    rf = result["raw_files"]
    assert set(rf.columns) >= {
        "raw_file_id", "original_path", "file_kind", "modality",
        "content_hash_sha256", "file_size_bytes", "file_mtime", "discovered_at",
        "animal_id_claimed", "session_date_claimed", "recording_start_time_claimed",
        "original_filename", "source_system", "registered_by", "status",
    }


def test_raw_files_row_count(synthetic_root):
    catalog_path, root, project = synthetic_root
    ingest_catalog(catalog_path, root, project_root=project)
    result = ingest_raw_files(catalog_path, root, project_root=project)
    assert len(result["raw_files"]) == 4


def test_raw_file_id_uniqueness(synthetic_root):
    catalog_path, root, project = synthetic_root
    ingest_catalog(catalog_path, root, project_root=project)
    result = ingest_raw_files(catalog_path, root, project_root=project)
    assert result["raw_files"]["raw_file_id"].is_unique


def test_sha256_determinism(synthetic_root):
    catalog_path, root, project = synthetic_root
    ingest_catalog(catalog_path, root, project_root=project)
    r1 = ingest_raw_files(catalog_path, root, project_root=project)

    # Re-run in a fresh root — same files, same hashes. Raw resolves under the
    # data root (ADR-043), so expose the synthetic exp01 data under root2.
    root2 = project / "data_root2"
    root2.mkdir()
    (root2 / "exp01").symlink_to(project / "data" / "exp01")
    ingest_catalog(catalog_path, root2, project_root=project)
    r2 = ingest_raw_files(catalog_path, root2, project_root=project)

    hashes1 = set(r1["raw_files"]["content_hash_sha256"])
    hashes2 = set(r2["raw_files"]["content_hash_sha256"])
    assert hashes1 == hashes2


def test_session_source_files_fk(synthetic_root):
    catalog_path, root, project = synthetic_root
    ingest_catalog(catalog_path, root, project_root=project)
    result = ingest_raw_files(catalog_path, root, project_root=project)
    valid_sessions = set(pd.read_parquet(root / "tables" / "sessions.parquet")["session_id"])
    valid_rf_ids = set(result["raw_files"]["raw_file_id"])
    ssf = result["session_source_files"]
    assert set(ssf["session_id"]) <= valid_sessions
    assert set(ssf["raw_file_id"]) <= valid_rf_ids


def test_session_source_count(synthetic_root):
    catalog_path, root, project = synthetic_root
    ingest_catalog(catalog_path, root, project_root=project)
    result = ingest_raw_files(catalog_path, root, project_root=project)
    # 2 animals × 1 active date per animal × 2 formats = 4 links
    # (drug date 2025-01-10 for P0001, none date 2025-01-11 for P0002 — both active)
    assert len(result["session_source_files"]) == 4


def test_ingest_runs_has_one_row(synthetic_root):
    catalog_path, root, project = synthetic_root
    ingest_catalog(catalog_path, root, project_root=project)
    result = ingest_raw_files(catalog_path, root, project_root=project)
    assert len(result["ingest_runs"]) == 1
    run = result["ingest_runs"].iloc[0]
    assert "code_commit" in result["ingest_runs"].columns
    assert "parameters_json" in result["ingest_runs"].columns
    assert run["operator"] == "automated"


def test_ingest_runs_files_registered_count(synthetic_root):
    catalog_path, root, project = synthetic_root
    ingest_catalog(catalog_path, root, project_root=project)
    result = ingest_raw_files(catalog_path, root, project_root=project)
    assert result["ingest_runs"]["files_registered"].iloc[0] == 4


def test_parquet_files_written(synthetic_root):
    catalog_path, root, project = synthetic_root
    ingest_catalog(catalog_path, root, project_root=project)
    ingest_raw_files(catalog_path, root, project_root=project)
    for name in ("raw_files", "ingest_runs", "session_source_files"):
        assert (root / "tables" / f"{name}.parquet").is_file()


def test_idempotent_rerun(synthetic_root):
    """Running ingest_raw_files twice on the same root should not duplicate rows."""
    catalog_path, root, project = synthetic_root
    ingest_catalog(catalog_path, root, project_root=project)
    ingest_raw_files(catalog_path, root, project_root=project)
    ingest_raw_files(catalog_path, root, project_root=project)  # second run
    rf = pd.read_parquet(root / "tables" / "raw_files.parquet")
    assert rf["raw_file_id"].is_unique


def test_file_kinds_behavioral(synthetic_root):
    catalog_path, root, project = synthetic_root
    ingest_catalog(catalog_path, root, project_root=project)
    result = ingest_raw_files(catalog_path, root, project_root=project)
    kinds = set(result["raw_files"]["file_kind"])
    assert kinds == {"behavioral_csv", "behavioral_mat"}


def test_session_source_role_vocabulary(synthetic_root):
    catalog_path, root, project = synthetic_root
    ingest_catalog(catalog_path, root, project_root=project)
    result = ingest_raw_files(catalog_path, root, project_root=project)
    valid_roles = {"primary_behavior", "photometry", "video", "metadata", "spikes", "lfp", "sync"}
    actual_roles = set(result["session_source_files"]["role"])
    assert actual_roles <= valid_roles


# ---------------------------------------------------------------------------
# Integration tests — real lab data (skipped when absent)
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def clon_tables(tmp_path_factory):
    if not CLON_CATALOG.is_file() or not CLON_DATA.is_dir():
        pytest.skip("clonidine_pilot data not found")
    root = tmp_path_factory.mktemp("clon_root")
    (root / "raw").symlink_to(PROJECT_ROOT / "data" / "raw")  # ADR-043: raw under data root
    ingest_catalog(CLON_CATALOG, root, project_root=PROJECT_ROOT)
    return ingest_raw_files(CLON_CATALOG, root, project_root=PROJECT_ROOT)


@pytest.fixture(scope="module")
def phot_tables(tmp_path_factory):
    if not PHOT_CATALOG.is_file() or not PHOT_DATA.is_dir():
        pytest.skip("photometry_mp_pilot data not found")
    root = tmp_path_factory.mktemp("phot_root")
    (root / "raw").symlink_to(PROJECT_ROOT / "data" / "raw")  # ADR-043: raw under data root
    (root / "photometry_sessions").symlink_to(PROJECT_ROOT / "data" / "photometry_sessions")
    ingest_catalog(PHOT_CATALOG, root, project_root=PROJECT_ROOT)
    return ingest_raw_files(PHOT_CATALOG, root, project_root=PROJECT_ROOT)


def test_clon_raw_files_count(clon_tables):
    # 41 .csv (+ 41 .mat when the lab store is present). On a fresh clone the
    # .mat are gitignored, so only the .csv are registered.
    assert len(clon_tables["raw_files"]) == (82 if _CLON_HAS_MAT else 41)


def test_clon_raw_file_ids_unique(clon_tables):
    assert clon_tables["raw_files"]["raw_file_id"].is_unique


def test_clon_session_source_count(clon_tables):
    # 5 animals × 6 active dates × 2 file formats = 60 (30 with csv-only on a
    # fresh clone, where the .mat are gitignored).
    assert len(clon_tables["session_source_files"]) == (60 if _CLON_HAS_MAT else 30)


def test_clon_session_source_only_active_dates(clon_tables):
    # Files on excluded dates (05-21, 05-22) and P1111's file must not appear.
    ssf = clon_tables["session_source_files"]
    # session_ids encode animal + session_number; all must be from real animals.
    # Any session_id starting with "P1111" would be wrong.
    assert not any(sid.startswith("P1111") for sid in ssf["session_id"])


def test_clon_both_file_kinds(clon_tables):
    kinds = set(clon_tables["raw_files"]["file_kind"])
    assert "behavioral_csv" in kinds
    # .mat are gitignored — only assert their kind when the lab store is present.
    if _CLON_HAS_MAT:
        assert "behavioral_mat" in kinds


def test_phot_raw_files_count(phot_tables):
    # Derive the expectation from the files actually present so this is honest on
    # a fresh clone (lab-store .doric absent); hardcoding the full-lab total made
    # it FAIL, not skip, on a clean clone (DATA-2).
    assert len(phot_tables["raw_files"]) == len(_discovered_phot_raw_files())


def test_phot_raw_file_ids_unique(phot_tables):
    assert phot_tables["raw_files"]["raw_file_id"].is_unique


def test_phot_session_source_count(phot_tables):
    # Every registered raw file links to a session (all pilot files are
    # canonically named and parse), so the link count tracks the raw-file count
    # whatever the present file set.
    assert len(phot_tables["session_source_files"]) == len(phot_tables["raw_files"])


def test_phot_h5_files_are_photometry_session_kind(phot_tables):
    rf = phot_tables["raw_files"]
    # Only .h5 files from data/photometry_sessions/ should be photometry_session kind
    sessions_h5 = rf[
        rf["original_path"].str.contains("photometry_sessions") &
        rf["original_path"].str.endswith(".h5")
    ]
    assert len(sessions_h5) == len(list(PHOT_DATA.glob("*.h5")))
    assert (sessions_h5["file_kind"] == "photometry_session").all()


def test_phot_ingest_run_recorded(phot_tables):
    assert len(phot_tables["ingest_runs"]) == 1
    assert phot_tables["ingest_runs"]["files_registered"].iloc[0] == len(
        phot_tables["raw_files"]
    )
