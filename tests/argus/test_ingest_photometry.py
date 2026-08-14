"""Unit + smoke tests for :func:`argus.ingest.photometry.ingest_photometry`.

# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"View and ingestion functions" line 1065
# SPEC: CODE_EXAMPLES_v0.35.md §"Ingesting photometry and alignment" lines 718-733
# SPEC: DATA_ARCHITECTURE_v0.35.md §"Session store" lines 665-707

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

from argus.dataset import Dataset
from argus.ingest.clock_alignment import ingest_clock_alignment
from argus.ingest.photometry import ingest_photometry
from argus.ingest.streams import ingest_streams
from argus.store import SessionStoreReader
from argus.tables import read_table


# ---------------------------------------------------------------------------
# Fixture helpers (parallel to test_phase8_ingest_streams.py)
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


def _streams_row(*, session_id, stream_name, fs=120.5):
    stream_id = f"{session_id}__S_{stream_name}"
    return {
        "stream_id": stream_id,
        "session_id": session_id,
        "stream_name": stream_name,
        "modality": "photometry",
        "sampling_kind": "dense_uniform",
        "n_channels": 1,
        "sample_rate_hz": fs,
        "units": "V",
        "alignment_id": f"{session_id}__ALN_v1",
        "backend_path": f"streams/{stream_id}",
        "quality_status": "ok",
        "notes": None,
    }


def _make_prereq_tables(
    project_root: Path,
    sessions: list[tuple[str, str]],  # (session_id, doric_rel)
    channels: list[str] = ("green", "red_VS", "red_DS", "control"),
    write_streams: bool = True,
    write_alignment: bool = True,
) -> None:
    raw_rows = []
    ssf_rows = []
    session_rows = []
    sa_rows = []
    stream_rows = []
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
        sa_rows.append(_session_alignment_row(session_id=session_id))
        for ch in channels:
            stream_rows.append(_streams_row(session_id=session_id, stream_name=ch))

    _write_table(project_root, "raw_files", pd.DataFrame(raw_rows))
    _write_table(project_root, "session_source_files", pd.DataFrame(ssf_rows))
    _write_table(project_root, "sessions", pd.DataFrame(session_rows))
    if write_alignment:
        _write_table(project_root, "session_alignment", pd.DataFrame(sa_rows))
    if write_streams:
        _write_table(project_root, "streams", pd.DataFrame(stream_rows))


def _touch(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")


@pytest.fixture
def fake_load_doric(monkeypatch):
    """Monkeypatch ``load_doric`` to return deterministic per-channel signals."""

    def _load_doric(path, **kw):
        n = 1000
        time_s = np.arange(n) / 100.0  # 100 Hz device clock
        # Distinguishable per-channel waveforms so we can verify
        # round-trip is column-correct, not just shape-correct.
        signals = pd.DataFrame(
            {
                "time_s": time_s,
                "green": np.sin(time_s).astype(np.float32),
                "red_VS": np.cos(time_s).astype(np.float32),
                "red_DS": (2 * np.sin(time_s)).astype(np.float32),
                "control": np.ones(n, dtype=np.float32) * 0.5,
            }
        )
        return {
            "signals": signals,
            "digital": pd.DataFrame({"time_s": time_s}),
            "metadata": {
                "fs": 100.0,
                "fs_digital": 100.0,
                "n_samples": n,
                "n_digital_samples": n,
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


def test_behavioral_only_catalog_no_session_store(tmp_path: Path):
    """Catalogs without a ``photometry:`` section produce no files + empty dict."""
    project_root = tmp_path
    catalog_path = _make_catalog(
        project_root / "catalogs",
        has_photometry=False,
        source_path="data/raw/clonidine_pilot",
    )
    _make_prereq_tables(project_root, sessions=[], write_streams=False)

    out = ingest_photometry(catalog_path, project_root, project_root=project_root)

    assert out == {}
    assert not (project_root / "session_store").exists()


def test_skips_session_when_streams_row_absent(tmp_path: Path, fake_load_doric):
    """Sessions with no streams.parquet rows are silently skipped."""
    project_root = tmp_path
    source_path = "raw/test_pilot"
    sessions = [
        ("P7763_S001", f"{source_path}/P7763_S001/P7763_S001_Photometry.doric"),
        ("P7761_S001", f"{source_path}/P7761_S001/P7761_S001_Photometry.doric"),
    ]
    for _, doric_rel in sessions:
        _touch(project_root / doric_rel)
    catalog_path = _make_catalog(
        project_root / "catalogs", has_photometry=True, source_path=source_path
    )
    # Build prereq tables for both sessions...
    _make_prereq_tables(project_root, sessions=sessions)
    # ...then overwrite streams.parquet with rows for only P7763_S001.
    streams_subset = pd.DataFrame(
        [
            _streams_row(session_id="P7763_S001", stream_name=ch)
            for ch in ("green", "red_VS", "red_DS", "control")
        ]
    ).astype({"n_channels": "Int64", "sample_rate_hz": "float64"})
    _write_table(project_root, "streams", streams_subset)

    out = ingest_photometry(catalog_path, project_root, project_root=project_root)

    # Only the session with streams rows materializes.
    assert out == {"P7763_S001": 4}
    assert (
        project_root / "session_store" / "P7763" / "P7763_S001.h5"
    ).is_file()
    assert not (
        project_root / "session_store" / "P7761" / "P7761_S001.h5"
    ).exists()


def test_single_session_four_channels(tmp_path: Path, fake_load_doric):
    """One session × four catalog channels → one .h5 with four /streams groups."""
    project_root = tmp_path
    source_path = "raw/test_pilot"
    doric_rel = f"{source_path}/P7763_S001/P7763_S001_Photometry.doric"
    _touch(project_root / doric_rel)
    catalog_path = _make_catalog(
        project_root / "catalogs", has_photometry=True, source_path=source_path
    )
    _make_prereq_tables(project_root, sessions=[("P7763_S001", doric_rel)])

    out = ingest_photometry(catalog_path, project_root, project_root=project_root)

    assert out == {"P7763_S001": 4}

    h5_path = project_root / "session_store" / "P7763" / "P7763_S001.h5"
    assert h5_path.is_file()

    reader = SessionStoreReader(h5_path)
    assert reader.list_streams() == sorted(
        [
            "P7763_S001__S_control",
            "P7763_S001__S_green",
            "P7763_S001__S_red_DS",
            "P7763_S001__S_red_VS",
        ]
    )


def test_payload_round_trip_matches_source_signals(
    tmp_path: Path, fake_load_doric
):
    """Round-trip: data + sample_rate + channel_labels + units + t0 all match."""
    project_root = tmp_path
    source_path = "raw/test_pilot"
    doric_rel = f"{source_path}/P7763_S001/P7763_S001_Photometry.doric"
    _touch(project_root / doric_rel)
    catalog_path = _make_catalog(
        project_root / "catalogs", has_photometry=True, source_path=source_path
    )
    _make_prereq_tables(project_root, sessions=[("P7763_S001", doric_rel)])

    ingest_photometry(catalog_path, project_root, project_root=project_root)

    h5_path = project_root / "session_store" / "P7763" / "P7763_S001.h5"

    # Independently compute what load_doric would have returned.
    expected = fake_load_doric(project_root / doric_rel)

    with SessionStoreReader(h5_path) as r:
        for ch in ("green", "red_VS", "red_DS", "control"):
            payload = r.read_stream(f"P7763_S001__S_{ch}")
            np.testing.assert_array_equal(
                payload.data, expected["signals"][ch].to_numpy()
            )
            assert payload.sample_rate_hz == pytest.approx(100.0)
            assert payload.t0_session_time_s == pytest.approx(0.0)
            assert payload.channel_labels == (ch,)
            assert payload.attributes["units"] == "V"
            assert payload.attributes["sampling_kind"] == "dense_uniform"


def test_writes_session_and_alignment_attrs(tmp_path: Path, fake_load_doric):
    """``/session/metadata`` + ``/session/alignment`` populated from canonical tables."""
    project_root = tmp_path
    source_path = "raw/test_pilot"
    doric_rel = f"{source_path}/P7763_S001/P7763_S001_Photometry.doric"
    _touch(project_root / doric_rel)
    catalog_path = _make_catalog(
        project_root / "catalogs", has_photometry=True, source_path=source_path
    )
    _make_prereq_tables(project_root, sessions=[("P7763_S001", doric_rel)])

    ingest_photometry(catalog_path, project_root, project_root=project_root)

    h5_path = project_root / "session_store" / "P7763" / "P7763_S001.h5"
    with SessionStoreReader(h5_path) as r:
        meta = r.session_metadata()
        align = r.session_alignment()

    assert meta["session_id"] == "P7763_S001"
    assert meta["animal_id"] == "P7763"
    assert meta["doric_source_file"].endswith("P7763_S001_Photometry.doric")
    # `created_at` is auto-injected by the writer.
    assert "created_at" in meta

    assert align["alignment_id"] == "P7763_S001__ALN_v1"
    assert align["method"] == "TTL solve"
    assert align["transform_model"] == "affine drift"
    assert align["status"] == "provisional"


def test_with_dataset_opens_one_run_per_session(tmp_path: Path, fake_load_doric):
    """``ds=Dataset(root)`` → one ``ingest_photometry_session_store_v1`` run per session."""
    project_root = tmp_path
    source_path = "raw/test_pilot"
    sessions = [
        ("P7763_S001", f"{source_path}/P7763_S001/P7763_S001_Photometry.doric"),
        ("P7761_S001", f"{source_path}/P7761_S001/P7761_S001_Photometry.doric"),
    ]
    for _, doric_rel in sessions:
        _touch(project_root / doric_rel)
    catalog_path = _make_catalog(
        project_root / "catalogs", has_photometry=True, source_path=source_path
    )
    _make_prereq_tables(project_root, sessions=sessions)

    ds = Dataset(project_root)
    ingest_photometry(
        catalog_path, project_root, project_root=project_root, ds=ds
    )

    runs = read_table(project_root, "analysis_runs")
    name_runs = runs[runs["run_name"] == "ingest_photometry_session_store_v1"]
    assert len(name_runs) == 2
    import json
    session_ids = {
        json.loads(p)["session_id"] for p in name_runs["parameters_json"]
    }
    assert session_ids == {"P7763_S001", "P7761_S001"}


def test_re_ingest_replaces_file(tmp_path: Path, fake_load_doric):
    """Running ingest twice doesn't raise; second run replaces the .h5."""
    project_root = tmp_path
    source_path = "raw/test_pilot"
    doric_rel = f"{source_path}/P7763_S001/P7763_S001_Photometry.doric"
    _touch(project_root / doric_rel)
    catalog_path = _make_catalog(
        project_root / "catalogs", has_photometry=True, source_path=source_path
    )
    _make_prereq_tables(project_root, sessions=[("P7763_S001", doric_rel)])

    ingest_photometry(catalog_path, project_root, project_root=project_root)
    # Second run must succeed despite the writer being non-idempotent at
    # the stream level — the function deletes the file first.
    out = ingest_photometry(
        catalog_path, project_root, project_root=project_root
    )

    assert out == {"P7763_S001": 4}
    h5_path = project_root / "session_store" / "P7763" / "P7763_S001.h5"
    reader = SessionStoreReader(h5_path)
    assert len(reader.list_streams()) == 4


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
def photometry_smoke_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Tmp project root with prereq tables + a freshly-run streams/alignment chain."""
    if not RAW_DATA_DIR.is_dir():
        pytest.skip(f"Raw photometry data not present at {RAW_DATA_DIR}")
    for name in PREREQ_TABLES:
        if not (CANONICAL_TABLES / f"{name}.parquet").is_file():
            pytest.skip(
                f"Canonical {name}.parquet not present (run Phase 2 ingest first)"
            )
    if not CATALOG.is_file():
        pytest.skip(f"Catalog not present at {CATALOG}")

    root = tmp_path_factory.mktemp("photometry_smoke_root")
    tables = root / "tables"
    tables.mkdir(parents=True)
    for name in PREREQ_TABLES:
        shutil.copy2(CANONICAL_TABLES / f"{name}.parquet", tables / f"{name}.parquet")
    # ADR-043: raw resolves under the data root.
    (root / "raw").symlink_to(PROJECT_ROOT / "data" / "raw")
    (root / "photometry_sessions").symlink_to(PROJECT_ROOT / "data" / "photometry_sessions")

    # Bootstrap alignment + streams against this catalog.
    ingest_clock_alignment(CATALOG, root, project_root=PROJECT_ROOT)
    ingest_streams(CATALOG, root, project_root=PROJECT_ROOT)
    return root


def test_smoke_ingest_photometry_mp_pilot(photometry_smoke_root: Path):
    """4 sessions × 4 channels → 4 .h5 files, 4 streams each."""
    root = photometry_smoke_root

    out = ingest_photometry(CATALOG, root, project_root=PROJECT_ROOT)

    streams = read_table(root, "streams")
    expected_session_ids = sorted(streams["session_id"].unique())
    assert len(expected_session_ids) == _N_PHOT_DORIC
    assert set(out.keys()) == set(expected_session_ids)
    # Per the catalog: 4 channels per session.
    assert all(n == 4 for n in out.values())

    # Per-file: SessionStoreReader returns the 4 expected channels.
    expected_channels = {"green", "red_VS", "red_DS", "control"}
    for session_id in expected_session_ids:
        animal_id = session_id.split("_")[0]
        h5_path = root / "session_store" / animal_id / f"{session_id}.h5"
        assert h5_path.is_file(), f"Missing {h5_path}"
        reader = SessionStoreReader(h5_path)
        listed = reader.list_streams()
        # stream_ids of the form "{session_id}__S_{channel}".
        listed_channels = {sid.split("__S_", 1)[1] for sid in listed}
        assert listed_channels == expected_channels

        # Sanity: read one stream and check shape + dtype + metadata.
        payload = reader.read_stream(f"{session_id}__S_green")
        assert payload.data.ndim == 1
        assert payload.data.size > 0
        assert payload.sample_rate_hz is not None
        assert payload.sample_rate_hz > 0
        assert payload.channel_labels == ("green",)
        assert payload.attributes["units"] == "V"
