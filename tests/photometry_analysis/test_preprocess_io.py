"""Tests for photometry_analysis.io.preprocess_io."""

import h5py
import numpy as np
import pytest

from photometry_analysis.io.preprocess_io import (
    preprocess_session,
    preprocess_all,
)


# ---------------------------------------------------------------------------
# Fixture: create a minimal extracted .h5
# ---------------------------------------------------------------------------

def _write_extracted_h5(path, n_samples=500, fs=100.0, n_trials=5):
    """Create a minimal extracted .h5 for testing."""
    time_s = np.arange(n_samples) / fs
    green = np.random.default_rng(42).normal(0.5, 0.01, n_samples)
    red_vs = np.ones(n_samples) * 0.3
    red_ds = np.ones(n_samples) * 0.2
    control = np.ones(n_samples) * 1.1

    with h5py.File(path, "w") as f:
        sig = f.create_group("signals")
        sig.create_dataset("time_s", data=time_s)
        sig.create_dataset("green", data=green)
        sig.create_dataset("red_VS", data=red_vs)
        sig.create_dataset("red_DS", data=red_ds)
        sig.create_dataset("control", data=control)

        evt = f.create_group("events")
        evt.create_dataset("trial_number", data=np.arange(1, n_trials + 1))
        evt.create_dataset("outcome", data=np.zeros(n_trials))

        f.attrs["animal_id"] = "P9999"
        f.attrs["session_date"] = "2026-01-01"
        f.attrs["session_id"] = "P9999_2026-01-01"
        f.attrs["fs"] = fs

    return {"n_samples": n_samples, "green": green, "control": control}


@pytest.fixture
def extracted_h5(tmp_path):
    """Create a minimal extracted .h5 file."""
    path = tmp_path / "extracted.h5"
    expected = _write_extracted_h5(path)
    return path, expected


# ---------------------------------------------------------------------------
# Tests: preprocess_session
# ---------------------------------------------------------------------------

class TestPreprocessSession:
    """Tests for preprocess_session."""

    def test_creates_output_file(self, extracted_h5, tmp_path):
        inp, _ = extracted_h5
        out = tmp_path / "output" / "preprocessed.h5"
        result = preprocess_session(inp, out, method="identity")
        assert result.exists()

    def test_output_has_expected_groups(self, extracted_h5, tmp_path):
        inp, _ = extracted_h5
        out = tmp_path / "preprocessed.h5"
        preprocess_session(inp, out, method="identity")

        with h5py.File(out, "r") as f:
            assert "raw" in f
            assert "processed" in f
            assert "events" in f
            assert "preprocessing" in f

    def test_raw_preserved(self, extracted_h5, tmp_path):
        inp, expected = extracted_h5
        out = tmp_path / "preprocessed.h5"
        preprocess_session(inp, out, method="identity")

        with h5py.File(out, "r") as f:
            np.testing.assert_array_equal(
                f["raw/green"][:], expected["green"]
            )
            assert "time_s" in f["raw"]

    def test_processed_channels_present(self, extracted_h5, tmp_path):
        inp, _ = extracted_h5
        out = tmp_path / "preprocessed.h5"
        preprocess_session(inp, out, method="identity")

        with h5py.File(out, "r") as f:
            proc_keys = set(f["processed"].keys())
            assert "green" in proc_keys
            assert "red_VS" in proc_keys
            assert "red_DS" in proc_keys
            assert "control" in proc_keys

    def test_identity_preserves_values(self, extracted_h5, tmp_path):
        inp, expected = extracted_h5
        out = tmp_path / "preprocessed.h5"
        preprocess_session(inp, out, method="identity")

        with h5py.File(out, "r") as f:
            np.testing.assert_array_equal(
                f["processed/green"][:], expected["green"]
            )

    def test_events_copied(self, extracted_h5, tmp_path):
        inp, _ = extracted_h5
        out = tmp_path / "preprocessed.h5"
        preprocess_session(inp, out, method="identity")

        with h5py.File(out, "r") as f:
            assert "trial_number" in f["events"]
            assert "outcome" in f["events"]

    def test_metadata_preserved(self, extracted_h5, tmp_path):
        inp, _ = extracted_h5
        out = tmp_path / "preprocessed.h5"
        preprocess_session(inp, out, method="identity")

        with h5py.File(out, "r") as f:
            assert f.attrs["animal_id"] == "P9999"
            assert f.attrs["fs"] == 100.0

    def test_preprocessing_params_stored(self, extracted_h5, tmp_path):
        inp, _ = extracted_h5
        out = tmp_path / "preprocessed.h5"
        preprocess_session(inp, out, method="identity")

        with h5py.File(out, "r") as f:
            assert f["preprocessing"].attrs["method"] == "identity"
            assert "timestamp" in f["preprocessing"].attrs

    def test_unknown_method_raises(self, extracted_h5, tmp_path):
        inp, _ = extracted_h5
        out = tmp_path / "preprocessed.h5"
        with pytest.raises(ValueError, match="Unknown method"):
            preprocess_session(inp, out, method="nonexistent_method")

    def test_input_not_found_raises(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            preprocess_session(
                tmp_path / "missing.h5",
                tmp_path / "out.h5",
            )

    def test_repreprocess_from_preprocessed(self, extracted_h5, tmp_path):
        """Can re-preprocess from a preprocessed file (reads raw/ group)."""
        inp, expected = extracted_h5
        pp1 = tmp_path / "pp1.h5"
        pp2 = tmp_path / "pp2.h5"

        preprocess_session(inp, pp1, method="identity")
        preprocess_session(pp1, pp2, method="identity")

        with h5py.File(pp2, "r") as f:
            np.testing.assert_array_equal(
                f["raw/green"][:], expected["green"]
            )


# ---------------------------------------------------------------------------
# Tests: preprocess_all
# ---------------------------------------------------------------------------

class TestPreprocessAll:
    """Tests for preprocess_all."""

    def test_processes_all_files(self, tmp_path):
        in_dir = tmp_path / "extracted"
        in_dir.mkdir()
        out_dir = tmp_path / "sessions"

        _write_extracted_h5(in_dir / "P9999_20260101.h5")
        _write_extracted_h5(in_dir / "P9998_20260102.h5")

        results = preprocess_all(in_dir, out_dir, method="identity")
        assert len(results) == 2
        assert all(r["status"] == "processed" for r in results)

    def test_output_naming(self, tmp_path):
        in_dir = tmp_path / "extracted"
        in_dir.mkdir()
        out_dir = tmp_path / "sessions"

        _write_extracted_h5(in_dir / "P9999_20260101.h5")
        results = preprocess_all(in_dir, out_dir, method="identity")

        assert results[0]["output"].name == "P9999_20260101__identity.h5"

    def test_skips_existing(self, tmp_path):
        in_dir = tmp_path / "extracted"
        in_dir.mkdir()
        out_dir = tmp_path / "sessions"
        out_dir.mkdir()

        _write_extracted_h5(in_dir / "P9999_20260101.h5")
        (out_dir / "P9999_20260101__identity.h5").write_bytes(b"dummy")

        results = preprocess_all(in_dir, out_dir, method="identity")
        assert results[0]["status"] == "skipped"

    def test_force_reprocesses(self, tmp_path):
        in_dir = tmp_path / "extracted"
        in_dir.mkdir()
        out_dir = tmp_path / "sessions"
        out_dir.mkdir()

        _write_extracted_h5(in_dir / "P9999_20260101.h5")
        (out_dir / "P9999_20260101__identity.h5").write_bytes(b"dummy")

        results = preprocess_all(
            in_dir, out_dir, method="identity", force=True
        )
        assert results[0]["status"] == "processed"
