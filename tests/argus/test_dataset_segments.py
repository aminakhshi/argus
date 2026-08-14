"""Tests for Dataset.segments(...) native-mode + SegmentBatch (Phase 8, G1).

# SPEC: ANALYSIS_OPERATIONS_v0.35.md §"SegmentBatch" lines 163-176
# SPEC: ANALYSIS_OPERATIONS_v0.35.md §"Segments" lines 374-386 (ragged native)
# SPEC: ROADMAP §5 Phase 8 line 338 (Dataset.segments deliverable)

The reused fixture (_make_full_fixture) writes a session store whose 'green'
stream is sin(t) and 'red_VS' is cos(t) at 100 Hz from t0=0, n=1200 (12 s).
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from argus.dataset import Dataset
from argus.errors import AlignmentNotApprovedError, ProjectionRequiredError
from argus.loaders import SegmentBatch

from tests.argus.test_dataset_snippets import _make_full_fixture, _write_table

_SESSION = "P7763_S001"


def _interval_row(*, interval_id, start, end, session_id=_SESSION, interval_type="trial"):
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


def _build(tmp_path: Path, *, alignment_status="provisional", intervals=None) -> Path:
    root = _make_full_fixture(
        tmp_path, sessions=[(_SESSION, [2.0, 5.0])], alignment_status=alignment_status
    )
    if intervals is None:
        intervals = [
            _interval_row(interval_id="IV1", start=2.0, end=5.0),   # 300 samples
            _interval_row(interval_id="IV2", start=5.0, end=6.5),   # 150 samples
            _interval_row(interval_id="IV3", start=11.5, end=13.0),  # truncated → 50
        ]
    _write_table(root, "intervals", pd.DataFrame(intervals))
    return root


def _seg(ds, ids, streams=("green", "red_VS"), **kw):
    kw.setdefault("alignment_policy", "allow_provisional")
    sel = ds.selection_from_ids("interval", np.asarray(ids))
    return ds.segments(sel, list(streams), **kw)


class TestRaggedShape:
    def test_returns_segmentbatch_with_ragged_lengths(self, tmp_path: Path):
        ds = Dataset(_build(tmp_path))
        batch = _seg(ds, ["IV1", "IV2", "IV3"])
        assert isinstance(batch, SegmentBatch)
        assert list(batch.entity_ids) == ["IV1", "IV2", "IV3"]
        assert batch.stream_ids == ("green", "red_VS")
        # Ragged: 300, 150, 50 samples; 2 streams each.
        assert [a.shape for a in batch.data] == [(2, 300), (2, 150), (2, 50)]
        assert [len(t) for t in batch.time_axes_s] == [300, 150, 50]
        assert batch.dropped.empty

    def test_time_axis_is_absolute_session_time(self, tmp_path: Path):
        ds = Dataset(_build(tmp_path))
        batch = _seg(ds, ["IV1"])
        # [2.0, 5.0) @ 100 Hz from t0=0 → session-time 2.00 .. 4.99.
        np.testing.assert_allclose(batch.time_axes_s[0], np.arange(200, 500) / 100.0)


class TestContent:
    def test_native_slice_matches_source_signal(self, tmp_path: Path):
        ds = Dataset(_build(tmp_path))
        batch = _seg(ds, ["IV1"])
        times = np.arange(200, 500) / 100.0
        # green == sin(t), red_VS == cos(t) (per the fixture's signal funcs).
        np.testing.assert_allclose(batch.data[0][0], np.sin(times), atol=1e-6)
        np.testing.assert_allclose(batch.data[0][1], np.cos(times), atol=1e-6)


class TestDropAndTruncate:
    def test_truncated_interval_returns_only_recorded_samples(self, tmp_path: Path):
        # IV3 [11.5, 13.0) but recording ends at 12.0 s → 50 samples, not 150.
        ds = Dataset(_build(tmp_path))
        batch = _seg(ds, ["IV3"])
        assert batch.data[0].shape == (2, 50)

    def test_interval_outside_recording_is_dropped(self, tmp_path: Path):
        intervals = [
            _interval_row(interval_id="IV1", start=2.0, end=5.0),
            _interval_row(interval_id="IV_OUT", start=50.0, end=51.0),  # no samples
        ]
        ds = Dataset(_build(tmp_path, intervals=intervals))
        batch = _seg(ds, ["IV1", "IV_OUT"])
        assert list(batch.entity_ids) == ["IV1"]
        assert list(batch.dropped["entity_id"]) == ["IV_OUT"]
        assert "outside recorded range" in batch.dropped.iloc[0]["reason"]


class TestFailureChecks:
    def test_failed_alignment_raises(self, tmp_path: Path):
        ds = Dataset(_build(tmp_path, alignment_status="failed"))
        with pytest.raises(AlignmentNotApprovedError, match="failed"):
            _seg(ds, ["IV1"])

    def test_resample_to_raises_projection_required(self, tmp_path: Path):
        ds = Dataset(_build(tmp_path))
        sel = ds.selection_from_ids("interval", np.asarray(["IV1"]))
        with pytest.raises(ProjectionRequiredError, match="resampling-projection"):
            ds.segments(sel, ["green"], resample_to=50, alignment_policy="allow_provisional")

    def test_event_selection_raises_notimplemented(self, tmp_path: Path):
        ds = Dataset(_build(tmp_path))
        with pytest.raises(NotImplementedError, match="interval/block"):
            ds.segments(ds.events(), ["green"], alignment_policy="allow_provisional")

    def test_unknown_interval_raises(self, tmp_path: Path):
        ds = Dataset(_build(tmp_path))
        with pytest.raises(ValueError, match="not in"):
            _seg(ds, ["NOPE"])
