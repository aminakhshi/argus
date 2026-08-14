"""Smoke test for ``ingest_clock_alignment`` against real photometry data.

# SPEC: DATA_ARCHITECTURE_v0.35.md §"clock_sources.parquet" lines 290-299
# SPEC: DATA_ARCHITECTURE_v0.35.md §"session_alignment.parquet" lines 301-321

Exercises the real ``photometry_analysis`` loaders against the
``photometry_mp_pilot`` catalog's 4 sessions. Skipped if either the raw
data directory or the canonical prerequisite tables are missing — the
test must remain skippable in CI environments that don't ship the raw
fiber-photometry data.

Writes to a temporary directory, never to ``data/tables/``.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pandas as pd
import pytest

from argus.ingest.clock_alignment import ingest_clock_alignment
from argus.schemas import ClockSourcesSchema, SessionAlignmentSchema
from argus.tables import read_table

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RAW_DATA_DIR = PROJECT_ROOT / "data" / "raw" / "photometry_mp_pilot"
CANONICAL_TABLES = PROJECT_ROOT / "data" / "tables"
CATALOG = PROJECT_ROOT / "catalogs" / "photometry_mp_pilot.yaml"

PREREQ_TABLES = ("sessions", "raw_files", "session_source_files")

# Photometry sessions that ingest = session folders with a present ``.doric``.
# The lab-store ``.doric`` (P7761 Long; the 861 MB Medium) are gitignored, so a
# fresh clone has fewer than the full lab set — derive rather than hardcoding 4
# (DATA-2). Fresh clone => {P7757_S001, P7763_S002}; full lab data => 4.
_N_PHOT_DORIC = len(list(RAW_DATA_DIR.rglob("*.doric")))
_COMMITTED_PHOT_SESSIONS = {"P7757_S001", "P7763_S002"}


@pytest.fixture(scope="module")
def smoke_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Copy prerequisite tables into a tmp project root so the smoke test
    can run without mutating ``data/tables/``."""
    if not RAW_DATA_DIR.is_dir():
        pytest.skip(f"Raw photometry data not present at {RAW_DATA_DIR}")
    for name in PREREQ_TABLES:
        if not (CANONICAL_TABLES / f"{name}.parquet").is_file():
            pytest.skip(f"Canonical {name}.parquet not present (run Phase 2 ingest first)")
    if not CATALOG.is_file():
        pytest.skip(f"Catalog not present at {CATALOG}")

    root = tmp_path_factory.mktemp("smoke_root")
    tables = root / "tables"
    tables.mkdir(parents=True)
    for name in PREREQ_TABLES:
        shutil.copy2(CANONICAL_TABLES / f"{name}.parquet", tables / f"{name}.parquet")
    # ADR-043: raw resolves under the data root.
    (root / "raw").symlink_to(PROJECT_ROOT / "data" / "raw")
    (root / "photometry_sessions").symlink_to(PROJECT_ROOT / "data" / "photometry_sessions")
    return root


def test_smoke_ingest_photometry_mp_pilot(smoke_root: Path):
    """Run against the 4 photometry_mp_pilot sessions end-to-end.

    Expected: 8 clock_sources rows (2 per session × 4 sessions), 4
    session_alignment rows. All schema-valid via the canonical loader.
    All ``approved_by`` values NULL (auto-ingest cannot self-approve).
    All ``status`` values in {``provisional``, ``failed``}.
    """
    out = ingest_clock_alignment(
        CATALOG, smoke_root, project_root=PROJECT_ROOT
    )

    cs = out["clock_sources"]
    sa = out["session_alignment"]

    # Cardinality: 2×N clock sources + 1×N alignments.
    n_sessions = len(sa)
    assert n_sessions == _N_PHOT_DORIC, (
        f"Expected one alignment per present .doric ({_N_PHOT_DORIC}), "
        f"got {n_sessions}"
    )
    assert len(cs) == 2 * n_sessions

    # Every session_id present twice in clock_sources (task + photometry).
    assert (cs.groupby("session_id").size() == 2).all()
    assert set(cs["clock_type"]) == {"task", "photometry"}

    # Q1 encoding holds on every successful row.
    assert sa["approved_by"].isna().all()
    assert set(sa["status"]).issubset({"provisional", "failed"})

    # Schema validation via the canonical loader (also confirms the
    # files round-tripped to disk).
    ClockSourcesSchema.validate(read_table(smoke_root, "clock_sources"))
    SessionAlignmentSchema.validate(read_table(smoke_root, "session_alignment"))

    # Committed-fixture sessions always ingest; the lab-store ones
    # (P7761_S001, P7763_S001 Medium) appear only when their .doric is present.
    assert _COMMITTED_PHOT_SESSIONS <= set(sa["session_id"])


def test_smoke_ingest_with_ds_writes_clock_transforms(smoke_root: Path):
    """``ds=`` path: real photometry_mp_pilot sessions get clock_transforms + AnalysisRun.

    Uses its own tmp subroot so it does not collide with the
    ``test_smoke_ingest_photometry_mp_pilot`` writes already in
    ``smoke_root``.

    # SPEC: DATA_ARCHITECTURE_v0.35.md §"clock_transforms.parquet" lines 1071-1085
    # SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"AnalysisRunHandle" lines 218-230
    # Rule #5: every persisted derived value goes through an AnalysisRun.
    """
    import json

    from argus.dataset import Dataset
    from argus.schemas import AnalysisRunsSchema, ClockTransformsSchema

    # Fresh subroot: copy prereq tables again so the two smoke tests don't
    # share write surfaces.
    subroot = smoke_root / "with_ds"
    (subroot / "tables").mkdir(parents=True)
    for name in PREREQ_TABLES:
        import shutil as _shutil
        _shutil.copy2(
            CANONICAL_TABLES / f"{name}.parquet",
            subroot / "tables" / f"{name}.parquet",
        )
    # ADR-043: raw resolves under the data root.
    (subroot / "raw").symlink_to(PROJECT_ROOT / "data" / "raw")
    (subroot / "photometry_sessions").symlink_to(PROJECT_ROOT / "data" / "photometry_sessions")

    ds = Dataset(subroot)
    out = ingest_clock_alignment(
        CATALOG, subroot, project_root=PROJECT_ROOT, ds=ds
    )

    ct = out["clock_transforms"]
    sa = out["session_alignment"]

    # One clock_transforms row per session_alignment row (success or failed).
    assert len(ct) == len(sa) == _N_PHOT_DORIC
    assert ct["clock_transform_id"].is_unique

    # Symmetric source/target per the spec: source=photo, target=task.
    assert (ct["source_clock_id"].str.endswith("__C_photo")).all()
    assert (ct["target_clock_id"].str.endswith("__C_task")).all()
    assert (ct["method"] == "TTL fit").all()

    # Provisional ↔ run_id non-NULL; failed ↔ run_id NULL (tombstone).
    provisional = ct[ct["status"] == "provisional"]
    failed = ct[ct["status"] == "failed"]
    assert provisional["source_run_id"].notna().all()
    assert failed["source_run_id"].isna().all()
    assert (provisional["source_run_id"].str.startswith("RUN_")).all()

    # parameters_json carries scale + offset for each provisional row.
    for _, row in provisional.iterrows():
        params = json.loads(row["parameters_json"])
        assert {"fit_form", "scale", "offset_s"} <= set(params)
        assert isinstance(params["scale"], float)
        assert isinstance(params["offset_s"], float)
    # Failed rows are tombstones.
    for _, row in failed.iterrows():
        params = json.loads(row["parameters_json"])
        assert params == {"fit_form": "n/a"}

    # Cross-table: clock_transforms.residual_error_ms agrees with session_alignment
    # on the same session for provisional rows.
    sa_indexed = sa.set_index("session_id")
    for _, row in provisional.iterrows():
        sa_row = sa_indexed.loc[row["session_id"]]
        assert row["residual_error_ms"] == pytest.approx(
            sa_row["max_residual_error_ms"]
        )

    # Schema validation via the canonical loader.
    ct_loaded = read_table(subroot, "clock_transforms")
    ClockTransformsSchema.validate(ct_loaded)
    assert len(ct_loaded) == _N_PHOT_DORIC

    # analysis_runs.parquet carries one row per provisional session.
    ar = read_table(subroot, "analysis_runs")
    AnalysisRunsSchema.validate(ar)
    matching = ar[ar["run_name"] == "compute_clock_transform_v1"]
    assert len(matching) == len(provisional)
    assert set(matching["run_id"]) == set(provisional["source_run_id"])

    # Every analysis_runs row captures environment fields (rule #6).
    for _, run_row in matching.iterrows():
        assert pd.notna(run_row["code_version"])
        assert pd.notna(run_row["argus_version"])
        assert pd.notna(run_row["python_version"])
        # parameters_json must be parseable + carry the session_id.
        params = json.loads(run_row["parameters_json"])
        assert "session_id" in params
        assert params["session_id"] in set(provisional["session_id"])
