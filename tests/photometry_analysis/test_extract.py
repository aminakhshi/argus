"""Tests for photometry_analysis.io.extract."""

import h5py
import numpy as np
import pytest

from photometry_analysis.io.extract import (
    extract_session,
    extract_all,
    _parse_phot_filename,
    _parse_beh_filename,
)


# ---------------------------------------------------------------------------
# Fixtures: create minimal source files for end-to-end testing
# ---------------------------------------------------------------------------

def _write_mock_doric(path, n_signal=500, n_digital=5000, fs=100.0,
                      fs_digital=1000.0, n_trials=5):
    """Create a mock .doric file with TTL bursts at known times.

    Returns trial onset times (photometry clock) for verification.
    """
    time_sig = np.arange(n_signal) / fs
    time_dig = np.arange(n_digital) / fs_digital

    # Create signal data
    control = np.ones(n_signal) * 1.1
    green = np.random.default_rng(42).normal(0.5, 0.01, n_signal)
    red_vs = np.ones(n_signal) * 0.3
    red_ds = np.ones(n_signal) * 0.2

    # Create TTL bursts for trials
    trial_times = np.linspace(0.5, time_dig[-1] - 0.5, n_trials)
    audts = np.ones(n_digital)  # default high
    for t in trial_times:
        # Create burst: alternating pulses for 0.1s
        start = int(t * fs_digital)
        end = min(int((t + 0.1) * fs_digital), n_digital)
        period = max(int(0.002 * fs_digital), 2)
        for i in range(start, end):
            if ((i - start) // (period // 2)) % 2 == 1:
                audts[i] = 0.0

    with h5py.File(path, "w") as f:
        base = f.create_group(
            "DataAcquisition/NC500/Signals/Series0001"
        )
        for grp_name, ch_name, data in [
            ("LockInAOUT01", "AIN01", control),
            ("LockInAOUT02", "AIN01", green),
        ]:
            g = base.create_group(grp_name)
            g.create_dataset("Time", data=time_sig)
            g.create_dataset(ch_name, data=data)

        g = base.create_group("LockInAOUT03")
        g.create_dataset("Time", data=time_sig)
        g.create_dataset("AIN02", data=red_vs)
        g.create_dataset("AIN06", data=red_ds)

        g = base.create_group("DigitalIO")
        g.create_dataset("Time", data=time_dig)
        g.create_dataset("DIO02", data=audts)
        g.create_dataset("DIO08", data=np.zeros(n_digital))

    return trial_times


def _write_mock_behavioral(path, animal="P7763", date_parts="2026_03_20",
                           time_parts="15_17_59", trial_times_ms=None,
                           n_trials=5):
    """Create a mock behavioral CSV with matching trial count."""
    filename = f"{animal}_{date_parts}_{time_parts}.csv"
    filepath = path / filename

    if trial_times_ms is None:
        trial_times_ms = np.arange(n_trials) * 10000 + 100000

    wells = ["L", "R"] * ((n_trials + 1) // 2)
    errors = [0, 1] * ((n_trials + 1) // 2)

    header = " well_id, error_flg, trial_start_ts, tone_on_ts, well_on_ts"
    rows = []
    for i in range(n_trials):
        t = trial_times_ms[i]
        rows.append(f" {wells[i]}, {errors[i]}, {t}, {t + 100}, {t + 1500}")
    rows.append(" , , , , ")  # empty last row

    filepath.write_text(header + "\n" + "\n".join(rows) + "\n")
    return filepath


@pytest.fixture
def mock_session_files(tmp_path):
    """Create matched .doric + behavioral CSV for one session."""
    n_trials = 5
    fs_digital = 1000.0

    doric_path = tmp_path / "NC500_Acq_20260320_M_P7763_VSDS_M_0000.doric"
    phot_trial_times = _write_mock_doric(
        doric_path, n_signal=500, n_digital=5000,
        fs=100.0, fs_digital=fs_digital, n_trials=n_trials,
    )

    # Behavioral trial times: match photometry times (convert to ms,
    # with a linear offset to simulate clock difference)
    beh_times_ms = phot_trial_times * 1000 + 100000  # offset in ms

    beh_path = _write_mock_behavioral(
        tmp_path, trial_times_ms=beh_times_ms, n_trials=n_trials,
    )

    return doric_path, beh_path, n_trials


# ---------------------------------------------------------------------------
# Tests: extract_session
# ---------------------------------------------------------------------------

class TestExtractSession:
    """Tests for extract_session."""

    def test_creates_h5_file(self, mock_session_files, tmp_path):
        doric_path, beh_path, _ = mock_session_files
        out = tmp_path / "output" / "test.h5"
        result = extract_session(doric_path, beh_path, out)
        assert result.exists()

    def test_h5_has_expected_groups(self, mock_session_files, tmp_path):
        doric_path, beh_path, _ = mock_session_files
        out = tmp_path / "output" / "test.h5"
        extract_session(doric_path, beh_path, out)

        with h5py.File(out, "r") as f:
            assert "signals" in f
            assert "events" in f

    def test_signals_have_expected_datasets(self, mock_session_files, tmp_path):
        doric_path, beh_path, _ = mock_session_files
        out = tmp_path / "output" / "test.h5"
        extract_session(doric_path, beh_path, out)

        with h5py.File(out, "r") as f:
            sig_keys = set(f["signals"].keys())
            assert "time_s" in sig_keys
            assert "green" in sig_keys
            assert "control" in sig_keys

    def test_events_have_trial_info(self, mock_session_files, tmp_path):
        doric_path, beh_path, n_trials = mock_session_files
        out = tmp_path / "output" / "test.h5"
        extract_session(doric_path, beh_path, out)

        with h5py.File(out, "r") as f:
            assert f["events/trial_number"].shape[0] == n_trials
            assert "outcome" in f["events"]
            assert "choice" in f["events"]
            assert "tone_on_s" in f["events"]

    def test_metadata_attributes(self, mock_session_files, tmp_path):
        doric_path, beh_path, _ = mock_session_files
        out = tmp_path / "output" / "test.h5"
        extract_session(doric_path, beh_path, out)

        with h5py.File(out, "r") as f:
            assert f.attrs["animal_id"] == "P7763"
            assert f.attrs["session_date"] == "2026-03-20"
            assert f.attrs["fs"] == 100.0
            assert "alignment_scale" in f.attrs
            assert "alignment_offset" in f.attrs

    def test_auto_source_detection(self, mock_session_files, tmp_path):
        doric_path, beh_path, _ = mock_session_files
        out = tmp_path / "output" / "test.h5"
        extract_session(doric_path, beh_path, out, source="auto")

        with h5py.File(out, "r") as f:
            assert f.attrs["source_type"] == "doric"


# ---------------------------------------------------------------------------
# Tests: extract_all
# ---------------------------------------------------------------------------

class TestExtractAll:
    """Tests for extract_all."""

    def test_extracts_matched_pairs(self, tmp_path):
        data_dir = tmp_path / "data"
        data_dir.mkdir()
        out_dir = tmp_path / "extracted"

        # Create one matched pair
        n_trials = 3
        doric_path = data_dir / "NC500_Acq_20260320_M_P7763_VSDS_M_0000.doric"
        phot_times = _write_mock_doric(
            doric_path, n_signal=300, n_digital=3000,
            fs=100.0, fs_digital=1000.0, n_trials=n_trials,
        )
        beh_times_ms = phot_times * 1000 + 50000
        _write_mock_behavioral(
            data_dir, trial_times_ms=beh_times_ms, n_trials=n_trials,
        )

        results = extract_all(data_dir, out_dir)
        assert len(results) == 1
        assert results[0]["status"] == "extracted"
        assert results[0]["output_path"].exists()

    def test_skips_existing(self, tmp_path):
        data_dir = tmp_path / "data"
        data_dir.mkdir()
        out_dir = tmp_path / "extracted"
        out_dir.mkdir()

        n_trials = 3
        doric_path = data_dir / "NC500_Acq_20260320_M_P7763_VSDS_M_0000.doric"
        phot_times = _write_mock_doric(
            doric_path, n_signal=300, n_digital=3000,
            fs=100.0, fs_digital=1000.0, n_trials=n_trials,
        )
        beh_times_ms = phot_times * 1000 + 50000
        _write_mock_behavioral(
            data_dir, trial_times_ms=beh_times_ms, n_trials=n_trials,
        )

        # Pre-create output
        (out_dir / "P7763_20260320.h5").write_bytes(b"dummy")

        results = extract_all(data_dir, out_dir)
        assert results[0]["status"] == "skipped"

    def test_force_re_extracts(self, tmp_path):
        data_dir = tmp_path / "data"
        data_dir.mkdir()
        out_dir = tmp_path / "extracted"
        out_dir.mkdir()

        n_trials = 3
        doric_path = data_dir / "NC500_Acq_20260320_M_P7763_VSDS_M_0000.doric"
        phot_times = _write_mock_doric(
            doric_path, n_signal=300, n_digital=3000,
            fs=100.0, fs_digital=1000.0, n_trials=n_trials,
        )
        beh_times_ms = phot_times * 1000 + 50000
        _write_mock_behavioral(
            data_dir, trial_times_ms=beh_times_ms, n_trials=n_trials,
        )

        # Pre-create output
        (out_dir / "P7763_20260320.h5").write_bytes(b"dummy")

        results = extract_all(data_dir, out_dir, force=True)
        assert results[0]["status"] == "extracted"


# ---------------------------------------------------------------------------
# Tests: filename parsing
# ---------------------------------------------------------------------------

class TestFilenameParsing:
    """Tests for internal filename parsing helpers."""

    def test_parse_doric_filename(self):
        key = _parse_phot_filename(
            "NC500_Acq_20260320_M_P7763_VSDS_M_0000.doric"
        )
        assert key == ("P7763", "20260320")

    def test_parse_preprocessed_csv_filename(self):
        key = _parse_phot_filename(
            "photometry_signals_20260320_VSDS_P7763_M_preprocessed.csv"
        )
        assert key == ("P7763", "20260320")

    def test_parse_behavioral_filename(self):
        key = _parse_beh_filename("P7763_2026_03_20_15_17_59.csv")
        assert key == ("P7763", "20260320")

    def test_unrecognized_returns_none(self):
        assert _parse_phot_filename("random_file.txt") is None
        assert _parse_beh_filename("random_file.csv") is None
