"""Tests for photometry_analysis.quality."""

import numpy as np
import pandas as pd
import pytest

from photometry_analysis.io.session import PhotometrySession
from photometry_analysis.quality import (
    check_alignment_quality,
    check_signal_quality,
    quality_report,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_session(
    n_samples=2000, fs=100.0, n_trials=10,
    bleaching=0.0, saturation=False, alignment_residual=5.0,
    alignment_scale=1.0006,
):
    """Create a synthetic session with controllable quality issues."""
    rng = np.random.default_rng(42)
    time_s = np.arange(n_samples) / fs

    # Green signal: optional bleaching decay
    green = rng.normal(0.5, 0.02, n_samples)
    if bleaching > 0:
        green += bleaching * np.exp(-0.1 * time_s)

    # Saturated signal
    if saturation:
        green = np.clip(green, 0.45, 0.55)
        green[:50] = 0.45  # rail at min
        green[-50:] = 0.55  # rail at max

    control = np.ones(n_samples) * 1.0 + rng.normal(0, 0.005, n_samples)

    signals = pd.DataFrame({
        "time_s": time_s,
        "green": green * 1.1,  # processed differs from raw
        "control": control,
    })
    raw = pd.DataFrame({
        "time_s": time_s,
        "green": green,
        "control": control,
    })

    events = pd.DataFrame({
        "trial_number": np.arange(1, n_trials + 1),
        "tone_on_s": np.linspace(2, n_samples / fs - 5, n_trials),
        "outcome": rng.choice([0.0, 1.0], n_trials),
        "animal_id": "P9999",
        "session_id": "P9999_2026-01-01",
    })

    metadata = {
        "animal_id": "P9999",
        "session_date": "2026-01-01",
        "session_id": "P9999_2026-01-01",
        "fs": fs,
        "alignment_scale": alignment_scale,
        "alignment_residual_ms": alignment_residual,
        "alignment_event": "tone_on_ts",
    }
    preprocessing = {"method": "identity"}

    return PhotometrySession(
        signals=signals, raw=raw, events=events,
        metadata=metadata, preprocessing=preprocessing,
    )


# ---------------------------------------------------------------------------
# Tests: check_signal_quality
# ---------------------------------------------------------------------------

class TestCheckSignalQuality:
    """Tests for check_signal_quality."""

    def test_returns_per_channel_metrics(self):
        session = _make_session()
        result = check_signal_quality(session)
        assert "green" in result
        assert "control" in result

    def test_metric_keys(self):
        session = _make_session()
        result = check_signal_quality(session)
        for key in ["snr", "bleaching_pct", "saturation_frac",
                     "std_raw", "std_processed", "n_samples"]:
            assert key in result["green"]

    def test_clean_signal_low_bleaching(self):
        session = _make_session(bleaching=0.0)
        result = check_signal_quality(session)
        assert abs(result["green"]["bleaching_pct"]) < 5.0

    def test_bleaching_detected(self):
        session = _make_session(bleaching=2.0)
        result = check_signal_quality(session)
        assert result["green"]["bleaching_pct"] > 10.0

    def test_saturation_detected(self):
        session = _make_session(saturation=True)
        result = check_signal_quality(session)
        assert result["green"]["saturation_frac"] > 0.01

    def test_clean_signal_low_saturation(self):
        session = _make_session(saturation=False)
        result = check_signal_quality(session)
        assert result["green"]["saturation_frac"] < 0.05

    def test_snr_positive(self):
        session = _make_session()
        result = check_signal_quality(session)
        assert result["green"]["snr"] > 0

    def test_n_samples_correct(self):
        session = _make_session(n_samples=500)
        result = check_signal_quality(session)
        assert result["green"]["n_samples"] == 500


# ---------------------------------------------------------------------------
# Tests: check_alignment_quality
# ---------------------------------------------------------------------------

class TestCheckAlignmentQuality:
    """Tests for check_alignment_quality."""

    def test_good_alignment(self):
        session = _make_session(alignment_residual=3.0)
        result = check_alignment_quality(session)
        assert result["quality"] == "good"
        assert result["residual_ms"] == 3.0

    def test_acceptable_alignment(self):
        session = _make_session(alignment_residual=30.0)
        result = check_alignment_quality(session)
        assert result["quality"] == "acceptable"

    def test_poor_alignment(self):
        session = _make_session(alignment_residual=80.0)
        result = check_alignment_quality(session)
        assert result["quality"] == "poor"

    def test_clock_drift(self):
        session = _make_session(alignment_scale=1.000612)
        result = check_alignment_quality(session)
        assert abs(result["clock_drift_ppm"] - 612.0) < 1.0

    def test_returns_expected_keys(self):
        session = _make_session()
        result = check_alignment_quality(session)
        for key in ["residual_ms", "max_residual_ms", "clock_drift_ppm",
                     "n_matched", "alignment_event", "quality"]:
            assert key in result


# ---------------------------------------------------------------------------
# Tests: quality_report
# ---------------------------------------------------------------------------

class TestQualityReport:
    """Tests for quality_report."""

    def test_returns_expected_keys(self):
        session = _make_session()
        report = quality_report(session)
        for key in ["animal_id", "session_date", "session_id",
                     "preprocessing_method", "n_trials", "duration_s",
                     "signal_quality", "alignment_quality", "warnings"]:
            assert key in report

    def test_correct_metadata(self):
        session = _make_session(n_trials=15)
        report = quality_report(session)
        assert report["animal_id"] == "P9999"
        assert report["n_trials"] == 15

    def test_no_warnings_clean_data(self):
        # Add slight bleaching to give signal a slow component (raises SNR
        # above 1.0) but not enough to trigger >20% bleaching warning
        session = _make_session(bleaching=0.1, alignment_residual=3.0)
        report = quality_report(session)
        assert len(report["warnings"]) == 0

    def test_bleaching_warning(self):
        session = _make_session(bleaching=3.0)
        report = quality_report(session)
        bleach_warns = [w for w in report["warnings"] if "bleaching" in w]
        assert len(bleach_warns) > 0

    def test_poor_alignment_warning(self):
        session = _make_session(alignment_residual=80.0)
        report = quality_report(session)
        align_warns = [w for w in report["warnings"] if "Alignment" in w]
        assert len(align_warns) > 0

    def test_duration_plausible(self):
        session = _make_session(n_samples=6000, fs=100.0)
        report = quality_report(session)
        assert abs(report["duration_s"] - 60.0) < 0.1
