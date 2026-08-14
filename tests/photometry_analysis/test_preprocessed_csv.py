"""Tests for photometry_analysis.io.preprocessed_csv."""

import numpy as np
import pandas as pd
import pytest

from photometry_analysis.io.preprocessed_csv import load_preprocessed_csv


def _write_csv(path, fs_signal=100.0, fs_digital=1000.0,
               n_signal=50, n_digital=500):
    """Write a mock preprocessed CSV with known values.

    Returns the expected signal and digital arrays for verification.
    """
    n_rows = max(n_signal, n_digital)

    time_sig = np.arange(n_signal) / fs_signal
    green = np.sin(2 * np.pi * time_sig)
    red_vs = np.ones(n_signal) * 0.5
    red_ds = np.ones(n_signal) * 0.3
    control = np.ones(n_signal) * 1.1

    time_dig = np.arange(n_digital) / fs_digital
    ts = np.zeros(n_digital)
    audts = (np.sin(2 * np.pi * 0.5 * time_dig) > 0).astype(float)

    # Pad shorter axis with NaN
    def pad(arr, target):
        if len(arr) < target:
            return np.concatenate([arr, np.full(target - len(arr), np.nan)])
        return arr

    rows = []
    time_sig_padded = pad(time_sig, n_rows)
    green_padded = pad(green, n_rows)
    red_vs_padded = pad(red_vs, n_rows)
    red_ds_padded = pad(red_ds, n_rows)
    control_padded = pad(control, n_rows)
    time_dig_padded = pad(time_dig, n_rows)
    ts_padded = pad(ts, n_rows)
    audts_padded = pad(audts, n_rows)

    with open(path, "w") as f:
        f.write("time_photometry,green_signal,red_signalVS,"
                "red_signalDS,control_signal,"
                "time_digital,ts_signal,audts_signal\n")
        f.write(f"fs={fs_signal}Hz,,,,,fs={fs_digital}Hz,,\n")
        for i in range(n_rows):
            vals = [time_sig_padded[i], green_padded[i], red_vs_padded[i],
                    red_ds_padded[i], control_padded[i],
                    time_dig_padded[i], ts_padded[i], audts_padded[i]]
            line = ",".join("" if np.isnan(v) else f"{v}" for v in vals)
            f.write(line + "\n")

    return {
        "n_signal": n_signal,
        "n_digital": n_digital,
        "fs_signal": fs_signal,
        "fs_digital": fs_digital,
        "green": green,
        "control": control,
    }


@pytest.fixture
def mock_csv(tmp_path):
    """Create a mock preprocessed CSV."""
    path = tmp_path / "test_preprocessed.csv"
    expected = _write_csv(path)
    return path, expected


class TestLoadPreprocessedCSV:
    """Tests for load_preprocessed_csv."""

    def test_returns_expected_keys(self, mock_csv):
        path, _ = mock_csv
        result = load_preprocessed_csv(path)
        assert set(result.keys()) == {"signals", "digital", "metadata"}

    def test_signals_shape_and_columns(self, mock_csv):
        path, expected = mock_csv
        result = load_preprocessed_csv(path)
        signals = result["signals"]
        assert isinstance(signals, pd.DataFrame)
        assert len(signals) == expected["n_signal"]
        assert list(signals.columns) == [
            "time_s", "control", "green", "red_VS", "red_DS"
        ]

    def test_digital_shape_and_columns(self, mock_csv):
        path, expected = mock_csv
        result = load_preprocessed_csv(path)
        digital = result["digital"]
        assert isinstance(digital, pd.DataFrame)
        assert len(digital) == expected["n_digital"]
        assert list(digital.columns) == [
            "time_s", "audts_signal", "ts_signal"
        ]

    def test_signal_values(self, mock_csv):
        path, expected = mock_csv
        result = load_preprocessed_csv(path)
        np.testing.assert_allclose(
            result["signals"]["green"].values,
            expected["green"], atol=1e-10,
        )
        np.testing.assert_allclose(
            result["signals"]["control"].values,
            expected["control"], atol=1e-10,
        )

    def test_nan_rows_removed(self, mock_csv):
        """Signal rows should not have NaN time values."""
        path, expected = mock_csv
        result = load_preprocessed_csv(path)
        assert result["signals"]["time_s"].isna().sum() == 0
        assert result["digital"]["time_s"].isna().sum() == 0

    def test_sampling_rates_parsed(self, mock_csv):
        path, expected = mock_csv
        result = load_preprocessed_csv(path)
        assert result["metadata"]["fs"] == expected["fs_signal"]
        assert result["metadata"]["fs_digital"] == expected["fs_digital"]

    def test_metadata_fields(self, mock_csv):
        path, expected = mock_csv
        result = load_preprocessed_csv(path)
        meta = result["metadata"]
        assert meta["n_samples"] == expected["n_signal"]
        assert meta["n_digital_samples"] == expected["n_digital"]
        assert meta["source_file"] == str(path.resolve())

    def test_file_not_found(self, tmp_path):
        with pytest.raises(FileNotFoundError, match="not found"):
            load_preprocessed_csv(tmp_path / "nonexistent.csv")

    def test_bad_fs_row(self, tmp_path):
        path = tmp_path / "bad_fs.csv"
        with open(path, "w") as f:
            f.write("time_photometry,green_signal,red_signalVS,"
                    "red_signalDS,control_signal,"
                    "time_digital,ts_signal,audts_signal\n")
            f.write("bad,,,,,bad,,\n")
            f.write("0.0,1.0,0.5,0.3,1.1,0.0,0.0,0.0\n")
        with pytest.raises(ValueError, match="Cannot parse"):
            load_preprocessed_csv(path)

    def test_missing_columns(self, tmp_path):
        path = tmp_path / "missing_cols.csv"
        with open(path, "w") as f:
            f.write("time_photometry,green_signal\n")
            f.write("fs=100.0Hz,\n")
            f.write("0.0,1.0\n")
        with pytest.raises(ValueError, match="missing expected columns"):
            load_preprocessed_csv(path)

    def test_same_rate_no_padding(self, tmp_path):
        """When signal and digital have the same number of samples."""
        path = tmp_path / "same_len.csv"
        expected = _write_csv(path, fs_signal=100.0, fs_digital=100.0,
                              n_signal=100, n_digital=100)
        result = load_preprocessed_csv(path)
        assert result["metadata"]["n_samples"] == 100
        assert result["metadata"]["n_digital_samples"] == 100

    def test_digital_longer_than_signal(self, tmp_path):
        """Digital axis longer than signal (the common case)."""
        path = tmp_path / "dig_longer.csv"
        expected = _write_csv(path, n_signal=30, n_digital=300)
        result = load_preprocessed_csv(path)
        assert result["metadata"]["n_samples"] == 30
        assert result["metadata"]["n_digital_samples"] == 300
