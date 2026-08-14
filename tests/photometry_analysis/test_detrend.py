"""Tests for photometry_analysis.preprocessing.detrend."""

import numpy as np
import pytest

from photometry_analysis.preprocessing.detrend import (
    airpls_detrend,
    exponential_detrend,
    lowpass_filter,
    moving_average_detrend,
    polynomial_detrend,
)


@pytest.fixture
def synthetic_signal():
    """Signal with known drift + fast component + noise."""
    rng = np.random.default_rng(42)
    fs = 100.0
    t = np.arange(2000) / fs  # 20 seconds
    drift = 3.0 * np.exp(-0.05 * t)  # slow exponential decay
    fast = 0.2 * np.sin(2 * np.pi * 5 * t)  # 5 Hz oscillation
    noise = rng.normal(0, 0.02, len(t))
    return t, fs, drift, fast, noise, drift + fast + noise


class TestLowpassFilter:
    """Tests for lowpass_filter."""

    def test_preserves_low_frequencies(self, synthetic_signal):
        t, fs, drift, _, _, _ = synthetic_signal
        # A 2 Hz lowpass should preserve a slow drift
        filtered = lowpass_filter(drift, fs, cutoff_hz=2.0)
        np.testing.assert_allclose(filtered, drift, atol=0.01)

    def test_attenuates_high_frequencies(self, synthetic_signal):
        t, fs, _, fast, _, _ = synthetic_signal
        # A 2 Hz lowpass should strongly attenuate a 5 Hz signal
        filtered = lowpass_filter(fast, fs, cutoff_hz=2.0)
        # Amplitude should be much reduced
        assert np.std(filtered) < np.std(fast) * 0.2

    def test_output_same_length(self, synthetic_signal):
        _, fs, _, _, _, signal = synthetic_signal
        filtered = lowpass_filter(signal, fs)
        assert len(filtered) == len(signal)

    def test_cutoff_at_nyquist_returns_copy(self):
        signal = np.random.randn(100)
        # cutoff >= nyquist should return copy
        result = lowpass_filter(signal, fs=100.0, cutoff_hz=50.0)
        np.testing.assert_array_equal(result, signal)


class TestMovingAverageDetrend:
    """Tests for moving_average_detrend."""

    def test_removes_slow_drift(self, synthetic_signal):
        _, fs, drift, fast, _, signal = synthetic_signal
        detrended = moving_average_detrend(signal, fs, cutoff_hz=0.5)
        # Mean should be near zero (drift removed)
        assert abs(detrended.mean()) < 0.05

    def test_preserves_fast_component(self, synthetic_signal):
        _, fs, _, fast, _, signal = synthetic_signal
        detrended = moving_average_detrend(signal, fs, cutoff_hz=0.5)
        # Fast oscillation energy should be largely preserved
        # std of detrended should be close to std of fast+noise
        assert detrended.std() > fast.std() * 0.5

    def test_output_same_length(self, synthetic_signal):
        _, fs, _, _, _, signal = synthetic_signal
        detrended = moving_average_detrend(signal, fs)
        assert len(detrended) == len(signal)

    def test_matches_original_implementation(self):
        """Verify window size formula matches preprocess_signals.py."""
        from scipy.ndimage import uniform_filter1d
        rng = np.random.default_rng(0)
        signal = rng.normal(1.0, 0.1, 1000)
        fs = 100.0
        low_frq = 0.5

        # Original formula
        window_size = int(2 * fs / low_frq)
        trend = uniform_filter1d(signal, size=window_size, mode="nearest")
        expected = signal - trend

        result = moving_average_detrend(signal, fs, cutoff_hz=low_frq)
        np.testing.assert_array_equal(result, expected)


class TestPolynomialDetrend:
    """Tests for polynomial_detrend."""

    def test_removes_linear_drift(self):
        t = np.linspace(0, 10, 1000)
        linear_drift = 2.0 * t + 5.0
        fast = 0.1 * np.sin(2 * np.pi * 3 * t)
        signal = linear_drift + fast

        detrended = polynomial_detrend(signal, t, order=1)
        # Should remove the linear component, leaving ~fast
        assert abs(detrended.mean()) < 0.01
        np.testing.assert_allclose(detrended, fast, atol=0.01)

    def test_removes_quadratic_drift(self):
        t = np.linspace(0, 10, 1000)
        quad_drift = 0.5 * t**2 - 3 * t + 10
        signal = quad_drift

        detrended = polynomial_detrend(signal, t, order=2)
        np.testing.assert_allclose(detrended, 0, atol=1e-8)

    def test_output_same_length(self):
        t = np.linspace(0, 1, 100)
        signal = np.random.randn(100)
        assert len(polynomial_detrend(signal, t)) == 100


class TestExponentialDetrend:
    """Tests for exponential_detrend."""

    def test_removes_exponential_decay(self):
        t = np.linspace(0, 20, 2000)
        decay = 2.0 * np.exp(-0.1 * t) + 1.0
        fast = 0.05 * np.sin(2 * np.pi * 5 * t)
        signal = decay + fast

        detrended = exponential_detrend(signal, t)
        # After removing decay, should be ~fast (mean near 0)
        assert abs(detrended.mean()) < 0.1
        assert detrended.std() < 0.2  # residual should be small

    def test_output_same_length(self):
        t = np.linspace(0, 10, 1000)
        signal = np.exp(-0.1 * t) + np.random.randn(1000) * 0.01
        assert len(exponential_detrend(signal, t)) == 1000


class TestAirplsDetrend:
    """Tests for airpls_detrend."""

    def test_removes_smooth_baseline(self):
        t = np.linspace(0, 10, 1000)
        baseline = np.sin(2 * np.pi * 0.1 * t) + 5  # very slow
        peaks = np.zeros(1000)
        peaks[200:220] = 1.0  # sharp peak
        peaks[600:620] = 0.8
        signal = baseline + peaks

        detrended = airpls_detrend(signal, lambda_=1e6)
        # Peaks should be approximately preserved
        assert detrended[210] > 0.5  # peak still visible
        # Baseline should be approximately removed
        assert abs(np.mean(detrended[:100])) < 0.5

    def test_output_same_length(self):
        signal = np.random.randn(500) + 10
        assert len(airpls_detrend(signal)) == 500
