"""Tests for photometry_analysis.io.session."""

import h5py
import numpy as np
import pandas as pd
import pytest

from photometry_analysis.io.session import (
    PhotometrySession,
    load_experiment,
    load_session,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _write_preprocessed_h5(path, animal_id="P9999", session_date="2026-01-01",
                           n_samples=200, fs=100.0, n_trials=5,
                           method="identity"):
    """Create a minimal preprocessed .h5 for testing."""
    time_s = np.arange(n_samples) / fs
    rng = np.random.default_rng(42)
    green_raw = rng.normal(0.5, 0.01, n_samples)
    green_proc = green_raw * 2  # different from raw to verify separation
    control = np.ones(n_samples) * 1.1

    session_id = f"{animal_id}_{session_date}"

    with h5py.File(path, "w") as f:
        # Raw group
        raw = f.create_group("raw")
        raw.create_dataset("time_s", data=time_s)
        raw.create_dataset("green", data=green_raw)
        raw.create_dataset("control", data=control)

        # Processed group
        proc = f.create_group("processed")
        proc.create_dataset("green", data=green_proc)
        proc.create_dataset("control", data=control)

        # Events group
        evt = f.create_group("events")
        evt.create_dataset("trial_number", data=np.arange(1, n_trials + 1))
        evt.create_dataset("outcome", data=np.zeros(n_trials))
        # String column
        choices = np.array(["L", "R"] * ((n_trials + 1) // 2),
                           dtype=object)[:n_trials]
        dt = h5py.string_dtype(encoding="utf-8")
        evt.create_dataset("choice", data=choices, dtype=dt)
        evt.create_dataset(
            "tone_on_s",
            data=np.linspace(1.0, float(n_samples) / fs, n_trials),
        )

        # Metadata
        f.attrs["animal_id"] = animal_id
        f.attrs["session_date"] = session_date
        f.attrs["session_id"] = session_id
        f.attrs["fs"] = fs

        # Preprocessing
        pp = f.create_group("preprocessing")
        pp.attrs["method"] = method
        pp.attrs["timestamp"] = "2026-01-01T00:00:00Z"

    return {
        "n_samples": n_samples,
        "n_trials": n_trials,
        "green_raw": green_raw,
        "green_proc": green_proc,
        "animal_id": animal_id,
        "session_date": session_date,
        "fs": fs,
        "method": method,
    }


@pytest.fixture
def preprocessed_h5(tmp_path):
    """Create one preprocessed .h5 file."""
    path = tmp_path / "test_session.h5"
    expected = _write_preprocessed_h5(path)
    return path, expected


# ---------------------------------------------------------------------------
# Tests: load_session
# ---------------------------------------------------------------------------

class TestLoadSession:
    """Tests for load_session."""

    def test_returns_photometry_session(self, preprocessed_h5):
        path, _ = preprocessed_h5
        session = load_session(path)
        assert isinstance(session, PhotometrySession)

    def test_signals_dataframe(self, preprocessed_h5):
        path, expected = preprocessed_h5
        session = load_session(path)
        assert isinstance(session.signals, pd.DataFrame)
        assert "time_s" in session.signals.columns
        assert "green" in session.signals.columns
        assert len(session.signals) == expected["n_samples"]

    def test_raw_dataframe(self, preprocessed_h5):
        path, expected = preprocessed_h5
        session = load_session(path)
        assert isinstance(session.raw, pd.DataFrame)
        assert "time_s" in session.raw.columns
        assert len(session.raw) == expected["n_samples"]

    def test_raw_vs_processed_differ(self, preprocessed_h5):
        """Processed values should differ from raw (not just a copy)."""
        path, expected = preprocessed_h5
        session = load_session(path)
        np.testing.assert_array_equal(
            session.raw["green"].values, expected["green_raw"]
        )
        np.testing.assert_array_equal(
            session.signals["green"].values, expected["green_proc"]
        )
        assert not np.array_equal(
            session.raw["green"].values,
            session.signals["green"].values,
        )

    def test_events_dataframe(self, preprocessed_h5):
        path, expected = preprocessed_h5
        session = load_session(path)
        assert isinstance(session.events, pd.DataFrame)
        assert len(session.events) == expected["n_trials"]
        assert "trial_number" in session.events.columns
        assert "outcome" in session.events.columns
        assert "choice" in session.events.columns
        assert "tone_on_s" in session.events.columns

    def test_string_columns_decoded(self, preprocessed_h5):
        """String columns should be str, not bytes."""
        path, _ = preprocessed_h5
        session = load_session(path)
        choices = session.events["choice"]
        assert choices.dtype == object
        assert choices.iloc[0] == "L"  # not b'L'

    def test_metadata_dict(self, preprocessed_h5):
        path, expected = preprocessed_h5
        session = load_session(path)
        assert isinstance(session.metadata, dict)
        assert session.metadata["animal_id"] == expected["animal_id"]
        assert session.metadata["session_date"] == expected["session_date"]
        assert session.metadata["fs"] == expected["fs"]

    def test_preprocessing_dict(self, preprocessed_h5):
        path, expected = preprocessed_h5
        session = load_session(path)
        assert isinstance(session.preprocessing, dict)
        assert session.preprocessing["method"] == expected["method"]
        assert "timestamp" in session.preprocessing

    def test_file_not_found(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            load_session(tmp_path / "nonexistent.h5")


# ---------------------------------------------------------------------------
# Tests: load_experiment
# ---------------------------------------------------------------------------

class TestLoadExperiment:
    """Tests for load_experiment."""

    def test_loads_all_sessions(self, tmp_path):
        session_dir = tmp_path / "sessions"
        session_dir.mkdir()
        _write_preprocessed_h5(
            session_dir / "P9999_20260101__identity.h5",
            animal_id="P9999", session_date="2026-01-01",
        )
        _write_preprocessed_h5(
            session_dir / "P9998_20260102__identity.h5",
            animal_id="P9998", session_date="2026-01-02",
        )

        sessions = load_experiment(session_dir)
        assert len(sessions) == 2
        assert all(isinstance(s, PhotometrySession) for s in sessions)

    def test_sorted_by_animal_and_date(self, tmp_path):
        session_dir = tmp_path / "sessions"
        session_dir.mkdir()
        # Write in reverse order
        _write_preprocessed_h5(
            session_dir / "Z.h5",
            animal_id="P9999", session_date="2026-01-02",
        )
        _write_preprocessed_h5(
            session_dir / "A.h5",
            animal_id="P9998", session_date="2026-01-01",
        )

        sessions = load_experiment(session_dir)
        assert sessions[0].metadata["animal_id"] == "P9998"
        assert sessions[1].metadata["animal_id"] == "P9999"

    def test_custom_pattern(self, tmp_path):
        session_dir = tmp_path / "sessions"
        session_dir.mkdir()
        _write_preprocessed_h5(
            session_dir / "P9999__identity.h5",
            animal_id="P9999",
        )
        _write_preprocessed_h5(
            session_dir / "P9999__isosbestic_dff.h5",
            animal_id="P9999", method="isosbestic_dff",
        )

        # Load only identity
        sessions = load_experiment(session_dir, pattern="*__identity.h5")
        assert len(sessions) == 1
        assert sessions[0].preprocessing["method"] == "identity"

    def test_empty_directory(self, tmp_path):
        session_dir = tmp_path / "empty"
        session_dir.mkdir()
        sessions = load_experiment(session_dir)
        assert sessions == []


# ---------------------------------------------------------------------------
# Tests: extracted-file layout + get_signals / lazy preprocessing
# ---------------------------------------------------------------------------

def _write_extracted_h5(path, animal_id="P9999", session_date="2026-01-01",
                        n_samples=512, fs=100.0, n_trials=5):
    """Create a minimal extracted-layout .h5 (signals/ at top level)."""
    time_s = np.arange(n_samples) / fs
    rng = np.random.default_rng(7)
    # Slowly drifting baseline + a few transients to make preprocessing non-trivial.
    drift = np.linspace(0.5, 0.6, n_samples)
    green = drift + 0.02 * rng.standard_normal(n_samples)
    green[100:110] += 0.2
    control = 0.9 + 0.01 * rng.standard_normal(n_samples)

    with h5py.File(path, "w") as f:
        sig = f.create_group("signals")
        sig.create_dataset("time_s", data=time_s)
        sig.create_dataset("green", data=green)
        sig.create_dataset("control", data=control)

        evt = f.create_group("events")
        evt.create_dataset("trial_number", data=np.arange(1, n_trials + 1))
        evt.create_dataset("tone_on_s",
                           data=np.linspace(0.5, time_s[-1] - 0.5, n_trials))

        f.attrs["animal_id"] = animal_id
        f.attrs["session_date"] = session_date
        f.attrs["session_id"] = f"{animal_id}_{session_date}"
        f.attrs["fs"] = fs

    return {
        "n_samples": n_samples, "n_trials": n_trials, "fs": fs,
        "green": green, "control": control,
    }


@pytest.fixture
def extracted_h5(tmp_path):
    path = tmp_path / "extracted.h5"
    expected = _write_extracted_h5(path)
    return path, expected


class TestExtractedLayout:
    """``load_session`` auto-detects extracted (``signals/``) files."""

    def test_extracted_loads(self, extracted_h5):
        path, expected = extracted_h5
        session = load_session(path)
        assert isinstance(session, PhotometrySession)
        assert len(session.raw) == expected["n_samples"]
        assert "green" in session.raw.columns
        assert "control" in session.raw.columns

    def test_extracted_signals_property_raises(self, extracted_h5):
        path, _ = extracted_h5
        session = load_session(path)
        assert not session.has_baked_signals()
        with pytest.raises(RuntimeError, match="no baked-in processed signals"):
            _ = session.signals

    def test_extracted_preprocessing_is_none(self, extracted_h5):
        path, _ = extracted_h5
        session = load_session(path)
        assert session.preprocessing.get("method") == "none"

    def test_unknown_layout_raises(self, tmp_path):
        path = tmp_path / "bad.h5"
        with h5py.File(path, "w") as f:
            f.create_group("junk")
        with pytest.raises(KeyError, match="expected either"):
            load_session(path)


class TestGetSignals:
    """Lazy preprocessing via :meth:`PhotometrySession.get_signals`."""

    def test_get_signals_none_returns_baked(self, preprocessed_h5):
        path, _ = preprocessed_h5
        session = load_session(path)
        df = session.get_signals(None)
        assert df is session.signals  # same object

    def test_get_signals_raw(self, extracted_h5):
        path, _ = extracted_h5
        session = load_session(path)
        assert session.get_signals("raw") is session.raw

    def test_get_signals_computes_isosbestic(self, extracted_h5):
        path, _ = extracted_h5
        session = load_session(path)
        df = session.get_signals("isosbestic_dff")
        assert "time_s" in df.columns
        assert "green" in df.columns
        # Control is consumed by the isosbestic pipeline — not in output.
        assert "control" not in df.columns
        # z-score output: mean near 0.
        assert abs(df["green"].mean()) < 0.1

    def test_get_signals_cached(self, extracted_h5):
        path, _ = extracted_h5
        session = load_session(path)
        first = session.get_signals("moving_avg_zscore")
        second = session.get_signals("moving_avg_zscore")
        assert first is second  # cached, not recomputed

    def test_get_signals_works_on_preprocessed_too(self, preprocessed_h5):
        """Lazy methods compute from raw, regardless of baked-in state."""
        path, _ = preprocessed_h5
        session = load_session(path)
        df = session.get_signals("moving_avg_zscore")
        assert "green" in df.columns
        # Different from baked-in (which is raw * 2 in the fixture).
        assert not np.allclose(df["green"].values, session.signals["green"].values)

    def test_clear_signal_cache(self, extracted_h5):
        path, _ = extracted_h5
        session = load_session(path)
        first = session.get_signals("moving_avg_zscore")
        session.clear_signal_cache()
        second = session.get_signals("moving_avg_zscore")
        assert first is not second  # recomputed after cache clear
        np.testing.assert_array_equal(first["green"].values, second["green"].values)


class TestSignalsSetter:
    """Backward-compat: existing code assigns to ``.signals``."""

    def test_setter_updates_baked(self, preprocessed_h5):
        path, _ = preprocessed_h5
        session = load_session(path)
        new_df = session.signals.copy()
        new_df["green"] = new_df["green"] * 3
        session.signals = new_df
        assert session.signals is new_df
