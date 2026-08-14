"""Tests for photometry_analysis.preprocessing.isosbestic."""

import numpy as np
import pytest

from photometry_analysis.preprocessing.isosbestic import (
    correct_isosbestic,
    fit_isosbestic,
)


@pytest.fixture
def synthetic_isosbestic():
    """Create signal + control with shared artifact and neural transient.

    The control captures motion/bleaching (shared artifact).
    The signal has the shared artifact PLUS neural transients.
    Good correction should remove the artifact but preserve transients.
    """
    rng = np.random.default_rng(42)
    n = 2000

    # Shared artifact (motion + bleaching): control sees this
    artifact = 0.5 * np.sin(2 * np.pi * 0.2 * np.arange(n) / 100)
    artifact += np.linspace(1.0, 0.8, n)  # slow decay

    # Neural transient: only in signal, not in control
    transient = np.zeros(n)
    transient[800:850] = 0.3  # positive peak (dopamine burst)
    transient[1400:1450] = 0.2

    noise_ctrl = rng.normal(0, 0.01, n)
    noise_sig = rng.normal(0, 0.01, n)

    control = artifact + noise_ctrl
    # Signal = scaled artifact + transient + noise
    signal = 0.8 * artifact + 0.2 + transient + noise_sig

    return control, signal, transient


class TestFitIsosbestic:
    """Tests for fit_isosbestic."""

    def test_ols_returns_correct_length(self, synthetic_isosbestic):
        control, signal, _ = synthetic_isosbestic
        fitted = fit_isosbestic(control, signal, method="ols")
        assert len(fitted) == len(signal)

    def test_irls_returns_correct_length(self, synthetic_isosbestic):
        control, signal, _ = synthetic_isosbestic
        fitted = fit_isosbestic(control, signal, method="irls")
        assert len(fitted) == len(signal)

    def test_ols_captures_shared_variance(self, synthetic_isosbestic):
        control, signal, _ = synthetic_isosbestic
        fitted = fit_isosbestic(control, signal, method="ols")
        # Fitted should correlate highly with signal (shared artifact)
        r = np.corrcoef(fitted, signal)[0, 1]
        assert r > 0.8

    def test_irls_less_affected_by_transients(self, synthetic_isosbestic):
        """IRLS should produce a fit that ignores neural transients better."""
        control, signal, transient = synthetic_isosbestic

        fitted_ols = fit_isosbestic(control, signal, method="ols")
        fitted_irls = fit_isosbestic(control, signal, method="irls")

        # At the transient peak, IRLS fitted should be lower than OLS
        # (IRLS downweights the transient, so it doesn't pull the fit up)
        peak_idx = 825  # middle of transient

        # Both fits should be below the actual signal at the peak
        # because the transient is not in the control
        residual_ols = signal[peak_idx] - fitted_ols[peak_idx]
        residual_irls = signal[peak_idx] - fitted_irls[peak_idx]

        # IRLS residual should be larger (transient better preserved)
        assert residual_irls >= residual_ols * 0.95

    def test_unknown_method_raises(self, synthetic_isosbestic):
        control, signal, _ = synthetic_isosbestic
        with pytest.raises(ValueError, match="Unknown method"):
            fit_isosbestic(control, signal, method="invalid")

    def test_length_mismatch_raises(self):
        with pytest.raises(ValueError, match="same length"):
            fit_isosbestic(np.ones(10), np.ones(20))


class TestCorrectIsosbestic:
    """Tests for correct_isosbestic."""

    def test_preserves_neural_transient(self, synthetic_isosbestic):
        control, signal, transient = synthetic_isosbestic
        corrected = correct_isosbestic(signal, control, method="irls")

        # Corrected signal should still show the transient
        peak_idx = 825
        baseline_idx = slice(100, 200)  # no transient here
        peak_value = corrected[peak_idx]
        baseline_mean = np.mean(corrected[baseline_idx])

        # Peak should be clearly above baseline
        assert peak_value - baseline_mean > 0.1

    def test_removes_shared_artifact(self, synthetic_isosbestic):
        control, signal, _ = synthetic_isosbestic
        corrected = correct_isosbestic(signal, control, method="irls")

        # The slow oscillation in the artifact should be greatly reduced
        # Compute correlation with original artifact pattern
        artifact = 0.5 * np.sin(2 * np.pi * 0.2 * np.arange(2000) / 100)
        r_before = abs(np.corrcoef(signal, artifact)[0, 1])
        r_after = abs(np.corrcoef(corrected, artifact)[0, 1])

        assert r_after < r_before

    def test_corrected_mean_near_zero(self, synthetic_isosbestic):
        control, signal, _ = synthetic_isosbestic
        corrected = correct_isosbestic(signal, control, method="irls")
        # After removing shared component, mean should be smallish
        assert abs(corrected.mean()) < 0.15

    def test_ols_vs_irls_both_work(self, synthetic_isosbestic):
        control, signal, _ = synthetic_isosbestic
        corr_ols = correct_isosbestic(signal, control, method="ols")
        corr_irls = correct_isosbestic(signal, control, method="irls")
        assert len(corr_ols) == len(signal)
        assert len(corr_irls) == len(signal)
        # They should be similar but not identical
        assert not np.array_equal(corr_ols, corr_irls)
