"""Smoke tests for photometry_analysis.viz.

Each plot function is called with synthetic data and verified to return
a matplotlib Figure without error. No visual regression — just confirms
the code path runs.
"""

import numpy as np
import pandas as pd
import pytest
from matplotlib.figure import Figure

from photometry_analysis.epochs import (
    EpochData,
    extract_epochs,
    split_epochs,
    epoch_summary,
    extract_group_epochs,
)
from photometry_analysis.io.session import PhotometrySession
from photometry_analysis.viz.peth import plot_peth, plot_peth_comparison
from photometry_analysis.viz.waterfall import (
    plot_waterfall,
    plot_peth_with_waterfall,
    plot_waterfall_3d,
    plot_waterfall_comparison,
)
from photometry_analysis.viz.summary import plot_group_peth, plot_group_summary
from photometry_analysis.viz.session import (
    plot_session_trace,
    plot_channel_comparison,
)
from photometry_analysis.viz.quality import plot_signal_quality


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _make_session(animal_id="P9999", n_trials=10, duration_s=60.0):
    """Synthetic session with known peaks at event times."""
    rng = np.random.default_rng(42)
    fs = 100.0
    n = int(duration_s * fs)
    t = np.arange(n) / fs

    peak_times = np.linspace(5, duration_s - 10, n_trials)
    green = rng.normal(0, 0.05, n)
    for tp in peak_times:
        idx = int(tp * fs)
        for i in range(max(0, idx - 50), min(n, idx + 100)):
            dt = (i - idx) / fs
            green[i] += 0.5 * np.exp(-dt**2 / (2 * 0.3**2))

    signals = pd.DataFrame({
        "time_s": t,
        "green": green,
        "red_VS": rng.normal(0, 0.05, n),
        "red_DS": rng.normal(0, 0.05, n),
        "control": np.ones(n),
    })

    events = pd.DataFrame({
        "trial_number": np.arange(1, n_trials + 1),
        "tone_on_s": peak_times,
        "well_on_s": peak_times + 1.5,
        "outcome": np.array([0.0, 1.0] * 5)[:n_trials],
        "choice": np.array(["L", "R"] * 5)[:n_trials],
        "animal_id": animal_id,
        "session_id": f"{animal_id}_2026-01-01",
        "session_date": "2026-01-01",
    })

    return PhotometrySession(
        signals=signals, raw=signals.copy(), events=events,
        metadata={"animal_id": animal_id, "session_date": "2026-01-01",
                   "session_id": f"{animal_id}_2026-01-01", "fs": fs},
        preprocessing={"method": "identity"},
    )


@pytest.fixture
def session():
    return _make_session()


@pytest.fixture
def epoch_data(session):
    return extract_epochs(session, "tone_on_s", "green",
                          window=(-2, 5), baseline=(-2, -0.5))


@pytest.fixture
def split_data(epoch_data):
    return split_epochs(epoch_data, "outcome")


# ---------------------------------------------------------------------------
# PETH tests
# ---------------------------------------------------------------------------

class TestPeth:
    def test_plot_peth_single(self, epoch_data):
        fig = plot_peth(epoch_data, title="Test PETH")
        assert isinstance(fig, Figure)

    def test_plot_peth_groups(self, epoch_data, split_data):
        fig = plot_peth(epoch_data, groups=split_data, title="Win vs Loss")
        assert isinstance(fig, Figure)

    def test_plot_peth_comparison(self, split_data):
        fig = plot_peth_comparison(split_data, title="Comparison")
        assert isinstance(fig, Figure)


# ---------------------------------------------------------------------------
# Waterfall tests
# ---------------------------------------------------------------------------

class TestWaterfall:
    def test_plot_waterfall(self, epoch_data):
        fig = plot_waterfall(epoch_data, title="Waterfall")
        assert isinstance(fig, Figure)

    def test_plot_waterfall_sorted(self, epoch_data):
        fig = plot_waterfall(epoch_data, sort_by="peak_amplitude")
        assert isinstance(fig, Figure)

    def test_plot_peth_with_waterfall(self, epoch_data):
        fig = plot_peth_with_waterfall(epoch_data, title="Combined")
        assert isinstance(fig, Figure)

    def test_plot_waterfall_comparison(self, split_data):
        fig = plot_waterfall_comparison(split_data, title="Win vs Loss")
        assert isinstance(fig, Figure)

    def test_plot_waterfall_3d(self, epoch_data):
        fig = plot_waterfall_3d(epoch_data, title="3D Waterfall")
        assert isinstance(fig, Figure)

    def test_plot_waterfall_3d_no_fill(self, epoch_data):
        fig = plot_waterfall_3d(epoch_data, fill=False)
        assert isinstance(fig, Figure)

    def test_plot_waterfall_3d_sorted_stride(self, epoch_data):
        fig = plot_waterfall_3d(epoch_data, sort_by="peak_amplitude", stride=2)
        assert isinstance(fig, Figure)


# ---------------------------------------------------------------------------
# Summary tests
# ---------------------------------------------------------------------------

class TestSummary:
    def test_plot_group_peth(self):
        s1 = _make_session("P0001", n_trials=5)
        s2 = _make_session("P0002", n_trials=5)
        combined = extract_group_epochs(
            [s1, s2], "tone_on_s", "green", window=(-2, 5)
        )
        fig = plot_group_peth(combined, group_col="animal_id",
                              title="Group PETH")
        assert isinstance(fig, Figure)

    def test_plot_group_summary(self):
        summary = pd.DataFrame({
            "animal_id": ["P1", "P2", "P3", "P4", "P1", "P2", "P3", "P4"],
            "condition": ["A", "A", "A", "A", "B", "B", "B", "B"],
            "peak_amplitude": [0.5, 0.6, 0.4, 0.7, 0.3, 0.2, 0.35, 0.25],
        })
        fig = plot_group_summary(summary, "peak_amplitude", "condition",
                                 title="Peak by Condition")
        assert isinstance(fig, Figure)


# ---------------------------------------------------------------------------
# Session trace tests
# ---------------------------------------------------------------------------

class TestSession:
    def test_plot_session_trace(self, session):
        fig = plot_session_trace(session, title="Session")
        assert isinstance(fig, Figure)

    def test_plot_session_trace_with_events(self, session):
        fig = plot_session_trace(session, channels=["green"],
                                 events=["tone_on_s", "well_on_s"])
        assert isinstance(fig, Figure)

    def test_plot_channel_comparison(self, session):
        fig = plot_channel_comparison(session, title="Channels")
        assert isinstance(fig, Figure)


# ---------------------------------------------------------------------------
# Quality tests
# ---------------------------------------------------------------------------

class TestQuality:
    def test_plot_signal_quality(self, session):
        fig = plot_signal_quality(session, title="Quality")
        assert isinstance(fig, Figure)
