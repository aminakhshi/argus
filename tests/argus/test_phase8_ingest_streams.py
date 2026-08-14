"""Unit + smoke tests for :func:`argus.ingest.streams.ingest_streams`.

# SPEC: DATA_ARCHITECTURE_v0.35.md §"streams.parquet" lines 323-340

``load_doric`` is monkeypatched in the unit tests; the smoke test runs
against the real ``photometry_mp_pilot`` data (skipped if absent).
"""

from __future__ import annotations

import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from argus.ingest.clock_alignment import ingest_clock_alignment
from argus.ingest.streams import ingest_streams
from argus.schemas import StreamsSchema
from argus.tables import read_table


# ---------------------------------------------------------------------------
# Fixture helpers (parallel to test_phase8_ingest_clock_alignment_unit.py)
# ---------------------------------------------------------------------------


def _write_table(root: Path, name: str, df: pd.DataFrame) -> None:
    tables = root / "tables"
    tables.mkdir(parents=True, exist_ok=True)
    df.to_parquet(tables / f"{name}.parquet", index=False)


def _make_catalog(
    catalogs_dir: Path,
    has_photometry: bool,
    source_path: str,
    channels: dict | None = None,
) -> Path:
    catalog = {
        "id": "test_pilot",
        "name": "Test Pilot",
        "year": 2026,
        "pi": "test",
        "data": {"source_path": source_path},
    }
    if has_photometry:
        default_channels = {
            "green": {"indicator": "GCaMP8m", "measures": "calcium", "region": "VS"},
            "red_VS": {"indicator": "rDA3m", "measures": "dopamine", "region": "VS"},
            "red_DS": {"indicator": "rDA3m", "measures": "dopamine", "region": "DS"},
            "control": {"type": "isosbestic", "wavelength_nm": 425},
        }
        catalog["photometry"] = {
            "channels": default_channels if channels is None else channels,
            "sync": {
                "digital_channel": "DIO02",
                "behavioral_event": "tone_on_ts",
                "gap_threshold_s": None,
            },
        }
    catalogs_dir.mkdir(parents=True, exist_ok=True)
    path = catalogs_dir / "test_pilot.yaml"
    path.write_text(yaml.safe_dump(catalog))
    return path


def _raw_file_row(*, raw_file_id, original_path, file_kind, modality, content_hash):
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


def _session_alignment_row(*, session_id, status="provisional"):
    """Build a schema-compliant session_alignment row."""
    return {
        "alignment_id": f"{session_id}__ALN_v1",
        "session_id": session_id,
        "reference_clock_id": f"{session_id}__C_task",
        "method": "TTL solve",
        "transform_model": "affine drift",
        "offset_s": 0.012,
        "max_residual_error_ms": 3.2,
        "rms_residual_error_ms": 1.1,
        "valid_start_time_s": 0.0,
        "valid_end_time_s": 3600.0,
        "status": status,
        "computed_by": "test-fixture",
        "approved_by": None,
        "software_version": "argus@test",
        "created_at": "2026-05-28T00:00:00+00:00",
    }


def _make_prereq_tables(
    project_root: Path,
    sessions: list[tuple[str, str]],  # (session_id, doric_rel)
    alignment_status: dict[str, str] | None = None,
) -> None:
    """Build sessions/raw_files/session_source_files/session_alignment."""
    alignment_status = alignment_status or {}
    raw_rows = []
    ssf_rows = []
    session_rows = []
    sa_rows = []
    for session_id, doric_rel in sessions:
        doric_id = f"RF_doric_{session_id}"
        raw_rows.append(
            _raw_file_row(
                raw_file_id=doric_id,
                original_path=doric_rel,
                file_kind="photometry_raw",
                modality="photometry",
                content_hash="0" * 64,
            )
        )
        ssf_rows.append(
            _ssf_row(session_id=session_id, raw_file_id=doric_id, role="photometry")
        )
        session_rows.append(_session_row(session_id=session_id))
        sa_rows.append(
            _session_alignment_row(
                session_id=session_id,
                status=alignment_status.get(session_id, "provisional"),
            )
        )

    _write_table(project_root, "raw_files", pd.DataFrame(raw_rows))
    _write_table(project_root, "session_source_files", pd.DataFrame(ssf_rows))
    _write_table(project_root, "sessions", pd.DataFrame(session_rows))
    _write_table(project_root, "session_alignment", pd.DataFrame(sa_rows))


def _touch(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")


@pytest.fixture
def fake_load_doric(monkeypatch):
    """Monkeypatch ``load_doric`` to return a deterministic fs."""

    def _load_doric(path, **kw):
        return {
            "signals": pd.DataFrame({"time_s": np.arange(1000) / 100.0}),
            "digital": pd.DataFrame({"time_s": np.arange(1000) / 100.0}),
            "metadata": {
                "fs": 120.5,
                "fs_digital": 120.5,
                "n_samples": 1000,
                "n_digital_samples": 1000,
                "source_file": str(path),
            },
        }

    monkeypatch.setattr(
        "photometry_analysis.io.doric.load_doric", _load_doric
    )
    return _load_doric


# ---------------------------------------------------------------------------
# Unit tests
# ---------------------------------------------------------------------------


def test_behavioral_only_catalog_returns_empty(tmp_path: Path):
    """Catalogs without a ``photometry:`` section emit zero rows + no parquet."""
    project_root = tmp_path
    catalog_path = _make_catalog(
        project_root / "catalogs",
        has_photometry=False,
        source_path="data/raw/clonidine_pilot",
    )
    _make_prereq_tables(project_root, sessions=[])

    out = ingest_streams(catalog_path, project_root, project_root=project_root)

    assert out.empty
    assert not (project_root / "tables" / "streams.parquet").exists()


def test_single_session_four_channels(tmp_path: Path, fake_load_doric):
    """One session × four catalog channels → four streams rows."""
    project_root = tmp_path
    source_path = "raw/test_pilot"
    doric_rel = f"{source_path}/P7763_S001/P7763_S001_Photometry.doric"
    _touch(project_root / doric_rel)
    catalog_path = _make_catalog(
        project_root / "catalogs", has_photometry=True, source_path=source_path
    )
    _make_prereq_tables(project_root, sessions=[("P7763_S001", doric_rel)])

    out = ingest_streams(catalog_path, project_root, project_root=project_root)

    assert len(out) == 4
    assert set(out["stream_name"]) == {"green", "red_VS", "red_DS", "control"}
    assert (out["session_id"] == "P7763_S001").all()
    assert (out["modality"] == "photometry").all()
    assert (out["sampling_kind"] == "dense_uniform").all()
    assert out["sample_rate_hz"].to_list() == pytest.approx([120.5] * 4)
    assert (out["units"] == "V").all()
    assert (out["quality_status"] == "ok").all()
    assert (out["n_channels"] == 1).all()
    assert (out["alignment_id"] == "P7763_S001__ALN_v1").all()
    # stream_id convention.
    assert set(out["stream_id"]) == {
        "P7763_S001__S_green",
        "P7763_S001__S_red_VS",
        "P7763_S001__S_red_DS",
        "P7763_S001__S_control",
    }
    # backend_path is forward-compatible placeholder.
    for _, row in out.iterrows():
        assert row["backend_path"] == f"streams/{row['stream_id']}"

    # Schema validation via the canonical loader.
    StreamsSchema.validate(read_table(project_root, "streams"))


def test_two_sessions(tmp_path: Path, fake_load_doric):
    """Two sessions × four channels → 8 rows, all schema-valid."""
    project_root = tmp_path
    source_path = "raw/test_pilot"
    sessions = [
        ("P7763_S001", f"{source_path}/P7763_S001/P7763_S001_Photometry.doric"),
        ("P7761_S001", f"{source_path}/P7761_S001/P7761_S001_Photometry.doric"),
    ]
    for _sid, doric_rel in sessions:
        _touch(project_root / doric_rel)
    catalog_path = _make_catalog(
        project_root / "catalogs", has_photometry=True, source_path=source_path
    )
    _make_prereq_tables(project_root, sessions=sessions)

    out = ingest_streams(catalog_path, project_root, project_root=project_root)

    assert len(out) == 8
    assert set(out["session_id"]) == {"P7763_S001", "P7761_S001"}
    assert (out.groupby("session_id").size() == 4).all()
    assert out["stream_id"].is_unique
    StreamsSchema.validate(read_table(project_root, "streams"))


def test_session_without_alignment_is_skipped(tmp_path: Path, fake_load_doric):
    """Missing FK target → warn + skip (no streams rows for that session)."""
    project_root = tmp_path
    source_path = "raw/test_pilot"
    doric_rel = f"{source_path}/P7763_S001/P7763_S001_Photometry.doric"
    _touch(project_root / doric_rel)
    catalog_path = _make_catalog(
        project_root / "catalogs", has_photometry=True, source_path=source_path
    )
    # Build prereqs WITHOUT a session_alignment row for P7763_S001.
    _make_prereq_tables(project_root, sessions=[("P7763_S001", doric_rel)])
    _write_table(
        project_root,
        "session_alignment",
        pd.DataFrame([_session_alignment_row(session_id="OTHER_S001")]),
    )

    with pytest.warns(UserWarning, match="No session_alignment row"):
        out = ingest_streams(
            catalog_path, project_root, project_root=project_root
        )

    assert out.empty
    # streams.parquet is still written but empty — that's fine, the row was
    # skipped, not the whole call.
    if (project_root / "tables" / "streams.parquet").exists():
        loaded = read_table(project_root, "streams")
        assert loaded.empty


def test_failed_alignment_still_gets_streams_rows(tmp_path: Path, fake_load_doric):
    """Failed alignment is a *recording* fact, not a *registry* exclusion.

    The streams row exists; loaders enforce failed-alignment at load time
    (SPEC line 565), not at registry time.
    """
    project_root = tmp_path
    source_path = "raw/test_pilot"
    doric_rel = f"{source_path}/P7763_S001/P7763_S001_Photometry.doric"
    _touch(project_root / doric_rel)
    catalog_path = _make_catalog(
        project_root / "catalogs", has_photometry=True, source_path=source_path
    )
    _make_prereq_tables(
        project_root,
        sessions=[("P7763_S001", doric_rel)],
        alignment_status={"P7763_S001": "failed"},
    )

    out = ingest_streams(catalog_path, project_root, project_root=project_root)

    assert len(out) == 4
    assert (out["alignment_id"] == "P7763_S001__ALN_v1").all()


def test_load_doric_failure_skips_session(tmp_path: Path, monkeypatch):
    """If ``load_doric`` raises, the session is skipped with a warning."""
    project_root = tmp_path
    source_path = "raw/test_pilot"
    doric_rel = f"{source_path}/P7763_S001/P7763_S001_Photometry.doric"
    _touch(project_root / doric_rel)
    catalog_path = _make_catalog(
        project_root / "catalogs", has_photometry=True, source_path=source_path
    )
    _make_prereq_tables(project_root, sessions=[("P7763_S001", doric_rel)])

    def _raise(path, **kw):
        raise KeyError("expected dataset not found")

    monkeypatch.setattr("photometry_analysis.io.doric.load_doric", _raise)

    with pytest.warns(UserWarning):  # may match either skip warning
        out = ingest_streams(
            catalog_path, project_root, project_root=project_root
        )

    assert out.empty


def test_rerun_is_idempotent(tmp_path: Path, fake_load_doric):
    """Re-running on the same catalog produces stable on-disk row counts."""
    project_root = tmp_path
    source_path = "raw/test_pilot"
    doric_rel = f"{source_path}/P7763_S001/P7763_S001_Photometry.doric"
    _touch(project_root / doric_rel)
    catalog_path = _make_catalog(
        project_root / "catalogs", has_photometry=True, source_path=source_path
    )
    _make_prereq_tables(project_root, sessions=[("P7763_S001", doric_rel)])

    ingest_streams(catalog_path, project_root, project_root=project_root)
    ingest_streams(catalog_path, project_root, project_root=project_root)

    full = read_table(project_root, "streams")
    assert len(full) == 4
    assert full["stream_id"].is_unique


def test_catalog_with_no_channels_returns_empty(tmp_path: Path, fake_load_doric):
    """Catalog with ``photometry:`` but no ``channels:`` map → empty + warn."""
    project_root = tmp_path
    source_path = "raw/test_pilot"
    doric_rel = f"{source_path}/P7763_S001/P7763_S001_Photometry.doric"
    _touch(project_root / doric_rel)
    catalog_path = _make_catalog(
        project_root / "catalogs",
        has_photometry=True,
        source_path=source_path,
        channels={},  # explicitly empty
    )
    _make_prereq_tables(project_root, sessions=[("P7763_S001", doric_rel)])

    with pytest.warns(UserWarning, match="no photometry.channels"):
        out = ingest_streams(
            catalog_path, project_root, project_root=project_root
        )

    assert out.empty


# ---------------------------------------------------------------------------
# Smoke test against the real photometry_mp_pilot data
# ---------------------------------------------------------------------------


PROJECT_ROOT = Path(__file__).resolve().parents[2]
RAW_DATA_DIR = PROJECT_ROOT / "data" / "raw" / "photometry_mp_pilot"
CANONICAL_TABLES = PROJECT_ROOT / "data" / "tables"
CATALOG = PROJECT_ROOT / "catalogs" / "photometry_mp_pilot.yaml"

PREREQ_TABLES = ("sessions", "raw_files", "session_source_files")

# Photometry sessions that ingest = session folders with a present ``.doric``.
# Lab-store ``.doric`` (P7761 Long; 861 MB Medium) are gitignored, so a fresh
# clone has 2, full lab data has 4 — derive rather than hardcoding 4 (DATA-2).
_N_PHOT_DORIC = len(list(RAW_DATA_DIR.rglob("*.doric")))


@pytest.fixture(scope="module")
def streams_smoke_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Tmp project root with prereq tables + a freshly-run session_alignment.

    Runs ``ingest_clock_alignment`` first so ``session_alignment.parquet``
    exists; then ``ingest_streams`` can run against it.
    """
    if not RAW_DATA_DIR.is_dir():
        pytest.skip(f"Raw photometry data not present at {RAW_DATA_DIR}")
    for name in PREREQ_TABLES:
        if not (CANONICAL_TABLES / f"{name}.parquet").is_file():
            pytest.skip(
                f"Canonical {name}.parquet not present (run Phase 2 ingest first)"
            )
    if not CATALOG.is_file():
        pytest.skip(f"Catalog not present at {CATALOG}")

    root = tmp_path_factory.mktemp("streams_smoke_root")
    tables = root / "tables"
    tables.mkdir(parents=True)
    for name in PREREQ_TABLES:
        shutil.copy2(CANONICAL_TABLES / f"{name}.parquet", tables / f"{name}.parquet")
    # ADR-043: raw resolves under the data root.
    (root / "raw").symlink_to(PROJECT_ROOT / "data" / "raw")
    (root / "photometry_sessions").symlink_to(PROJECT_ROOT / "data" / "photometry_sessions")

    # Bootstrap session_alignment by running the round-1 ingest.
    ingest_clock_alignment(CATALOG, root, project_root=PROJECT_ROOT)
    return root


def test_smoke_ingest_streams_photometry_mp_pilot(streams_smoke_root: Path):
    """Run against the 4 photometry_mp_pilot sessions × 4 channels = 16 rows.

    Every row must FK-resolve to a ``session_alignment`` row (including
    the one with ~170 s residual — registry doesn't filter on quality).
    """
    out = ingest_streams(CATALOG, streams_smoke_root, project_root=PROJECT_ROOT)

    sa = read_table(streams_smoke_root, "session_alignment")
    n_sessions = len(sa)
    assert n_sessions == _N_PHOT_DORIC, f"Expected {_N_PHOT_DORIC} sessions, got {n_sessions}"

    # Per the photometry_mp_pilot catalog: 4 channels per session.
    expected_channels = {"green", "red_VS", "red_DS", "control"}
    assert set(out["stream_name"]) == expected_channels
    assert len(out) == n_sessions * len(expected_channels)

    # All rows photometry / dense_uniform / 1-channel / 'V' / 'ok'.
    assert (out["modality"] == "photometry").all()
    assert (out["sampling_kind"] == "dense_uniform").all()
    assert (out["n_channels"] == 1).all()
    assert (out["units"] == "V").all()
    assert (out["quality_status"] == "ok").all()

    # FK integrity: every alignment_id in streams refers to a real
    # session_alignment row.
    assert set(out["alignment_id"]).issubset(set(sa["alignment_id"]))
    # And we get 4 streams per session_id present in session_alignment.
    assert (out.groupby("session_id").size() == 4).all()

    # PK uniqueness.
    assert out["stream_id"].is_unique

    # Schema validation via the canonical loader.
    StreamsSchema.validate(read_table(streams_smoke_root, "streams"))

    # Sample rate is positive and realistic for Doric NC500 (typ. 50-1000 Hz).
    assert (out["sample_rate_hz"] > 0).all()
    assert (out["sample_rate_hz"] < 10_000).all()
