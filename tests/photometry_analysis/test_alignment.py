"""Tests for photometry_analysis.io.alignment."""

import warnings

import numpy as np
import pandas as pd
import pytest

from photometry_analysis.io.alignment import (
    beh_to_phot_time,
    build_event_table,
    compute_time_mapping,
    detect_trial_events,
)


# ---------------------------------------------------------------------------
# Helpers to create synthetic TTL signals
# ---------------------------------------------------------------------------

def _make_ttl_bursts(trial_times_s, fs, burst_duration=0.15,
                     pulse_period=0.002, total_duration=None):
    """Create a synthetic TTL signal with bursts at known times.

    Parameters
    ----------
    trial_times_s : array-like
        Desired trial onset times in seconds.
    fs : float
        Sampling rate.
    burst_duration : float
        Duration of each burst in seconds.
    pulse_period : float
        Period of pulses within a burst.
    total_duration : float, optional
        Total signal duration. Defaults to last trial + 10s.

    Returns
    -------
    signal : ndarray
        Digital signal (0/1).
    time : ndarray
        Time vector in seconds.
    """
    if total_duration is None:
        total_duration = max(trial_times_s) + 10.0

    n_samples = int(total_duration * fs)
    time = np.arange(n_samples) / fs
    signal = np.ones(n_samples)  # default high

    for t_onset in trial_times_s:
        # Create alternating pulses within burst
        burst_start = int(t_onset * fs)
        burst_end = int((t_onset + burst_duration) * fs)
        burst_end = min(burst_end, n_samples)

        for i in range(burst_start, burst_end):
            t_in_burst = (i - burst_start) / fs
            # Square wave: high for first half of period, low for second
            if (t_in_burst % pulse_period) >= (pulse_period / 2):
                signal[i] = 0.0

    return signal, time


def _make_behavioral_df(n_trials, beh_times_ms, animal_id="P9999",
                        session_date="2026-01-01"):
    """Create a minimal behavioral DataFrame for testing."""
    outcomes = np.random.randint(0, 2, n_trials).astype(float)
    choices = np.array(["L", "R"] * ((n_trials + 1) // 2))[:n_trials]

    return pd.DataFrame({
        "animal_id": animal_id,
        "session_date": session_date,
        "session_id": f"{animal_id}_{session_date}",
        "trial_number": np.arange(1, n_trials + 1),
        "tone_on_ts": beh_times_ms,
        "well_on_ts": beh_times_ms + 1500,  # 1.5s after tone
        "outcome": outcomes,
        "choice": choices,
        "well_id": choices,
        "error_flg": outcomes,
    })


# ---------------------------------------------------------------------------
# Tests: detect_trial_events
# ---------------------------------------------------------------------------

class TestDetectTrialEvents:
    """Tests for detect_trial_events."""

    def test_detects_correct_number_of_trials(self):
        trial_times = [10.0, 25.0, 40.0, 55.0, 70.0]
        signal, time = _make_ttl_bursts(trial_times, fs=10000)
        detected = detect_trial_events(signal, time, fs=10000)
        assert len(detected) == len(trial_times)

    def test_detected_times_near_true_times(self):
        trial_times = [10.0, 25.0, 40.0]
        signal, time = _make_ttl_bursts(trial_times, fs=10000)
        detected = detect_trial_events(signal, time, fs=10000)
        # First falling edge should be within 1 pulse period of onset
        np.testing.assert_allclose(detected, trial_times, atol=0.005)

    def test_auto_threshold_high_fs(self):
        trial_times = [5.0, 20.0]
        signal, time = _make_ttl_bursts(trial_times, fs=10000)
        detected = detect_trial_events(signal, time, fs=10000)
        assert len(detected) == 2

    def test_auto_threshold_low_fs(self):
        trial_times = [5.0, 20.0]
        signal, time = _make_ttl_bursts(
            trial_times, fs=100, burst_duration=0.15, pulse_period=0.05
        )
        detected = detect_trial_events(signal, time, fs=100)
        assert len(detected) == 2

    def test_custom_gap_threshold(self):
        trial_times = [5.0, 20.0]
        signal, time = _make_ttl_bursts(trial_times, fs=10000)
        detected = detect_trial_events(
            signal, time, fs=10000, gap_threshold=1.0
        )
        assert len(detected) == 2

    def test_min_edges_filter(self):
        # Create signal with one real burst and one single-pulse noise
        trial_times = [10.0, 30.0]
        signal, time = _make_ttl_bursts(trial_times, fs=10000)

        # Insert a single high->low->high pulse (one falling edge) at t=35
        # Must set a window to high first, then create a single drop
        noise_start = int(34.99 * 10000)
        noise_end = int(35.01 * 10000)
        signal[noise_start:noise_end] = 1.0  # ensure surrounding is high
        noise_idx = int(35.0 * 10000)
        signal[noise_idx] = 0.0  # single low sample = one falling edge

        # Without filter: 3 events
        all_events = detect_trial_events(signal, time, fs=10000, min_edges=1)
        assert len(all_events) == 3

        # With filter: only real bursts (many edges each)
        filtered = detect_trial_events(signal, time, fs=10000, min_edges=5)
        assert len(filtered) == 2

    def test_no_edges_raises(self):
        signal = np.ones(1000)  # all high, no transitions
        time = np.arange(1000) / 100.0
        with pytest.raises(ValueError, match="No falling edges"):
            detect_trial_events(signal, time, fs=100)

    def test_single_trial(self):
        signal, time = _make_ttl_bursts([5.0], fs=10000)
        detected = detect_trial_events(signal, time, fs=10000)
        assert len(detected) == 1
        assert abs(detected[0] - 5.0) < 0.005


# ---------------------------------------------------------------------------
# Tests: compute_time_mapping
# ---------------------------------------------------------------------------

class TestComputeTimeMapping:
    """Tests for compute_time_mapping."""

    def test_identity_mapping(self):
        """No clock drift: scale ~1, offset ~0."""
        phot = np.array([1.0, 2.0, 3.0, 4.0, 5.0])
        beh_ms = np.array([1000.0, 2000.0, 3000.0, 4000.0, 5000.0])
        mapping = compute_time_mapping(phot, beh_ms)
        assert abs(mapping["scale"] - 1.0) < 1e-10
        assert abs(mapping["offset"]) < 1e-10
        assert mapping["n_matched"] == 5

    def test_with_clock_drift(self):
        """Simulate 612 ppm drift."""
        scale_true = 1.000612
        offset_true = -1300.0
        beh_ms = np.linspace(1000000, 4000000, 100)
        phot = scale_true * (beh_ms / 1000.0) + offset_true

        mapping = compute_time_mapping(phot, beh_ms)
        assert abs(mapping["scale"] - scale_true) < 1e-8
        assert abs(mapping["offset"] - offset_true) < 1e-4
        assert mapping["residual_ms"] < 0.01

    def test_with_noise(self):
        """Fit should be robust to small timing jitter."""
        rng = np.random.default_rng(42)
        beh_ms = np.linspace(1000000, 4000000, 100)
        phot = 1.0006 * (beh_ms / 1000.0) - 1300.0
        phot += rng.normal(0, 0.003, len(phot))  # ~3 ms jitter

        mapping = compute_time_mapping(phot, beh_ms)
        assert abs(mapping["scale"] - 1.0006) < 1e-5
        assert mapping["residual_ms"] < 5.0

    def test_trial_count_off_by_one(self):
        """Should handle 1 extra photometry event with warning."""
        phot = np.array([1.0, 2.0, 3.0, 4.0, 5.0, 6.0])  # 6
        beh_ms = np.array([1000.0, 2000.0, 3000.0, 4000.0, 5000.0])  # 5

        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            mapping = compute_time_mapping(phot, beh_ms)
            assert len(w) == 1
            assert "extra" in str(w[0].message).lower()

        assert mapping["n_matched"] == 5

    def test_trial_count_mismatch_raises(self):
        phot = np.array([1.0, 2.0, 3.0])
        beh_ms = np.array([1000.0, 2000.0, 3000.0, 4000.0, 5000.0])
        with pytest.raises(ValueError, match="Trial count mismatch"):
            compute_time_mapping(phot, beh_ms)

    def test_too_few_trials_raises(self):
        phot = np.array([1.0])
        beh_ms = np.array([1000.0])
        with pytest.raises(ValueError, match="at least 2"):
            compute_time_mapping(phot, beh_ms)

    def test_high_residual_warns(self):
        """Large residuals should trigger a warning."""
        beh_ms = np.array([1000.0, 2000.0, 3000.0])
        phot = np.array([1.0, 2.0, 3.5])  # last point way off

        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            compute_time_mapping(phot, beh_ms, max_residual_ms=10.0)
            residual_warns = [x for x in w if "residual" in str(x.message).lower()]
            assert len(residual_warns) >= 1


# ---------------------------------------------------------------------------
# Tests: beh_to_phot_time
# ---------------------------------------------------------------------------

class TestBehToPhotTime:
    """Tests for beh_to_phot_time."""

    def test_scalar_conversion(self):
        mapping = {"scale": 1.0, "offset": -100.0}
        result = beh_to_phot_time(150000.0, mapping)
        assert abs(result - 50.0) < 1e-10

    def test_array_conversion(self):
        mapping = {"scale": 2.0, "offset": 10.0}
        beh_ms = np.array([1000.0, 2000.0, 3000.0])
        result = beh_to_phot_time(beh_ms, mapping)
        expected = 2.0 * (beh_ms / 1000.0) + 10.0
        np.testing.assert_allclose(result, expected)

    def test_round_trip(self):
        """Convert beh -> phot and check consistency with fit."""
        scale, offset = 1.0006, -1300.0
        mapping = {"scale": scale, "offset": offset}
        beh_ms = np.array([1500000.0, 2000000.0, 2500000.0])
        phot = beh_to_phot_time(beh_ms, mapping)
        expected = scale * (beh_ms / 1000.0) + offset
        np.testing.assert_allclose(phot, expected)


# ---------------------------------------------------------------------------
# Tests: build_event_table
# ---------------------------------------------------------------------------

class TestBuildEventTable:
    """Tests for build_event_table."""

    def test_ts_columns_converted_to_s(self):
        beh_df = _make_behavioral_df(
            5, np.array([1000, 2000, 3000, 4000, 5000], dtype=float)
        )
        mapping = {"scale": 1.0, "offset": 0.0}
        events = build_event_table(beh_df, mapping)

        assert "tone_on_s" in events.columns
        assert "well_on_s" in events.columns
        # Original _ts columns should be gone
        assert "tone_on_ts" not in events.columns
        assert "well_on_ts" not in events.columns

    def test_identity_columns_preserved(self):
        beh_df = _make_behavioral_df(
            3, np.array([1000, 2000, 3000], dtype=float)
        )
        mapping = {"scale": 1.0, "offset": 0.0}
        events = build_event_table(beh_df, mapping)

        assert "trial_number" in events.columns
        assert "animal_id" in events.columns
        assert "session_id" in events.columns
        assert "outcome" in events.columns
        assert "choice" in events.columns

    def test_converted_times_correct(self):
        beh_df = _make_behavioral_df(
            3, np.array([10000, 20000, 30000], dtype=float)
        )
        mapping = {"scale": 1.0, "offset": -5.0}
        events = build_event_table(beh_df, mapping)

        # tone_on_ts=10000ms -> tone_on_s = 1.0*(10000/1000) + (-5) = 5.0
        np.testing.assert_allclose(
            events["tone_on_s"].values, [5.0, 15.0, 25.0]
        )

    def test_row_count_preserved(self):
        n = 10
        beh_df = _make_behavioral_df(
            n, np.arange(1, n + 1, dtype=float) * 1000
        )
        mapping = {"scale": 1.0, "offset": 0.0}
        events = build_event_table(beh_df, mapping)
        assert len(events) == n
