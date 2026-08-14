"""Tests for per-sample provenance tracing — :meth:`Dataset.trace_sample`.

# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 531 (method signature)
# SPEC: CODE_EXAMPLES_v0.35.md lines 777-788 ("Expected contents")
# SPEC: IMPLEMENTATION_CONTRACT_v0.35.md lines 364, 367 (Traceability tests #1, #4)
# SPEC: DATA_ARCHITECTURE_v0.35.md lines 1002-1015 (source_record_map lineage)

The return dict is the *union* of the two canonical lists (CODE_EXAMPLES adds
``anchor_event_id``/``clock_transform_id``; IMPLEMENTATION_CONTRACT adds
``grid_id``/``projection_id``) — 12 keys, all typed IDs, never folder paths.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from argus.dataset import Dataset

# Reuse the canonical fixture builders (tests/argus is a package).
from tests.argus.test_dataset_snippets import (
    _make_full_fixture,
    _register_grid,
    _ssf_row,
    _write_table,
)

_SESSION = "P7763_S001"
_ANIMAL = "P7763"

# The 12 canonical keys (union of CODE_EXAMPLES 777-788 + IMPLEMENTATION_CONTRACT 364).
_CANONICAL_KEYS = {
    "entity_id",
    "stream_id",
    "session_id",
    "animal_id",
    "absolute_session_time_s",
    "anchor_event_id",
    "grid_id",
    "projection_id",
    "signal_source_file_id",
    "behavior_source_file_id",
    "alignment_id",
    "clock_transform_id",
}


def _clock_sources_rows(session_id: str) -> list[dict]:
    """Mirror argus.ingest.clock_alignment._build_clock_sources_rows."""
    return [
        {
            "clock_id": f"{session_id}__C_task",
            "session_id": session_id,
            "clock_name": "med_pc_task_clock",
            "clock_type": "task",
            "native_units": "seconds",
            "notes": None,
        },
        {
            "clock_id": f"{session_id}__C_photo",
            "session_id": session_id,
            "clock_name": "doric_clock",
            "clock_type": "photometry",
            "native_units": "samples",
            "notes": None,
        },
    ]


def _clock_transform_row(session_id: str) -> dict:
    """Mirror argus.ingest.clock_alignment._build_clock_transform_row_provisional."""
    return {
        "clock_transform_id": f"{session_id}__T_photo_to_task_v1",
        "session_id": session_id,
        "source_clock_id": f"{session_id}__C_photo",
        "target_clock_id": f"{session_id}__C_task",
        "method": "TTL fit",
        "parameters_json": "{}",
        "residual_error_ms": 1.0,
        "status": "provisional",
        "source_run_id": None,
    }


def _build_trace_fixture(
    tmp_path: Path,
    *,
    sessions=(("P7763_S001", (2.0, 5.0, 8.0)),),
) -> Path:
    """Full snippets fixture + the three tables trace_sample reads.

    Adds, on top of :func:`_make_full_fixture`:
    - ``source_record_map`` — each event ``created_from`` the session's
      *primary* behavior file (the per-entity lineage trace_sample uses).
    - a *second* ``primary_behavior`` ``session_source_files`` row per session,
      so a naive session-level role lookup would be ambiguous — proving
      trace_sample resolves the specific file via ``source_record_map``.
    - ``clock_sources`` (task + photometry) and ``clock_transforms``
      (photometry → task) per session.
    """
    sessions = [(sid, list(times)) for sid, times in sessions]
    root = _make_full_fixture(tmp_path, sessions=sessions)

    events = pd.read_parquet(root / "tables" / "events.parquet")

    # source_record_map: one created_from row per event → session primary file.
    srm_rows = [
        {
            "canonical_kind": "event",
            "canonical_id": ev["event_id"],
            "raw_file_id": f"RF_beh_{ev['session_id']}",
            "source_record_id": "1",
            "ingest_run_id": "IRUN_test_fixture",
            "source_role": "created_from",
        }
        for _, ev in events.iterrows()
    ]
    _write_table(root, "source_record_map", pd.DataFrame(srm_rows))

    # A second primary_behavior link per session (the disambiguation foil).
    ssf_path = root / "tables" / "session_source_files.parquet"
    ssf = pd.read_parquet(ssf_path)
    extra_ssf = []
    for session_id, _ in sessions:
        extra_ssf.append(
            _ssf_row(session_id=session_id, raw_file_id=f"RF_beh_{session_id}",
                     role="primary_behavior")
        )
        extra_ssf.append(
            _ssf_row(session_id=session_id, raw_file_id=f"RF_beh2_{session_id}",
                     role="primary_behavior")
        )
    pd.concat([ssf, pd.DataFrame(extra_ssf)], ignore_index=True).to_parquet(
        ssf_path, index=False
    )

    # clock tables.
    cs_rows, ct_rows = [], []
    for session_id, _ in sessions:
        cs_rows.extend(_clock_sources_rows(session_id))
        ct_rows.append(_clock_transform_row(session_id))
    _write_table(root, "clock_sources", pd.DataFrame(cs_rows))
    _write_table(
        root,
        "clock_transforms",
        pd.DataFrame(ct_rows).astype({"residual_error_ms": "float64"}),
    )
    return root


def _snippets(ds: Dataset, **kw):
    """events() → snippets() with the provisional-pilot opt-in."""
    sel = ds.events()
    kw.setdefault("alignment_policy", "allow_provisional")
    return ds.snippets(sel, **kw)


# ---------------------------------------------------------------------------
# Return contract
# ---------------------------------------------------------------------------


class TestReturnContract:
    def test_returns_exactly_the_twelve_canonical_keys(self, tmp_path: Path):
        # SPEC: CODE_EXAMPLES 777-788 ∪ IMPLEMENTATION_CONTRACT 364.
        root = _build_trace_fixture(tmp_path)
        ds = Dataset(root)
        batch = _snippets(ds, streams=["green"], window=(-1.0, 1.0))
        trace = ds.trace_sample(batch, entity_index=0, stream="green", time_index=0)
        assert set(trace) == _CANONICAL_KEYS

    def test_values_match_batch_and_tables(self, tmp_path: Path):
        # Entity 1 = EV @ anchor 5.0; time_index 100 of a (-1,1)@100Hz axis = 0.0 s.
        root = _build_trace_fixture(tmp_path)
        ds = Dataset(root)
        batch = _snippets(ds, streams=["green"], window=(-1.0, 1.0))

        i = 1
        trace = ds.trace_sample(batch, entity_index=i, stream="green", time_index=100)

        assert trace["entity_id"] == str(batch.entity_ids[i])
        assert trace["anchor_event_id"] == str(batch.anchor_event_ids[i])
        assert trace["session_id"] == _SESSION
        assert trace["animal_id"] == _ANIMAL
        assert trace["stream_id"] == f"{_SESSION}__S_green"
        assert trace["signal_source_file_id"] == f"RF_doric_{_SESSION}"
        assert trace["alignment_id"] == f"{_SESSION}__ALN_v1"
        assert trace["grid_id"] == "_ad_hoc_window_v1"
        assert trace["projection_id"] is None
        # absolute = anchor (5.0) + relative (time_axis[100] = 0.0).
        assert trace["absolute_session_time_s"] == pytest.approx(5.0, abs=1e-9)

    def test_absolute_time_tracks_time_index(self, tmp_path: Path):
        root = _build_trace_fixture(tmp_path)
        ds = Dataset(root)
        batch = _snippets(ds, streams=["green"], window=(-1.0, 1.0))
        # time_index 150 → time_axis = -1 + 150/100 = 0.5 → 5.0 + 0.5.
        trace = ds.trace_sample(batch, entity_index=1, stream="green", time_index=150)
        expected = float(batch.anchor_times_s[1] + batch.time_axis_s[150])
        assert trace["absolute_session_time_s"] == pytest.approx(expected, abs=1e-9)
        assert trace["absolute_session_time_s"] == pytest.approx(5.5, abs=1e-9)

    def test_values_are_plain_python_types(self, tmp_path: Path):
        root = _build_trace_fixture(tmp_path)
        ds = Dataset(root)
        batch = _snippets(ds, streams=["green"], window=(-1.0, 1.0))
        trace = ds.trace_sample(batch, entity_index=0, stream="green", time_index=0)
        assert isinstance(trace["absolute_session_time_s"], float)
        for key in _CANONICAL_KEYS - {"absolute_session_time_s"}:
            assert trace[key] is None or isinstance(trace[key], str), key


# ---------------------------------------------------------------------------
# Source-file tracing
# ---------------------------------------------------------------------------


class TestSourceFiles:
    def test_behavior_file_via_source_record_map_disambiguates(self, tmp_path: Path):
        # SPEC: DATA_ARCHITECTURE 1002-1015 — per-entity created_from lineage.
        # The session has TWO primary_behavior files; the per-entity
        # source_record_map row picks the specific one (a session-level role
        # lookup would be ambiguous).
        root = _build_trace_fixture(tmp_path)
        ds = Dataset(root)
        batch = _snippets(ds, streams=["green"], window=(-1.0, 1.0))
        trace = ds.trace_sample(batch, entity_index=2, stream="green", time_index=0)
        assert trace["behavior_source_file_id"] == f"RF_beh_{_SESSION}"

    def test_signal_source_traceable_without_folder_path(self, tmp_path: Path):
        # SPEC: IMPLEMENTATION_CONTRACT 367 — trace to source file w/o folder path.
        root = _build_trace_fixture(tmp_path)
        ds = Dataset(root)
        batch = _snippets(ds, streams=["red_VS"], window=(-1.0, 1.0))
        trace = ds.trace_sample(batch, entity_index=0, stream="red_VS", time_index=0)
        sig = trace["signal_source_file_id"]
        assert sig == f"RF_doric_{_SESSION}"
        # It is an ID, not a path: no separators.
        assert "/" not in sig and "\\" not in sig

    def test_clock_transform_resolved_via_photometry_clock(self, tmp_path: Path):
        root = _build_trace_fixture(tmp_path)
        ds = Dataset(root)
        batch = _snippets(ds, streams=["green"], window=(-1.0, 1.0))
        trace = ds.trace_sample(batch, entity_index=0, stream="green", time_index=0)
        assert trace["clock_transform_id"] == f"{_SESSION}__T_photo_to_task_v1"

    def test_missing_lineage_tables_yield_none(self, tmp_path: Path):
        # Without source_record_map / clock tables, those fields are None
        # (graceful), but the rest still resolves.
        root = _make_full_fixture(tmp_path, sessions=[(_SESSION, [5.0])])
        ds = Dataset(root)
        batch = _snippets(ds, streams=["green"], window=(-1.0, 1.0))
        trace = ds.trace_sample(batch, entity_index=0, stream="green", time_index=0)
        assert trace["behavior_source_file_id"] is None
        assert trace["clock_transform_id"] is None
        assert trace["signal_source_file_id"] == f"RF_doric_{_SESSION}"
        assert trace["animal_id"] == _ANIMAL


# ---------------------------------------------------------------------------
# Named-grid path + multi-stream resolution
# ---------------------------------------------------------------------------


class TestGridAndStreams:
    def test_grid_id_flows_from_named_grid(self, tmp_path: Path):
        root = _build_trace_fixture(tmp_path)
        ds = Dataset(root)
        _register_grid(ds, "pm_pm1s_100hz_v1", window=(-1.0, 1.0), fs=100.0)
        batch = _snippets(ds, streams=["green"], grid="pm_pm1s_100hz_v1")
        trace = ds.trace_sample(batch, entity_index=0, stream="green", time_index=0)
        assert trace["grid_id"] == "pm_pm1s_100hz_v1"
        assert trace["grid_id"] == batch.grid_id

    def test_stream_by_name_and_by_index_agree(self, tmp_path: Path):
        root = _build_trace_fixture(tmp_path)
        ds = Dataset(root)
        batch = _snippets(ds, streams=["green", "red_VS"], window=(-1.0, 1.0))
        by_name = ds.trace_sample(batch, entity_index=0, stream="red_VS", time_index=0)
        by_index = ds.trace_sample(batch, entity_index=0, stream=1, time_index=0)
        assert by_name == by_index
        assert by_name["stream_id"] == f"{_SESSION}__S_red_VS"


# ---------------------------------------------------------------------------
# Failure checks
# ---------------------------------------------------------------------------


class TestFailureChecks:
    @pytest.fixture()
    def batch_and_ds(self, tmp_path: Path):
        root = _build_trace_fixture(tmp_path)
        ds = Dataset(root)
        batch = _snippets(ds, streams=["green"], window=(-1.0, 1.0))
        return ds, batch

    def test_entity_index_out_of_range_raises(self, batch_and_ds):
        ds, batch = batch_and_ds
        with pytest.raises(IndexError, match="entity_index"):
            ds.trace_sample(batch, entity_index=99, stream="green", time_index=0)

    def test_time_index_out_of_range_raises(self, batch_and_ds):
        ds, batch = batch_and_ds
        with pytest.raises(IndexError, match="time_index"):
            ds.trace_sample(batch, entity_index=0, stream="green", time_index=9999)

    def test_unknown_stream_name_raises(self, batch_and_ds):
        ds, batch = batch_and_ds
        with pytest.raises(ValueError, match="unknown stream"):
            ds.trace_sample(batch, entity_index=0, stream="nope", time_index=0)

    def test_stream_index_out_of_range_raises(self, batch_and_ds):
        ds, batch = batch_and_ds
        with pytest.raises(IndexError, match="stream index"):
            ds.trace_sample(batch, entity_index=0, stream=7, time_index=0)
