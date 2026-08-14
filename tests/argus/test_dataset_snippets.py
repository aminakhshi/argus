"""Unit + smoke tests for :meth:`argus.dataset.Dataset.snippets` v1.

# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Dataset" lines 132-133
# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"SnippetBatch" lines 144-160
# SPEC: ANALYSIS_OPERATIONS_v0.35.md §"Snippets" lines 354-372

Phase-8 step-C smoke against synthetic + real ``photometry_mp_pilot``
data. ``load_doric`` is monkeypatched in the unit tests.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from argus.dataset import Dataset
from argus.errors import AlignmentNotApprovedError, ProjectionRequiredError
from argus.grids import make_sampled_grid, register_default_grids
from argus.ingest.clock_alignment import ingest_clock_alignment
from argus.ingest.photometry import ingest_photometry
from argus.ingest.streams import ingest_streams
from argus.loaders import SnippetBatch


# ---------------------------------------------------------------------------
# Fixture helpers (mirror tests/argus/test_ingest_photometry.py)
# ---------------------------------------------------------------------------


def _write_table(root: Path, name: str, df: pd.DataFrame) -> None:
    tables = root / "tables"
    tables.mkdir(parents=True, exist_ok=True)
    df.to_parquet(tables / f"{name}.parquet", index=False)


def _make_catalog(
    catalogs_dir: Path,
    source_path: str,
    channels: dict | None = None,
) -> Path:
    default_channels = {
        "green": {"indicator": "GCaMP8m", "measures": "calcium", "region": "VS"},
        "red_VS": {"indicator": "rDA3m", "measures": "dopamine", "region": "VS"},
        "red_DS": {"indicator": "rDA3m", "measures": "dopamine", "region": "DS"},
        "control": {"type": "isosbestic", "wavelength_nm": 425},
    }
    catalog = {
        "id": "test_pilot",
        "name": "Test Pilot",
        "year": 2026,
        "pi": "test",
        "data": {"source_path": source_path},
        "photometry": {
            "channels": default_channels if channels is None else channels,
            "sync": {
                "digital_channel": "DIO02",
                "behavioral_event": "tone_on_ts",
                "gap_threshold_s": None,
            },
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


def _streams_row(*, session_id, stream_name, fs=100.0):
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


def _event_row(*, event_id, session_id, time_s, event_type="tone_on", trial_number=None):
    animal_id = session_id.split("_")[0]
    return {
        "event_id": event_id,
        "session_id": session_id,
        "animal_id": animal_id,
        "event_type": event_type,
        "label": event_type,
        "trial_number_in_session": trial_number,
        "time_s": time_s,
        "source": "test-fixture",
        "source_ref": None,
        "annotation_status": "approved",
        "notes": None,
    }


def _make_full_fixture(
    tmp_path: Path,
    *,
    sessions: list[tuple[str, list[float]]],  # (session_id, [event_times_s])
    fs: float = 100.0,
    n_samples: int = 1200,
    alignment_status: str = "provisional",
    write_alignment: bool = True,
) -> Path:
    """Build a fully-stocked tmp dataset root with sessions/raw_files/streams/events
    + session-store .h5 files containing known sine-wave signals.

    Returns the dataset root Path. Each session gets 4 photometry channels
    with distinguishable waveforms (sine, cos, 2*sine, constant).
    """
    project_root = tmp_path
    source_path = "raw/test_pilot"

    raw_rows = []
    ssf_rows = []
    session_rows = []
    sa_rows = []
    stream_rows = []
    event_rows = []
    event_counter = 1

    for session_id, event_times in sessions:
        # Touch .doric file so paths resolve.
        doric_rel = f"{source_path}/{session_id}/{session_id}_Photometry.doric"
        (project_root / doric_rel).parent.mkdir(parents=True, exist_ok=True)
        (project_root / doric_rel).write_bytes(b"")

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
        sa_rows.append(_session_alignment_row(session_id=session_id, status=alignment_status))
        for ch in ("green", "red_VS", "red_DS", "control"):
            stream_rows.append(_streams_row(session_id=session_id, stream_name=ch, fs=fs))

        # Events for this session.
        for t in event_times:
            event_rows.append(
                _event_row(
                    event_id=f"EV{event_counter:06d}",
                    session_id=session_id,
                    time_s=t,
                )
            )
            event_counter += 1

    _write_table(project_root, "raw_files", pd.DataFrame(raw_rows))
    _write_table(project_root, "session_source_files", pd.DataFrame(ssf_rows))
    _write_table(project_root, "sessions", pd.DataFrame(session_rows))
    if write_alignment:
        _write_table(project_root, "session_alignment", pd.DataFrame(sa_rows))
    _write_table(
        project_root,
        "streams",
        pd.DataFrame(stream_rows).astype(
            {"n_channels": "Int64", "sample_rate_hz": "float64"}
        ),
    )
    _write_table(project_root, "events", pd.DataFrame(event_rows))

    # Write session-store .h5 files with known signals.
    from argus.store._writer import _write_dense_uniform_stream

    time_s = np.arange(n_samples) / fs
    signal_funcs = {
        "green": np.sin(time_s).astype(np.float32),
        "red_VS": np.cos(time_s).astype(np.float32),
        "red_DS": (2 * np.sin(time_s)).astype(np.float32),
        "control": (np.ones(n_samples) * 0.5).astype(np.float32),
    }
    for session_id, _ in sessions:
        animal_id = session_id.split("_")[0]
        h5_path = project_root / "session_store" / animal_id / f"{session_id}.h5"
        for ch in ("green", "red_VS", "red_DS", "control"):
            _write_dense_uniform_stream(
                h5_path,
                stream_id=f"{session_id}__S_{ch}",
                data=signal_funcs[ch],
                sample_rate_hz=fs,
                t0_session_time_s=0.0,
                channel_labels=(ch,),
                units="V",
                session_attrs={"session_id": session_id, "animal_id": animal_id},
                alignment_attrs={
                    "alignment_id": f"{session_id}__ALN_v1",
                    "status": alignment_status,
                },
            )

    return project_root


# ---------------------------------------------------------------------------
# Unit tests — synthetic
# ---------------------------------------------------------------------------


class TestShapeAndContent:
    """Round-trip the known sine wave through snippets."""

    def test_shape_contract(self, tmp_path: Path):
        # 3 events at 2s, 5s, 8s; one stream; ±1s window @ 100 Hz → 201 samples.
        root = _make_full_fixture(
            tmp_path,
            sessions=[("P7763_S001", [2.0, 5.0, 8.0])],
        )
        ds = Dataset(root)
        sel = ds.events()
        batch = ds.snippets(
            sel,
            streams=["green"],
            window=(-1.0, 1.0),
            alignment_policy="allow_provisional",
        )

        assert isinstance(batch, SnippetBatch)
        assert batch.data.shape == (3, 1, 201)
        assert batch.valid_mask.shape == batch.data.shape
        assert batch.stream_ids == ["green"]
        assert batch.session_ids.tolist() == ["P7763_S001"] * 3
        assert batch.time_axis_s[0] == pytest.approx(-1.0)
        assert batch.time_axis_s[-1] == pytest.approx(1.0)
        np.testing.assert_array_equal(batch.anchor_times_s, [2.0, 5.0, 8.0])

    def test_signal_content_matches_source(self, tmp_path: Path):
        """Snippet at anchor_t=5.0 with window (-1, 1) must equal sin(t)
        for t in [4.0, 6.0]."""
        root = _make_full_fixture(
            tmp_path, sessions=[("P7763_S001", [5.0])]
        )
        ds = Dataset(root)
        sel = ds.events()
        batch = ds.snippets(
            sel,
            streams=["green"],
            window=(-1.0, 1.0),
            alignment_policy="allow_provisional",
        )

        # The source is sin(time_s) sampled at 100 Hz starting at 0.
        # At anchor 5.0 with window (-1, 1) → samples 400..600 inclusive.
        expected = np.sin(np.arange(400, 601) / 100.0).astype(np.float32)
        np.testing.assert_array_almost_equal(
            batch.data[0, 0, :], expected, decimal=6
        )
        assert batch.valid_mask[0, 0, :].all()


class TestEdgeBehavior:
    def test_valid_mask_at_session_edges(self, tmp_path: Path):
        # Anchors near both ends of a 12-second recording.
        root = _make_full_fixture(
            tmp_path, sessions=[("P7763_S001", [0.5, 11.5])]
        )
        ds = Dataset(root)
        sel = ds.events()
        batch = ds.snippets(
            sel,
            streams=["green"],
            window=(-1.0, 1.0),
            alignment_policy="allow_provisional",
        )

        # Entity 0 (anchor 0.5s, window -1..+1) → samples -50..150;
        # the first ~50 samples are out of bounds.
        m0 = batch.valid_mask[0, 0, :]
        assert not m0[0]  # before sample 0
        assert m0[-1]      # well within stream
        # NaN where mask is False, real number where True.
        assert np.isnan(batch.data[0, 0, 0])
        assert not np.isnan(batch.data[0, 0, -1])

        # Entity 1 (anchor 11.5s, end of 12s stream) → tail goes past end.
        m1 = batch.valid_mask[1, 0, :]
        assert m1[0]
        assert not m1[-1]


class TestMultipleStreamsAndSessions:
    def test_multi_stream_single_session(self, tmp_path: Path):
        root = _make_full_fixture(
            tmp_path, sessions=[("P7763_S001", [5.0])]
        )
        ds = Dataset(root)
        sel = ds.events()
        batch = ds.snippets(
            sel,
            streams=["green", "red_VS"],
            window=(-1.0, 1.0),
            alignment_policy="allow_provisional",
        )

        assert batch.data.shape == (1, 2, 201)
        assert batch.stream_ids == ["green", "red_VS"]

        sin_expected = np.sin(np.arange(400, 601) / 100.0).astype(np.float32)
        cos_expected = np.cos(np.arange(400, 601) / 100.0).astype(np.float32)
        np.testing.assert_array_almost_equal(
            batch.data[0, 0, :], sin_expected, decimal=6
        )
        np.testing.assert_array_almost_equal(
            batch.data[0, 1, :], cos_expected, decimal=6
        )

    def test_multi_session(self, tmp_path: Path):
        root = _make_full_fixture(
            tmp_path,
            sessions=[
                ("P7763_S001", [5.0]),
                ("P7761_S001", [3.0, 7.0]),
            ],
        )
        ds = Dataset(root)
        sel = ds.events().order(("session_id", "time_s"))
        batch = ds.snippets(
            sel,
            streams=["green"],
            window=(-1.0, 1.0),
            alignment_policy="allow_provisional",
        )

        # Three entities total; session_ids should map per-row.
        assert batch.data.shape == (3, 1, 201)
        # Both unique sessions present in the source_map.
        assert set(batch.session_ids.tolist()) == {"P7763_S001", "P7761_S001"}
        assert set(batch.source_map["session_id"]) == {
            "P7763_S001",
            "P7761_S001",
        }


# ---------------------------------------------------------------------------
# Alignment policy enforcement
# ---------------------------------------------------------------------------


class TestAlignmentPolicy:
    def test_rejects_failed_alignment_under_any_policy(self, tmp_path: Path):
        root = _make_full_fixture(
            tmp_path,
            sessions=[("P7763_S001", [5.0])],
            alignment_status="failed",
        )
        ds = Dataset(root)
        sel = ds.events()
        for policy in ("approved_only", "strict", "allow_provisional"):
            with pytest.raises(AlignmentNotApprovedError, match="failed"):
                ds.snippets(
                    sel,
                    streams=["green"],
                    window=(-1.0, 1.0),
                    alignment_policy=policy,
                )

    def test_default_approved_only_rejects_provisional(self, tmp_path: Path):
        root = _make_full_fixture(
            tmp_path,
            sessions=[("P7763_S001", [5.0])],
            alignment_status="provisional",
        )
        ds = Dataset(root)
        sel = ds.events()
        # Default policy is approved_only — provisional must raise.
        with pytest.raises(AlignmentNotApprovedError, match="provisional"):
            ds.snippets(sel, streams=["green"], window=(-1.0, 1.0))

    def test_allow_provisional_opts_in(self, tmp_path: Path):
        root = _make_full_fixture(
            tmp_path,
            sessions=[("P7763_S001", [5.0])],
            alignment_status="provisional",
        )
        ds = Dataset(root)
        sel = ds.events()
        batch = ds.snippets(
            sel,
            streams=["green"],
            window=(-1.0, 1.0),
            alignment_policy="allow_provisional",
        )
        assert batch.data.shape == (1, 1, 201)
        assert batch.provenance["alignment_policy"] == "allow_provisional"


# ---------------------------------------------------------------------------
# Source map + provenance
# ---------------------------------------------------------------------------


class TestSourceMap:
    def test_source_map_completeness(self, tmp_path: Path):
        root = _make_full_fixture(
            tmp_path,
            sessions=[("P7763_S001", [5.0]), ("P7761_S001", [3.0])],
        )
        ds = Dataset(root)
        sel = ds.events().order(("session_id", "time_s"))
        batch = ds.snippets(
            sel,
            streams=["green", "red_VS"],
            window=(-1.0, 1.0),
            alignment_policy="allow_provisional",
        )

        sm = batch.source_map
        # 2 entities × 2 streams = 4 rows.
        assert len(sm) == 4
        for col in ("entity_id", "session_id", "stream_id", "raw_file_id", "alignment_id"):
            assert col in sm.columns
            assert sm[col].notna().all()
        # FK sanity: every stream_id is in streams.parquet.
        from argus.tables import read_table
        streams_df = read_table(root, "streams")
        assert set(sm["stream_id"]).issubset(set(streams_df["stream_id"]))


# ---------------------------------------------------------------------------
# v1 NotImplementedErrors
# ---------------------------------------------------------------------------


def _register_grid(ds, grid_id, *, window, fs, anchor_role="self"):
    """Open a run, register one sampled grid, finish; return the grid_id."""
    handle = ds.begin_run("register_test_grid", {})
    spec = make_sampled_grid(
        grid_id, anchor_role=anchor_role, window=window, sample_rate_hz=fs
    )
    ds.register_grid(spec, run_id=handle.run_id)
    handle.finish()
    return grid_id


class TestNamedGrid:
    """snippets(..., grid=...) — Phase 8 named-grid registry (ADR-035).

    # SPEC: ANALYSIS_OPERATIONS_v0.35.md §"Shape consistency" line 756
    # SPEC: DATA_ARCHITECTURE_v0.35.md §"Loader shape rules" lines 1159-1163
    """

    def test_named_grid_fixed_shape_and_signal(self, tmp_path: Path):
        root = _make_full_fixture(tmp_path, sessions=[("P7763_S001", [5.0])])
        ds = Dataset(root)
        _register_grid(ds, "pm_pm1s_100hz_v1", window=(-1.0, 1.0), fs=100.0)
        batch = ds.snippets(
            ds.events(),
            streams=["green"],
            grid="pm_pm1s_100hz_v1",
            alignment_policy="allow_provisional",
        )
        # extract_epochs convention: (-1, 1) @ 100 Hz → 200 samples (exclusive end).
        assert batch.data.shape == (1, 1, 200)
        assert batch.grid_id == "pm_pm1s_100hz_v1"
        assert batch.provenance["grid_id"] == "pm_pm1s_100hz_v1"
        assert batch.provenance["time_axis_hash"] is not None
        np.testing.assert_array_almost_equal(
            batch.time_axis_s, ds.grid("pm_pm1s_100hz_v1").time_axis_s
        )
        # Signal round-trips: green = sin(t); anchor 5.0 → samples 400..599.
        expected = np.sin(np.arange(400, 600) / 100.0).astype(np.float32)
        np.testing.assert_array_almost_equal(batch.data[0, 0, :], expected, decimal=6)
        assert batch.valid_mask[0, 0, :].all()

    def test_grid_axis_differs_from_adhoc_by_one_sample(self, tmp_path: Path):
        # ADR-035: named grid (extract_epochs, exclusive end) = 200; ad-hoc
        # window (inclusive end) = 201. Lock the intentional divergence.
        root = _make_full_fixture(tmp_path, sessions=[("P7763_S001", [5.0])])
        ds = Dataset(root)
        _register_grid(ds, "pm_pm1s_100hz_v1", window=(-1.0, 1.0), fs=100.0)
        sel = ds.events()
        grid_batch = ds.snippets(
            sel, streams=["green"], grid="pm_pm1s_100hz_v1",
            alignment_policy="allow_provisional",
        )
        adhoc_batch = ds.snippets(
            sel, streams=["green"], window=(-1.0, 1.0),
            alignment_policy="allow_provisional",
        )
        assert grid_batch.data.shape[-1] == 200
        assert adhoc_batch.data.shape[-1] == 201
        assert adhoc_batch.grid_id == "_ad_hoc_window_v1"

    def test_default_grid_via_snippets(self, tmp_path: Path):
        # 20 s recording so the [-5, 10] window at anchor 6.0 is fully in-bounds.
        root = _make_full_fixture(
            tmp_path, sessions=[("P7763_S001", [6.0])], n_samples=2000
        )
        ds = Dataset(root)
        register_default_grids(ds)
        batch = ds.snippets(
            ds.events(),
            streams=["green"],
            grid="tone_photometry_100hz_v1",
            alignment_policy="allow_provisional",
        )
        assert batch.data.shape == (1, 1, 1500)  # B3 parity length
        assert batch.grid_id == "tone_photometry_100hz_v1"
        assert batch.valid_mask[0, 0, :].all()

    def test_fs_mismatch_raises_projection_required(self, tmp_path: Path):
        root = _make_full_fixture(tmp_path, sessions=[("P7763_S001", [5.0])])  # 100 Hz
        ds = Dataset(root)
        _register_grid(ds, "pm_50hz_v1", window=(-1.0, 1.0), fs=50.0)
        with pytest.raises(ProjectionRequiredError, match="resampling projection"):
            ds.snippets(
                ds.events(),
                streams=["green"],
                grid="pm_50hz_v1",
                alignment_policy="allow_provisional",
            )

    def test_grid_and_window_conflict_raises(self, tmp_path: Path):
        root = _make_full_fixture(tmp_path, sessions=[("P7763_S001", [5.0])])
        ds = Dataset(root)
        _register_grid(ds, "pm_pm1s_100hz_v1", window=(-1.0, 1.0), fs=100.0)
        with pytest.raises(ValueError, match="either window= or grid="):
            ds.snippets(
                ds.events(),
                streams=["green"],
                grid="pm_pm1s_100hz_v1",
                window=(-2.0, 2.0),
                alignment_policy="allow_provisional",
            )


class TestV1Limitations:
    def test_rejects_interval_selection(self, tmp_path: Path):
        root = _make_full_fixture(
            tmp_path, sessions=[("P7763_S001", [5.0])]
        )
        ds = Dataset(root)
        # Construct an interval selection by hand (no intervals table needed
        # for this NotImplementedError path — the kind check fires first).
        from argus.selection import Selection
        sel = Selection(
            kind="interval",
            ids=np.array(["I000001"]),
            _dataset=ds,
        )
        with pytest.raises(NotImplementedError, match="event selections only"):
            ds.snippets(sel, streams=["green"], window=(-1.0, 1.0))

    def test_rejects_named_anchor(self, tmp_path: Path):
        root = _make_full_fixture(
            tmp_path, sessions=[("P7763_S001", [5.0])]
        )
        ds = Dataset(root)
        sel = ds.events()
        with pytest.raises(NotImplementedError, match="anchor='self'"):
            ds.snippets(
                sel,
                streams=["green"],
                window=(-1.0, 1.0),
                anchor="reward",
                alignment_policy="allow_provisional",
            )


class TestLoaderOrder:
    """Snippet rows preserve input selection order (no implicit sort)."""

    # SPEC: ROADMAP §5 Phase 8 line 350 ("Snippet rows preserve input selection
    # order under shuffling") + IMPLEMENTATION_CONTRACT_v0.35.md traceability
    # test #3 ("Loaded snippet rows preserve input Selection order").
    def test_entity_order_preserved_under_shuffle(self, tmp_path: Path):
        root = _make_full_fixture(
            tmp_path, sessions=[("P7763_S001", [1.0, 2.0, 3.0, 4.0, 5.0])]
        )
        ds = Dataset(root)
        # Deliberately non-sorted input order (not ascending event_id or time).
        shuffled = ["EV000003", "EV000001", "EV000005", "EV000002", "EV000004"]
        sel = ds.selection_from_ids("event", np.asarray(shuffled))
        batch = ds.snippets(
            sel, streams=["green"], window=(-0.5, 0.5),
            alignment_policy="allow_provisional",
        )
        # entity_ids come back in the exact shuffled input order.
        assert list(batch.entity_ids) == shuffled
        # anchor times track that order (EV3->3.0, EV1->1.0, EV5->5.0, ...).
        np.testing.assert_array_equal(batch.anchor_times_s, [3.0, 1.0, 5.0, 2.0, 4.0])
        # source_map rows are keyed by entity_id (identity), so each entity's
        # row is recoverable regardless of order.
        assert set(batch.source_map["entity_id"]) == set(shuffled)


# ---------------------------------------------------------------------------
# Smoke test against the real photometry_mp_pilot data
# ---------------------------------------------------------------------------


PROJECT_ROOT = Path(__file__).resolve().parents[2]
RAW_DATA_DIR = PROJECT_ROOT / "data" / "raw" / "photometry_mp_pilot"
CANONICAL_TABLES = PROJECT_ROOT / "data" / "tables"
CATALOG = PROJECT_ROOT / "catalogs" / "photometry_mp_pilot.yaml"

PREREQ_TABLES = ("sessions", "raw_files", "session_source_files", "events")


@pytest.fixture(scope="module")
def snippets_smoke_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Tmp project root populated end-to-end against real photometry_mp_pilot data."""
    if not RAW_DATA_DIR.is_dir():
        pytest.skip(f"Raw photometry data not present at {RAW_DATA_DIR}")
    for name in PREREQ_TABLES:
        if not (CANONICAL_TABLES / f"{name}.parquet").is_file():
            pytest.skip(
                f"Canonical {name}.parquet not present (run Phase 2/3 ingest first)"
            )
    if not CATALOG.is_file():
        pytest.skip(f"Catalog not present at {CATALOG}")

    root = tmp_path_factory.mktemp("snippets_smoke_root")
    tables = root / "tables"
    tables.mkdir(parents=True)
    for name in PREREQ_TABLES:
        shutil.copy2(CANONICAL_TABLES / f"{name}.parquet", tables / f"{name}.parquet")
    # ADR-043: raw resolves under the data root.
    (root / "raw").symlink_to(PROJECT_ROOT / "data" / "raw")
    (root / "photometry_sessions").symlink_to(PROJECT_ROOT / "data" / "photometry_sessions")

    # Full Phase 8 ingest chain.
    ingest_clock_alignment(CATALOG, root, project_root=PROJECT_ROOT)
    ingest_streams(CATALOG, root, project_root=PROJECT_ROOT)
    ingest_photometry(CATALOG, root, project_root=PROJECT_ROOT)
    return root


def test_smoke_snippets_photometry_mp_pilot(snippets_smoke_root: Path):
    """Read green-channel snippets for one session's first 10 events."""
    ds = Dataset(snippets_smoke_root)
    # Pick one session with at least 10 events.
    events = ds.table("events")
    # The fixture excludes any session without a session_alignment row.
    from argus.tables import read_table
    sa = read_table(snippets_smoke_root, "session_alignment")
    valid_sessions = set(sa["session_id"])
    events = events[events["session_id"].isin(valid_sessions)]
    target_session = events["session_id"].iloc[0]
    events_subset = events[events["session_id"] == target_session].head(10)
    sel = ds.selection_from_ids("event", events_subset["event_id"].to_numpy())

    batch = ds.snippets(
        sel,
        streams=["green"],
        window=(-2.0, 5.0),
        alignment_policy="allow_provisional",
    )

    assert batch.data.shape == (len(events_subset), 1, batch.time_axis_s.size)
    assert batch.stream_ids == ["green"]
    # Most snippets should be fully in-bounds → valid_mask should be mostly True.
    in_bounds_frac = batch.valid_mask.mean()
    assert in_bounds_frac > 0.8, (
        f"Expected >80% of samples in-bounds; got {in_bounds_frac:.2%}"
    )
    assert batch.provenance["alignment_policy"] == "allow_provisional"
    assert batch.provenance["window_s"] == (-2.0, 5.0)
