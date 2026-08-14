"""Tests for mp_analysis.quality.

Uses temporary directories with small hand-crafted CSV files and catalogs
to test each helper and the public data_quality_report function.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from mp_analysis.quality import (
    _build_session_matrix,
    _find_duplicate_files,
    _find_excluded_animals,
    _find_filtered_sessions,
    _find_missing_sessions,
    _find_unlabelled_dates,
    _get_condition_dates,
    _scan_csv_inventory,
    data_quality_report,
)


# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------

def _minimal_catalog(
    animals: list[str] | None = None,
    excluded: list[dict] | None = None,
    condition_dates: dict[str, list[str]] | None = None,
    min_trials: int = 5,
    merge_sessions: bool = False,
) -> dict:
    """Build a minimal catalog dict for testing."""
    if animals is None:
        animals = ["P1000", "P2000"]
    if condition_dates is None:
        condition_dates = {
            "drug": ["2024-01-10", "2024-01-12"],
            "none": ["2024-01-11", "2024-01-13"],
        }
    conditions_values = {}
    for cond, dates in condition_dates.items():
        conditions_values[cond] = {
            "description": f"{cond} condition",
            "dates": dates,
        }
    catalog = {
        "id": "test_experiment",
        "groups": {"all": {"animals": animals}},
        "conditions": {"values": conditions_values},
        "analysis": {
            "min_trials_per_session": min_trials,
            "merge_sessions": merge_sessions,
        },
    }
    if excluded:
        catalog["exclusions"] = {"animals": excluded}
    return catalog


def _write_csv(path: Path, n_rows: int = 3) -> None:
    """Write a minimal CSV file (just needs to exist for scanning)."""
    df = pd.DataFrame({
        "trial_start_ts": range(n_rows),
        "well_id": ["L"] * n_rows,
        "error_flg": [0] * n_rows,
    })
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, index=False)


def _loaded_df(
    sessions: list[tuple[str, str, int]],
) -> pd.DataFrame:
    """Build a minimal loaded DataFrame.

    Parameters
    ----------
    sessions : list of (animal_id, date, n_trials)
        Each tuple becomes rows in the DataFrame.
    """
    rows = []
    for animal_id, date, n_trials in sessions:
        for i in range(n_trials):
            rows.append({
                "animal_id": animal_id,
                "session_date": date,
                "session_id": f"{animal_id}_{date}_120000",
                "trial_number": i + 1,
                "error_flg": 0.0,
                "session_elapsed_time": float(i * 30),
                "condition": "drug",
            })
    if not rows:
        return pd.DataFrame(columns=[
            "animal_id", "session_date", "session_id",
            "trial_number", "error_flg", "session_elapsed_time", "condition",
        ])
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# _scan_csv_inventory
# ---------------------------------------------------------------------------


class TestScanCsvInventory:
    def test_finds_csv_files(self, tmp_path):
        _write_csv(tmp_path / "P1000_2024_01_10_12_00_00.csv")
        _write_csv(tmp_path / "P2000_2024_01_10_14_00_00.csv")

        inv = _scan_csv_inventory(tmp_path)
        assert ("P1000", "2024-01-10") in inv
        assert ("P2000", "2024-01-10") in inv
        assert len(inv) == 2

    def test_groups_duplicates(self, tmp_path):
        _write_csv(tmp_path / "P1000_2024_01_10_12_00_00.csv")
        _write_csv(tmp_path / "P1000_2024_01_10_14_00_00.csv")

        inv = _scan_csv_inventory(tmp_path)
        assert len(inv[("P1000", "2024-01-10")]) == 2

    def test_empty_directory(self, tmp_path):
        inv = _scan_csv_inventory(tmp_path)
        assert inv == {}

    def test_ignores_non_matching_files(self, tmp_path):
        _write_csv(tmp_path / "notes.csv")
        _write_csv(tmp_path / "summary_2024.csv")

        inv = _scan_csv_inventory(tmp_path)
        assert inv == {}

    def test_recursive_search(self, tmp_path):
        _write_csv(tmp_path / "subfolder" / "P1000_2024_01_10_12_00_00.csv")

        inv = _scan_csv_inventory(tmp_path)
        assert ("P1000", "2024-01-10") in inv


# ---------------------------------------------------------------------------
# _get_condition_dates
# ---------------------------------------------------------------------------


class TestGetConditionDates:
    def test_basic(self):
        catalog = _minimal_catalog()
        result = _get_condition_dates(catalog)
        assert result["2024-01-10"] == "drug"
        assert result["2024-01-11"] == "none"
        assert len(result) == 4

    def test_empty_conditions(self):
        catalog = {"conditions": {"values": {}}}
        assert _get_condition_dates(catalog) == {}


# ---------------------------------------------------------------------------
# _find_excluded_animals
# ---------------------------------------------------------------------------


class TestFindExcludedAnimals:
    def test_excluded_with_files(self, tmp_path):
        _write_csv(tmp_path / "P9999_2024_01_10_12_00_00.csv")
        inv = _scan_csv_inventory(tmp_path)
        catalog = _minimal_catalog(
            excluded=[{"id": "P9999", "reason": "dummy animal"}]
        )
        result = _find_excluded_animals(catalog, inv)
        assert len(result) == 1
        assert result[0]["id"] == "P9999"
        assert result[0]["reason"] == "dummy animal"
        assert result[0]["files_skipped"] == 1

    def test_excluded_without_files(self, tmp_path):
        inv = _scan_csv_inventory(tmp_path)
        catalog = _minimal_catalog(
            excluded=[{"id": "P9999", "reason": "dummy"}]
        )
        result = _find_excluded_animals(catalog, inv)
        assert result == []

    def test_no_exclusions(self, tmp_path):
        _write_csv(tmp_path / "P1000_2024_01_10_12_00_00.csv")
        inv = _scan_csv_inventory(tmp_path)
        catalog = _minimal_catalog()
        result = _find_excluded_animals(catalog, inv)
        assert result == []


# ---------------------------------------------------------------------------
# _find_duplicate_files
# ---------------------------------------------------------------------------


class TestFindDuplicateFiles:
    def test_detects_duplicates(self, tmp_path):
        _write_csv(tmp_path / "P1000_2024_01_10_12_00_00.csv")
        _write_csv(tmp_path / "P1000_2024_01_10_14_00_00.csv")
        inv = _scan_csv_inventory(tmp_path)
        catalog = _minimal_catalog()

        result = _find_duplicate_files(catalog, inv)
        assert len(result) == 1
        assert result[0]["animal_id"] == "P1000"
        assert result[0]["n_files"] == 2
        assert result[0]["action"] == "separate"

    def test_merge_flag(self, tmp_path):
        _write_csv(tmp_path / "P1000_2024_01_10_12_00_00.csv")
        _write_csv(tmp_path / "P1000_2024_01_10_14_00_00.csv")
        inv = _scan_csv_inventory(tmp_path)
        catalog = _minimal_catalog(merge_sessions=True)

        result = _find_duplicate_files(catalog, inv)
        assert result[0]["action"] == "merged"

    def test_no_duplicates(self, tmp_path):
        _write_csv(tmp_path / "P1000_2024_01_10_12_00_00.csv")
        _write_csv(tmp_path / "P2000_2024_01_10_14_00_00.csv")
        inv = _scan_csv_inventory(tmp_path)
        catalog = _minimal_catalog()

        result = _find_duplicate_files(catalog, inv)
        assert result == []

    def test_skips_excluded_animals(self, tmp_path):
        _write_csv(tmp_path / "P9999_2024_01_10_12_00_00.csv")
        _write_csv(tmp_path / "P9999_2024_01_10_14_00_00.csv")
        inv = _scan_csv_inventory(tmp_path)
        catalog = _minimal_catalog(
            excluded=[{"id": "P9999", "reason": "dummy"}]
        )
        result = _find_duplicate_files(catalog, inv)
        assert result == []


# ---------------------------------------------------------------------------
# _find_missing_sessions
# ---------------------------------------------------------------------------


class TestFindMissingSessions:
    def test_detects_missing(self, tmp_path):
        # P1000 has file for 2024-01-10 but not 2024-01-11
        _write_csv(tmp_path / "P1000_2024_01_10_12_00_00.csv")
        # P2000 has no files at all
        inv = _scan_csv_inventory(tmp_path)
        catalog = _minimal_catalog()

        result = _find_missing_sessions(catalog, inv)
        # P1000 missing: 01-11, 01-12, 01-13 (3 dates)
        # P2000 missing: all 4 dates
        assert len(result) == 7
        missing_keys = {(r["animal_id"], r["date"]) for r in result}
        assert ("P1000", "2024-01-11") in missing_keys
        assert ("P2000", "2024-01-10") in missing_keys

    def test_all_present(self, tmp_path):
        for animal in ["P1000", "P2000"]:
            for date in ["2024_01_10", "2024_01_11", "2024_01_12", "2024_01_13"]:
                _write_csv(tmp_path / f"{animal}_{date}_12_00_00.csv")
        inv = _scan_csv_inventory(tmp_path)
        catalog = _minimal_catalog()

        result = _find_missing_sessions(catalog, inv)
        assert result == []

    def test_skips_excluded_animals(self, tmp_path):
        inv = _scan_csv_inventory(tmp_path)
        catalog = _minimal_catalog(
            animals=["P1000", "P9999"],
            excluded=[{"id": "P9999", "reason": "dummy"}],
        )
        result = _find_missing_sessions(catalog, inv)
        # Only P1000's missing dates should appear, not P9999
        assert all(r["animal_id"] == "P1000" for r in result)


# ---------------------------------------------------------------------------
# _find_filtered_sessions
# ---------------------------------------------------------------------------


class TestFindFilteredSessions:
    def test_detects_filtered(self, tmp_path):
        # File exists but session not in df
        _write_csv(tmp_path / "P1000_2024_01_10_12_00_00.csv")
        inv = _scan_csv_inventory(tmp_path)
        catalog = _minimal_catalog()
        df = _loaded_df([])  # empty df — nothing survived

        result = _find_filtered_sessions(catalog, inv, df)
        assert len(result) == 1
        assert result[0]["animal_id"] == "P1000"
        assert result[0]["date"] == "2024-01-10"
        assert result[0]["condition"] == "drug"

    def test_no_filtered_when_present(self, tmp_path):
        _write_csv(tmp_path / "P1000_2024_01_10_12_00_00.csv")
        inv = _scan_csv_inventory(tmp_path)
        catalog = _minimal_catalog()
        df = _loaded_df([("P1000", "2024-01-10", 10)])

        result = _find_filtered_sessions(catalog, inv, df)
        assert result == []

    def test_ignores_unlabelled_dates(self, tmp_path):
        # File on a date not in any condition
        _write_csv(tmp_path / "P1000_2024_02_01_12_00_00.csv")
        inv = _scan_csv_inventory(tmp_path)
        catalog = _minimal_catalog()
        df = _loaded_df([])

        result = _find_filtered_sessions(catalog, inv, df)
        assert result == []


# ---------------------------------------------------------------------------
# _find_unlabelled_dates
# ---------------------------------------------------------------------------


class TestFindUnlabelledDates:
    def test_detects_unlabelled(self, tmp_path):
        _write_csv(tmp_path / "P1000_2024_02_01_12_00_00.csv")
        inv = _scan_csv_inventory(tmp_path)
        catalog = _minimal_catalog()

        result = _find_unlabelled_dates(catalog, inv)
        assert len(result) == 1
        assert result[0]["date"] == "2024-02-01"
        assert "P1000" in result[0]["animals"]

    def test_no_unlabelled(self, tmp_path):
        _write_csv(tmp_path / "P1000_2024_01_10_12_00_00.csv")
        inv = _scan_csv_inventory(tmp_path)
        catalog = _minimal_catalog()

        result = _find_unlabelled_dates(catalog, inv)
        assert result == []


# ---------------------------------------------------------------------------
# _build_session_matrix
# ---------------------------------------------------------------------------


class TestBuildSessionMatrix:
    def test_matrix_shape(self, tmp_path):
        _write_csv(tmp_path / "P1000_2024_01_10_12_00_00.csv")
        _write_csv(tmp_path / "P2000_2024_01_10_12_00_00.csv")
        inv = _scan_csv_inventory(tmp_path)
        catalog = _minimal_catalog()
        df = _loaded_df([("P1000", "2024-01-10", 10)])

        matrix = _build_session_matrix(catalog, inv, df)
        assert matrix.shape == (2, 4)  # 2 animals x 4 dates
        assert list(matrix.index) == ["P1000", "P2000"]

    def test_status_values(self, tmp_path):
        _write_csv(tmp_path / "P1000_2024_01_10_12_00_00.csv")
        inv = _scan_csv_inventory(tmp_path)
        catalog = _minimal_catalog()
        df = _loaded_df([("P1000", "2024-01-10", 10)])

        matrix = _build_session_matrix(catalog, inv, df)
        # P1000 on 2024-01-10: loaded with 10 trials
        assert "✅" in matrix.loc["P1000", "2024-01-10"]
        assert "10t" in matrix.loc["P1000", "2024-01-10"]
        # P1000 on 2024-01-11: no file
        assert "❌" in matrix.loc["P1000", "2024-01-11"]
        # P2000 on 2024-01-10: file exists but not in df
        assert "❌" in matrix.loc["P2000", "2024-01-10"]

    def test_filtered_status(self, tmp_path):
        _write_csv(tmp_path / "P1000_2024_01_10_12_00_00.csv")
        inv = _scan_csv_inventory(tmp_path)
        catalog = _minimal_catalog()
        df = _loaded_df([])  # empty — session was filtered

        matrix = _build_session_matrix(catalog, inv, df)
        assert "⚠️" in matrix.loc["P1000", "2024-01-10"]


# ---------------------------------------------------------------------------
# data_quality_report (integration)
# ---------------------------------------------------------------------------


class TestDataQualityReport:
    def test_full_report_keys(self, tmp_path):
        _write_csv(tmp_path / "P1000_2024_01_10_12_00_00.csv")
        _write_csv(tmp_path / "P2000_2024_01_10_12_00_00.csv")
        catalog = _minimal_catalog()
        df = _loaded_df([
            ("P1000", "2024-01-10", 10),
            ("P2000", "2024-01-10", 10),
        ])

        report = data_quality_report(tmp_path, catalog, df)

        expected_keys = {
            "files_scanned", "sessions_found", "sessions_loaded",
            "trials_loaded", "excluded_animals", "duplicate_files",
            "missing_sessions", "filtered_sessions", "unlabelled_dates",
            "session_matrix",
        }
        assert set(report.keys()) == expected_keys

    def test_counts(self, tmp_path):
        _write_csv(tmp_path / "P1000_2024_01_10_12_00_00.csv")
        _write_csv(tmp_path / "P1000_2024_01_10_14_00_00.csv")  # duplicate
        _write_csv(tmp_path / "P2000_2024_01_10_12_00_00.csv")
        catalog = _minimal_catalog()
        df = _loaded_df([
            ("P1000", "2024-01-10", 50),
            ("P2000", "2024-01-10", 30),
        ])

        report = data_quality_report(tmp_path, catalog, df)
        assert report["files_scanned"] == 3
        assert report["sessions_found"] == 2  # 2 unique (animal, date) pairs
        assert report["sessions_loaded"] == 2
        assert report["trials_loaded"] == 80

    def test_all_issues_detected(self, tmp_path):
        # P1000: has file on drug day, loaded
        _write_csv(tmp_path / "P1000_2024_01_10_12_00_00.csv")
        # P1000: duplicate file on drug day
        _write_csv(tmp_path / "P1000_2024_01_10_14_00_00.csv")
        # P2000: has file on drug day but filtered (not in df)
        _write_csv(tmp_path / "P2000_2024_01_10_12_00_00.csv")
        # P9999: excluded animal with a file
        _write_csv(tmp_path / "P9999_2024_01_10_12_00_00.csv")
        # Unlabelled date
        _write_csv(tmp_path / "P1000_2024_06_01_12_00_00.csv")

        catalog = _minimal_catalog(
            excluded=[{"id": "P9999", "reason": "dummy"}],
        )
        df = _loaded_df([("P1000", "2024-01-10", 10)])

        report = data_quality_report(tmp_path, catalog, df)

        assert len(report["excluded_animals"]) == 1
        assert len(report["duplicate_files"]) == 1
        assert len(report["filtered_sessions"]) == 1  # P2000 on 01-10
        assert len(report["unlabelled_dates"]) == 1
        # Missing: P1000 missing 3 dates, P2000 missing 3 dates = 6
        assert len(report["missing_sessions"]) == 6

    def test_empty_directory(self, tmp_path):
        catalog = _minimal_catalog()
        df = _loaded_df([])

        report = data_quality_report(tmp_path, catalog, df)
        assert report["files_scanned"] == 0
        assert report["sessions_found"] == 0
        assert report["sessions_loaded"] == 0

    def test_session_matrix_type(self, tmp_path):
        _write_csv(tmp_path / "P1000_2024_01_10_12_00_00.csv")
        catalog = _minimal_catalog()
        df = _loaded_df([("P1000", "2024-01-10", 10)])

        report = data_quality_report(tmp_path, catalog, df)
        assert isinstance(report["session_matrix"], pd.DataFrame)
