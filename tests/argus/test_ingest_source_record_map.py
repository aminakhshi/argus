"""Tests for argus.ingest.annotations.ingest_source_record_map — Phase 3.

Verifies the ROADMAP required test:
  "Source-record map: every emitted entity points to a registered row in
   a registered raw file."

Unit tests use synthetic data. Integration test uses clonidine_pilot.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest
import yaml

from argus.ingest.annotations import (
    ingest_annotations,
    ingest_block_intervals,
    ingest_events,
    ingest_source_record_map,
)

# ---------------------------------------------------------------------------
# Project paths
# ---------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).parent.parent.parent
CLON_CATALOG = PROJECT_ROOT / "catalogs" / "clonidine_pilot.yaml"
DATA_ROOT = PROJECT_ROOT / "data"

# ---------------------------------------------------------------------------
# Helpers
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


def _write_beh_csv(path: Path, n_trials: int, t0_ms: float = 10_000_000.0) -> None:
    rows = []
    for i in range(n_trials):
        t = t0_ms + i * 20_000.0
        win = i % 2 == 0
        rows.append(
            {
                "trial_start_ts": int(t),
                "odor_port_on_ts": int(t + 50),
                "odor_port_off_ts": int(t + 80),
                "tone_on_ts": int(t + 100),
                "tone_off_ts": int(t + 200),
                "well_on_ts": int(t + 500),
                "well_id": "L",
                "L_reward_id": 1,
                "R_reward_id": 1,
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


def _make_tables(tables_dir: Path, sessions: list[tuple[str, str, str]]) -> None:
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


@pytest.fixture
def full_root(tmp_path: Path):
    """1 session, 4 trials — all four ingest tables populated."""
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

    ingest_annotations(cat, root, project_root=project)
    ingest_block_intervals(cat, root, project_root=project)
    ingest_events(cat, root, project_root=project)
    return root, cat, project


# ---------------------------------------------------------------------------
# Tests — schema
# ---------------------------------------------------------------------------


class TestSourceRecordMapSchema:
    def test_required_columns_present(self, full_root):
        root, cat, project = full_root
        df = ingest_source_record_map(cat, root, project_root=project)
        required = {
            "canonical_kind", "canonical_id", "raw_file_id",
            "source_record_id", "ingest_run_id", "source_role",
        }
        assert required.issubset(set(df.columns))

    def test_canonical_id_is_unique(self, full_root):
        root, cat, project = full_root
        df = ingest_source_record_map(cat, root, project_root=project)
        assert df["canonical_id"].nunique() == len(df)


# ---------------------------------------------------------------------------
# Tests — coverage (the ROADMAP required test)
# ---------------------------------------------------------------------------


class TestEveryEntityHasProvenance:
    def test_every_event_has_a_source_record(self, full_root):
        root, cat, project = full_root
        df = ingest_source_record_map(cat, root, project_root=project)
        events = pd.read_parquet(root / "tables" / "events.parquet")
        event_ids_in_srm = set(
            df.loc[df["canonical_kind"] == "event", "canonical_id"]
        )
        assert set(events["event_id"]) == event_ids_in_srm

    def test_every_trial_interval_has_a_source_record(self, full_root):
        root, cat, project = full_root
        df = ingest_source_record_map(cat, root, project_root=project)
        intervals = pd.read_parquet(root / "tables" / "intervals.parquet")
        trial_ids = set(
            intervals.loc[intervals["interval_type"] == "trial", "interval_id"]
        )
        interval_ids_in_srm = set(
            df.loc[df["canonical_kind"] == "interval", "canonical_id"]
        )
        assert trial_ids.issubset(interval_ids_in_srm)

    def test_every_block_interval_has_a_source_record(self, full_root):
        root, cat, project = full_root
        df = ingest_source_record_map(cat, root, project_root=project)
        intervals = pd.read_parquet(root / "tables" / "intervals.parquet")
        block_ids = set(
            intervals.loc[intervals["interval_type"] == "block", "interval_id"]
        )
        interval_ids_in_srm = set(
            df.loc[df["canonical_kind"] == "interval", "canonical_id"]
        )
        assert block_ids.issubset(interval_ids_in_srm)


# ---------------------------------------------------------------------------
# Tests — raw_file_id points to a registered file
# ---------------------------------------------------------------------------


class TestRawFileIdIsRegistered:
    def test_all_raw_file_ids_exist_in_raw_files_table(self, full_root):
        root, cat, project = full_root
        df = ingest_source_record_map(cat, root, project_root=project)
        raw_files = pd.read_parquet(root / "tables" / "raw_files.parquet")
        registered_rf_ids = set(raw_files["raw_file_id"])
        srm_rf_ids = set(df["raw_file_id"].dropna())
        assert srm_rf_ids.issubset(registered_rf_ids), (
            f"Unregistered raw_file_ids: {srm_rf_ids - registered_rf_ids}"
        )


# ---------------------------------------------------------------------------
# Tests — source_record_id values
# ---------------------------------------------------------------------------


class TestSourceRecordIds:
    def test_trial_intervals_use_trial_number_as_record_id(self, full_root):
        root, cat, project = full_root
        df = ingest_source_record_map(cat, root, project_root=project)
        intervals = pd.read_parquet(root / "tables" / "intervals.parquet")
        trial_ivs = intervals[intervals["interval_type"] == "trial"]

        trial_srm = df[df["canonical_kind"] == "interval"].merge(
            trial_ivs[["interval_id", "trial_number_in_session"]],
            left_on="canonical_id",
            right_on="interval_id",
        )
        # source_record_id should equal str(trial_number_in_session)
        assert (
            trial_srm["source_record_id"]
            == trial_srm["trial_number_in_session"].astype(str)
        ).all()

    def test_events_use_trial_number_as_record_id(self, full_root):
        root, cat, project = full_root
        df = ingest_source_record_map(cat, root, project_root=project)
        events = pd.read_parquet(root / "tables" / "events.parquet")

        ev_srm = df[df["canonical_kind"] == "event"].merge(
            events[["event_id", "trial_number_in_session"]],
            left_on="canonical_id",
            right_on="event_id",
        )
        assert (
            ev_srm["source_record_id"]
            == ev_srm["trial_number_in_session"].astype(str)
        ).all()

    def test_block_intervals_use_range_notation(self, full_root):
        root, cat, project = full_root
        df = ingest_source_record_map(cat, root, project_root=project)
        intervals = pd.read_parquet(root / "tables" / "intervals.parquet")
        block_ids = set(
            intervals.loc[intervals["interval_type"] == "block", "interval_id"]
        )
        block_srm = df[df["canonical_id"].isin(block_ids)]
        # source_record_id should be "first-last" format
        for rec_id in block_srm["source_record_id"].dropna():
            assert "-" in str(rec_id), f"Expected range format, got {rec_id!r}"


# ---------------------------------------------------------------------------
# Tests — source_role
# ---------------------------------------------------------------------------


class TestSourceRole:
    def test_all_source_roles_are_created_from(self, full_root):
        root, cat, project = full_root
        df = ingest_source_record_map(cat, root, project_root=project)
        assert (df["source_role"] == "created_from").all()


# ---------------------------------------------------------------------------
# Tests — idempotency
# ---------------------------------------------------------------------------


class TestIdempotency:
    def test_second_run_no_duplicates(self, full_root):
        root, cat, project = full_root
        ingest_source_record_map(cat, root, project_root=project)
        ingest_source_record_map(cat, root, project_root=project)
        on_disk = pd.read_parquet(root / "tables" / "source_record_map.parquet")
        assert on_disk["canonical_id"].nunique() == len(on_disk)


# ---------------------------------------------------------------------------
# Integration — real clonidine_pilot data
# ---------------------------------------------------------------------------

_REAL_DATA = pytest.mark.skipif(
    not (DATA_ROOT / "raw" / "clonidine_pilot").is_dir(),
    reason="real lab data not present",
)


@_REAL_DATA
def test_integration_all_entities_covered():
    """Every clonidine event and interval has a source_record_map entry."""
    import warnings
    import yaml
    with open(CLON_CATALOG) as f:
        cat = yaml.safe_load(f)
    enrolled = {a for g in cat["groups"].values() for a in g.get("animals", [])}

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        df = ingest_source_record_map(CLON_CATALOG, DATA_ROOT, project_root=PROJECT_ROOT)

    assert df["canonical_id"].nunique() == len(df)

    events = pd.read_parquet(DATA_ROOT / "tables" / "events.parquet")
    intervals = pd.read_parquet(DATA_ROOT / "tables" / "intervals.parquet")
    events = events[events["animal_id"].isin(enrolled)]
    intervals = intervals[intervals["animal_id"].isin(enrolled)]

    srm_ids = set(df["canonical_id"])
    assert set(events["event_id"]).issubset(srm_ids)
    assert set(intervals["interval_id"]).issubset(srm_ids)


@_REAL_DATA
def test_integration_raw_file_ids_registered():
    """All raw_file_ids in source_record_map point to registered raw files."""
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        df = ingest_source_record_map(CLON_CATALOG, DATA_ROOT, project_root=PROJECT_ROOT)

    raw_files = pd.read_parquet(DATA_ROOT / "tables" / "raw_files.parquet")
    registered = set(raw_files["raw_file_id"])
    used = set(df["raw_file_id"].dropna())
    assert used.issubset(registered), f"Unregistered: {used - registered}"


# ---------------------------------------------------------------------------
# Audit fix — source_record_map raw_file_id matches the CSV the entity was
# actually extracted from (ADR-016).
# ---------------------------------------------------------------------------


@_REAL_DATA
def test_integration_srm_raw_file_matches_extracted_source_ref():
    """For every event/interval, ``source_record_map.raw_file_id`` must point
    to the *same* raw file whose path is stored in ``source_ref``.

    The pre-fix code picked the CSV one way (earliest by recording time) for
    extraction and a different way (sort by raw_file_id) for source_record_map,
    silently mapping P3319 entities to the wrong CSV. This test guards against
    that class of bug.
    """
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        srm = ingest_source_record_map(
            CLON_CATALOG, DATA_ROOT, project_root=PROJECT_ROOT
        )
    intervals = pd.read_parquet(DATA_ROOT / "tables" / "intervals.parquet")
    events = pd.read_parquet(DATA_ROOT / "tables" / "events.parquet")
    raw_files = pd.read_parquet(DATA_ROOT / "tables" / "raw_files.parquet")

    rf_path = raw_files.set_index("raw_file_id")["original_path"].to_dict()

    iv_join = intervals.merge(srm, left_on="interval_id", right_on="canonical_id")
    for _, row in iv_join.iterrows():
        path = rf_path.get(row["raw_file_id"])
        if path is None:
            continue
        assert path in row["source_ref"], (
            f"interval {row['interval_id']}: srm raw_file path {path!r} not in "
            f"source_ref {row['source_ref']!r}"
        )

    ev_join = events.merge(srm, left_on="event_id", right_on="canonical_id")
    sample = ev_join.sample(min(2000, len(ev_join)), random_state=0)
    for _, row in sample.iterrows():
        path = rf_path.get(row["raw_file_id"])
        if path is None:
            continue
        assert path in row["source_ref"], (
            f"event {row['event_id']}: srm raw_file path {path!r} not in "
            f"source_ref {row['source_ref']!r}"
        )


@_REAL_DATA
def test_integration_p3319_merged_srm_routes_per_csv():
    """SPEC: ADR-026 — P3319 / 2024-05-16 had two acquisitions (15:40 + 15:53)
    that the clonidine catalog declares as `policy: merge` (hardware reset).
    The merged session is ``P3319_S003`` (single, no suffix). Its
    ``source_record_map`` entries must reference *two* distinct raw_file_ids
    — CSV A's for trials 1..N and CSV B's for trials N+1..N+M — preserving
    per-CSV provenance even though the session is logically one record.
    """
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        srm = ingest_source_record_map(
            CLON_CATALOG, DATA_ROOT, project_root=PROJECT_ROOT
        )
    intervals = pd.read_parquet(DATA_ROOT / "tables" / "intervals.parquet")

    s003_trials = intervals[
        (intervals["session_id"] == "P3319_S003")
        & (intervals["interval_type"] == "trial")
    ]
    assert not s003_trials.empty, "P3319_S003 trial intervals missing — re-ingest needed?"

    s003_srm = srm[srm["canonical_id"].isin(s003_trials["interval_id"])]
    raw_file_ids = set(s003_srm["raw_file_id"])
    assert len(raw_file_ids) == 2, (
        f"Merged session must reference exactly 2 raw_file_ids "
        f"(CSV A and CSV B); got {raw_file_ids}"
    )


@_REAL_DATA
def test_integration_srm_ingest_run_id_populated():
    """``source_record_map.ingest_run_id`` must propagate from the owning
    ``session_source_files`` row — not be silently null (audit finding 2)."""
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        srm = ingest_source_record_map(
            CLON_CATALOG, DATA_ROOT, project_root=PROJECT_ROOT
        )
    ingest_runs = pd.read_parquet(DATA_ROOT / "tables" / "ingest_runs.parquet")

    populated = srm["ingest_run_id"].notna().sum()
    assert populated > 0, "source_record_map.ingest_run_id is entirely null"
    assert populated == len(srm), (
        f"{len(srm) - populated} of {len(srm)} source_record_map rows have a "
        f"null ingest_run_id"
    )
    registered = set(ingest_runs["ingest_run_id"])
    referenced = set(srm["ingest_run_id"].dropna())
    assert referenced.issubset(registered), (
        f"Unregistered ingest_run_ids in source_record_map: {referenced - registered}"
    )
