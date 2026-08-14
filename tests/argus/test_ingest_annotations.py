"""Tests for argus.ingest.annotations — Phase 3 trial-interval ingest.

Structure:
  - Unit tests using synthetic tmp_path fixtures (no real lab data required).
  - Integration test using the real clonidine_pilot catalog (skipped when
    data is absent).

Unit-test strategy: create minimal behavioral CSVs that satisfy
``mp_analysis.io.load_session`` (filename pattern + ``trial_start_ts`` column
+ empty trailing row), wire them up via synthetic Parquet tables, and assert
on the structural properties of the resulting ``intervals.parquet``.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from argus.ids import is_interval_id
from argus.ingest.annotations import (
    _compute_wall_clock_offset_s,
    _shift_ts_columns_in_place,
    ingest_annotations,
)

# ---------------------------------------------------------------------------
# Project paths (integration tests only)
# ---------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).parent.parent.parent
CLON_CATALOG = PROJECT_ROOT / "catalogs" / "clonidine_pilot.yaml"
DATA_ROOT = PROJECT_ROOT / "data"


# ---------------------------------------------------------------------------
# Synthetic fixture helpers
# ---------------------------------------------------------------------------


def _write_beh_csv(path: Path, n_trials: int, t0_ms: float = 0.0) -> None:
    """Write a minimal behavioral CSV that passes mp_analysis.io.load_session
    and the ingest's :func:`_session_rejection_reason` guard.

    Includes ``trial_start_ts`` (so ``session_elapsed_time`` is computed),
    plus ``well_id`` / ``well_on_ts`` (required by ``_REQUIRED_TRIAL_COLUMNS``;
    a session lacking them is rejected as aborted/partial), and an empty
    trailing row (which load_session drops).
    """
    rows = [
        {
            "trial_start_ts": t0_ms + i * 10_000,
            "well_id": "L" if i % 2 == 0 else "R",
            "well_on_ts": t0_ms + i * 10_000 + 1_000,
        }
        for i in range(n_trials)
    ]
    rows.append({})  # load_session always drops the last row
    pd.DataFrame(rows).to_csv(path, index=False)


def _make_catalog_yaml(path: Path, catalog_id: str, animals: list[str]) -> None:
    catalog = {
        "id": catalog_id,
        "task": "matching_pennies",
        "groups": {"all": {"animals": animals}},
        "conditions": {"values": {}},
        "data": {},
    }
    path.write_text(yaml.dump(catalog))


def _make_tables(
    tables_dir: Path,
    sessions: list[tuple[str, str, str]],  # (session_id, animal_id, csv_path)
) -> None:
    """Populate sessions.parquet, raw_files.parquet, session_source_files.parquet."""
    tables_dir.mkdir(parents=True, exist_ok=True)

    sess_rows = [
        {
            "session_id": sid,
            "primary_animal_id": aid,
            "primary_task_id": "matching_pennies",
            "date": "2024-01-01",
            "session_number_in_animal": i + 1,
            "phase": None,
            "experimenter": None,
            "arena_id": None,
            "notes": None,
        }
        for i, (sid, aid, _) in enumerate(sessions)
    ]
    pd.DataFrame(sess_rows).to_parquet(tables_dir / "sessions.parquet", index=False)

    rf_rows = []
    ssf_rows = []
    for sid, _aid, csv_path in sessions:
        rfid = f"RF_{sid}"
        rf_rows.append(
            {
                "raw_file_id": rfid,
                "animal_id_claimed": _aid,
                "session_date_claimed": "2024-01-01",
                "recording_start_time_claimed": None,
                "modality": "behavior",
                "file_kind": "behavioral_csv",
                "source_system": "matlab",
                "original_filename": Path(csv_path).name,
                "original_path": str(csv_path),
                "file_size_bytes": 0,
                "file_mtime": None,
                "content_hash_sha256": "abc",
                "discovered_at": "2026-01-01T00:00:00+00:00",
                "registered_by": "test",
                "status": "active",
                "notes": None,
            }
        )
        ssf_rows.append(
            {
                "session_id": sid,
                "raw_file_id": rfid,
                "role": "primary_behavior",
                "ingest_run_id": "INGEST_TEST",
                "time_offset_to_session_s": float("nan"),
                "confidence": "filename_match",
                "link_method": "filename_match",
                "created_at": "2026-01-01T00:00:00+00:00",
            }
        )
    pd.DataFrame(rf_rows).to_parquet(tables_dir / "raw_files.parquet", index=False)
    pd.DataFrame(ssf_rows).to_parquet(
        tables_dir / "session_source_files.parquet", index=False
    )


# ---------------------------------------------------------------------------
# Shared synthetic fixture
# ---------------------------------------------------------------------------


@pytest.fixture
def synthetic_root(tmp_path: Path) -> tuple[Path, Path, Path]:
    """Build a minimal synthetic dataset with 2 animals × 1 session each.

    Returns (root, catalog_yaml_path, project_root).
    """
    project = tmp_path / "project"
    root = project / "data"
    raw_dir = project / "data" / "raw" / "exp01"
    raw_dir.mkdir(parents=True)
    catalogs_dir = project / "catalogs"
    catalogs_dir.mkdir()

    # Two animals: P0001 (3 trials), P0002 (4 trials)
    csv1 = raw_dir / "P0001_2024_01_01_10_00_00_BEH.csv"
    csv2 = raw_dir / "P0002_2024_01_01_10_00_00_BEH.csv"
    _write_beh_csv(csv1, n_trials=3, t0_ms=0)
    _write_beh_csv(csv2, n_trials=4, t0_ms=5_000)

    catalog_yaml = catalogs_dir / "exp01.yaml"
    _make_catalog_yaml(catalog_yaml, "exp01", ["P0001", "P0002"])

    tables_dir = root / "tables"
    _make_tables(
        tables_dir,
        sessions=[
            ("P0001_S001", "P0001", str(csv1)),
            ("P0002_S001", "P0002", str(csv2)),
        ],
    )

    return root, catalog_yaml, project


# ---------------------------------------------------------------------------
# Unit tests
# ---------------------------------------------------------------------------


class TestIntervalIds:
    def test_all_ids_are_valid_interval_ids(self, synthetic_root):
        root, catalog_yaml, project = synthetic_root
        df = ingest_annotations(catalog_yaml, root, project_root=project)
        assert df["interval_id"].apply(is_interval_id).all()

    def test_ids_are_unique(self, synthetic_root):
        root, catalog_yaml, project = synthetic_root
        df = ingest_annotations(catalog_yaml, root, project_root=project)
        assert df["interval_id"].nunique() == len(df)

    def test_id_encodes_session(self, synthetic_root):
        root, catalog_yaml, project = synthetic_root
        df = ingest_annotations(catalog_yaml, root, project_root=project)
        for _, row in df.iterrows():
            assert row["interval_id"].startswith(row["session_id"])


class TestIntervalCounts:
    def test_total_row_count(self, synthetic_root):
        root, catalog_yaml, project = synthetic_root
        df = ingest_annotations(catalog_yaml, root, project_root=project)
        # P0001: 3 trials, P0002: 4 trials
        assert len(df) == 7

    def test_rows_per_session(self, synthetic_root):
        root, catalog_yaml, project = synthetic_root
        df = ingest_annotations(catalog_yaml, root, project_root=project)
        counts = df.groupby("session_id").size()
        assert counts["P0001_S001"] == 3
        assert counts["P0002_S001"] == 4


class TestTimeBoundaries:
    def test_start_times_are_monotone_within_session(self, synthetic_root):
        root, catalog_yaml, project = synthetic_root
        df = ingest_annotations(catalog_yaml, root, project_root=project)
        for _sid, grp in df.groupby("session_id"):
            grp = grp.sort_values("trial_number_in_session")
            assert (grp["start_time_s"].diff().dropna() >= 0).all()

    def test_end_equals_next_start_within_session(self, synthetic_root):
        root, catalog_yaml, project = synthetic_root
        df = ingest_annotations(catalog_yaml, root, project_root=project)
        for _sid, grp in df.groupby("session_id"):
            grp = grp.sort_values("trial_number_in_session").reset_index(drop=True)
            for i in range(len(grp) - 1):
                assert math.isclose(
                    grp.loc[i, "end_time_s"],
                    grp.loc[i + 1, "start_time_s"],
                    rel_tol=1e-9,
                )

    def test_last_trial_end_is_nan(self, synthetic_root):
        root, catalog_yaml, project = synthetic_root
        df = ingest_annotations(catalog_yaml, root, project_root=project)
        for _sid, grp in df.groupby("session_id"):
            last = grp.sort_values("trial_number_in_session").iloc[-1]
            assert math.isnan(last["end_time_s"])

    def test_first_trial_start_is_zero(self, synthetic_root):
        root, catalog_yaml, project = synthetic_root
        df = ingest_annotations(catalog_yaml, root, project_root=project)
        for _sid, grp in df.groupby("session_id"):
            first = grp.sort_values("trial_number_in_session").iloc[0]
            assert first["start_time_s"] == pytest.approx(0.0)


class TestIntervalMetadata:
    def test_interval_type_is_trial(self, synthetic_root):
        root, catalog_yaml, project = synthetic_root
        df = ingest_annotations(catalog_yaml, root, project_root=project)
        assert (df["interval_type"] == "trial").all()

    def test_annotation_status_is_provisional(self, synthetic_root):
        root, catalog_yaml, project = synthetic_root
        df = ingest_annotations(catalog_yaml, root, project_root=project)
        assert (df["annotation_status"] == "provisional").all()

    def test_trial_number_in_session_is_one_indexed(self, synthetic_root):
        root, catalog_yaml, project = synthetic_root
        df = ingest_annotations(catalog_yaml, root, project_root=project)
        for _sid, grp in df.groupby("session_id"):
            assert grp["trial_number_in_session"].min() == 1

    def test_animal_id_matches_session(self, synthetic_root):
        root, catalog_yaml, project = synthetic_root
        df = ingest_annotations(catalog_yaml, root, project_root=project)
        s1 = df[df["session_id"] == "P0001_S001"]
        assert (s1["animal_id"] == "P0001").all()
        s2 = df[df["session_id"] == "P0002_S001"]
        assert (s2["animal_id"] == "P0002").all()


class TestIdempotency:
    def test_second_run_does_not_duplicate(self, synthetic_root):
        root, catalog_yaml, project = synthetic_root
        ingest_annotations(catalog_yaml, root, project_root=project)
        ingest_annotations(catalog_yaml, root, project_root=project)
        on_disk = pd.read_parquet(root / "tables" / "intervals.parquet")
        assert on_disk["interval_id"].nunique() == len(on_disk)
        assert len(on_disk) == 7


class TestMissingCsv:
    def test_session_without_csv_is_skipped_with_warning(self, tmp_path: Path):
        """Session with no behavioral CSV emits a warning and is skipped."""
        project = tmp_path / "project"
        root = project / "data"
        catalogs_dir = project / "catalogs"
        catalogs_dir.mkdir(parents=True)

        catalog_yaml = catalogs_dir / "exp02.yaml"
        _make_catalog_yaml(catalog_yaml, "exp02", ["P0003"])

        # Build tables but give no CSV file
        tables_dir = root / "tables"
        tables_dir.mkdir(parents=True)
        pd.DataFrame(
            [
                {
                    "session_id": "P0003_S001",
                    "primary_animal_id": "P0003",
                    "primary_task_id": "matching_pennies",
                    "date": "2024-01-01",
                    "session_number_in_animal": 1,
                    "phase": None,
                    "experimenter": None,
                    "arena_id": None,
                    "notes": None,
                }
            ]
        ).to_parquet(tables_dir / "sessions.parquet", index=False)
        pd.DataFrame(
            columns=[
                "raw_file_id", "animal_id_claimed", "session_date_claimed",
                "recording_start_time_claimed", "modality", "file_kind",
                "source_system", "original_filename", "original_path",
                "file_size_bytes", "file_mtime", "content_hash_sha256",
                "discovered_at", "registered_by", "status", "notes",
            ]
        ).to_parquet(tables_dir / "raw_files.parquet", index=False)
        pd.DataFrame(
            columns=[
                "session_id", "raw_file_id", "role", "ingest_run_id",
                "time_offset_to_session_s", "confidence", "link_method", "created_at",
            ]
        ).to_parquet(tables_dir / "session_source_files.parquet", index=False)

        with pytest.warns(UserWarning, match="P0003_S001"):
            result = ingest_annotations(catalog_yaml, root, project_root=project)

        assert len(result) == 0


class TestCatalogScoping:
    def test_unenrolled_animals_are_excluded(self, tmp_path: Path):
        """Sessions for animals not in the catalog are ignored."""
        project = tmp_path / "project"
        root = project / "data"
        raw_dir = project / "data" / "raw" / "exp03"
        raw_dir.mkdir(parents=True)
        catalogs_dir = project / "catalogs"
        catalogs_dir.mkdir()

        csv1 = raw_dir / "P0004_2024_01_01_10_00_00_BEH.csv"
        csv2 = raw_dir / "P0005_2024_01_01_10_00_00_BEH.csv"
        _write_beh_csv(csv1, n_trials=2)
        _write_beh_csv(csv2, n_trials=3)

        # Catalog only enrolls P0004
        catalog_yaml = catalogs_dir / "exp03.yaml"
        _make_catalog_yaml(catalog_yaml, "exp03", ["P0004"])

        tables_dir = root / "tables"
        _make_tables(
            tables_dir,
            sessions=[
                ("P0004_S001", "P0004", str(csv1)),
                ("P0005_S001", "P0005", str(csv2)),  # not in catalog
            ],
        )

        df = ingest_annotations(catalog_yaml, root, project_root=project)
        assert set(df["animal_id"].unique()) == {"P0004"}
        assert len(df) == 2


class TestWallClockOffset:
    """SPEC: ADR-026 §"Decision" item (3) — CSV B's t=0 in session time =
    (CSV B's rec_time - CSV A's rec_time) in seconds; for P3319/2024-05-16
    the canonical value is 15:53:56 - 15:40:14 = 822 s."""

    def test_p3319_canonical_822s(self):
        assert _compute_wall_clock_offset_s("15:40:14", "15:53:56") == 822.0

    def test_same_time_zero(self):
        assert _compute_wall_clock_offset_s("10:00:00", "10:00:00") == 0.0

    def test_minute_difference(self):
        assert _compute_wall_clock_offset_s("10:00:00", "10:01:00") == 60.0

    def test_hour_difference(self):
        assert _compute_wall_clock_offset_s("09:00:00", "10:00:00") == 3600.0

    def test_reverse_order_returns_negative(self):
        # Callers (Pass E2) only invoke this with B after A, but the function
        # itself doesn't enforce ordering — sign tells the caller about the
        # ordering.
        assert _compute_wall_clock_offset_s("15:53:56", "15:40:14") == -822.0


class TestShiftTsColumns:
    """SPEC: ADR-026 §"Decision" item (3) + Pass E3 — every ``*_ts`` column
    in CSV B must be shifted onto CSV A's clock so the events ingest
    computes correct ``time_s`` for events from either half."""

    def test_shifts_float_ts_columns(self):
        df = pd.DataFrame(
            {
                "trial_number": [1, 2],
                "trial_start_ts": [100.0, 200.0],
                "tone_on_ts": [150.0, 250.0],
                "well_on_ts": [180.0, 280.0],
            }
        )
        _shift_ts_columns_in_place(df, 1000.0)
        assert list(df["trial_start_ts"]) == [1100.0, 1200.0]
        assert list(df["tone_on_ts"]) == [1150.0, 1250.0]
        assert list(df["well_on_ts"]) == [1180.0, 1280.0]

    def test_skips_non_ts_columns(self):
        df = pd.DataFrame(
            {
                "trial_number": [1, 2],
                "trial_start_ts": [100.0, 200.0],
                "session_id": ["P0001_S001", "P0001_S001"],
            }
        )
        _shift_ts_columns_in_place(df, 50.0)
        assert list(df["trial_start_ts"]) == [150.0, 250.0]
        assert list(df["trial_number"]) == [1, 2]  # unchanged
        assert list(df["session_id"]) == ["P0001_S001", "P0001_S001"]

    def test_shifts_multi_value_string_ts(self):
        df = pd.DataFrame(
            {
                "trial_number": [1, 2],
                "L_lick_ts": ["100.0 200.0 300.0", "500.0 600.0"],
            }
        )
        _shift_ts_columns_in_place(df, 1000.0)
        toks_a = df.loc[0, "L_lick_ts"].split()
        toks_b = df.loc[1, "L_lick_ts"].split()
        assert [float(t) for t in toks_a] == [1100.0, 1200.0, 1300.0]
        assert [float(t) for t in toks_b] == [1500.0, 1600.0]

    def test_passes_through_nan_and_empty(self):
        df = pd.DataFrame(
            {
                "L_lick_ts": ["", float("nan"), None],
            }
        )
        _shift_ts_columns_in_place(df, 100.0)
        assert df.loc[0, "L_lick_ts"] == ""
        assert pd.isna(df.loc[1, "L_lick_ts"])
        assert df.loc[2, "L_lick_ts"] is None


class TestMergedSessionLoading:
    def test_multiple_csvs_for_session_merge_path_e2(self, tmp_path: Path):
        """SPEC: ADR-026 + Pass E2 — two CSVs pointing at one session_id
        is structurally the "merged session" case. Pass E2 routes through
        :func:`_load_trials_for_session` which loads both CSVs and produces
        a concatenated trial frame with renumbered + time-shifted CSV B
        trials. The legacy "use the first CSV silently" warning path is
        retired. ``ingest_annotations`` produces ``N+M`` interval rows
        with continuous ``trial_number_in_session``."""
        project = tmp_path / "project"
        root = project / "data"
        raw_dir = project / "data" / "raw" / "exp04"
        raw_dir.mkdir(parents=True)
        catalogs_dir = project / "catalogs"
        catalogs_dir.mkdir()

        csv1 = raw_dir / "P0006_2024_01_01_10_00_00_BEH.csv"
        csv2 = raw_dir / "P0006_2024_01_01_10_53_00_BEH.csv"
        _write_beh_csv(csv1, n_trials=2)
        _write_beh_csv(csv2, n_trials=2)

        catalog_yaml = catalogs_dir / "exp04.yaml"
        _make_catalog_yaml(catalog_yaml, "exp04", ["P0006"])

        tables_dir = root / "tables"
        tables_dir.mkdir(parents=True)
        pd.DataFrame(
            [
                {
                    "session_id": "P0006_S001",
                    "primary_animal_id": "P0006",
                    "primary_task_id": "matching_pennies",
                    "date": "2024-01-01",
                    "session_number_in_animal": 1,
                    "phase": None,
                    "experimenter": None,
                    "arena_id": None,
                    "notes": None,
                }
            ]
        ).to_parquet(tables_dir / "sessions.parquet", index=False)
        pd.DataFrame(
            [
                {
                    "raw_file_id": "RF_A",
                    "animal_id_claimed": "P0006",
                    "session_date_claimed": "2024-01-01",
                    "recording_start_time_claimed": None,
                    "modality": "behavior",
                    "file_kind": "behavioral_csv",
                    "source_system": "matlab",
                    "original_filename": csv1.name,
                    "original_path": str(csv1),
                    "file_size_bytes": 0,
                    "file_mtime": None,
                    "content_hash_sha256": "aaa",
                    "discovered_at": "2026-01-01T00:00:00+00:00",
                    "registered_by": "test",
                    "status": "active",
                    "notes": None,
                },
                {
                    "raw_file_id": "RF_B",
                    "animal_id_claimed": "P0006",
                    "session_date_claimed": "2024-01-01",
                    "recording_start_time_claimed": None,
                    "modality": "behavior",
                    "file_kind": "behavioral_csv",
                    "source_system": "matlab",
                    "original_filename": csv2.name,
                    "original_path": str(csv2),
                    "file_size_bytes": 0,
                    "file_mtime": None,
                    "content_hash_sha256": "bbb",
                    "discovered_at": "2026-01-01T00:00:00+00:00",
                    "registered_by": "test",
                    "status": "active",
                    "notes": None,
                },
            ]
        ).to_parquet(tables_dir / "raw_files.parquet", index=False)
        pd.DataFrame(
            [
                {
                    "session_id": "P0006_S001",
                    "raw_file_id": "RF_A",
                    "role": "primary_behavior",
                    "ingest_run_id": "INGEST_TEST",
                    "time_offset_to_session_s": float("nan"),
                    "confidence": "filename_match",
                    "link_method": "filename_match",
                    "created_at": "2026-01-01T00:00:00+00:00",
                },
                {
                    "session_id": "P0006_S001",
                    "raw_file_id": "RF_B",
                    "role": "primary_behavior",
                    "ingest_run_id": "INGEST_TEST",
                    "time_offset_to_session_s": float("nan"),
                    "confidence": "filename_match",
                    "link_method": "filename_match",
                    "created_at": "2026-01-01T00:00:00+00:00",
                },
            ]
        ).to_parquet(tables_dir / "session_source_files.parquet", index=False)

        # Pass E2: the merged-source filenames carry HH_MM_SS so the
        # raw_files claimed recording_start_times are 10:00:00 and 10:53:00.
        # Need to backfill those into the synthetic raw_files frame for the
        # merge helper to sort the CSVs deterministically.
        rf_path = tables_dir / "raw_files.parquet"
        rf = pd.read_parquet(rf_path)
        rf.loc[rf["raw_file_id"] == "RF_A", "recording_start_time_claimed"] = "10:00:00"
        rf.loc[rf["raw_file_id"] == "RF_B", "recording_start_time_claimed"] = "10:53:00"
        rf.to_parquet(rf_path, index=False)
        # Sessions table must have the merged session row with
        # recording_start_time = CSV A's, per Pass E1 convention.
        sess_path = tables_dir / "sessions.parquet"
        sess = pd.read_parquet(sess_path)
        sess.loc[sess["session_id"] == "P0006_S001", "recording_start_time"] = "10:00:00"
        sess.to_parquet(sess_path, index=False)

        df = ingest_annotations(catalog_yaml, root, project_root=project)

        # 2 trials from CSV A + 2 trials from CSV B = 4 merged intervals.
        rows = df[df["session_id"] == "P0006_S001"]
        assert len(rows) == 4
        assert sorted(rows["trial_number_in_session"]) == [1, 2, 3, 4]
        # CSV B trials (3 and 4) start at or after CSV A's last trial start
        # under the hardware-reset semantic (PROGRESS.md journal 2026-05-11):
        # offset_s = session_elapsed_time.iloc[-1] of CSV A = 10 s
        # (2 trials at 10s spacing → last trial_start at index 1 = 10s).
        csv_a_duration_s = 10.0
        late = rows[rows["trial_number_in_session"].isin([3, 4])]
        assert (late["start_time_s"] >= csv_a_duration_s).all()


# ---------------------------------------------------------------------------
# Integration test — real clonidine_pilot data
# ---------------------------------------------------------------------------

_REAL_DATA = pytest.mark.skipif(
    not (DATA_ROOT / "raw" / "clonidine_pilot").is_dir(),
    reason="real lab data not present",
)


@_REAL_DATA
def test_integration_clonidine_row_count():
    """Clonidine pilot: all 5 animals × 6 sessions × ≤180 trials per session."""
    result = ingest_annotations(CLON_CATALOG, DATA_ROOT, project_root=PROJECT_ROOT)
    # Sanity: should have rows for every session
    assert len(result) > 0
    # All interval_ids must be valid and unique
    assert result["interval_id"].apply(is_interval_id).all()
    assert result["interval_id"].nunique() == len(result)
    # interval_type must be 'trial' throughout
    assert (result["interval_type"] == "trial").all()


@_REAL_DATA
def test_integration_clonidine_on_disk():
    """After ingest, intervals.parquet must exist and match the returned rows."""
    result = ingest_annotations(CLON_CATALOG, DATA_ROOT, project_root=PROJECT_ROOT)
    on_disk = pd.read_parquet(DATA_ROOT / "tables" / "intervals.parquet")
    # The returned rows are a subset of what's on disk
    returned_ids = set(result["interval_id"])
    disk_ids = set(on_disk["interval_id"])
    assert returned_ids.issubset(disk_ids)
    # No duplicates on disk
    assert on_disk["interval_id"].nunique() == len(on_disk)
