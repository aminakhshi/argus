"""Tests for argus.ingest.annotations.ingest_entity_relations — Phase 3.

Covers the two relation types:
  - event → interval (child_of): every event links to its parent trial
  - interval → interval (contains): every block links to its contained trials

Unit tests use synthetic data (no real lab data required).
Integration tests use the real clonidine_pilot catalog.
"""

from __future__ import annotations

import math
from pathlib import Path

import pandas as pd
import pytest
import yaml

from argus.ingest.annotations import (
    _BLOCK_ID_OFFSET,
    ingest_annotations,
    ingest_block_intervals,
    ingest_entity_relations,
    ingest_events,
)

# ---------------------------------------------------------------------------
# Project paths
# ---------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).parent.parent.parent
CLON_CATALOG = PROJECT_ROOT / "catalogs" / "clonidine_pilot.yaml"
DATA_ROOT = PROJECT_ROOT / "data"

# ---------------------------------------------------------------------------
# Helpers (shared with other test modules)
# ---------------------------------------------------------------------------


def _make_catalog(path: Path, catalog_id: str, animals: list[str]) -> None:
    catalog = {
        "id": catalog_id,
        "task": "matching_pennies",
        "groups": {"all": {"animals": animals}},
        "conditions": {"values": {}},
        "data": {},
    }
    path.write_text(yaml.dump(catalog))


def _write_beh_csv(
    path: Path,
    n_trials: int,
    *,
    t0_ms: float = 10_000_000.0,
    trial_gap_ms: float = 20_000.0,
    l_reward_id: int = 1,
    r_reward_id: int = 1,
    win_mask: list[bool] | None = None,
) -> None:
    if win_mask is None:
        win_mask = [i % 2 == 0 for i in range(n_trials)]
    rows = []
    for i in range(n_trials):
        t = t0_ms + i * trial_gap_ms
        win = win_mask[i]
        rows.append(
            {
                "trial_start_ts": int(t),
                "odor_port_on_ts": int(t + 50),
                "odor_port_off_ts": int(t + 80),
                "tone_on_ts": int(t + 100),
                "tone_off_ts": int(t + 200),
                "well_on_ts": int(t + 500),
                "well_id": "L",
                "L_reward_id": l_reward_id,
                "R_reward_id": r_reward_id,
                "L_reward_ts": t + 510 if win else float("nan"),
                "R_reward_ts": float("nan"),
                "house_light_on_ts": float("nan") if win else int(t + 600),
                "L_lick_ts": "",
                "R_lick_ts": "",
                "error_flg": 0 if win else 1,
            }
        )
    rows.append({})
    pd.DataFrame(rows).to_csv(path, index=False)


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


def _setup_full_ingest(root: Path, cat: Path, project: Path) -> None:
    """Run all four ingest functions to populate all tables."""
    ingest_annotations(cat, root, project_root=project)
    ingest_block_intervals(cat, root, project_root=project)
    ingest_events(cat, root, project_root=project)


# ---------------------------------------------------------------------------
# Fixture
# ---------------------------------------------------------------------------


@pytest.fixture
def simple_root(tmp_path: Path):
    """1 session, 4 trials (alternating wins), 1 block."""
    project = tmp_path / "project"
    root = project / "data"
    raw_dir = project / "data" / "raw" / "exp01"
    raw_dir.mkdir(parents=True)
    (project / "catalogs").mkdir()

    csv = raw_dir / "P0001_2024_01_01_10_00_00_BEH.csv"
    _write_beh_csv(csv, n_trials=4)

    cat = project / "catalogs" / "exp01.yaml"
    _make_catalog(cat, "exp01", ["P0001"])
    _make_tables(root / "tables", [("P0001_S001", "P0001", str(csv))])
    _setup_full_ingest(root, cat, project)
    return root, cat, project


# ---------------------------------------------------------------------------
# Tests — relation IDs and schema
# ---------------------------------------------------------------------------


class TestRelationSchema:
    def test_required_columns_present(self, simple_root):
        root, cat, project = simple_root
        df = ingest_entity_relations(cat, root, project_root=project)
        required = {
            "relation_id", "source_kind", "source_id",
            "target_kind", "target_id", "relation_type", "created_at",
        }
        assert required.issubset(set(df.columns))

    def test_relation_ids_are_unique(self, simple_root):
        root, cat, project = simple_root
        df = ingest_entity_relations(cat, root, project_root=project)
        assert df["relation_id"].nunique() == len(df)

    def test_relation_types_are_valid(self, simple_root):
        root, cat, project = simple_root
        df = ingest_entity_relations(cat, root, project_root=project)
        assert set(df["relation_type"].unique()).issubset({"child_of", "contains"})


# ---------------------------------------------------------------------------
# Tests — child_of (event → trial) relations
# ---------------------------------------------------------------------------


class TestChildOfRelations:
    def test_every_event_has_a_child_of_relation(self, simple_root):
        root, cat, project = simple_root
        df = ingest_entity_relations(cat, root, project_root=project)
        events = pd.read_parquet(root / "tables" / "events.parquet")
        child_of = df[df["relation_type"] == "child_of"]

        # Every event_id in events.parquet must appear as a source_id
        emitted_sources = set(child_of["source_id"])
        assert set(events["event_id"]).issubset(emitted_sources)

    def test_child_of_source_kind_is_event(self, simple_root):
        root, cat, project = simple_root
        df = ingest_entity_relations(cat, root, project_root=project)
        child_of = df[df["relation_type"] == "child_of"]
        assert (child_of["source_kind"] == "event").all()

    def test_child_of_target_kind_is_interval(self, simple_root):
        root, cat, project = simple_root
        df = ingest_entity_relations(cat, root, project_root=project)
        child_of = df[df["relation_type"] == "child_of"]
        assert (child_of["target_kind"] == "interval").all()

    def test_child_of_target_ids_are_trial_intervals(self, simple_root):
        root, cat, project = simple_root
        df = ingest_entity_relations(cat, root, project_root=project)
        intervals = pd.read_parquet(root / "tables" / "intervals.parquet")
        trial_ids = set(intervals.loc[intervals["interval_type"] == "trial", "interval_id"])
        child_of = df[df["relation_type"] == "child_of"]
        assert set(child_of["target_id"]).issubset(trial_ids)

    def test_correct_number_of_child_of_relations(self, simple_root):
        root, cat, project = simple_root
        df = ingest_entity_relations(cat, root, project_root=project)
        events = pd.read_parquet(root / "tables" / "events.parquet")
        child_of = df[df["relation_type"] == "child_of"]
        assert len(child_of) == len(events)


# ---------------------------------------------------------------------------
# Tests — contains (block → trial) relations
# ---------------------------------------------------------------------------


class TestContainsRelations:
    def test_every_trial_has_a_contains_relation(self, simple_root):
        root, cat, project = simple_root
        df = ingest_entity_relations(cat, root, project_root=project)
        intervals = pd.read_parquet(root / "tables" / "intervals.parquet")
        trial_ids = set(intervals.loc[intervals["interval_type"] == "trial", "interval_id"])
        contains = df[df["relation_type"] == "contains"]
        assert set(contains["target_id"]) == trial_ids

    def test_contains_source_kind_is_interval(self, simple_root):
        root, cat, project = simple_root
        df = ingest_entity_relations(cat, root, project_root=project)
        contains = df[df["relation_type"] == "contains"]
        assert (contains["source_kind"] == "interval").all()

    def test_contains_target_kind_is_interval(self, simple_root):
        root, cat, project = simple_root
        df = ingest_entity_relations(cat, root, project_root=project)
        contains = df[df["relation_type"] == "contains"]
        assert (contains["target_kind"] == "interval").all()

    def test_contains_source_ids_are_block_intervals(self, simple_root):
        root, cat, project = simple_root
        df = ingest_entity_relations(cat, root, project_root=project)
        intervals = pd.read_parquet(root / "tables" / "intervals.parquet")
        block_ids = set(intervals.loc[intervals["interval_type"] == "block", "interval_id"])
        contains = df[df["relation_type"] == "contains"]
        assert set(contains["source_id"]).issubset(block_ids)

    def test_correct_number_of_contains_relations(self, simple_root):
        """One contains row per trial (4 trials × 1 block = 4 rows)."""
        root, cat, project = simple_root
        df = ingest_entity_relations(cat, root, project_root=project)
        intervals = pd.read_parquet(root / "tables" / "intervals.parquet")
        n_trials = (intervals["interval_type"] == "trial").sum()
        contains = df[df["relation_type"] == "contains"]
        assert len(contains) == n_trials


# ---------------------------------------------------------------------------
# Tests — half-open [start, end) boundary semantics (ROADMAP required test)
# ---------------------------------------------------------------------------


class TestHalfOpenBoundarySemantics:
    """ROADMAP: 'trial [start, end) correctly classifies events at exact boundaries.'

    Event at trial.start_time_s → INSIDE that trial (inclusive lower bound).
    Event at trial.end_time_s  → OUTSIDE that trial (exclusive upper bound),
                                 belongs to the NEXT trial.
    """

    def test_event_at_trial_start_is_inside(self, tmp_path: Path):
        """An event at exactly start_time_s belongs to that trial."""
        root, cat, project = _make_boundary_root(tmp_path)
        _run_all_ingest(root, cat, project)
        df = ingest_entity_relations(cat, root, project_root=project)

        events = pd.read_parquet(root / "tables" / "events.parquet")
        intervals = pd.read_parquet(root / "tables" / "intervals.parquet")
        child_of = df[df["relation_type"] == "child_of"]

        # Trial 2 starts at t=10.0 s.  Its cue event is placed at t=10.0 exactly.
        trial_2 = intervals[
            (intervals["interval_type"] == "trial")
            & (intervals["trial_number_in_session"] == 2)
        ].iloc[0]
        assert trial_2["start_time_s"] == 10.0

        # Find the cue event for trial 2 (time_s == 10.0)
        ev_at_boundary = events[
            (events["event_type"] == "cue")
            & (abs(events["time_s"] - 10.0) < 1e-9)
        ]
        assert len(ev_at_boundary) == 1, "Expected exactly one cue at t=10.0"
        ev_id = ev_at_boundary.iloc[0]["event_id"]

        # That event must link to trial 2 (start=10.0 is INCLUSIVE)
        link = child_of[child_of["source_id"] == ev_id]
        assert len(link) == 1
        assert link.iloc[0]["target_id"] == trial_2["interval_id"], (
            "Event at trial.start_time_s must belong to THAT trial (inclusive)"
        )

    def test_event_at_trial_end_belongs_to_next_trial(self, tmp_path: Path):
        """An event at exactly end_time_s of trial N belongs to trial N+1."""
        root, cat, project = _make_boundary_root(tmp_path)
        _run_all_ingest(root, cat, project)
        df = ingest_entity_relations(cat, root, project_root=project)

        events = pd.read_parquet(root / "tables" / "events.parquet")
        intervals = pd.read_parquet(root / "tables" / "intervals.parquet")
        child_of = df[df["relation_type"] == "child_of"]

        trials = intervals[intervals["interval_type"] == "trial"].sort_values(
            "trial_number_in_session"
        ).reset_index(drop=True)

        trial_1 = trials.iloc[0]
        trial_2 = trials.iloc[1]
        # trial_1.end_time_s == trial_2.start_time_s == 10.0
        assert abs(trial_1["end_time_s"] - 10.0) < 1e-9
        assert abs(trial_2["start_time_s"] - 10.0) < 1e-9

        # cue event placed at t=10.0 must NOT be in trial 1 (exclusive upper bound)
        ev_at_10 = events[
            (events["event_type"] == "cue")
            & (abs(events["time_s"] - 10.0) < 1e-9)
        ]
        assert len(ev_at_10) == 1
        ev_id = ev_at_10.iloc[0]["event_id"]
        link = child_of[child_of["source_id"] == ev_id]
        assert len(link) == 1
        assert link.iloc[0]["target_id"] != trial_1["interval_id"], (
            "Event at trial.end_time_s must NOT belong to that trial (exclusive)"
        )
        assert link.iloc[0]["target_id"] == trial_2["interval_id"], (
            "Event at trial.end_time_s must belong to the NEXT trial"
        )


def _make_boundary_root(tmp_path: Path) -> tuple:
    """Synthetic session with two trials and a cue event placed at exactly t=10.0s.

    Trial 1: [0.0, 10.0)   — trial_start_ts = T0,       tone_on_ts = T0 + 100 ms
    Trial 2: [10.0, NaN)   — trial_start_ts = T0+10000, tone_on_ts = T0 + 10000 ms

    The cue of trial 2 is at t = (T0+10000 - T0)/1000 = 10.000 s exactly,
    which is the boundary: excluded from trial 1, included in trial 2.
    """
    project = tmp_path / "project"
    root = project / "data"
    raw_dir = project / "data" / "raw" / "exp_boundary"
    raw_dir.mkdir(parents=True)
    (project / "catalogs").mkdir()

    T0 = 10_000_000  # arbitrary large t0 in ms
    rows = [
        {
            "trial_start_ts": T0,
            "odor_port_on_ts": T0 + 50,
            "odor_port_off_ts": T0 + 80,
            "tone_on_ts": T0 + 100,      # cue at t=0.1 s
            "tone_off_ts": T0 + 200,
            "well_on_ts": T0 + 500,
            "well_id": "L",
            "L_reward_id": 1, "R_reward_id": 1,
            "L_reward_ts": T0 + 510,
            "R_reward_ts": float("nan"),
            "house_light_on_ts": float("nan"),
            "L_lick_ts": "", "R_lick_ts": "",
            "error_flg": 0,
        },
        {
            "trial_start_ts": T0 + 10_000,
            "odor_port_on_ts": T0 + 10_000 - 50,  # nose-poke just before the boundary cue
            "odor_port_off_ts": T0 + 10_000 - 20,
            "tone_on_ts": T0 + 10_000,   # cue at t=10.0 s exactly — the boundary
            "tone_off_ts": T0 + 10_100,
            "well_on_ts": T0 + 10_500,
            "well_id": "R",
            "L_reward_id": 1, "R_reward_id": 1,
            "L_reward_ts": float("nan"),
            "R_reward_ts": T0 + 10_510,
            "house_light_on_ts": float("nan"),
            "L_lick_ts": "", "R_lick_ts": "",
            "error_flg": 0,
        },
        {},  # trailing empty row
    ]
    csv = raw_dir / "P0099_2024_01_01_10_00_00_BEH.csv"
    pd.DataFrame(rows).to_csv(csv, index=False)

    import yaml
    cat = project / "catalogs" / "exp_boundary.yaml"
    cat.write_text(yaml.dump({
        "id": "exp_boundary", "task": "matching_pennies",
        "groups": {"all": {"animals": ["P0099"]}},
        "conditions": {"values": {}}, "data": {},
    }))

    tables_dir = root / "tables"
    tables_dir.mkdir(parents=True)
    pd.DataFrame([{
        "session_id": "P0099_S001", "primary_animal_id": "P0099",
        "primary_task_id": "matching_pennies", "date": "2024-01-01",
        "session_number_in_animal": 1, "phase": None, "experimenter": None,
        "arena_id": None, "notes": None,
    }]).to_parquet(tables_dir / "sessions.parquet", index=False)
    pd.DataFrame([{
        "raw_file_id": "RF_BOUNDARY",
        "animal_id_claimed": "P0099", "session_date_claimed": "2024-01-01",
        "recording_start_time_claimed": None, "modality": "behavior",
        "file_kind": "behavioral_csv", "source_system": "matlab",
        "original_filename": csv.name, "original_path": str(csv),
        "file_size_bytes": 0, "file_mtime": None,
        "content_hash_sha256": "bnd", "discovered_at": "2026-01-01T00:00:00+00:00",
        "registered_by": "test", "status": "active", "notes": None,
    }]).to_parquet(tables_dir / "raw_files.parquet", index=False)
    pd.DataFrame([{
        "session_id": "P0099_S001", "raw_file_id": "RF_BOUNDARY",
        "role": "primary_behavior", "ingest_run_id": "INGEST_TEST",
        "time_offset_to_session_s": float("nan"),
        "confidence": "filename_match", "link_method": "filename_match",
        "created_at": "2026-01-01T00:00:00+00:00",
    }]).to_parquet(tables_dir / "session_source_files.parquet", index=False)

    return root, cat, project


def _run_all_ingest(root, cat, project):
    ingest_annotations(cat, root, project_root=project)
    ingest_block_intervals(cat, root, project_root=project)
    ingest_events(cat, root, project_root=project)


# ---------------------------------------------------------------------------
# Tests — relation cardinality (ROADMAP required test)
# ---------------------------------------------------------------------------


class TestRelationCardinality:
    def test_each_event_links_to_exactly_one_trial(self, simple_root):
        """Each event_id appears as source_id exactly once (one parent trial)."""
        root, cat, project = simple_root
        df = ingest_entity_relations(cat, root, project_root=project)
        child_of = df[df["relation_type"] == "child_of"]
        counts = child_of["source_id"].value_counts()
        assert (counts == 1).all()

    def test_each_trial_is_contained_by_exactly_one_block(self, simple_root):
        """Each trial interval_id appears as target_id in contains exactly once."""
        root, cat, project = simple_root
        df = ingest_entity_relations(cat, root, project_root=project)
        contains = df[df["relation_type"] == "contains"]
        counts = contains["target_id"].value_counts()
        assert (counts == 1).all()


# ---------------------------------------------------------------------------
# Tests — idempotency
# ---------------------------------------------------------------------------


class TestIdempotency:
    def test_second_run_no_duplicates(self, simple_root):
        root, cat, project = simple_root
        ingest_entity_relations(cat, root, project_root=project)
        ingest_entity_relations(cat, root, project_root=project)
        on_disk = pd.read_parquet(root / "tables" / "entity_relations.parquet")
        assert on_disk["relation_id"].nunique() == len(on_disk)


# ---------------------------------------------------------------------------
# Integration tests — real clonidine_pilot data
# ---------------------------------------------------------------------------

_REAL_DATA = pytest.mark.skipif(
    not (DATA_ROOT / "raw" / "clonidine_pilot").is_dir(),
    reason="real lab data not present",
)


def _clonidine_animals():
    import yaml
    with open(CLON_CATALOG) as f:
        cat = yaml.safe_load(f)
    return {a for g in cat["groups"].values() for a in g.get("animals", [])}


@_REAL_DATA
def test_integration_every_event_has_child_of():
    """Every clonidine event in events.parquet has a child_of relation to a trial."""
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        df = ingest_entity_relations(CLON_CATALOG, DATA_ROOT, project_root=PROJECT_ROOT)

    enrolled = _clonidine_animals()
    events = pd.read_parquet(DATA_ROOT / "tables" / "events.parquet")
    events = events[events["animal_id"].isin(enrolled)]
    child_of = df[df["relation_type"] == "child_of"]

    assert len(child_of) == len(events), (
        f"{len(child_of)} child_of rows but {len(events)} clonidine events"
    )
    assert set(events["event_id"]) == set(child_of["source_id"])


@_REAL_DATA
def test_integration_every_trial_is_contained():
    """Every clonidine trial interval has exactly one contains relation."""
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        df = ingest_entity_relations(CLON_CATALOG, DATA_ROOT, project_root=PROJECT_ROOT)

    enrolled = _clonidine_animals()
    intervals = pd.read_parquet(DATA_ROOT / "tables" / "intervals.parquet")
    intervals = intervals[intervals["animal_id"].isin(enrolled)]
    trial_ids = set(intervals.loc[intervals["interval_type"] == "trial", "interval_id"])
    contains = df[df["relation_type"] == "contains"]

    assert set(contains["target_id"]) == trial_ids
    counts = contains["target_id"].value_counts()
    assert (counts == 1).all(), "Some trials are contained by more than one block"


@_REAL_DATA
def test_integration_relation_id_uniqueness():
    """No duplicate relation_ids on disk."""
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        ingest_entity_relations(CLON_CATALOG, DATA_ROOT, project_root=PROJECT_ROOT)

    on_disk = pd.read_parquet(DATA_ROOT / "tables" / "entity_relations.parquet")
    assert on_disk["relation_id"].nunique() == len(on_disk)
