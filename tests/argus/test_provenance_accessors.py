"""Tests for the Phase-8 read-side provenance accessors on Dataset.

# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Required public methods" lines 527-532
# SPEC: CODE_EXAMPLES_v0.35.md lines 739-745 (source_files), 790-797 (interval_at)
# SPEC: IMPLEMENTATION_CONTRACT_v0.35.md line 365 (interval_at returns correct trial/block)
# SPEC: ANALYSIS_OPERATIONS_v0.35.md line 341 (half-open [start, end))
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from argus.dataset import Dataset
from argus.selection import Selection

from tests.argus.test_dataset_snippets import (
    _event_row,
    _raw_file_row,
    _session_row,
    _ssf_row,
    _streams_row,
    _write_table,
)

_SESSION = "P7763_S001"
_ANIMAL = "P7763"
_SRC = "raw/test_pilot"


def _interval_row(*, interval_id, session_id, interval_type, start, end):
    return {
        "interval_id": interval_id,
        "session_id": session_id,
        "interval_type": interval_type,
        "label": interval_type,
        "start_time_s": start,
        "end_time_s": end,
        "source": "test-fixture",
        "source_ref": None,
        "annotation_status": "approved",
        "notes": None,
    }


def _srm_row(*, kind, canonical_id, raw_file_id):
    return {
        "canonical_kind": kind,
        "canonical_id": canonical_id,
        "raw_file_id": raw_file_id,
        "source_record_id": "1",
        "ingest_run_id": "IRUN_test_fixture",
        "source_role": "created_from",
    }


def _build_fixture(tmp_path: Path) -> Path:
    root = tmp_path

    raw_rows = [
        _raw_file_row(raw_file_id="RF_doric", original_path=f"{_SRC}/x.doric",
                      file_kind="photometry_raw", modality="photometry", content_hash="a" * 64),
        _raw_file_row(raw_file_id="RF_beh", original_path=f"{_SRC}/x_BEH.csv",
                      file_kind="photometry_csv", modality="behavior", content_hash="b" * 64),
        _raw_file_row(raw_file_id="RF_video", original_path=f"{_SRC}/x.mp4",
                      file_kind="video_raw", modality="video", content_hash="c" * 64),
    ]
    ssf_rows = [
        _ssf_row(session_id=_SESSION, raw_file_id="RF_doric", role="photometry"),
        _ssf_row(session_id=_SESSION, raw_file_id="RF_beh", role="primary_behavior"),
        _ssf_row(session_id=_SESSION, raw_file_id="RF_video", role="video"),
    ]
    event_rows = [
        _event_row(event_id="EV000001", session_id=_SESSION, time_s=2.0, event_type="reward"),
        _event_row(event_id="EV000002", session_id=_SESSION, time_s=5.0, event_type="reward"),
    ]
    interval_rows = [
        _interval_row(interval_id="TR1", session_id=_SESSION, interval_type="trial", start=0.0, end=3.0),
        _interval_row(interval_id="TR2", session_id=_SESSION, interval_type="trial", start=3.0, end=6.0),
        _interval_row(interval_id="BLK1", session_id=_SESSION, interval_type="block", start=0.0, end=6.0),
    ]
    srm_rows = [
        _srm_row(kind="event", canonical_id="EV000001", raw_file_id="RF_beh"),
        _srm_row(kind="event", canonical_id="EV000002", raw_file_id="RF_beh"),
        _srm_row(kind="interval", canonical_id="TR1", raw_file_id="RF_beh"),
        _srm_row(kind="interval", canonical_id="TR2", raw_file_id="RF_beh"),
        _srm_row(kind="interval", canonical_id="BLK1", raw_file_id="RF_beh"),
    ]
    stream_rows = [
        _streams_row(session_id=_SESSION, stream_name="green"),
        _streams_row(session_id=_SESSION, stream_name="red_VS"),
    ]

    _write_table(root, "raw_files", pd.DataFrame(raw_rows))
    _write_table(root, "session_source_files", pd.DataFrame(ssf_rows))
    _write_table(root, "sessions", pd.DataFrame([_session_row(session_id=_SESSION)]))
    _write_table(root, "events", pd.DataFrame(event_rows))
    _write_table(root, "intervals", pd.DataFrame(interval_rows))
    _write_table(root, "source_record_map", pd.DataFrame(srm_rows))
    _write_table(
        root, "streams",
        pd.DataFrame(stream_rows).astype({"n_channels": "Int64", "sample_rate_hz": "float64"}),
    )
    return root


@pytest.fixture()
def ds(tmp_path: Path) -> Dataset:
    return Dataset(_build_fixture(tmp_path))


# ---------------------------------------------------------------------------
# raw_files / source_files
# ---------------------------------------------------------------------------


class TestRawFiles:
    def test_by_modality(self, ds: Dataset):
        out = ds.raw_files(modality="photometry")
        assert set(out["raw_file_id"]) == {"RF_doric"}

    def test_by_session_links_all_modalities(self, ds: Dataset):
        out = ds.raw_files(session_id=_SESSION)
        assert set(out["raw_file_id"]) == {"RF_doric", "RF_beh", "RF_video"}

    def test_by_animal(self, ds: Dataset):
        out = ds.raw_files(animal_id=_ANIMAL)
        assert set(out["raw_file_id"]) == {"RF_doric", "RF_beh", "RF_video"}

    def test_session_and_modality_compose(self, ds: Dataset):
        out = ds.raw_files(session_id=_SESSION, modality="behavior")
        assert set(out["raw_file_id"]) == {"RF_beh"}

    def test_unlinked_session_returns_empty(self, ds: Dataset):
        assert ds.raw_files(session_id="NOPE").empty


class TestSourceFiles:
    def test_all_roles_with_link_metadata(self, ds: Dataset):
        out = ds.source_files(_SESSION)
        assert set(out["raw_file_id"]) == {"RF_doric", "RF_beh", "RF_video"}
        # carries link metadata + joined modality
        for col in ("role", "confidence", "link_method", "modality"):
            assert col in out.columns
        assert set(out["modality"]) == {"photometry", "behavior", "video"}

    def test_role_filter(self, ds: Dataset):
        out = ds.source_files(_SESSION, role="photometry")
        assert list(out["raw_file_id"]) == ["RF_doric"]


# ---------------------------------------------------------------------------
# source_map
# ---------------------------------------------------------------------------


class TestSourceMap:
    def test_no_streams_behavior_lineage(self, ds: Dataset):
        sm = ds.source_map(ds.events())
        assert set(sm["entity_id"]) == {"EV000001", "EV000002"}
        assert set(sm["behavior_source_file_id"]) == {"RF_beh"}
        assert "stream_id" not in sm.columns  # streams=None → no stream cols

    def test_with_streams_signal_lineage(self, ds: Dataset):
        sm = ds.source_map(ds.events(), streams=["green"])
        assert len(sm) == 2  # 2 events × 1 stream
        row = sm[sm["entity_id"] == "EV000001"].iloc[0]
        assert row["stream_id"] == f"{_SESSION}__S_green"
        assert row["signal_source_file_id"] == "RF_doric"
        assert row["alignment_id"] == f"{_SESSION}__ALN_v1"
        assert row["behavior_source_file_id"] == "RF_beh"

    def test_interval_selection_supported(self, ds: Dataset):
        sm = ds.source_map(ds.intervals(interval_type="trial"))
        assert set(sm["entity_id"]) == {"TR1", "TR2"}

    def test_unsupported_kind_raises(self, ds: Dataset):
        sel = Selection(kind="session", ids=pd.array([_SESSION]), _dataset=ds)
        with pytest.raises(NotImplementedError, match="event/interval/block"):
            ds.source_map(sel)


# ---------------------------------------------------------------------------
# trace_entity
# ---------------------------------------------------------------------------


class TestTraceEntity:
    def test_event(self, ds: Dataset):
        t = ds.trace_entity("EV000002")
        assert t["canonical_kind"] == "event"
        assert t["session_id"] == _SESSION
        assert t["animal_id"] == _ANIMAL
        assert t["source_file_id"] == "RF_beh"
        assert t["time_s"] == pytest.approx(5.0)
        assert t["event_type"] == "reward"

    def test_interval(self, ds: Dataset):
        t = ds.trace_entity("TR1")
        assert t["canonical_kind"] == "interval"
        assert t["interval_type"] == "trial"
        assert t["start_time_s"] == pytest.approx(0.0)
        assert t["end_time_s"] == pytest.approx(3.0)
        assert t["source_file_id"] == "RF_beh"

    def test_unknown_raises(self, ds: Dataset):
        with pytest.raises(ValueError, match="no event or interval"):
            ds.trace_entity("NOPE")


# ---------------------------------------------------------------------------
# interval_at
# ---------------------------------------------------------------------------


class TestIntervalAt:
    # SPEC: IMPLEMENTATION_CONTRACT_v0.35.md line 365 — correct trial/block for known time.
    def test_returns_interval_selection(self, ds: Dataset):
        sel = ds.interval_at(_SESSION, 1.5, interval_type="trial")
        assert isinstance(sel, Selection)
        assert sel.kind == "interval"
        assert list(sel.ids) == ["TR1"]

    def test_block_lookup(self, ds: Dataset):
        sel = ds.interval_at(_SESSION, 4.0, interval_type="block")
        assert list(sel.ids) == ["BLK1"]

    def test_half_open_start_inside_end_outside(self, ds: Dataset):
        # time == start(0.0) is inside TR1; time == end(3.0) is NOT TR1, it is TR2.
        assert list(ds.interval_at(_SESSION, 0.0, interval_type="trial").ids) == ["TR1"]
        assert list(ds.interval_at(_SESSION, 3.0, interval_type="trial").ids) == ["TR2"]

    def test_no_containing_interval_returns_empty(self, ds: Dataset):
        sel = ds.interval_at(_SESSION, 99.0, interval_type="trial")
        assert len(sel.ids) == 0
