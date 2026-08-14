"""Tests for photometry_analysis.preprocessing.pipeline."""

import numpy as np
import pytest

from photometry_analysis.preprocessing.pipeline import (
    preprocess,
    preprocess_detailed,
    METHODS,
)


@pytest.fixture
def synthetic_data():
    """Create synthetic photometry signal + control for pipeline tests."""
    rng = np.random.default_rng(42)
    fs = 100.0
    n = 2000
    t = np.arange(n) / fs

    # Shared artifact
    artifact = np.linspace(1.0, 0.8, n) + 0.3 * np.sin(2 * np.pi * 0.1 * t)

    # Neural transient (only in signal)
    transient = np.zeros(n)
    transient[800:850] = 0.2

    control = artifact + rng.normal(0, 0.01, n)
    signal = 0.7 * artifact + 0.3 + transient + rng.normal(0, 0.01, n)

    return signal, control, t, fs


class TestPreprocess:
    """Tests for the preprocess function."""

    def test_identity(self, synthetic_data):
        signal, _, _, _ = synthetic_data
        result = preprocess(signal, method="identity")
        np.testing.assert_array_equal(result, signal)

    def test_isosbestic_dff(self, synthetic_data):
        signal, control, t, fs = synthetic_data
        result = preprocess(signal, control=control, fs=fs,
                            method="isosbestic_dff")
        assert len(result) == len(signal)
        # Should be z-scored: mean ~0, std ~1
        assert abs(result.mean()) < 0.1
        assert abs(result.std() - 1.0) < 0.2

    def test_moving_avg_zscore(self, synthetic_data):
        signal, _, _, fs = synthetic_data
        result = preprocess(signal, fs=fs, method="moving_avg_zscore")
        assert len(result) == len(signal)
        # Should be in [0, 5] range (minmax scaled)
        assert result.min() >= -1e-10
        assert result.max() <= 5.0 + 1e-10

    def test_detrend_isosbestic_dff(self, synthetic_data):
        signal, control, t, fs = synthetic_data
        result = preprocess(signal, control=control, fs=fs,
                            method="detrend_isosbestic_dff")
        assert len(result) == len(signal)
        # Should be z-scored
        assert abs(result.mean()) < 0.1

    def test_unknown_method_raises(self, synthetic_data):
        signal, _, _, _ = synthetic_data
        with pytest.raises(ValueError, match="Unknown method"):
            preprocess(signal, method="nonexistent")

    def test_missing_control_raises(self, synthetic_data):
        signal, _, _, fs = synthetic_data
        with pytest.raises(ValueError, match="control"):
            preprocess(signal, fs=fs, method="isosbestic_dff")

    def test_missing_fs_raises(self, synthetic_data):
        signal, control, _, _ = synthetic_data
        with pytest.raises(ValueError, match="fs"):
            preprocess(signal, control=control, method="isosbestic_dff")

    def test_custom_parameters(self, synthetic_data):
        signal, control, t, fs = synthetic_data
        # Custom lowpass cutoff
        result = preprocess(
            signal, control=control, fs=fs,
            method="isosbestic_dff",
            lowpass_cutoff_hz=1.0,
            isosbestic_method="ols",
        )
        assert len(result) == len(signal)

    def test_all_methods_in_registry(self):
        assert "isosbestic_dff" in METHODS
        assert "moving_avg_zscore" in METHODS
        assert "detrend_isosbestic_dff" in METHODS
        assert "identity" in METHODS


class TestPreprocessDetailed:
    """Tests for preprocess_detailed."""

    def test_identity_returns_result(self, synthetic_data):
        signal, _, _, _ = synthetic_data
        result = preprocess_detailed(signal, method="identity")
        assert "result" in result
        np.testing.assert_array_equal(result["result"], signal)

    def test_isosbestic_dff_intermediates(self, synthetic_data):
        signal, control, t, fs = synthetic_data
        result = preprocess_detailed(
            signal, control=control, fs=fs, method="isosbestic_dff"
        )
        assert "signal_filtered" in result
        assert "control_filtered" in result
        assert "fitted_control" in result
        assert "dff" in result
        assert "result" in result
        # All should have same length
        for key in result:
            assert len(result[key]) == len(signal)

    def test_moving_avg_zscore_intermediates(self, synthetic_data):
        signal, _, _, fs = synthetic_data
        result = preprocess_detailed(signal, fs=fs,
                                     method="moving_avg_zscore")
        assert "detrended" in result
        assert "zscored" in result
        assert "result" in result

    def test_detailed_result_matches_preprocess(self, synthetic_data):
        signal, control, t, fs = synthetic_data
        result = preprocess(signal, control=control, fs=fs,
                            method="isosbestic_dff")
        detailed = preprocess_detailed(signal, control=control, fs=fs,
                                       method="isosbestic_dff")
        np.testing.assert_array_equal(result, detailed["result"])
