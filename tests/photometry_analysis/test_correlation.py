"""Tests for photometry_analysis.correlation."""

import numpy as np
import pandas as pd
import pytest

from photometry_analysis.correlation import (
    cross_correlation,
    epoch_correlation,
    signal_behavior_by_group,
    signal_behavior_correlation,
    sliding_correlation,
    trial_correlation,
)


# ---------------------------------------------------------------------------
# Signal-signal correlation tests
# ---------------------------------------------------------------------------

class TestCrossCorrelation:
    """Tests for cross_correlation."""

    def test_identical_signals_peak_at_zero(self):
        rng = np.random.default_rng(42)
        sig = rng.normal(0, 1, 1000)
        result = cross_correlation(sig, sig, fs=100.0, max_lag_s=1.0)
        assert abs(result["peak_lag"]) < 0.02
        assert result["peak_r"] > 0.9

    def test_shifted_signal_detects_lag(self):
        fs = 100.0
        t = np.arange(2000) / fs
        sig_a = np.sin(2 * np.pi * 2 * t)
        # Shift by 0.1s (10 samples)
        sig_b = np.sin(2 * np.pi * 2 * (t - 0.1))
        result = cross_correlation(sig_a, sig_b, fs=fs, max_lag_s=1.0)
        # Lag magnitude should be ~0.1s (sign depends on convention)
        assert abs(abs(result["peak_lag"]) - 0.1) < 0.02

    def test_returns_expected_keys(self):
        sig = np.random.randn(500)
        result = cross_correlation(sig, sig, fs=100.0)
        for key in ["lags", "correlation", "peak_lag", "peak_r"]:
            assert key in result

    def test_lags_symmetric(self):
        sig = np.random.randn(500)
        result = cross_correlation(sig, sig, fs=100.0, max_lag_s=2.0)
        assert result["lags"][0] == pytest.approx(-2.0, abs=0.02)
        assert result["lags"][-1] == pytest.approx(2.0, abs=0.02)


    def test_mismatched_lengths_raises(self):
        sig_a = np.random.randn(500)
        sig_b = np.random.randn(400)
        with pytest.raises(ValueError, match="equal length"):
            cross_correlation(sig_a, sig_b, fs=100.0)


class TestSlidingCorrelation:
    """Tests for sliding_correlation."""

    def test_mismatched_lengths_raises(self):
        sig_a = np.random.randn(10000)
        sig_b = np.random.randn(9000)
        with pytest.raises(ValueError, match="equal length"):
            sliding_correlation(sig_a, sig_b, fs=100.0)

    def test_correlated_signals(self):
        rng = np.random.default_rng(42)
        n = 10000
        shared = rng.normal(0, 1, n)
        sig_a = shared + rng.normal(0, 0.1, n)
        sig_b = shared + rng.normal(0, 0.1, n)
        result = sliding_correlation(sig_a, sig_b, fs=100.0,
                                     window_s=10.0, step_s=5.0)
        assert isinstance(result, pd.DataFrame)
        assert "time" in result.columns
        assert "r" in result.columns
        assert "p_value" in result.columns
        # All windows should be highly correlated
        assert result["r"].mean() > 0.9

    def test_uncorrelated_signals(self):
        rng = np.random.default_rng(42)
        sig_a = rng.normal(0, 1, 10000)
        sig_b = rng.normal(0, 1, 10000)
        result = sliding_correlation(sig_a, sig_b, fs=100.0)
        assert abs(result["r"].mean()) < 0.2


class TestEpochCorrelation:
    """Tests for epoch_correlation."""

    def test_correlated_epochs(self):
        rng = np.random.default_rng(42)
        n_trials, n_time = 50, 200
        shared = rng.normal(0, 1, (n_trials, n_time))
        epochs_a = shared + rng.normal(0, 0.1, (n_trials, n_time))
        epochs_b = shared + rng.normal(0, 0.1, (n_trials, n_time))
        result = epoch_correlation(epochs_a, epochs_b)
        assert result["r"].shape == (n_time,)
        assert np.mean(result["r"]) > 0.9

    def test_uncorrelated_epochs(self):
        rng = np.random.default_rng(42)
        epochs_a = rng.normal(0, 1, (50, 200))
        epochs_b = rng.normal(0, 1, (50, 200))
        result = epoch_correlation(epochs_a, epochs_b)
        assert abs(np.mean(result["r"])) < 0.3

    def test_shape_mismatch_raises(self):
        with pytest.raises(ValueError, match="shape"):
            epoch_correlation(np.zeros((10, 100)), np.zeros((10, 200)))


class TestTrialCorrelation:
    """Tests for trial_correlation."""

    def test_correlated_metrics(self):
        rng = np.random.default_rng(42)
        n = 30
        vals = rng.normal(0, 1, n)
        summary_a = pd.DataFrame({
            "trial_number": np.arange(1, n + 1),
            "peak_amplitude": vals,
        })
        summary_b = pd.DataFrame({
            "trial_number": np.arange(1, n + 1),
            "peak_amplitude": vals * 0.8 + rng.normal(0, 0.1, n),
        })
        result = trial_correlation(summary_a, summary_b, "peak_amplitude")
        assert result["r"] > 0.9
        assert result["p_value"] < 0.05
        assert result["n"] == n

    def test_returns_expected_keys(self):
        summary = pd.DataFrame({
            "trial_number": [1, 2, 3],
            "metric": [1.0, 2.0, 3.0],
        })
        result = trial_correlation(summary, summary, "metric")
        for key in ["r", "p_value", "slope", "intercept", "n"]:
            assert key in result

    def test_too_few_trials(self):
        summary = pd.DataFrame({
            "trial_number": [1, 2],
            "metric": [1.0, 2.0],
        })
        result = trial_correlation(summary, summary, "metric")
        assert np.isnan(result["r"])


# ---------------------------------------------------------------------------
# Signal-behavior correlation tests
# ---------------------------------------------------------------------------

class TestSignalBehaviorCorrelation:
    """Tests for signal_behavior_correlation."""

    def test_correlated_signal_and_behavior(self):
        rng = np.random.default_rng(42)
        n = 50
        vals = rng.normal(0, 1, n)
        epoch_df = pd.DataFrame({
            "trial_number": np.arange(1, n + 1),
            "peak_amplitude": vals,
        })
        beh_df = pd.DataFrame({
            "trial_number": np.arange(1, n + 1),
            "response_time": vals * 100 + rng.normal(0, 10, n),
        })
        result = signal_behavior_correlation(
            epoch_df, beh_df, "peak_amplitude", "response_time"
        )
        assert result["r"] > 0.9
        assert result["p_value"] < 0.05
        assert result["n"] == n
        assert "merged_df" in result

    def test_no_correlation(self):
        rng = np.random.default_rng(42)
        n = 50
        epoch_df = pd.DataFrame({
            "trial_number": np.arange(1, n + 1),
            "peak_amplitude": rng.normal(0, 1, n),
        })
        beh_df = pd.DataFrame({
            "trial_number": np.arange(1, n + 1),
            "win_stay": rng.choice([0.0, 1.0], n),
        })
        result = signal_behavior_correlation(
            epoch_df, beh_df, "peak_amplitude", "win_stay"
        )
        assert abs(result["r"]) < 0.5  # weak at most

    def test_handles_nan(self):
        epoch_df = pd.DataFrame({
            "trial_number": [1, 2, 3, 4, 5],
            "peak_amplitude": [0.5, np.nan, 0.3, 0.8, 0.2],
        })
        beh_df = pd.DataFrame({
            "trial_number": [1, 2, 3, 4, 5],
            "iti": [1000, 2000, np.nan, 4000, 5000],
        })
        result = signal_behavior_correlation(
            epoch_df, beh_df, "peak_amplitude", "iti"
        )
        assert result["n"] == 3  # only 3 valid pairs


class TestSignalBehaviorByGroup:
    """Tests for signal_behavior_by_group."""

    def test_returns_per_group_results(self):
        rng = np.random.default_rng(42)
        n = 30
        epoch_df = pd.DataFrame({
            "trial_number": np.arange(1, n + 1),
            "peak_amplitude": rng.normal(0, 1, n),
        })
        beh_df = pd.DataFrame({
            "trial_number": np.arange(1, n + 1),
            "response_time": rng.normal(500, 100, n),
            "condition": ["A"] * 15 + ["B"] * 15,
        })
        result = signal_behavior_by_group(
            epoch_df, beh_df, "peak_amplitude", "response_time",
            group_col="condition",
        )
        assert isinstance(result, pd.DataFrame)
        assert len(result) == 2
        assert set(result["group"]) == {"A", "B"}
        for col in ["r", "p_value", "slope", "n"]:
            assert col in result.columns
