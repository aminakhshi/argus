"""Tests for photometry_analysis.preprocessing.normalize."""

import numpy as np
import pytest

from photometry_analysis.preprocessing.normalize import (
    dff,
    dff_isosbestic,
    minmax_scale,
    zscore,
)


class TestDff:
    """Tests for dff (dF/F)."""

    def test_known_values(self):
        # F0 = 100, F = [90, 100, 110, 120]
        signal = np.array([90.0, 100.0, 110.0, 120.0])
        result = dff(signal)
        # F0 = mean = 105, dF/F = (F - 105)/105
        expected = (signal - 105.0) / 105.0
        np.testing.assert_allclose(result, expected)

    def test_with_explicit_baseline(self):
        signal = np.array([90.0, 100.0, 110.0, 120.0])
        baseline = np.array([95.0, 100.0, 105.0])  # F0 = 100
        result = dff(signal, baseline=baseline)
        expected = (signal - 100.0) / 100.0
        np.testing.assert_allclose(result, expected)

    def test_zero_baseline_returns_zeros(self):
        signal = np.array([0.0, 0.0, 0.0])
        result = dff(signal)
        np.testing.assert_array_equal(result, [0.0, 0.0, 0.0])


class TestDffIsosbestic:
    """Tests for dff_isosbestic."""

    def test_known_values(self):
        signal = np.array([110.0, 120.0, 130.0])
        fitted_control = np.array([100.0, 100.0, 100.0])
        result = dff_isosbestic(signal, fitted_control)
        expected = np.array([0.1, 0.2, 0.3])
        np.testing.assert_allclose(result, expected)

    def test_perfect_match_returns_zero(self):
        signal = np.array([100.0, 100.0, 100.0])
        fitted_control = np.array([100.0, 100.0, 100.0])
        result = dff_isosbestic(signal, fitted_control)
        np.testing.assert_allclose(result, 0.0, atol=1e-10)

    def test_handles_near_zero_control(self):
        signal = np.array([0.1, 0.2])
        fitted_control = np.array([0.0, 0.0])
        # Should not raise or produce inf
        result = dff_isosbestic(signal, fitted_control)
        assert np.all(np.isfinite(result))


class TestZscore:
    """Tests for zscore."""

    def test_mean_zero_std_one(self):
        rng = np.random.default_rng(42)
        signal = rng.normal(5.0, 2.0, 1000)
        z = zscore(signal)
        assert abs(z.mean()) < 0.01
        assert abs(z.std() - 1.0) < 0.01

    def test_with_baseline_mask(self):
        signal = np.array([0, 0, 0, 0, 0, 10, 10, 10, 10, 10], dtype=float)
        mask = np.array([True]*5 + [False]*5)
        z = zscore(signal, baseline_mask=mask)
        # Baseline (first 5): mean=0, std=0 -> returns zeros
        # Actually std=0 for constant, so returns zeros
        # Let's use a non-constant baseline
        signal2 = np.array([1, 2, 3, 4, 5, 100, 100, 100, 100, 100], dtype=float)
        mask2 = np.array([True]*5 + [False]*5)
        z2 = zscore(signal2, baseline_mask=mask2)
        # Baseline mean=3, std=sqrt(2) ~1.414
        baseline_mean = 3.0
        baseline_std = np.std([1, 2, 3, 4, 5])
        expected_first = (1.0 - baseline_mean) / baseline_std
        assert abs(z2[0] - expected_first) < 1e-10

    def test_zero_std_returns_zeros(self):
        signal = np.ones(10) * 5.0
        z = zscore(signal)
        np.testing.assert_array_equal(z, 0.0)


class TestMinmaxScale:
    """Tests for minmax_scale."""

    def test_range_zero_to_scalemax(self):
        rng = np.random.default_rng(42)
        signal = rng.normal(5.0, 2.0, 1000)
        scaled = minmax_scale(signal, scalemax=5.0)
        assert scaled.min() >= -1e-10
        assert abs(scaled.max() - 5.0) < 1e-10

    def test_custom_scalemax(self):
        signal = np.random.randn(100)
        scaled = minmax_scale(signal, scalemax=10.0)
        assert abs(scaled.max() - 10.0) < 1e-10

    def test_zero_std_returns_zeros(self):
        signal = np.ones(10) * 5.0
        scaled = minmax_scale(signal)
        np.testing.assert_array_equal(scaled, 0.0)

    def test_matches_original_zscorescale(self):
        """Verify output matches the original preprocess_signals.py."""
        rng = np.random.default_rng(0)
        signal = rng.normal(1.0, 0.1, 500)
        scalemax = 5.0

        # Original implementation
        z_scored = (signal - np.mean(signal)) / np.std(signal)
        shifted = z_scored - np.min(z_scored)
        expected = (shifted / np.max(shifted)) * scalemax

        result = minmax_scale(signal, scalemax=scalemax)
        np.testing.assert_allclose(result, expected, atol=1e-10)
