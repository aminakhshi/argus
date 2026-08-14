"""Unit tests for ``argus.viz.plot_group_snippets`` (Phase 9.5 S5 / gap G3).

# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 1044; ADR-034.
"""

from __future__ import annotations

import matplotlib

matplotlib.use("Agg")  # headless; no display

import matplotlib.figure  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import pytest  # noqa: E402

from argus import plot_group_snippets  # noqa: E402
from argus.loaders import SnippetBatch  # noqa: E402


def _make_batch(*, n_entities=6, n_t=15, streams=("green_dff",)):
    rng = np.random.RandomState(2)
    data = rng.randn(n_entities, len(streams), n_t)
    eids = np.array([f"EV{i:03d}" for i in range(n_entities)])
    return SnippetBatch(
        data=data,
        valid_mask=np.ones((n_entities, len(streams), n_t), dtype=bool),
        entity_ids=eids,
        stream_ids=list(streams),
        session_ids=np.array([f"S{(i % 2) + 1:03d}" for i in range(n_entities)]),
        time_axis_s=np.linspace(-5.0, 10.0, n_t),
        anchor_times_s=np.zeros(n_entities),
        anchor_event_ids=eids,
        grid_id="g_test",
        projection_id=None,
        source_map=pd.DataFrame(),
        provenance={},
    )


def test_returns_figure_with_mean_line_and_sem_band():
    fig = plot_group_snippets(_make_batch(), by="session")
    assert isinstance(fig, matplotlib.figure.Figure)
    ax = fig.axes[0]
    assert len(ax.lines) >= 1  # mean line (+ event-onset axvline)
    assert len(ax.collections) >= 1  # SEM fill_between band


def test_axis_labels_overridable():
    fig = plot_group_snippets(
        _make_batch(), by="session", title="T", xlabel="X", ylabel="Y"
    )
    ax = fig.axes[0]
    assert ax.get_title() == "T"
    assert ax.get_xlabel() == "X"
    assert ax.get_ylabel() == "Y"


def test_unknown_reducer_raises():
    # delegated to aggregate_trace, which only wires 'group_mean' in H1
    with pytest.raises(NotImplementedError):
        plot_group_snippets(_make_batch(), reducer="epoch_summary", by="session")
