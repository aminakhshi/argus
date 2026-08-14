"""Tests for ``build_dataset`` — the canonical-dataset build orchestrator.

# SPEC: MIGRATION_PLAN_v0.35 §Stage A line 383 — "trial view rebuilds
#       deterministically from intervals/events/features" (the acceptance gate).
# SPEC: DATA_ARCHITECTURE_v0.35 §"Recommended pipeline" lines 52-62 (ordering).
# SPEC: DATA_ARCHITECTURE_v0.35 §ingest_runs line 971 — "one row per build action".

These build a real dataset from the committed catalogs + raw inputs into a
tmp root, so they skip when the (gitignored) data root is absent.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from argus.ingest import build_dataset, discover_catalogs
from argus.schemas import get_schema
from argus.tables import read_table

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CATALOGS_DIR = PROJECT_ROOT / "catalogs"
CLON = CATALOGS_DIR / "clonidine_pilot.yaml"


def _have_behavioral_inputs() -> bool:
    return CLON.is_file() and (PROJECT_ROOT / "data" / "raw" / "clonidine_pilot").is_dir()


pytestmark = pytest.mark.skipif(
    not _have_behavioral_inputs(),
    reason="clonidine raw inputs not present (gitignored data root absent)",
)


def _mk_data_root(base: Path) -> Path:
    """A tmp data root with the repo's raw + session extracts symlinked in.

    ADR-043: raw resolves under the data root, so the build needs ``raw/`` (and
    the legacy ``photometry_sessions/``) under this tmp root. Symlinks avoid
    copying the heavy ``.doric`` files.
    """
    root = base / "data"
    root.mkdir(parents=True, exist_ok=True)
    (root / "raw").symlink_to(PROJECT_ROOT / "data" / "raw")
    (root / "photometry_sessions").symlink_to(PROJECT_ROOT / "data" / "photometry_sessions")
    return root


@pytest.fixture(scope="module")
def full_built_root(tmp_path_factory) -> Path:
    """Build the full dataset (all catalogs) once, into a tmp root."""
    root = _mk_data_root(tmp_path_factory.mktemp("build_full"))
    build_dataset(
        root,
        catalogs=discover_catalogs(CATALOGS_DIR),
        project_root=PROJECT_ROOT,
        clean=True,
    )
    return root


_CORE_TABLES = [
    "groups", "animals", "sessions", "tasks", "interventions", "session_subjects",
    "raw_files", "ingest_runs", "session_source_files",
    "intervals", "events", "entity_relations", "source_record_map",
    "task_schemas", "entity_flags", "flag_policies",
]


class TestFullBuild:
    def test_produces_core_tables_and_trials_view(self, full_built_root):
        for name in _CORE_TABLES:
            assert (full_built_root / "tables" / f"{name}.parquet").is_file(), name
        assert (full_built_root / "views" / "trials.parquet").is_file()

    def test_final_validation_is_clean(self, full_built_root):
        # build_dataset runs validate_canonical_tables(raise_on_error=True), so a
        # clean build is implied; assert explicitly on a re-validation.
        from argus.validation import validate_canonical_tables

        report = validate_canonical_tables(full_built_root)
        assert report.ok, report.errors

    def test_every_written_table_passes_its_schema(self, full_built_root):
        # The conformance guarantee: every table — including empty ones —
        # round-trips through its pandera schema.
        for p in (full_built_root / "tables").glob("*.parquet"):
            model = get_schema(p.stem)
            if model is None:
                continue
            model.validate(pd.read_parquet(p))

    def test_per_step_ingest_runs_recorded(self, full_built_root):
        # SPEC: DATA_ARCHITECTURE line 971 — one row per build action.
        ir = read_table(full_built_root, "ingest_runs")
        ops = set(ir.loc[ir["operator"] == "build_dataset", "ingest_function"])
        assert {
            "ingest_catalog",
            "ingest_annotations",
            "ingest_events",
            "ingest_entity_relations",
            "rebuild_view:trials",
        } <= ops
        assert (ir["status"] == "success").all()


class TestDeterministicRebuild:
    def test_trials_view_rebuilds_deterministically(self, tmp_path):
        # SPEC: MIGRATION_PLAN_v0.35 line 383 — the Stage-A acceptance gate.
        root_a = _mk_data_root(tmp_path / "a")
        root_b = _mk_data_root(tmp_path / "b")
        build_dataset(root_a, catalogs=[CLON], project_root=PROJECT_ROOT, clean=True)
        build_dataset(root_b, catalogs=[CLON], project_root=PROJECT_ROOT, clean=True)
        va = (
            pd.read_parquet(root_a / "views" / "trials.parquet")
            .sort_values("trial_id")
            .reset_index(drop=True)
        )
        vb = (
            pd.read_parquet(root_b / "views" / "trials.parquet")
            .sort_values("trial_id")
            .reset_index(drop=True)
        )
        pd.testing.assert_frame_equal(va, vb)


class TestCleanScope:
    def test_clean_clears_only_derived_layer(self, tmp_path):
        # clean=True must never touch raw/ or the session store.
        root = _mk_data_root(tmp_path)  # raw symlinked under the data root
        (root / "session_store").mkdir(parents=True, exist_ok=True)
        (root / "session_store" / "sentinel.txt").write_text("keep me")
        # a stale derived file that SHOULD be cleared
        (root / "tables").mkdir(parents=True, exist_ok=True)
        (root / "tables" / "stale.parquet").write_text("stale")

        build_dataset(root, catalogs=[CLON], project_root=PROJECT_ROOT, clean=True)

        assert (root / "raw").is_symlink()  # raw untouched
        assert (root / "session_store" / "sentinel.txt").read_text() == "keep me"
        assert not (root / "tables" / "stale.parquet").exists()  # derived layer wiped
