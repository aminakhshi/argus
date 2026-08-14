"""Tests for photometry_analysis.io.behavioral."""

import numpy as np
import pandas as pd
import pytest

from photometry_analysis.io.behavioral import load_behavioral


def _write_mock_csv(path, animal="P7763", date="2026_03_20",
                    time="15_17_59", n_trials=5):
    """Write a minimal mock behavioral CSV matching the real format.

    Returns expected values dict.
    """
    filename = f"{animal}_{date}_{time}.csv"
    filepath = path / filename

    well_ids = ["L", "R", "L", "R", ""] [:n_trials]
    error_flgs = [0, 1, 0, 1, 0][:n_trials]
    trial_starts = [1000 * (i + 1) for i in range(n_trials)]

    # Build CSV with leading spaces (mimicking real data quirks)
    header = " well_id, error_flg, trial_start_ts, tone_on_ts"
    rows = []
    for i in range(n_trials):
        rows.append(
            f" {well_ids[i]}, {error_flgs[i]}, {trial_starts[i]}, {trial_starts[i] + 100}"
        )
    # Add empty last row (real CSVs always have one)
    rows.append(" , , , ")

    filepath.write_text(header + "\n" + "\n".join(rows) + "\n")
    return filepath, {
        "animal_id": animal,
        "session_date": date.replace("_", "-"),
        "n_trials": n_trials,
        "well_ids": well_ids,
        "error_flgs": error_flgs,
    }


@pytest.fixture
def mock_behavioral(tmp_path):
    """Create a mock behavioral CSV."""
    return _write_mock_csv(tmp_path)


class TestLoadBehavioral:
    """Tests for load_behavioral."""

    def test_returns_dataframe(self, mock_behavioral):
        filepath, _ = mock_behavioral
        result = load_behavioral(filepath)
        assert isinstance(result, pd.DataFrame)

    def test_row_count(self, mock_behavioral):
        filepath, expected = mock_behavioral
        result = load_behavioral(filepath)
        # Last row (empty) should be dropped
        assert len(result) == expected["n_trials"]

    def test_outcome_column(self, mock_behavioral):
        filepath, expected = mock_behavioral
        result = load_behavioral(filepath)
        assert "outcome" in result.columns
        np.testing.assert_array_equal(
            result["outcome"].values,
            np.array(expected["error_flgs"], dtype=float),
        )

    def test_choice_column(self, mock_behavioral):
        filepath, expected = mock_behavioral
        result = load_behavioral(filepath)
        assert "choice" in result.columns
        # Non-empty well_ids should be preserved
        assert result["choice"].iloc[0] == "L"
        assert result["choice"].iloc[1] == "R"

    def test_empty_well_id_becomes_nan(self, mock_behavioral):
        filepath, _ = mock_behavioral
        result = load_behavioral(filepath)
        # Last trial has empty well_id
        assert pd.isna(result["choice"].iloc[-1])

    def test_animal_id_from_filename(self, mock_behavioral):
        filepath, expected = mock_behavioral
        result = load_behavioral(filepath)
        assert result["animal_id"].iloc[0] == expected["animal_id"]

    def test_session_date_from_filename(self, mock_behavioral):
        filepath, expected = mock_behavioral
        result = load_behavioral(filepath)
        assert result["session_date"].iloc[0] == expected["session_date"]

    def test_session_id_present(self, mock_behavioral):
        filepath, _ = mock_behavioral
        result = load_behavioral(filepath)
        assert "session_id" in result.columns
        assert result["session_id"].iloc[0].startswith("P7763_")

    def test_trial_number_present(self, mock_behavioral):
        filepath, expected = mock_behavioral
        result = load_behavioral(filepath)
        assert "trial_number" in result.columns
        np.testing.assert_array_equal(
            result["trial_number"].values,
            np.arange(1, expected["n_trials"] + 1),
        )

    def test_session_elapsed_time(self, mock_behavioral):
        filepath, _ = mock_behavioral
        result = load_behavioral(filepath)
        assert "session_elapsed_time" in result.columns
        # First trial should be 0
        assert result["session_elapsed_time"].iloc[0] == 0.0

    def test_ts_columns_numeric(self, mock_behavioral):
        filepath, _ = mock_behavioral
        result = load_behavioral(filepath)
        assert np.issubdtype(result["tone_on_ts"].dtype, np.number)

    def test_file_not_found(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            load_behavioral(tmp_path / "P9999_2026_01_01_00_00_00.csv")

    def test_bad_filename(self, tmp_path):
        filepath = tmp_path / "not_a_session.csv"
        filepath.write_text("col1,col2\n1,2\n")
        with pytest.raises(ValueError):
            load_behavioral(filepath)
