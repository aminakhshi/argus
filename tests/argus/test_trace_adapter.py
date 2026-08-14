"""Tests for the SnippetBatch → EpochData adapter (Phase 9.5 S3).

# SPEC: MIGRATION_PLAN_v0.35.md:30 (extract_epochs → Dataset.snippets);
#       CODE_EXAMPLES_v0.35.md:233 (reduce via batch.data);
#       missing_policy vocabulary DATA_ARCHITECTURE_v0.35.md:1128.
# Mirrors the B3/B4 inline reduction (test_argus_parity.py:2090-2107). The
# actual B3/B4 baseline parity stays covered by tests/regression_v035; this
# unit test proves the adapter == that inline reduction + composes with the
# frozen group_mean reducer.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from argus._trace_adapter import _snippetbatch_to_epochdata
from argus.loaders import SnippetBatch
from photometry_analysis.epochs import EpochData, group_mean


def _make_batch(*, green_all_valid: bool) -> SnippetBatch:
    """A 4-entity × 2-stream × 5-timepoint synthetic batch.

    Stream 0 = 'control', stream 1 = 'green_dff'. Sessions: e0,e1,e2 → S001;
    e3 → S002. Unless *green_all_valid*, entity 2's green window has one
    out-of-bounds sample (NaN in data, False in valid_mask — the SnippetBatch
    contract).
    """
    n_e, n_s, n_t = 4, 2, 5
    rng = np.random.default_rng(0)
    data = rng.standard_normal((n_e, n_s, n_t)).astype(np.float64)
    valid = np.ones((n_e, n_s, n_t), dtype=bool)
    if not green_all_valid:
        valid[2, 1, 0] = False
        data[2, 1, 0] = np.nan
    return SnippetBatch(
        data=data,
        valid_mask=valid,
        entity_ids=np.array(["e0", "e1", "e2", "e3"]),
        stream_ids=["control", "green_dff"],
        session_ids=np.array(["S001", "S001", "S001", "S002"]),
        time_axis_s=np.linspace(-0.02, 0.02, n_t),
        anchor_times_s=np.array([1.0, 2.0, 3.0, 4.0]),
        anchor_event_ids=np.array(["ev0", "ev1", "ev2", "ev3"]),
        grid_id="_ad_hoc_window_v1",
        projection_id=None,
        source_map=pd.DataFrame(),
        provenance={},
    )


def test_drop_entity_matches_inline_b3_reduction():
    batch = _make_batch(green_all_valid=False)
    ed = _snippetbatch_to_epochdata(batch, "green_dff")  # default drop_entity

    # Inline B3/B4-style reduction (test_argus_parity.py:2090-2092) for comparison.
    idx = batch.stream_ids.index("green_dff")
    keep = batch.valid_mask[:, idx, :].all(axis=1)
    assert keep.tolist() == [True, True, False, True]  # entity 2 dropped
    expected = batch.data[keep, idx, :]

    np.testing.assert_array_equal(ed.epochs, expected)
    np.testing.assert_array_equal(ed.time, batch.time_axis_s)
    assert ed.epochs.shape == (3, 5)
    assert not np.isnan(ed.epochs).any()  # the OOB/NaN row was dropped
    assert isinstance(ed, EpochData)


def test_trial_info_is_metadata_thin():
    # SPEC: aggregate_trace(ds, batch, by, hierarchy) resolves animal/condition
    # via the Dataset (FUNCTIONS_AND_OBJECTS_SPEC:1042) — so the adapter carries
    # only the identity keys present on the batch.
    batch = _make_batch(green_all_valid=False)
    ed = _snippetbatch_to_epochdata(batch, "green_dff")
    assert list(ed.trial_info.columns) == ["entity_id", "session_id"]
    assert ed.trial_info["entity_id"].tolist() == ["e0", "e1", "e3"]
    assert ed.trial_info["session_id"].tolist() == ["S001", "S001", "S002"]


def test_feeds_frozen_group_mean():
    # green_all_valid → no drop; sessions S001 (×3) + S002 (×1).
    batch = _make_batch(green_all_valid=True)
    ed = _snippetbatch_to_epochdata(batch, "green_dff")
    gm = group_mean(ed, group_col="session_id")  # frozen reducer; thin info suffices
    assert set(gm) >= {"mean", "sem", "n", "time"}
    assert gm["n"] == 2  # two sessions
    assert gm["mean"].shape == (5,)
    np.testing.assert_array_equal(gm["time"], batch.time_axis_s)


def test_selects_the_requested_stream():
    batch = _make_batch(green_all_valid=True)
    ed_green = _snippetbatch_to_epochdata(batch, "green_dff")
    np.testing.assert_array_equal(ed_green.epochs, batch.data[:, 1, :])
    ed_ctrl = _snippetbatch_to_epochdata(batch, "control")
    np.testing.assert_array_equal(ed_ctrl.epochs, batch.data[:, 0, :])


def test_unknown_stream_raises():
    batch = _make_batch(green_all_valid=True)
    with pytest.raises(KeyError, match="not in batch"):
        _snippetbatch_to_epochdata(batch, "red_VS_dff")


def test_nan_with_mask_deferred():
    batch = _make_batch(green_all_valid=True)
    with pytest.raises(NotImplementedError, match="nan_with_mask"):
        _snippetbatch_to_epochdata(batch, "green_dff", missing_policy="nan_with_mask")


def test_unknown_missing_policy_raises():
    batch = _make_batch(green_all_valid=True)
    with pytest.raises(ValueError, match="unknown missing_policy"):
        _snippetbatch_to_epochdata(batch, "green_dff", missing_policy="bogus")
