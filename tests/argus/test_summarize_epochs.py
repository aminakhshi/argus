"""Unit tests for ``argus.aggregate.summarize_epochs`` (Phase 9.5 S4b).

Lock the per-trial *scalar* epoch-metric path: ``summarize_epochs`` wraps the
frozen ``photometry_analysis.epochs.epoch_summary`` via the S3 adapter and
returns a per-entity table (peak_amplitude / peak_latency / mean_in_window /
auc). Real-data B4 parity is locked in
``tests/regression_v035/test_argus_parity.py``.

# SPEC: docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md §5 line 80 (epoch_summary -> ds.aggregate by='trial')
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from argus import summarize_epochs
from argus.loaders import SnippetBatch


def _make_batch(*, n_entities=5, n_t=20, streams=("green_dff",), invalid_row=None):
    rng = np.random.RandomState(1)
    data = rng.randn(n_entities, len(streams), n_t)
    valid = np.ones((n_entities, len(streams), n_t), dtype=bool)
    if invalid_row is not None:
        valid[invalid_row, 0, 0] = False
        data[invalid_row, 0, 0] = np.nan
    eids = np.array([f"EV{i:03d}" for i in range(n_entities)])
    return SnippetBatch(
        data=data,
        valid_mask=valid,
        entity_ids=eids,
        stream_ids=list(streams),
        session_ids=np.array([f"S{(i % 2) + 1:03d}" for i in range(n_entities)]),
        time_axis_s=np.linspace(-1.0, 1.0, n_t),
        anchor_times_s=np.zeros(n_entities),
        anchor_event_ids=eids,
        grid_id="g_test",
        projection_id=None,
        source_map=pd.DataFrame(),
        provenance={},
    )


def test_returns_per_entity_metric_table():
    out = summarize_epochs(_make_batch(n_entities=5))
    assert len(out) == 5
    for col in (
        "entity_id",
        "session_id",
        "peak_amplitude",
        "peak_latency",
        "mean_in_window",
        "auc",
    ):
        assert col in out.columns


def test_metrics_match_numpy_on_known_rows():
    """peak/latency/mean reproduce numpy on the raw epochs (window=None)."""
    batch = _make_batch(n_entities=3, n_t=20)
    out = summarize_epochs(batch).set_index("entity_id")
    data = batch.data[:, 0, :]
    t = batch.time_axis_s
    for i, eid in enumerate(batch.entity_ids):
        row = data[i]
        np.testing.assert_allclose(out.loc[eid, "peak_amplitude"], row.max(), atol=1e-12)
        np.testing.assert_allclose(out.loc[eid, "peak_latency"], t[row.argmax()], atol=1e-12)
        np.testing.assert_allclose(out.loc[eid, "mean_in_window"], row.mean(), atol=1e-12)


def test_drops_out_of_bounds_entity():
    out = summarize_epochs(_make_batch(n_entities=5, invalid_row=0))
    assert len(out) == 4
    assert "EV000" not in set(out["entity_id"])


def test_multistream_batch_raises():
    with pytest.raises(NotImplementedError, match="single-stream"):
        summarize_epochs(_make_batch(streams=("green_dff", "red_dff")))
