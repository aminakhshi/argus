"""Unit tests for ``argus.aggregate.aggregate_trace`` (Phase 9.5 S4 / gap G2).

These lock the *wiring* on small synthetic ``SnippetBatch`` inputs with known
answers: the public ``aggregate_trace`` surface reduces a batch through the S3
adapter to the frozen ``photometry_analysis.epochs.group_mean`` reducer and
returns an ``AggregatedTrace``. Real-data B3 parity (vs the frozen baseline) is
locked separately in ``tests/regression_v035/test_argus_parity.py``.

# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 1042 (aggregate_trace signature)
# SPEC: ANALYSIS_OPERATIONS_v0.35.md lines 178-191 (AggregatedMeasure sibling shape)
# SPEC: docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md §5 line 82 (group_mean -> ds.aggregate trace)
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from argus import AggregatedTrace, aggregate_trace
from argus.errors import FlagPolicyError
from argus.loaders import SnippetBatch


def _make_batch(
    *,
    n_entities: int = 6,
    n_t: int = 12,
    n_sessions: int = 2,
    streams=("green_dff",),
    seed: int = 0,
    invalid_row: int | None = None,
) -> SnippetBatch:
    """A synthetic single-/multi-stream batch with deterministic data."""
    rng = np.random.RandomState(seed)
    n_streams = len(streams)
    data = rng.randn(n_entities, n_streams, n_t)
    valid = np.ones((n_entities, n_streams, n_t), dtype=bool)
    if invalid_row is not None:
        valid[invalid_row, 0, 0] = False
        data[invalid_row, 0, 0] = np.nan
    entity_ids = np.array([f"EV{i:03d}" for i in range(n_entities)])
    session_ids = np.array([f"S{(i % n_sessions) + 1:03d}" for i in range(n_entities)])
    return SnippetBatch(
        data=data,
        valid_mask=valid,
        entity_ids=entity_ids,
        stream_ids=list(streams),
        session_ids=session_ids,
        time_axis_s=np.linspace(-1.0, 1.0, n_t),
        anchor_times_s=np.zeros(n_entities),
        anchor_event_ids=entity_ids,
        grid_id="g_test",
        projection_id=None,
        source_map=pd.DataFrame(),
        provenance={"alignment_policy": "allow_provisional"},
    )


def test_returns_aggregated_trace_with_spec_shape():
    batch = _make_batch()
    res = aggregate_trace(batch, by="session")

    assert isinstance(res, AggregatedTrace)
    assert list(res.data.columns) == ["time_s", "mean", "sem"]
    assert len(res.data) == len(batch.time_axis_s)
    np.testing.assert_allclose(res.data["time_s"].to_numpy(), batch.time_axis_s)
    assert res.metric_names == ("green_dff",)
    assert res.entity_kind == "event"
    # counts: one row, n_groups == n_sessions, n_trials == all (none dropped)
    assert list(res.counts.columns) == ["n_groups", "n_trials", "n_sessions"]
    assert res.counts.loc[0, "n_groups"] == 2
    assert res.counts.loc[0, "n_trials"] == 6
    assert res.counts.loc[0, "n_sessions"] == 2


def test_group_mean_matches_manual_reduction():
    """aggregate_trace(by='session') == manual session-hierarchical mean+SEM.

    Locks that the frozen group_mean is wired correctly through the adapter:
    average within each session, then mean + SEM (ddof=1) across sessions.
    """
    batch = _make_batch(n_entities=6, n_t=12, n_sessions=2)
    res = aggregate_trace(batch, by="session")

    data = batch.data[:, 0, :]
    sids = batch.session_ids
    sessions = sorted(set(sids.tolist()))
    session_means = np.stack([data[sids == s].mean(axis=0) for s in sessions])
    exp_mean = session_means.mean(axis=0)
    exp_sem = session_means.std(axis=0, ddof=1) / np.sqrt(len(sessions))

    np.testing.assert_allclose(res.data["mean"].to_numpy(), exp_mean, atol=1e-12)
    np.testing.assert_allclose(res.data["sem"].to_numpy(), exp_sem, atol=1e-12)


def test_provenance_records_resolved_params():
    batch = _make_batch()
    res = aggregate_trace(batch, by="session", reducer="group_mean")
    prov = res.provenance
    assert prov["reducer"] == "group_mean"
    assert prov["by"] == ("session",)
    assert prov["group_col"] == "session_id"
    assert prov["stream"] == "green_dff"
    assert prov["grid_id"] == "g_test"
    assert prov["projection_id"] is None
    assert prov["alignment_policy"] == "allow_provisional"
    assert prov["missing_policy"] == "drop_entity"
    assert prov["n_groups"] == 2 and prov["n_trials"] == 6 and prov["n_sessions"] == 2


def test_drop_entity_drops_out_of_bounds_row():
    """A row with any invalid sample is dropped (drop_entity), reducing n_trials."""
    batch = _make_batch(n_entities=6, invalid_row=0)
    res = aggregate_trace(batch, by="session")
    assert res.counts.loc[0, "n_trials"] == 5  # one row dropped


def test_unknown_reducer_raises_not_implemented():
    batch = _make_batch()
    with pytest.raises(NotImplementedError, match="epoch_summary|reducer"):
        aggregate_trace(batch, by="session", reducer="epoch_summary")


def test_unknown_flag_policy_raises_typed_error():
    batch = _make_batch()
    with pytest.raises(FlagPolicyError, match="unknown policy"):
        aggregate_trace(batch, by="session", flag_policy="strict_qc_v1")


def test_multistream_batch_raises_not_implemented():
    batch = _make_batch(streams=("green_dff", "red_dff"))
    with pytest.raises(NotImplementedError, match="single-stream"):
        aggregate_trace(batch, by="session")


def test_by_animal_without_dataset_raises():
    """by='animal' needs the owning Dataset to resolve animal_id from session_id."""
    batch = _make_batch()
    with pytest.raises(ValueError, match="needs the owning Dataset"):
        aggregate_trace(batch, by="animal", dataset=None)
