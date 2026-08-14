"""Tests for ``argus.validation.validate_canonical_tables``.

Covers:

- The happy path on a fresh ingest of clonidine_pilot.
- Each of the typed failure modes raised by ``raise_on_error=True``.
- Integration against the real on-disk dataset root (skipped when the
  data is not present).
"""

from __future__ import annotations

import warnings
from pathlib import Path

import pandas as pd
import pytest

from argus import (
    SchemaValidationError,
    RelationCardinalityError,
    validate_canonical_tables,
)
from argus.ingest.annotations import (
    ingest_annotations,
    ingest_block_intervals,
    ingest_entity_relations,
    ingest_events,
    ingest_source_record_map,
)
from argus.ingest.metadata import ingest_catalog
from argus.ingest.raw_files import ingest_raw_files
from argus.ingest.task_schema import compile_task_schemas


PROJECT_ROOT = Path(__file__).parent.parent.parent
CLON_CATALOG = PROJECT_ROOT / "catalogs" / "clonidine_pilot.yaml"
DATA_ROOT = PROJECT_ROOT / "data"
TASK_SCHEMAS = PROJECT_ROOT / "catalogs" / "task_schemas"
CLON_DATA = DATA_ROOT / "raw" / "clonidine_pilot"

_REAL_DATA = pytest.mark.skipif(
    not CLON_DATA.is_dir() or not CLON_CATALOG.is_file(),
    reason="real lab data not present",
)


@pytest.fixture(scope="module")
def fresh_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Ingest clonidine_pilot from scratch into a temporary root."""
    if not CLON_DATA.is_dir():
        pytest.skip("real clonidine data not present")
    root = tmp_path_factory.mktemp("validate_root") / "data"
    root.mkdir(parents=True)
    (root / "raw").symlink_to(PROJECT_ROOT / "data" / "raw")  # ADR-043: raw under data root
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        ingest_catalog(CLON_CATALOG, root, project_root=PROJECT_ROOT)
        ingest_raw_files(CLON_CATALOG, root, project_root=PROJECT_ROOT)
        compile_task_schemas(TASK_SCHEMAS, root)
        ingest_annotations(CLON_CATALOG, root, project_root=PROJECT_ROOT)
        ingest_block_intervals(CLON_CATALOG, root, project_root=PROJECT_ROOT)
        ingest_events(CLON_CATALOG, root, project_root=PROJECT_ROOT)
        ingest_entity_relations(CLON_CATALOG, root, project_root=PROJECT_ROOT)
        ingest_source_record_map(CLON_CATALOG, root, project_root=PROJECT_ROOT)
    return root


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


@_REAL_DATA
def test_fresh_ingest_validates_clean(fresh_root: Path):
    report = validate_canonical_tables(fresh_root)
    assert report.ok, (
        f"Expected clean validation, got {len(report.errors)} errors:\n"
        + "\n".join(f"  - {e['check']} ({e['table']}): {e['detail']}" for e in report.errors[:5])
    )
    assert not report.errors


@_REAL_DATA
def test_report_has_counts(fresh_root: Path):
    report = validate_canonical_tables(fresh_root)
    # 30 clonidine sessions post-ADR-026 (P3319 same-day double merged).
    assert report.counts["sessions"] == 30
    assert report.counts["task_schemas"] >= 1
    assert report.counts["intervals"] > 0
    assert report.counts["events"] > 0
    assert report.counts["source_record_map"] > 0


# ---------------------------------------------------------------------------
# Failure modes — synthetic mutations
# ---------------------------------------------------------------------------


@_REAL_DATA
def test_detects_duplicate_primary_key(fresh_root: Path, tmp_path: Path):
    # Copy the tables, then duplicate a session_id row.
    bad = tmp_path / "bad" / "tables"
    bad.mkdir(parents=True)
    for p in (fresh_root / "tables").iterdir():
        if p.suffix == ".parquet":
            (bad / p.name).write_bytes(p.read_bytes())

    sessions = pd.read_parquet(bad / "sessions.parquet")
    dup_row = sessions.iloc[[0]].copy()
    pd.concat([sessions, dup_row], ignore_index=True).to_parquet(
        bad / "sessions.parquet", index=False
    )
    report = validate_canonical_tables(bad.parent)
    assert not report.ok
    assert any(
        e["check"] == "primary_key_unique" and e["table"] == "sessions"
        for e in report.errors
    )


@_REAL_DATA
def test_detects_orphan_event_relation(fresh_root: Path, tmp_path: Path):
    # Drop one event's child_of relation row.
    bad = tmp_path / "bad" / "tables"
    bad.mkdir(parents=True)
    for p in (fresh_root / "tables").iterdir():
        if p.suffix == ".parquet":
            (bad / p.name).write_bytes(p.read_bytes())

    rels = pd.read_parquet(bad / "entity_relations.parquet")
    ev_rows = rels[
        (rels["source_kind"] == "event") & (rels["relation_type"] == "child_of")
    ]
    drop_id = ev_rows.iloc[0]["relation_id"]
    rels[rels["relation_id"] != drop_id].to_parquet(
        bad / "entity_relations.parquet", index=False
    )

    report = validate_canonical_tables(bad.parent)
    assert not report.ok
    assert any(
        e["check"] == "event_child_of_trial_cardinality"
        for e in report.errors
    )

    # raise_on_error=True should surface RelationCardinalityError specifically.
    with pytest.raises(RelationCardinalityError):
        validate_canonical_tables(bad.parent, raise_on_error=True)


@_REAL_DATA
def test_detects_missing_srm_for_event(fresh_root: Path, tmp_path: Path):
    bad = tmp_path / "bad" / "tables"
    bad.mkdir(parents=True)
    for p in (fresh_root / "tables").iterdir():
        if p.suffix == ".parquet":
            (bad / p.name).write_bytes(p.read_bytes())

    srm = pd.read_parquet(bad / "source_record_map.parquet")
    # Drop the first event's srm row.
    ev_srm = srm[srm["canonical_kind"] == "event"]
    drop_id = ev_srm.iloc[0]["canonical_id"]
    srm[srm["canonical_id"] != drop_id].to_parquet(
        bad / "source_record_map.parquet", index=False
    )

    report = validate_canonical_tables(bad.parent)
    assert not report.ok
    assert any(e["check"] == "srm_event_coverage" for e in report.errors)


@_REAL_DATA
def test_detects_unregistered_raw_file_in_srm(fresh_root: Path, tmp_path: Path):
    bad = tmp_path / "bad" / "tables"
    bad.mkdir(parents=True)
    for p in (fresh_root / "tables").iterdir():
        if p.suffix == ".parquet":
            (bad / p.name).write_bytes(p.read_bytes())

    srm = pd.read_parquet(bad / "source_record_map.parquet")
    srm.loc[srm.index[0], "raw_file_id"] = "RF_FAKE_DOES_NOT_EXIST"
    srm.to_parquet(bad / "source_record_map.parquet", index=False)

    report = validate_canonical_tables(bad.parent)
    assert not report.ok
    assert any(e["check"] == "srm_raw_file_id_registered" for e in report.errors)


def test_missing_tables_dir_returns_error(tmp_path: Path):
    report = validate_canonical_tables(tmp_path)
    assert not report.ok
    assert report.errors[0]["check"] == "layout"


def test_raise_on_error_for_missing_layout(tmp_path: Path):
    with pytest.raises(SchemaValidationError):
        validate_canonical_tables(tmp_path, raise_on_error=True)
