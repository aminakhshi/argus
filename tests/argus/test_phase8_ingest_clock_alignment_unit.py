"""Unit tests for :func:`argus.ingest.clock_alignment.ingest_clock_alignment`.

# SPEC: DATA_ARCHITECTURE_v0.35.md §"clock_sources.parquet" lines 290-299
# SPEC: DATA_ARCHITECTURE_v0.35.md §"session_alignment.parquet" lines 301-321
# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 565 (loader enforcement)

All photometry_analysis loaders are monkeypatched so the tests do not
require real ``.doric`` files. The smoke test
(``test_phase8_ingest_clock_alignment_smoke.py``) exercises the real
loaders against the photometry_mp_pilot data.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from argus.ingest.clock_alignment import ingest_clock_alignment
from argus.schemas import ClockSourcesSchema, SessionAlignmentSchema
from argus.tables import read_table


# ---------------------------------------------------------------------------
# Fixture: synthetic project root with the prerequisite tables
# ---------------------------------------------------------------------------


def _write_table(root: Path, name: str, df: pd.DataFrame) -> None:
    tables = root / "tables"
    tables.mkdir(parents=True, exist_ok=True)
    df.to_parquet(tables / f"{name}.parquet", index=False)


def _make_catalog(catalogs_dir: Path, has_photometry: bool, source_path: str) -> Path:
    catalog = {
        "id": "test_pilot",
        "name": "Test Pilot",
        "year": 2026,
        "pi": "test",
        "data": {"source_path": source_path},
    }
    if has_photometry:
        catalog["photometry"] = {
            "sync": {
                "digital_channel": "DIO02",
                "behavioral_event": "tone_on_ts",
                "gap_threshold_s": None,
            }
        }
    catalogs_dir.mkdir(parents=True, exist_ok=True)
    path = catalogs_dir / "test_pilot.yaml"
    path.write_text(yaml.safe_dump(catalog))
    return path


def _raw_file_row(*, raw_file_id, original_path, file_kind, modality, content_hash):
    """Build a schema-compliant raw_files row."""
    return {
        "raw_file_id": raw_file_id,
        "animal_id_claimed": None,
        "session_date_claimed": None,
        "recording_start_time_claimed": None,
        "modality": modality,
        "file_kind": file_kind,
        "source_system": None,
        "original_filename": Path(original_path).name,
        "original_path": original_path,
        "file_size_bytes": 0,
        "file_mtime": None,
        "content_hash_sha256": content_hash,
        "discovered_at": "2026-05-28T00:00:00+00:00",
        "registered_by": "test-fixture",
        "status": "registered",
        "notes": None,
    }


def _ssf_row(*, session_id, raw_file_id, role):
    """Build a schema-compliant session_source_files row."""
    return {
        "session_id": session_id,
        "raw_file_id": raw_file_id,
        "role": role,
        "ingest_run_id": "IRUN_test_fixture",
        "time_offset_to_session_s": np.nan,
        "confidence": "exact",
        "link_method": "filename_match",
        "created_at": "2026-05-28T00:00:00+00:00",
    }


def _session_row(*, session_id):
    animal_id = session_id.split("_")[0]
    return {
        "session_id": session_id,
        "primary_animal_id": animal_id,
        "primary_task_id": None,
        "date": "2026-05-28",
        "recording_start_time": None,
        "session_number_in_animal": 1,
        "phase": None,
        "condition": None,
        "experimenter": None,
        "arena_id": None,
        "notes": None,
    }


def _make_prereq_tables(
    project_root: Path,
    sessions: list[tuple[str, str, str]],  # (session_id, doric_rel, beh_rel)
) -> None:
    """Build sessions/raw_files/session_source_files for *sessions*."""
    raw_rows = []
    ssf_rows = []
    session_rows = []
    for session_id, doric_rel, beh_rel in sessions:
        doric_id = f"RF_doric_{session_id}"
        beh_id = f"RF_beh_{session_id}"
        raw_rows.append(
            _raw_file_row(
                raw_file_id=doric_id,
                original_path=doric_rel,
                file_kind="photometry_raw",
                modality="photometry",
                content_hash="0" * 64,
            )
        )
        raw_rows.append(
            _raw_file_row(
                raw_file_id=beh_id,
                original_path=beh_rel,
                file_kind="photometry_csv",
                modality="behavior",
                content_hash="1" * 64,
            )
        )
        ssf_rows.append(_ssf_row(session_id=session_id, raw_file_id=doric_id, role="photometry"))
        ssf_rows.append(_ssf_row(session_id=session_id, raw_file_id=beh_id, role="primary_behavior"))
        session_rows.append(_session_row(session_id=session_id))

    _write_table(project_root, "raw_files", pd.DataFrame(raw_rows))
    _write_table(project_root, "session_source_files", pd.DataFrame(ssf_rows))
    _write_table(project_root, "sessions", pd.DataFrame(session_rows))


def _touch(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")


@pytest.fixture
def fake_loaders(monkeypatch):
    """Monkeypatch the three photometry_analysis loaders to deterministic returns.

    By default returns clean affine-fit results. Tests that need failure
    paths override individual entries via ``fake_loaders["XYZ"] = ...``.
    """
    state: dict = {
        "load_doric": lambda path, **kw: {
            "signals": pd.DataFrame({"time_s": np.arange(1000) / 100.0}),
            "digital": pd.DataFrame(
                {
                    "time_s": np.arange(1000) / 100.0,
                    "trial_sync": (np.arange(1000) % 100 < 5).astype(int),
                }
            ),
            "metadata": {
                "fs": 100.0,
                "fs_digital": 100.0,
                "n_samples": 1000,
                "n_digital_samples": 1000,
                "source_file": str(path),
            },
        },
        "detect_trial_events": lambda **kw: np.array([1.0, 2.0, 3.0, 4.0]),
        "compute_time_mapping": lambda phot, beh: {
            "scale": 1.0006,
            "offset": 0.012,
            "residual_ms": 1.1,
            "max_residual_ms": 3.2,
            "n_matched": 4,
        },
        "load_behavioral": lambda path: pd.DataFrame(
            {"tone_on_ts": [1000.0, 2000.0, 3000.0, 4000.0]}
        ),
    }

    def _wire(name, target):
        monkeypatch.setattr(
            f"photometry_analysis.io.{target}",
            lambda *a, **kw: state[name](*a, **kw),
        )

    monkeypatch.setattr(
        "photometry_analysis.io.doric.load_doric",
        lambda *a, **kw: state["load_doric"](*a, **kw),
    )
    monkeypatch.setattr(
        "photometry_analysis.io.alignment.detect_trial_events",
        lambda *a, **kw: state["detect_trial_events"](*a, **kw),
    )
    monkeypatch.setattr(
        "photometry_analysis.io.alignment.compute_time_mapping",
        lambda *a, **kw: state["compute_time_mapping"](*a, **kw),
    )
    monkeypatch.setattr(
        "photometry_analysis.io.behavioral.load_behavioral",
        lambda *a, **kw: state["load_behavioral"](*a, **kw),
    )
    return state


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_behavioral_only_catalog_returns_empty(tmp_path: Path):
    """Catalogs without a ``photometry:`` section get zero rows."""
    project_root = tmp_path
    catalog_path = _make_catalog(
        project_root / "catalogs",
        has_photometry=False,
        source_path="data/raw/clonidine_pilot",
    )
    _make_prereq_tables(project_root, sessions=[])

    out = ingest_clock_alignment(
        catalog_path, project_root, project_root=project_root
    )

    assert out["clock_sources"].empty
    assert out["session_alignment"].empty
    # No tables should have been written.
    assert not (project_root / "tables" / "clock_sources.parquet").exists()
    assert not (project_root / "tables" / "session_alignment.parquet").exists()


def test_single_photometry_session(tmp_path: Path, fake_loaders):
    """One photometry session → 2 clock_sources rows + 1 session_alignment row."""
    project_root = tmp_path
    source_path = "raw/test_pilot"
    doric_rel = f"{source_path}/P7763_S001/P7763_S001_Photometry.doric"
    beh_rel = f"{source_path}/P7763_S001/P7763_S001_BEH.csv"
    _touch(project_root / doric_rel)
    _touch(project_root / beh_rel)

    catalog_path = _make_catalog(
        project_root / "catalogs", has_photometry=True, source_path=source_path
    )
    _make_prereq_tables(project_root, sessions=[("P7763_S001", doric_rel, beh_rel)])

    out = ingest_clock_alignment(
        catalog_path, project_root, project_root=project_root
    )

    assert len(out["clock_sources"]) == 2
    assert len(out["session_alignment"]) == 1

    cs = out["clock_sources"]
    assert set(cs["clock_id"]) == {"P7763_S001__C_task", "P7763_S001__C_photo"}
    assert set(cs["clock_type"]) == {"task", "photometry"}

    sa = out["session_alignment"].iloc[0]
    assert sa["alignment_id"] == "P7763_S001__ALN_v1"
    assert sa["reference_clock_id"] == "P7763_S001__C_task"
    assert sa["status"] == "provisional"
    assert sa["approved_by"] is None
    assert sa["transform_model"] == "affine drift"
    assert sa["offset_s"] == pytest.approx(0.012)
    assert sa["max_residual_error_ms"] == pytest.approx(3.2)
    assert sa["rms_residual_error_ms"] == pytest.approx(1.1)

    # Schema validation on written tables via the canonical loader.
    cs_loaded = read_table(project_root, "clock_sources")
    sa_loaded = read_table(project_root, "session_alignment")
    ClockSourcesSchema.validate(cs_loaded)
    SessionAlignmentSchema.validate(sa_loaded)


# SPEC: DATA_ARCHITECTURE_v0.35.md §"Required clock tables" lines 1059-1069
# (source_file_id, nominal_rate_hz) — the v0.35-additions columns added per ADR-037.
def test_clock_sources_source_file_id_and_nominal_rate_populated(tmp_path: Path, fake_loaders):
    """ADR-037 union columns: photo clock -> Doric file + nominal_rate; task clock -> behavior file + NULL rate."""
    project_root = tmp_path
    source_path = "raw/test_pilot"
    doric_rel = f"{source_path}/P7763_S001/P7763_S001_Photometry.doric"
    beh_rel = f"{source_path}/P7763_S001/P7763_S001_BEH.csv"
    _touch(project_root / doric_rel)
    _touch(project_root / beh_rel)
    catalog_path = _make_catalog(
        project_root / "catalogs", has_photometry=True, source_path=source_path
    )
    _make_prereq_tables(project_root, sessions=[("P7763_S001", doric_rel, beh_rel)])

    out = ingest_clock_alignment(catalog_path, project_root, project_root=project_root)
    cs = out["clock_sources"].set_index("clock_id")

    photo = cs.loc["P7763_S001__C_photo"]
    task = cs.loc["P7763_S001__C_task"]

    # source_file_id is the raw file whose timestamps define the clock.
    assert photo["source_file_id"] == "RF_doric_P7763_S001"
    assert task["source_file_id"] == "RF_beh_P7763_S001"

    # nominal_rate_hz populated for the dense photometry clock, NULL for the
    # event-timestamped task clock.
    assert photo["nominal_rate_hz"] is not None and float(photo["nominal_rate_hz"]) > 0
    assert pd.isna(task["nominal_rate_hz"])

    # The union also retains clock_name (early-spec column).
    assert task["clock_name"] == "med_pc_task_clock"

    # Round-trips through the canonical loader + schema.
    ClockSourcesSchema.validate(read_table(project_root, "clock_sources"))


def test_two_photometry_sessions(tmp_path: Path, fake_loaders):
    """Two sessions → 4 clock_sources rows + 2 session_alignment rows."""
    project_root = tmp_path
    source_path = "raw/test_pilot"
    sessions = [
        (
            "P7763_S001",
            f"{source_path}/P7763_S001/P7763_S001_Photometry.doric",
            f"{source_path}/P7763_S001/P7763_S001_BEH.csv",
        ),
        (
            "P7761_S001",
            f"{source_path}/P7761_S001/P7761_S001_Photometry.doric",
            f"{source_path}/P7761_S001/P7761_S001_BEH.csv",
        ),
    ]
    for _sid, doric_rel, beh_rel in sessions:
        _touch(project_root / doric_rel)
        _touch(project_root / beh_rel)

    catalog_path = _make_catalog(
        project_root / "catalogs", has_photometry=True, source_path=source_path
    )
    _make_prereq_tables(project_root, sessions=sessions)

    out = ingest_clock_alignment(
        catalog_path, project_root, project_root=project_root
    )

    assert len(out["clock_sources"]) == 4
    assert len(out["session_alignment"]) == 2
    assert set(out["session_alignment"]["session_id"]) == {"P7763_S001", "P7761_S001"}
    # Every successful row carries the Q1 encoding.
    assert (out["session_alignment"]["status"] == "provisional").all()
    assert out["session_alignment"]["approved_by"].isna().all()


def test_rerun_is_idempotent(tmp_path: Path, fake_loaders):
    """Re-running on the same catalog produces the same on-disk row counts."""
    project_root = tmp_path
    source_path = "raw/test_pilot"
    doric_rel = f"{source_path}/P7763_S001/P7763_S001_Photometry.doric"
    beh_rel = f"{source_path}/P7763_S001/P7763_S001_BEH.csv"
    _touch(project_root / doric_rel)
    _touch(project_root / beh_rel)
    catalog_path = _make_catalog(
        project_root / "catalogs", has_photometry=True, source_path=source_path
    )
    _make_prereq_tables(project_root, sessions=[("P7763_S001", doric_rel, beh_rel)])

    ingest_clock_alignment(catalog_path, project_root, project_root=project_root)
    ingest_clock_alignment(catalog_path, project_root, project_root=project_root)

    cs_full = read_table(project_root, "clock_sources")
    sa_full = read_table(project_root, "session_alignment")
    assert len(cs_full) == 2
    assert len(sa_full) == 1
    # PK uniqueness preserved.
    assert cs_full["clock_id"].is_unique
    assert sa_full["alignment_id"].is_unique


def test_failed_alignment_when_compute_time_mapping_raises(
    tmp_path: Path, fake_loaders
):
    """ValueError from compute_time_mapping → status='failed' row, no crash."""
    project_root = tmp_path
    source_path = "raw/test_pilot"
    doric_rel = f"{source_path}/P7763_S001/P7763_S001_Photometry.doric"
    beh_rel = f"{source_path}/P7763_S001/P7763_S001_BEH.csv"
    _touch(project_root / doric_rel)
    _touch(project_root / beh_rel)
    catalog_path = _make_catalog(
        project_root / "catalogs", has_photometry=True, source_path=source_path
    )
    _make_prereq_tables(project_root, sessions=[("P7763_S001", doric_rel, beh_rel)])

    def _raise(*a, **kw):
        raise ValueError("trial-count mismatch")

    fake_loaders["compute_time_mapping"] = _raise

    with pytest.warns(UserWarning, match="compute_time_mapping failed"):
        out = ingest_clock_alignment(
            catalog_path, project_root, project_root=project_root
        )

    sa = out["session_alignment"].iloc[0]
    assert sa["status"] == "failed"
    assert sa["transform_model"] == "unknown"
    assert sa["offset_s"] == 0.0
    assert pd.isna(sa["max_residual_error_ms"])
    assert pd.isna(sa["rms_residual_error_ms"])
    assert pd.isna(sa["valid_end_time_s"])

    # Failed row still schema-valid via the canonical loader.
    SessionAlignmentSchema.validate(read_table(project_root, "session_alignment"))


def test_failed_alignment_when_detect_trial_events_raises(
    tmp_path: Path, fake_loaders
):
    """ValueError from detect_trial_events → status='failed' row."""
    project_root = tmp_path
    source_path = "raw/test_pilot"
    doric_rel = f"{source_path}/P7763_S001/P7763_S001_Photometry.doric"
    beh_rel = f"{source_path}/P7763_S001/P7763_S001_BEH.csv"
    _touch(project_root / doric_rel)
    _touch(project_root / beh_rel)
    catalog_path = _make_catalog(
        project_root / "catalogs", has_photometry=True, source_path=source_path
    )
    _make_prereq_tables(project_root, sessions=[("P7763_S001", doric_rel, beh_rel)])

    def _raise(*a, **kw):
        raise ValueError("No falling edges found in digital signal.")

    fake_loaders["detect_trial_events"] = _raise

    with pytest.warns(UserWarning, match="detect_trial_events failed"):
        out = ingest_clock_alignment(
            catalog_path, project_root, project_root=project_root
        )

    sa = out["session_alignment"].iloc[0]
    assert sa["status"] == "failed"


def test_q1_encoding_provisional_with_null_approver(
    tmp_path: Path, fake_loaders
):
    """The Q1 (2026-05-28) encoding: provisional + approved_by=NULL.

    No 4th ``unverified`` value — that state is exactly this combination.
    """
    project_root = tmp_path
    source_path = "raw/test_pilot"
    doric_rel = f"{source_path}/P7763_S001/P7763_S001_Photometry.doric"
    beh_rel = f"{source_path}/P7763_S001/P7763_S001_BEH.csv"
    _touch(project_root / doric_rel)
    _touch(project_root / beh_rel)
    catalog_path = _make_catalog(
        project_root / "catalogs", has_photometry=True, source_path=source_path
    )
    _make_prereq_tables(project_root, sessions=[("P7763_S001", doric_rel, beh_rel)])

    out = ingest_clock_alignment(
        catalog_path, project_root, project_root=project_root
    )
    sa = out["session_alignment"].iloc[0]
    assert sa["status"] == "provisional"
    assert sa["approved_by"] is None


def test_provenance_columns_populated(tmp_path: Path, fake_loaders):
    """``computed_by`` + ``software_version`` + ``created_at`` are non-null."""
    project_root = tmp_path
    source_path = "raw/test_pilot"
    doric_rel = f"{source_path}/P7763_S001/P7763_S001_Photometry.doric"
    beh_rel = f"{source_path}/P7763_S001/P7763_S001_BEH.csv"
    _touch(project_root / doric_rel)
    _touch(project_root / beh_rel)
    catalog_path = _make_catalog(
        project_root / "catalogs", has_photometry=True, source_path=source_path
    )
    _make_prereq_tables(project_root, sessions=[("P7763_S001", doric_rel, beh_rel)])

    out = ingest_clock_alignment(
        catalog_path, project_root, project_root=project_root
    )
    sa = out["session_alignment"].iloc[0]
    assert "ingest_clock_alignment" in sa["computed_by"]
    assert sa["software_version"].startswith("argus@")
    assert sa["created_at"]  # non-empty ISO-8601 string


def test_no_behavioral_csv_skips_session(tmp_path: Path, fake_loaders):
    """If a session has no linked behavioral CSV, it is skipped with a warning."""
    project_root = tmp_path
    source_path = "raw/test_pilot"
    doric_rel = f"{source_path}/P7763_S001/P7763_S001_Photometry.doric"
    _touch(project_root / doric_rel)
    catalog_path = _make_catalog(
        project_root / "catalogs", has_photometry=True, source_path=source_path
    )

    # Build prereq tables WITHOUT the behavioral CSV link.
    raw_rows = [
        _raw_file_row(
            raw_file_id="RF_doric_P7763_S001",
            original_path=doric_rel,
            file_kind="photometry_raw",
            modality="photometry",
            content_hash="0" * 64,
        )
    ]
    ssf_rows = [
        _ssf_row(
            session_id="P7763_S001",
            raw_file_id="RF_doric_P7763_S001",
            role="photometry",
        )
    ]
    _write_table(project_root, "raw_files", pd.DataFrame(raw_rows))
    _write_table(project_root, "session_source_files", pd.DataFrame(ssf_rows))
    _write_table(
        project_root,
        "sessions",
        pd.DataFrame([_session_row(session_id="P7763_S001")]),
    )

    with pytest.warns(UserWarning, match="No behavioral CSV"):
        out = ingest_clock_alignment(
            catalog_path, project_root, project_root=project_root
        )

    assert out["clock_sources"].empty
    assert out["session_alignment"].empty


# ---------------------------------------------------------------------------
# clock_transforms + AnalysisRun integration (ds= path)
#
# SPEC: DATA_ARCHITECTURE_v0.35.md §"clock_transforms.parquet" lines 1071-1085
# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"AnalysisRunHandle" lines 218-230
# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 138 (begin_run signature)
# Rule #5 (.claude/rules/argus-migration.md): every persisted derived value
# goes through an AnalysisRun.
# ---------------------------------------------------------------------------


def _setup_one_session(tmp_path: Path) -> tuple[Path, Path]:
    """Helper for the ds= tests: returns (catalog_path, project_root)."""
    project_root = tmp_path
    source_path = "raw/test_pilot"
    doric_rel = f"{source_path}/P7763_S001/P7763_S001_Photometry.doric"
    beh_rel = f"{source_path}/P7763_S001/P7763_S001_BEH.csv"
    _touch(project_root / doric_rel)
    _touch(project_root / beh_rel)
    catalog_path = _make_catalog(
        project_root / "catalogs", has_photometry=True, source_path=source_path
    )
    _make_prereq_tables(
        project_root, sessions=[("P7763_S001", doric_rel, beh_rel)]
    )
    return catalog_path, project_root


def test_ds_provided_writes_clock_transforms_with_run_id(
    tmp_path: Path, fake_loaders
):
    """Provisional sessions: one ``clock_transforms`` row with non-NULL ``source_run_id``."""
    import json

    from argus.dataset import Dataset
    from argus.schemas import AnalysisRunsSchema, ClockTransformsSchema

    catalog_path, project_root = _setup_one_session(tmp_path)
    ds = Dataset(project_root)

    out = ingest_clock_alignment(
        catalog_path, project_root, project_root=project_root, ds=ds
    )

    # Returned-rows shape.
    assert "clock_transforms" in out
    ct = out["clock_transforms"]
    assert len(ct) == 1
    row = ct.iloc[0]

    # Spec line 1075: clock_transform_id is PK.
    assert row["clock_transform_id"] == "P7763_S001__T_photo_to_task_v1"
    # Spec line 1077-78: source/target. Task is canonical (DATA_ARCHITECTURE:307).
    assert row["source_clock_id"] == "P7763_S001__C_photo"
    assert row["target_clock_id"] == "P7763_S001__C_task"
    # Spec line 1079: method ∈ {offset, TTL fit, pulse matching, drift model, piecewise affine}.
    assert row["method"] == "TTL fit"
    # parameters_json (spec line 1080) carries scale + offset.
    params = json.loads(row["parameters_json"])
    assert params["scale"] == pytest.approx(1.0006)
    assert params["offset_s"] == pytest.approx(0.012)
    assert "phot_time_s" in params["fit_form"]
    # Spec line 1081: residual_error_ms is the quality metric.
    assert row["residual_error_ms"] == pytest.approx(3.2)
    # Spec line 1082: status ∈ {approved, provisional, failed}.
    assert row["status"] == "provisional"
    # Spec line 1083: source_run_id points at the run that computed transform.
    assert row["source_run_id"] is not None
    assert row["source_run_id"].startswith("RUN_")

    # Schema validates via the canonical loader.
    ct_loaded = read_table(project_root, "clock_transforms")
    ClockTransformsSchema.validate(ct_loaded)
    assert len(ct_loaded) == 1

    # analysis_runs.parquet carries the matching row (rule #5: derived value
    # is traceable to a registered AnalysisRun).
    ar = read_table(project_root, "analysis_runs")
    AnalysisRunsSchema.validate(ar)
    assert (ar["run_id"] == row["source_run_id"]).any()
    assert (ar["run_name"] == "compute_clock_transform_v1").any()


def test_ds_provided_failed_session_writes_tombstone_no_run(
    tmp_path: Path, fake_loaders
):
    """Failed sessions: ``status='failed'``, ``source_run_id=NULL``, no AnalysisRun opened."""
    import json

    from argus.dataset import Dataset
    from argus.schemas import ClockTransformsSchema

    catalog_path, project_root = _setup_one_session(tmp_path)

    def _raise(*a, **kw):
        raise ValueError("trial-count mismatch")

    fake_loaders["compute_time_mapping"] = _raise

    ds = Dataset(project_root)
    with pytest.warns(UserWarning, match="compute_time_mapping failed"):
        out = ingest_clock_alignment(
            catalog_path, project_root, project_root=project_root, ds=ds
        )

    ct = out["clock_transforms"]
    assert len(ct) == 1
    row = ct.iloc[0]
    assert row["status"] == "failed"
    assert row["source_run_id"] is None
    assert pd.isna(row["residual_error_ms"])
    # Tombstone parameters_json: no derived value persisted.
    params = json.loads(row["parameters_json"])
    assert params == {"fit_form": "n/a"}

    # Schema validates (status='failed' and source_run_id NULL are both allowed).
    ClockTransformsSchema.validate(read_table(project_root, "clock_transforms"))

    # No AnalysisRun was opened — analysis_runs.parquet does not exist.
    assert not (project_root / "tables" / "analysis_runs").exists()
    assert not (project_root / "tables" / "analysis_runs.parquet").exists()


def test_ds_none_does_not_write_clock_transforms(tmp_path: Path, fake_loaders):
    """``ds=None`` (default) is byte-identical to pre-AnalysisRun behavior."""
    catalog_path, project_root = _setup_one_session(tmp_path)

    out = ingest_clock_alignment(
        catalog_path, project_root, project_root=project_root
    )

    assert "clock_transforms" not in out
    assert not (project_root / "tables" / "clock_transforms.parquet").exists()
    # AnalysisRun side-effects are skipped too.
    assert not (project_root / "tables" / "analysis_runs").exists()


def test_residual_error_ms_matches_session_alignment(tmp_path: Path, fake_loaders):
    """Cross-table: ``clock_transforms.residual_error_ms`` == ``session_alignment.max_residual_error_ms``."""
    from argus.dataset import Dataset

    catalog_path, project_root = _setup_one_session(tmp_path)
    ds = Dataset(project_root)

    out = ingest_clock_alignment(
        catalog_path, project_root, project_root=project_root, ds=ds
    )

    sa = out["session_alignment"].iloc[0]
    ct = out["clock_transforms"].iloc[0]
    assert ct["residual_error_ms"] == pytest.approx(sa["max_residual_error_ms"])


def test_ds_provided_behavioral_only_catalog_returns_empty_clock_transforms(
    tmp_path: Path,
):
    """Behavioral-only catalog with ``ds`` set: returns empty clock_transforms, no writes."""
    project_root = tmp_path
    catalog_path = _make_catalog(
        project_root / "catalogs",
        has_photometry=False,
        source_path="data/raw/clonidine_pilot",
    )
    _make_prereq_tables(project_root, sessions=[])

    from argus.dataset import Dataset

    ds = Dataset(project_root)
    out = ingest_clock_alignment(
        catalog_path, project_root, project_root=project_root, ds=ds
    )

    assert "clock_transforms" in out
    assert out["clock_transforms"].empty
    assert not (project_root / "tables" / "clock_transforms.parquet").exists()


def test_two_sessions_get_distinct_run_ids(tmp_path: Path, fake_loaders):
    """Two provisional sessions → two transform rows with distinct ``source_run_id``s."""
    from argus.dataset import Dataset
    from argus.schemas import AnalysisRunsSchema

    project_root = tmp_path
    source_path = "raw/test_pilot"
    sessions = [
        (
            "P7763_S001",
            f"{source_path}/P7763_S001/P7763_S001_Photometry.doric",
            f"{source_path}/P7763_S001/P7763_S001_BEH.csv",
        ),
        (
            "P7761_S001",
            f"{source_path}/P7761_S001/P7761_S001_Photometry.doric",
            f"{source_path}/P7761_S001/P7761_S001_BEH.csv",
        ),
    ]
    for _sid, doric_rel, beh_rel in sessions:
        _touch(project_root / doric_rel)
        _touch(project_root / beh_rel)
    catalog_path = _make_catalog(
        project_root / "catalogs", has_photometry=True, source_path=source_path
    )
    _make_prereq_tables(project_root, sessions=sessions)
    ds = Dataset(project_root)

    out = ingest_clock_alignment(
        catalog_path, project_root, project_root=project_root, ds=ds
    )

    ct = out["clock_transforms"]
    assert len(ct) == 2
    # Distinct PKs, distinct run_ids.
    assert ct["clock_transform_id"].is_unique
    assert ct["source_run_id"].is_unique
    assert ct["source_run_id"].notna().all()

    # Two rows in analysis_runs.parquet, both with the same function name.
    ar = read_table(project_root, "analysis_runs")
    AnalysisRunsSchema.validate(ar)
    matching = ar[ar["run_name"] == "compute_clock_transform_v1"]
    assert len(matching) == 2
    # And the run_ids match the transform rows' source_run_ids.
    assert set(matching["run_id"]) == set(ct["source_run_id"])


def test_clock_transforms_rerun_is_idempotent(tmp_path: Path, fake_loaders):
    """Re-running with ``ds`` produces stable on-disk row counts (PK dedup)."""
    from argus.dataset import Dataset
    from argus.schemas import ClockTransformsSchema

    catalog_path, project_root = _setup_one_session(tmp_path)
    ds = Dataset(project_root)

    ingest_clock_alignment(
        catalog_path, project_root, project_root=project_root, ds=ds
    )
    ingest_clock_alignment(
        catalog_path, project_root, project_root=project_root, ds=ds
    )

    ct_full = read_table(project_root, "clock_transforms")
    ClockTransformsSchema.validate(ct_full)
    assert len(ct_full) == 1
    assert ct_full["clock_transform_id"].is_unique
