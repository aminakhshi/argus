"""Tests for photometry_analysis.epochs."""

import numpy as np
import pandas as pd
import pytest

from photometry_analysis.epochs import (
    EpochData,
    concat_epochs,
    epoch_summary,
    extract_epochs,
    extract_group_epochs,
    filter_epochs,
    group_mean,
    sort_epochs,
    split_epochs,
)
from photometry_analysis.io.session import PhotometrySession


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _make_session(
    animal_id="P9999",
    session_date="2026-01-01",
    fs=100.0,
    duration_s=60.0,
    n_trials=10,
    peak_times=None,
    peak_amplitude=1.0,
):
    """Create a synthetic PhotometrySession with known signal peaks.

    Signal: baseline noise + Gaussian peaks at event times.
    """
    rng = np.random.default_rng(42)
    n_samples = int(duration_s * fs)
    time_s = np.arange(n_samples) / fs

    # Generate trial event times
    if peak_times is None:
        peak_times = np.linspace(5, duration_s - 10, n_trials)

    n_trials = len(peak_times)

    # Create signal with known peaks at event times
    green = rng.normal(0, 0.05, n_samples)
    for t_peak in peak_times:
        idx = int(t_peak * fs)
        # Gaussian peak: amplitude at t=0, width ~0.5s
        for i in range(max(0, idx - 100), min(n_samples, idx + 200)):
            dt = (i - idx) / fs
            green[i] += peak_amplitude * np.exp(-dt**2 / (2 * 0.3**2))

    control = np.ones(n_samples) * 1.0

    signals = pd.DataFrame({
        "time_s": time_s,
        "green": green,
        "control": control,
    })
    raw = signals.copy()

    # Events
    outcomes = np.array([0.0, 1.0] * ((n_trials + 1) // 2))[:n_trials]
    choices = np.array(["L", "R"] * ((n_trials + 1) // 2))[:n_trials]
    session_id = f"{animal_id}_{session_date}"

    events = pd.DataFrame({
        "trial_number": np.arange(1, n_trials + 1),
        "tone_on_s": peak_times,
        "well_on_s": peak_times + 1.5,
        "outcome": outcomes,
        "choice": choices,
        "animal_id": animal_id,
        "session_id": session_id,
        "session_date": session_date,
    })

    metadata = {"animal_id": animal_id, "session_date": session_date,
                "session_id": session_id, "fs": fs}
    preprocessing = {"method": "identity"}

    return PhotometrySession(
        signals=signals, raw=raw, events=events,
        metadata=metadata, preprocessing=preprocessing,
    )


@pytest.fixture
def session():
    return _make_session()


@pytest.fixture
def epoch_data(session):
    return extract_epochs(session, "tone_on_s", "green",
                          window=(-2, 5), baseline=(-2, -0.5))


# ---------------------------------------------------------------------------
# Tests: extract_epochs
# ---------------------------------------------------------------------------

class TestExtractEpochs:
    """Tests for extract_epochs."""

    def test_returns_epoch_data(self, session):
        result = extract_epochs(session, "tone_on_s", "green")
        assert isinstance(result, EpochData)

    def test_epoch_shape(self, session):
        result = extract_epochs(session, "tone_on_s", "green",
                                window=(-2, 5))
        n_trials = len(session.events)
        n_timepoints = int(7 * session.metadata["fs"])  # 7s window
        assert result.epochs.shape == (n_trials, n_timepoints)

    def test_time_vector(self, session):
        result = extract_epochs(session, "tone_on_s", "green",
                                window=(-2, 5))
        assert result.time[0] == pytest.approx(-2.0, abs=0.02)
        assert result.time[-1] == pytest.approx(5.0 - 0.01, abs=0.02)

    def test_trial_info_preserved(self, session):
        result = extract_epochs(session, "tone_on_s", "green")
        assert "outcome" in result.trial_info.columns
        assert "choice" in result.trial_info.columns
        assert "animal_id" in result.trial_info.columns
        assert len(result.trial_info) == result.epochs.shape[0]

    def test_peaks_captured(self, session):
        """Signal peaks should appear near t=0 in the epochs."""
        result = extract_epochs(session, "tone_on_s", "green",
                                window=(-2, 5), baseline=None)
        # Mean epoch should peak near t=0
        mean_epoch = np.mean(result.epochs, axis=0)
        peak_idx = np.argmax(mean_epoch)
        peak_time = result.time[peak_idx]
        assert abs(peak_time) < 0.5  # peak within 0.5s of event

    def test_baseline_correction(self, session):
        # Without baseline
        no_bl = extract_epochs(session, "tone_on_s", "green",
                               window=(-2, 5), baseline=None)
        # With baseline
        with_bl = extract_epochs(session, "tone_on_s", "green",
                                 window=(-2, 5), baseline=(-2, -0.5))

        # After baseline correction, pre-event mean should be ~0
        pre_event_mask = with_bl.time < -0.5
        pre_event_mean = np.mean(with_bl.epochs[:, pre_event_mask])
        assert abs(pre_event_mean) < 0.1

    def test_skips_out_of_bounds_events(self):
        """Events too close to start/end of signal should be skipped."""
        session = _make_session(
            duration_s=30.0, n_trials=3,
            peak_times=np.array([1.0, 15.0, 29.0]),  # first/last near edge
        )
        result = extract_epochs(session, "tone_on_s", "green",
                                window=(-5, 10))
        # Only middle trial has room for full window
        assert result.epochs.shape[0] <= 2

    def test_different_events(self, session):
        """Can align to different event columns."""
        tone = extract_epochs(session, "tone_on_s", "green", window=(-1, 2))
        well = extract_epochs(session, "well_on_s", "green", window=(-1, 2))
        # Should have same shape but different values
        assert tone.epochs.shape == well.epochs.shape
        assert not np.array_equal(tone.epochs, well.epochs)


# ---------------------------------------------------------------------------
# Tests: filter_epochs
# ---------------------------------------------------------------------------

class TestFilterEpochs:
    """Tests for filter_epochs."""

    def test_filter_by_outcome(self, epoch_data):
        wins = filter_epochs(epoch_data, "outcome", 0.0)
        losses = filter_epochs(epoch_data, "outcome", 1.0)
        assert len(wins.epochs) + len(losses.epochs) == len(epoch_data.epochs)
        assert all(wins.trial_info["outcome"] == 0.0)

    def test_preserves_time(self, epoch_data):
        wins = filter_epochs(epoch_data, "outcome", 0.0)
        np.testing.assert_array_equal(wins.time, epoch_data.time)

    def test_filter_by_choice(self, epoch_data):
        left = filter_epochs(epoch_data, "choice", "L")
        assert all(left.trial_info["choice"] == "L")


# ---------------------------------------------------------------------------
# Tests: split_epochs
# ---------------------------------------------------------------------------

class TestSplitEpochs:
    """Tests for split_epochs."""

    def test_split_by_outcome(self, epoch_data):
        groups = split_epochs(epoch_data, "outcome")
        assert "0.0" in groups
        assert "1.0" in groups
        total = sum(len(g.epochs) for g in groups.values())
        assert total == len(epoch_data.epochs)

    def test_split_by_choice(self, epoch_data):
        groups = split_epochs(epoch_data, "choice")
        assert "L" in groups
        assert "R" in groups


# ---------------------------------------------------------------------------
# Tests: sort_epochs
# ---------------------------------------------------------------------------

class TestSortEpochs:
    """Tests for sort_epochs."""

    def test_trial_order_is_noop(self, epoch_data):
        sorted_ep = sort_epochs(epoch_data, by="trial_order")
        np.testing.assert_array_equal(sorted_ep.epochs, epoch_data.epochs)

    def test_peak_amplitude_ordering(self, epoch_data):
        sorted_ep = sort_epochs(epoch_data, by="peak_amplitude")
        peaks = np.max(sorted_ep.epochs, axis=1)
        assert np.all(np.diff(peaks) >= 0)  # ascending

    def test_preserves_trial_count(self, epoch_data):
        sorted_ep = sort_epochs(epoch_data, by="peak_amplitude")
        assert len(sorted_ep.epochs) == len(epoch_data.epochs)


# ---------------------------------------------------------------------------
# Tests: epoch_summary
# ---------------------------------------------------------------------------

class TestEpochSummary:
    """Tests for epoch_summary."""

    def test_returns_dataframe(self, epoch_data):
        summary = epoch_summary(epoch_data)
        assert isinstance(summary, pd.DataFrame)

    def test_has_metric_columns(self, epoch_data):
        summary = epoch_summary(epoch_data)
        for col in ["peak_amplitude", "peak_latency", "mean_in_window", "auc"]:
            assert col in summary.columns

    def test_row_count_matches(self, epoch_data):
        summary = epoch_summary(epoch_data)
        assert len(summary) == len(epoch_data.epochs)

    def test_preserves_trial_info(self, epoch_data):
        summary = epoch_summary(epoch_data)
        assert "outcome" in summary.columns
        assert "choice" in summary.columns
        assert "animal_id" in summary.columns

    def test_window_parameter(self, epoch_data):
        full = epoch_summary(epoch_data)
        windowed = epoch_summary(epoch_data, window=(0, 2))
        # Windowed peak latency should be within [0, 2]
        assert all(windowed["peak_latency"] >= 0)
        assert all(windowed["peak_latency"] <= 2)

    def test_peak_latency_near_event(self, epoch_data):
        """Peaks in synthetic data should be near t=0."""
        summary = epoch_summary(epoch_data, window=(-1, 3))
        median_latency = summary["peak_latency"].median()
        assert abs(median_latency) < 1.0


# ---------------------------------------------------------------------------
# Tests: concat_epochs and group_mean
# ---------------------------------------------------------------------------

class TestConcatEpochs:
    """Tests for concat_epochs."""

    def test_concatenates_sessions(self):
        s1 = _make_session(animal_id="P0001", peak_times=np.array([10, 20, 30.0]))
        s2 = _make_session(animal_id="P0002", peak_times=np.array([10, 20, 30.0]))

        e1 = extract_epochs(s1, "tone_on_s", "green", window=(-2, 5))
        e2 = extract_epochs(s2, "tone_on_s", "green", window=(-2, 5))

        combined = concat_epochs([e1, e2])
        assert combined.epochs.shape[0] == e1.epochs.shape[0] + e2.epochs.shape[0]
        assert len(combined.trial_info) == combined.epochs.shape[0]

    def test_preserves_animal_id(self):
        s1 = _make_session(animal_id="P0001", peak_times=np.array([10, 20.0]))
        s2 = _make_session(animal_id="P0002", peak_times=np.array([10, 20.0]))

        e1 = extract_epochs(s1, "tone_on_s", "green", window=(-2, 5))
        e2 = extract_epochs(s2, "tone_on_s", "green", window=(-2, 5))

        combined = concat_epochs([e1, e2])
        animals = combined.trial_info["animal_id"].unique()
        assert set(animals) == {"P0001", "P0002"}

    def test_mismatched_time_raises(self):
        s1 = _make_session(peak_times=np.array([10.0]))
        e1 = extract_epochs(s1, "tone_on_s", "green", window=(-2, 5))
        e2 = extract_epochs(s1, "tone_on_s", "green", window=(-1, 5))
        with pytest.raises(ValueError, match="same time vector"):
            concat_epochs([e1, e2])

    def test_empty_raises(self):
        with pytest.raises(ValueError, match="empty"):
            concat_epochs([])


class TestExtractGroupEpochs:
    """Tests for extract_group_epochs."""

    def test_convenience_wrapper(self):
        s1 = _make_session(animal_id="P0001", peak_times=np.array([10, 20.0]))
        s2 = _make_session(animal_id="P0002", peak_times=np.array([10, 20.0]))

        combined = extract_group_epochs(
            [s1, s2], "tone_on_s", "green", window=(-2, 5)
        )
        assert combined.epochs.shape[0] == 4


class TestGroupMean:
    """Tests for group_mean."""

    def test_returns_expected_keys(self):
        s1 = _make_session(animal_id="P0001", peak_times=np.array([10, 20, 30.0]))
        s2 = _make_session(animal_id="P0002", peak_times=np.array([10, 20, 30.0]))

        combined = extract_group_epochs(
            [s1, s2], "tone_on_s", "green", window=(-2, 5)
        )
        result = group_mean(combined, group_col="animal_id")

        assert "mean" in result
        assert "sem" in result
        assert "n" in result
        assert "time" in result

    def test_correct_n(self):
        s1 = _make_session(animal_id="P0001", peak_times=np.array([10, 20.0]))
        s2 = _make_session(animal_id="P0002", peak_times=np.array([10, 20.0]))
        s3 = _make_session(animal_id="P0003", peak_times=np.array([10, 20.0]))

        combined = extract_group_epochs(
            [s1, s2, s3], "tone_on_s", "green", window=(-2, 5)
        )
        result = group_mean(combined, group_col="animal_id")
        assert result["n"] == 3

    def test_mean_shape(self):
        s1 = _make_session(animal_id="P0001", peak_times=np.array([10.0]))
        e1 = extract_epochs(s1, "tone_on_s", "green", window=(-2, 5))
        result = group_mean(e1, group_col="animal_id")
        assert result["mean"].shape == (len(e1.time),)
        assert result["sem"].shape == (len(e1.time),)

    def test_single_animal_sem_zero(self):
        s1 = _make_session(animal_id="P0001", peak_times=np.array([10, 20.0]))
        e1 = extract_epochs(s1, "tone_on_s", "green", window=(-2, 5))
        result = group_mean(e1, group_col="animal_id")
        assert result["n"] == 1
        np.testing.assert_array_equal(result["sem"], 0.0)
