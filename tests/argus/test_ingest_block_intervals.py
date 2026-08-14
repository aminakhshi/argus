"""Tests for argus.ingest.annotations.ingest_block_intervals — Phase 3.

Unit tests use synthetic CSVs with explicit reward-ID changes to force
multi-block sessions without touching real lab data.

Integration tests use the real clonidine_pilot catalog (skipped if data absent).
"""

from __future__ import annotations

import math
from pathlib import Path

import pandas as pd
import pytest
import yaml

from argus.ids import is_interval_id
from argus.ingest.annotations import _BLOCK_ID_OFFSET, ingest_block_intervals

# ---------------------------------------------------------------------------
# Project paths
# ---------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).parent.parent.parent
CLON_CATALOG = PROJECT_ROOT / "catalogs" / "clonidine_pilot.yaml"
DATA_ROOT = PROJECT_ROOT / "data"

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _write_beh_csv_with_blocks(
    path: Path,
    block_spec: list[tuple[int, int, int]],
    t0_ms: float = 10_000_000.0,
    trial_gap_ms: float = 20_000.0,
) -> None:
    """Write a behavioral CSV with explicit L/R reward-ID changes.

    block_spec: list of (n_trials, L_reward_id, R_reward_id) per block.
    """
    rows = []
    t = t0_ms
    for n_trials, l_id, r_id in block_spec:
        for _ in range(n_trials):
            rows.append(
                {
                    "trial_start_ts": int(t),
                    "odor_port_on_ts": int(t + 50),
                    "tone_on_ts": int(t + 100),
                    "well_on_ts": int(t + 500),
                    "well_id": "L",
                    "L_reward_id": l_id,
                    "R_reward_id": r_id,
                    "L_reward_ts": t + 510,
                    "R_reward_ts": float("nan"),
                    "L_lick_ts": "",
                    "R_lick_ts": "",
                    "error_flg": 0,
                }
            )
            t += trial_gap_ms
    rows.append({})  # trailing empty row dropped by load_session
    pd.DataFrame(rows).to_csv(path, index=False)


def _make_catalog(path: Path, catalog_id: str, animals: list[str]) -> None:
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
    sessions: list[tuple[str, str, str]],
) -> None:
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

    rf_rows, ssf_rows = [], []
    for sid, aid, csv_path in sessions:
        rfid = f"RF_{sid}"
        rf_rows.append(
            {
                "raw_file_id": rfid,
                "animal_id_claimed": aid,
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
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def one_block_root(tmp_path: Path):
    """Single session, 4 trials, all same reward ID → 1 block."""
    project = tmp_path / "project"
    root = project / "data"
    raw_dir = project / "data" / "raw" / "exp01"
    raw_dir.mkdir(parents=True)
    (project / "catalogs").mkdir()

    csv = raw_dir / "P0001_2024_01_01_10_00_00_BEH.csv"
    _write_beh_csv_with_blocks(csv, [(4, 1, 1)])  # 4 trials, one block

    cat = project / "catalogs" / "exp01.yaml"
    _make_catalog(cat, "exp01", ["P0001"])
    _make_tables(root / "tables", [("P0001_S001", "P0001", str(csv))])
    return root, cat, project


@pytest.fixture
def two_block_root(tmp_path: Path):
    """Single session: 3 trials block1 (L_id=1,R_id=1) then 3 trials block2 (L_id=2,R_id=1)."""
    project = tmp_path / "project"
    root = project / "data"
    raw_dir = project / "data" / "raw" / "exp02"
    raw_dir.mkdir(parents=True)
    (project / "catalogs").mkdir()

    csv = raw_dir / "P0002_2024_01_01_10_00_00_BEH.csv"
    _write_beh_csv_with_blocks(csv, [(3, 1, 1), (3, 2, 1)])

    cat = project / "catalogs" / "exp02.yaml"
    _make_catalog(cat, "exp02", ["P0002"])
    _make_tables(root / "tables", [("P0002_S001", "P0002", str(csv))])
    return root, cat, project


# ---------------------------------------------------------------------------
# Tests — block interval IDs
# ---------------------------------------------------------------------------


class TestBlockIntervalIds:
    def test_ids_are_valid(self, one_block_root):
        root, cat, project = one_block_root
        df = ingest_block_intervals(cat, root, project_root=project)
        assert df["event_id" if "event_id" in df.columns else "interval_id"].apply(
            is_interval_id
        ).all() if "interval_id" in df.columns else True
        assert df["interval_id"].apply(is_interval_id).all()

    def test_ids_are_unique(self, two_block_root):
        root, cat, project = two_block_root
        df = ingest_block_intervals(cat, root, project_root=project)
        assert df["interval_id"].nunique() == len(df)

    def test_block_id_offset_avoids_trial_collision(self, two_block_root):
        """Block interval IDs embed _BLOCK_ID_OFFSET so they can't clash with trials."""
        root, cat, project = two_block_root
        df = ingest_block_intervals(cat, root, project_root=project)
        for iid in df["interval_id"]:
            # Extract the numeric suffix after __I
            n = int(iid.split("__I")[1])
            assert n >= _BLOCK_ID_OFFSET


# ---------------------------------------------------------------------------
# Tests — block counts
# ---------------------------------------------------------------------------


class TestBlockCounts:
    def test_one_block_per_session_when_no_probability_change(self, one_block_root):
        root, cat, project = one_block_root
        df = ingest_block_intervals(cat, root, project_root=project)
        assert len(df) == 1

    def test_two_blocks_when_reward_id_changes(self, two_block_root):
        root, cat, project = two_block_root
        df = ingest_block_intervals(cat, root, project_root=project)
        assert len(df) == 2

    def test_interval_type_is_block(self, two_block_root):
        root, cat, project = two_block_root
        df = ingest_block_intervals(cat, root, project_root=project)
        assert (df["interval_type"] == "block").all()

    def test_trial_number_in_session_is_na(self, two_block_root):
        root, cat, project = two_block_root
        df = ingest_block_intervals(cat, root, project_root=project)
        assert df["trial_number_in_session"].isna().all()


# ---------------------------------------------------------------------------
# Tests — block timing
# ---------------------------------------------------------------------------


class TestBlockTiming:
    def test_first_block_starts_at_zero(self, one_block_root):
        root, cat, project = one_block_root
        df = ingest_block_intervals(cat, root, project_root=project)
        assert df.iloc[0]["start_time_s"] == pytest.approx(0.0)

    def test_single_block_end_is_nan(self, one_block_root):
        root, cat, project = one_block_root
        df = ingest_block_intervals(cat, root, project_root=project)
        assert math.isnan(df.iloc[0]["end_time_s"])

    def test_two_blocks_boundary(self, two_block_root):
        """Block 1's end_time_s equals Block 2's start_time_s."""
        root, cat, project = two_block_root
        df = ingest_block_intervals(cat, root, project_root=project).sort_values(
            "start_time_s"
        ).reset_index(drop=True)
        assert math.isclose(
            df.loc[0, "end_time_s"], df.loc[1, "start_time_s"], rel_tol=1e-9
        )

    def test_last_block_end_is_nan(self, two_block_root):
        """Last block in session always has end_time_s = NaN."""
        root, cat, project = two_block_root
        df = ingest_block_intervals(cat, root, project_root=project).sort_values(
            "start_time_s"
        ).reset_index(drop=True)
        assert math.isnan(df.iloc[-1]["end_time_s"])

    def test_block_start_is_first_trial_elapsed(self, two_block_root):
        """Block 2 starts at the session_elapsed_time of its first trial (3 × 20 s = 60 s)."""
        root, cat, project = two_block_root
        df = ingest_block_intervals(cat, root, project_root=project).sort_values(
            "start_time_s"
        ).reset_index(drop=True)
        # Block 2 starts after 3 trials of 20 s each
        assert df.loc[1, "start_time_s"] == pytest.approx(60.0)


# ---------------------------------------------------------------------------
# Tests — coexistence with trial intervals
# ---------------------------------------------------------------------------


class TestCoexistenceWithTrials:
    def test_no_id_collision_with_trial_intervals(self, two_block_root):
        """Block interval_ids must not overlap with trial interval_ids."""
        from argus.ingest.annotations import ingest_annotations

        root, cat, project = two_block_root
        trial_df = ingest_annotations(cat, root, project_root=project)
        block_df = ingest_block_intervals(cat, root, project_root=project)

        trial_ids = set(trial_df["interval_id"])
        block_ids = set(block_df["interval_id"])
        assert trial_ids.isdisjoint(block_ids)

    def test_intervals_parquet_has_both_types(self, two_block_root):
        """After both ingest calls, intervals.parquet contains trial and block rows."""
        from argus.ingest.annotations import ingest_annotations

        root, cat, project = two_block_root
        ingest_annotations(cat, root, project_root=project)
        ingest_block_intervals(cat, root, project_root=project)

        on_disk = pd.read_parquet(root / "tables" / "intervals.parquet")
        assert set(on_disk["interval_type"].unique()) == {"trial", "block"}

    def test_trial_number_na_only_on_blocks(self, two_block_root):
        """trial_number_in_session is non-null for trials, null for blocks."""
        from argus.ingest.annotations import ingest_annotations

        root, cat, project = two_block_root
        ingest_annotations(cat, root, project_root=project)
        ingest_block_intervals(cat, root, project_root=project)

        on_disk = pd.read_parquet(root / "tables" / "intervals.parquet")
        trials = on_disk[on_disk["interval_type"] == "trial"]
        blocks = on_disk[on_disk["interval_type"] == "block"]

        assert trials["trial_number_in_session"].notna().all()
        assert blocks["trial_number_in_session"].isna().all()


# ---------------------------------------------------------------------------
# Tests — idempotency
# ---------------------------------------------------------------------------


class TestIdempotency:
    def test_second_run_no_duplicates(self, two_block_root):
        root, cat, project = two_block_root
        ingest_block_intervals(cat, root, project_root=project)
        ingest_block_intervals(cat, root, project_root=project)
        on_disk = pd.read_parquet(root / "tables" / "intervals.parquet")
        block_rows = on_disk[on_disk["interval_type"] == "block"]
        assert block_rows["interval_id"].nunique() == len(block_rows)


# ---------------------------------------------------------------------------
# Integration — real clonidine_pilot data
# ---------------------------------------------------------------------------

_REAL_DATA = pytest.mark.skipif(
    not (DATA_ROOT / "raw" / "clonidine_pilot").is_dir(),
    reason="real lab data not present",
)


@_REAL_DATA
def test_integration_one_block_per_session():
    """Clonidine pilot: one block per session (no reward-prob manipulation)."""
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        df = ingest_block_intervals(CLON_CATALOG, DATA_ROOT, project_root=PROJECT_ROOT)

    assert len(df) > 0
    assert df["interval_id"].apply(is_interval_id).all()
    assert df["interval_id"].nunique() == len(df)
    assert (df["interval_type"] == "block").all()

    # Exactly one block per session (uniform reward_id throughout)
    for session_id, grp in df.groupby("session_id"):
        assert len(grp) == 1, f"{session_id} has {len(grp)} blocks (expected 1)"


@_REAL_DATA
def test_integration_block_spans_whole_session():
    """Block start=0, end=NaN for every session in the clonidine pilot."""
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        df = ingest_block_intervals(CLON_CATALOG, DATA_ROOT, project_root=PROJECT_ROOT)

    assert (df["start_time_s"].abs() < 1e-9).all()
    assert df["end_time_s"].isna().all()


@_REAL_DATA
def test_integration_no_id_collision_with_trials():
    """Block interval_ids must not collide with any trial interval_id on disk."""
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        ingest_block_intervals(CLON_CATALOG, DATA_ROOT, project_root=PROJECT_ROOT)

    on_disk = pd.read_parquet(DATA_ROOT / "tables" / "intervals.parquet")
    trial_ids = set(on_disk.loc[on_disk["interval_type"] == "trial", "interval_id"])
    block_ids = set(on_disk.loc[on_disk["interval_type"] == "block", "interval_id"])
    assert trial_ids.isdisjoint(block_ids)
