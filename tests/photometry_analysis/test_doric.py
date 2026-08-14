"""Tests for photometry_analysis.io.doric."""

import tempfile
from pathlib import Path

import h5py
import numpy as np
import pandas as pd
import pytest

from photometry_analysis.io.doric import load_doric


@pytest.fixture
def mock_doric_file(tmp_path):
    """Create a minimal mock .doric HDF5 file with known values."""
    filepath = tmp_path / "test.doric"
    n_signal = 500  # 5 seconds at 100 Hz
    n_digital = 5000  # 5 seconds at 1000 Hz
    fs_signal = 100.0
    fs_digital = 1000.0

    time_signal = np.arange(n_signal) / fs_signal
    time_digital = np.arange(n_digital) / fs_digital

    # Known signal values
    control = np.sin(2 * np.pi * 1.0 * time_signal)  # 1 Hz sine
    green = np.sin(2 * np.pi * 2.0 * time_signal)  # 2 Hz sine
    red_vs = np.ones(n_signal) * 0.5
    red_ds = np.ones(n_signal) * 0.3

    # Digital: square wave for DIO02 (audio sync), zeros for DIO08
    dio02 = (np.sin(2 * np.pi * 0.5 * time_digital) > 0).astype(float)
    dio08 = np.zeros(n_digital)

    with h5py.File(filepath, "w") as f:
        base = f.create_group(
            "DataAcquisition/NC500/Signals/Series0001"
        )

        # LockInAOUT01 (control)
        g = base.create_group("LockInAOUT01")
        g.create_dataset("Time", data=time_signal)
        g.create_dataset("AIN01", data=control)

        # LockInAOUT02 (green)
        g = base.create_group("LockInAOUT02")
        g.create_dataset("Time", data=time_signal)
        g.create_dataset("AIN01", data=green)

        # LockInAOUT03 (red)
        g = base.create_group("LockInAOUT03")
        g.create_dataset("Time", data=time_signal)
        g.create_dataset("AIN02", data=red_vs)
        g.create_dataset("AIN06", data=red_ds)

        # DigitalIO
        g = base.create_group("DigitalIO")
        g.create_dataset("Time", data=time_digital)
        g.create_dataset("DIO02", data=dio02)
        g.create_dataset("DIO08", data=dio08)

    return filepath, {
        "n_signal": n_signal,
        "n_digital": n_digital,
        "fs_signal": fs_signal,
        "fs_digital": fs_digital,
        "control": control,
        "green": green,
        "red_vs": red_vs,
        "red_ds": red_ds,
    }


class TestLoadDoric:
    """Tests for load_doric."""

    def test_returns_dict_with_expected_keys(self, mock_doric_file):
        filepath, _ = mock_doric_file
        result = load_doric(filepath)
        assert set(result.keys()) == {"signals", "digital", "metadata"}

    def test_signals_dataframe_shape(self, mock_doric_file):
        filepath, expected = mock_doric_file
        result = load_doric(filepath)
        signals = result["signals"]
        assert isinstance(signals, pd.DataFrame)
        assert len(signals) == expected["n_signal"]
        assert list(signals.columns) == [
            "time_s", "control", "green", "red_VS", "red_DS"
        ]

    def test_digital_dataframe_shape(self, mock_doric_file):
        filepath, expected = mock_doric_file
        result = load_doric(filepath)
        digital = result["digital"]
        assert isinstance(digital, pd.DataFrame)
        assert len(digital) == expected["n_digital"]
        assert list(digital.columns) == [
            "time_s", "audts_signal", "ts_signal"
        ]

    def test_signal_values_match(self, mock_doric_file):
        filepath, expected = mock_doric_file
        result = load_doric(filepath)
        signals = result["signals"]
        np.testing.assert_array_equal(signals["control"].values, expected["control"])
        np.testing.assert_array_equal(signals["green"].values, expected["green"])
        np.testing.assert_array_equal(signals["red_VS"].values, expected["red_vs"])
        np.testing.assert_array_equal(signals["red_DS"].values, expected["red_ds"])

    def test_sampling_rates(self, mock_doric_file):
        filepath, expected = mock_doric_file
        result = load_doric(filepath)
        meta = result["metadata"]
        assert meta["fs"] == expected["fs_signal"]
        assert meta["fs_digital"] == expected["fs_digital"]

    def test_metadata_fields(self, mock_doric_file):
        filepath, expected = mock_doric_file
        result = load_doric(filepath)
        meta = result["metadata"]
        assert meta["n_samples"] == expected["n_signal"]
        assert meta["n_digital_samples"] == expected["n_digital"]
        assert meta["source_file"] == str(filepath.resolve())

    def test_file_not_found(self, tmp_path):
        with pytest.raises(FileNotFoundError, match="not found"):
            load_doric(tmp_path / "nonexistent.doric")

    def test_bad_hdf5_structure(self, tmp_path):
        filepath = tmp_path / "bad.doric"
        with h5py.File(filepath, "w") as f:
            f.create_group("SomeOtherGroup")
        with pytest.raises(KeyError):
            load_doric(filepath)

    def test_custom_signal_map(self, mock_doric_file):
        filepath, expected = mock_doric_file
        # Only load green channel
        custom_map = {"my_green": ("LockInAOUT02", "AIN01")}
        result = load_doric(filepath, signal_map=custom_map)
        assert list(result["signals"].columns) == ["time_s", "my_green"]
        np.testing.assert_array_equal(
            result["signals"]["my_green"].values, expected["green"]
        )

    def test_auto_detect_series_path(self, tmp_path):
        """Verify auto-detection when default series path differs."""
        filepath = tmp_path / "alt_series.doric"
        n = 100
        time_s = np.arange(n) / 100.0
        signal = np.random.randn(n)

        with h5py.File(filepath, "w") as f:
            # Use a non-default series name
            base = f.create_group(
                "DataAcquisition/NC500/Signals/Series0002"
            )
            g = base.create_group("LockInAOUT01")
            g.create_dataset("Time", data=time_s)
            g.create_dataset("AIN01", data=signal)

            g = base.create_group("DigitalIO")
            g.create_dataset("Time", data=time_s)
            g.create_dataset("DIO02", data=np.zeros(n))

        custom_signal = {"control": ("LockInAOUT01", "AIN01")}
        custom_digital = {"sync": ("DigitalIO", "DIO02")}
        result = load_doric(
            filepath, signal_map=custom_signal, digital_map=custom_digital
        )
        assert len(result["signals"]) == n

    def test_same_rate_signals_and_digital(self, tmp_path):
        """When signal and digital have same sampling rate."""
        filepath = tmp_path / "same_rate.doric"
        n = 200
        time_s = np.arange(n) / 100.0

        with h5py.File(filepath, "w") as f:
            base = f.create_group(
                "DataAcquisition/NC500/Signals/Series0001"
            )
            for grp in ["LockInAOUT01", "LockInAOUT02", "LockInAOUT03"]:
                g = base.create_group(grp)
                g.create_dataset("Time", data=time_s)
                if grp == "LockInAOUT03":
                    g.create_dataset("AIN02", data=np.zeros(n))
                    g.create_dataset("AIN06", data=np.zeros(n))
                else:
                    g.create_dataset("AIN01", data=np.zeros(n))
            g = base.create_group("DigitalIO")
            g.create_dataset("Time", data=time_s)
            g.create_dataset("DIO02", data=np.zeros(n))
            g.create_dataset("DIO08", data=np.zeros(n))

        result = load_doric(filepath)
        assert result["metadata"]["fs"] == result["metadata"]["fs_digital"]
        assert result["metadata"]["fs"] == 100.0
