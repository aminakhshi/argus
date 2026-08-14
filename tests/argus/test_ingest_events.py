"""Tests for argus.ingest.annotations.ingest_events — Phase 3 event ingest.

Unit tests use minimal synthetic behavioral CSVs (no real lab data).
Integration tests use the real clonidine_pilot catalog (skipped if data absent).
"""

from __future__ import annotations

import math
from pathlib import Path

import pandas as pd
import pytest
import yaml

from argus.ids import is_event_id
from argus.ingest.annotations import ingest_events

# ---------------------------------------------------------------------------
# Project paths
# ---------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).parent.parent.parent
CLON_CATALOG = PROJECT_ROOT / "catalogs" / "clonidine_pilot.yaml"
DATA_ROOT = PROJECT_ROOT / "data"

# ---------------------------------------------------------------------------
# Synthetic fixture helpers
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
    win_mask: list[bool] | None = None,
    sides: list[str] | None = None,
) -> None:
    """Write a minimal behavioral CSV parseable by mp_analysis.io.load_session.

    Each trial has: trial_start_ts, tone_on_ts (+100 ms), well_on_ts (+500 ms),
    L_reward_ts or R_reward_ts (+510 ms on wins), empty lick columns.
    Adds an empty trailing row (load_session drops it).
    """
    if win_mask is None:
        win_mask = [i % 2 == 0 for i in range(n_trials)]
    if sides is None:
        sides = ["L" if i % 2 == 0 else "R" for i in range(n_trials)]

    rows = []
    for i in range(n_trials):
        t_start = t0_ms + i * trial_gap_ms
        side = sides[i]
        win = win_mask[i]
        row = {
            "trial_start_ts": int(t_start),
            "odor_port_on_ts": int(t_start + 50),
            "odor_port_off_ts": int(t_start + 80),
            "tone_on_ts": int(t_start + 100),
            "tone_off_ts": int(t_start + 200),
            "well_on_ts": int(t_start + 500),
            "well_id": side,
            "L_reward_ts": (t_start + 510) if (win and side == "L") else float("nan"),
            "R_reward_ts": (t_start + 510) if (win and side == "R") else float("nan"),
            # house_light_on fires iff trial was unrewarded.
            "house_light_on_ts": float("nan") if win else int(t_start + 600),
            "L_lick_ts": "",
            "R_lick_ts": "",
            "error_flg": 0 if win else 1,
        }
        rows.append(row)
    rows.append({})  # trailing empty row dropped by load_session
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


@pytest.fixture
def synthetic_root(tmp_path: Path):
    """3 trials: alternating L/R wins, no lick data."""
    project = tmp_path / "project"
    root = project / "data"
    raw_dir = project / "data" / "raw" / "exp01"
    raw_dir.mkdir(parents=True)
    (project / "catalogs").mkdir()

    csv1 = raw_dir / "P0001_2024_01_01_10_00_00_BEH.csv"
    _write_beh_csv(csv1, n_trials=3, win_mask=[True, False, True], sides=["L", "R", "L"])

    cat_path = project / "catalogs" / "exp01.yaml"
    _make_catalog(cat_path, "exp01", ["P0001"])
    _make_tables(root / "tables", [("P0001_S001", "P0001", str(csv1))])

    return root, cat_path, project


# ---------------------------------------------------------------------------
# Unit tests — event IDs
# ---------------------------------------------------------------------------


class TestEventIds:
    def test_all_ids_are_valid(self, synthetic_root):
        root, cat, project = synthetic_root
        df = ingest_events(cat, root, project_root=project)
        assert df["event_id"].apply(is_event_id).all()

    def test_ids_are_unique(self, synthetic_root):
        root, cat, project = synthetic_root
        df = ingest_events(cat, root, project_root=project)
        assert df["event_id"].nunique() == len(df)

    def test_id_encodes_session(self, synthetic_root):
        root, cat, project = synthetic_root
        df = ingest_events(cat, root, project_root=project)
        assert df["event_id"].str.startswith("P0001_S001").all()


# ---------------------------------------------------------------------------
# Unit tests — event counts
# ---------------------------------------------------------------------------


class TestEventCounts:
    def test_one_nose_poke_per_trial(self, synthetic_root):
        # ADR-017: nose_poke is exactly_one per trial.
        root, cat, project = synthetic_root
        df = ingest_events(cat, root, project_root=project)
        nps = df[df["event_type"] == "nose_poke"]
        assert len(nps) == 3

    def test_one_cue_per_trial(self, synthetic_root):
        root, cat, project = synthetic_root
        df = ingest_events(cat, root, project_root=project)
        cues = df[df["event_type"] == "cue"]
        assert len(cues) == 3  # 3 trials

    def test_one_response_per_trial(self, synthetic_root):
        root, cat, project = synthetic_root
        df = ingest_events(cat, root, project_root=project)
        responses = df[df["event_type"] == "response"]
        assert len(responses) == 3

    def test_reward_count_matches_wins(self, synthetic_root):
        root, cat, project = synthetic_root
        df = ingest_events(cat, root, project_root=project)
        rewards = df[df["event_type"] == "reward"]
        assert len(rewards) == 2  # trials 1 and 3 are wins

    def test_no_licks_when_csv_has_none(self, synthetic_root):
        root, cat, project = synthetic_root
        df = ingest_events(cat, root, project_root=project)
        licks = df[df["event_type"] == "lick"]
        assert len(licks) == 0

    # Pass 4 / Q-iti-1 (2026-05-21): three new event roles added to
    # task_schemas/matching_pennies.yaml — house_light_on (loss trials only),
    # odor_port_off (every trial), tone_off (every trial, may be multi-value
    # in real data but is single-value in the synthetic fixture).
    # SPEC: task_schemas/matching_pennies.yaml events.house_light_on /
    #       events.odor_port_off / events.tone_off
    def test_house_light_on_emitted_only_on_loss_trials(self, synthetic_root):
        root, cat, project = synthetic_root
        df = ingest_events(cat, root, project_root=project)
        # synthetic_root: 3 trials, win_mask=[True, False, True] → 1 loss.
        hl = df[df["event_type"] == "house_light_on"]
        assert len(hl) == 1
        assert hl["trial_number_in_session"].iloc[0] == 2

    def test_odor_port_off_one_per_trial(self, synthetic_root):
        root, cat, project = synthetic_root
        df = ingest_events(cat, root, project_root=project)
        op_off = df[df["event_type"] == "odor_port_off"]
        assert len(op_off) == 3  # exactly_one per trial × 3 trials

    def test_tone_off_one_per_trial_in_synthetic(self, synthetic_root):
        """Synthetic CSV has single-value tone_off_ts; real CSVs are multi-value."""
        root, cat, project = synthetic_root
        df = ingest_events(cat, root, project_root=project)
        toff = df[df["event_type"] == "tone_off"]
        assert len(toff) == 3  # one ts per trial in synthetic fixture


# ---------------------------------------------------------------------------
# Unit tests — event ordering and timing
# ---------------------------------------------------------------------------


class TestEventTiming:
    def test_no_negative_time_s(self, synthetic_root):
        root, cat, project = synthetic_root
        df = ingest_events(cat, root, project_root=project)
        assert (df["time_s"] >= 0).all()

    def test_cue_before_response_within_trial(self, synthetic_root):
        root, cat, project = synthetic_root
        df = ingest_events(cat, root, project_root=project)
        for trial_num in df["trial_number_in_session"].unique():
            trial_ev = df[df["trial_number_in_session"] == trial_num]
            cue_t = trial_ev.loc[trial_ev["event_type"] == "cue", "time_s"].iloc[0]
            resp_t = trial_ev.loc[trial_ev["event_type"] == "response", "time_s"].iloc[0]
            assert cue_t < resp_t

    def test_nose_poke_before_cue_within_trial(self, synthetic_root):
        # ADR-017: nose-poke (odor port entry) precedes the cue tone on every trial.
        root, cat, project = synthetic_root
        df = ingest_events(cat, root, project_root=project)
        for trial_num in df["trial_number_in_session"].unique():
            trial_ev = df[df["trial_number_in_session"] == trial_num]
            np_t = trial_ev.loc[trial_ev["event_type"] == "nose_poke", "time_s"].iloc[0]
            cue_t = trial_ev.loc[trial_ev["event_type"] == "cue", "time_s"].iloc[0]
            assert np_t < cue_t

    def test_reward_after_response_within_trial(self, synthetic_root):
        root, cat, project = synthetic_root
        df = ingest_events(cat, root, project_root=project)
        for trial_num in df["trial_number_in_session"].unique():
            trial_ev = df[df["trial_number_in_session"] == trial_num]
            reward_rows = trial_ev[trial_ev["event_type"] == "reward"]
            if reward_rows.empty:
                continue
            resp_t = trial_ev.loc[trial_ev["event_type"] == "response", "time_s"].iloc[0]
            reward_t = reward_rows["time_s"].iloc[0]
            assert reward_t >= resp_t

    def test_first_trial_cue_near_zero(self, synthetic_root):
        root, cat, project = synthetic_root
        df = ingest_events(cat, root, project_root=project)
        first_cue = df[(df["event_type"] == "cue") & (df["trial_number_in_session"] == 1)]
        assert first_cue["time_s"].iloc[0] == pytest.approx(0.1)  # +100 ms


# ---------------------------------------------------------------------------
# Unit tests — event metadata
# ---------------------------------------------------------------------------


class TestEventMetadata:
    def test_response_label_matches_side(self, synthetic_root):
        root, cat, project = synthetic_root
        df = ingest_events(cat, root, project_root=project)
        responses = df[df["event_type"] == "response"].sort_values("trial_number_in_session")
        assert list(responses["label"]) == ["L", "R", "L"]

    def test_reward_label_matches_side(self, synthetic_root):
        root, cat, project = synthetic_root
        df = ingest_events(cat, root, project_root=project)
        rewards = df[df["event_type"] == "reward"].sort_values("trial_number_in_session")
        assert list(rewards["label"]) == ["L", "L"]  # trials 1 and 3 both chose L

    def test_cue_label_is_none(self, synthetic_root):
        root, cat, project = synthetic_root
        df = ingest_events(cat, root, project_root=project)
        cues = df[df["event_type"] == "cue"]
        assert cues["label"].isna().all()

    def test_annotation_status_provisional(self, synthetic_root):
        root, cat, project = synthetic_root
        df = ingest_events(cat, root, project_root=project)
        assert (df["annotation_status"] == "provisional").all()


# ---------------------------------------------------------------------------
# Unit tests — lick parsing
# ---------------------------------------------------------------------------


class TestLickParsing:
    def test_licks_extracted_from_csv(self, tmp_path: Path):
        """L_lick_ts with 3 valid timestamps → 3 lick event rows."""
        project = tmp_path / "project"
        root = project / "data"
        raw_dir = project / "data" / "raw" / "exp02"
        raw_dir.mkdir(parents=True)
        (project / "catalogs").mkdir()

        t0 = 5_000_000.0
        # One trial: lick 3 times on L after tone
        rows = [
            {
                "trial_start_ts": int(t0),
                "odor_port_on_ts": int(t0 + 50),
                "odor_port_off_ts": int(t0 + 80),
                "tone_on_ts": int(t0 + 100),
                "tone_off_ts": int(t0 + 200),
                "well_on_ts": int(t0 + 500),
                "well_id": "L",
                "L_reward_ts": t0 + 510,
                "R_reward_ts": float("nan"),
                "house_light_on_ts": float("nan"),  # rewarded trial → no house light
                "L_lick_ts": f"{int(t0+600)} {int(t0+700)} {int(t0+800)}",
                "R_lick_ts": "",
                "error_flg": 0,
            },
            {},  # trailing empty row
        ]
        csv_path = raw_dir / "P0010_2024_01_01_10_00_00_BEH.csv"
        pd.DataFrame(rows).to_csv(csv_path, index=False)

        cat_path = project / "catalogs" / "exp02.yaml"
        _make_catalog(cat_path, "exp02", ["P0010"])
        _make_tables(root / "tables", [("P0010_S001", "P0010", str(csv_path))])

        df = ingest_events(cat_path, root, project_root=project)
        licks = df[df["event_type"] == "lick"]
        assert len(licks) == 3
        assert (licks["label"] == "L").all()
        # Times should be 0.6, 0.7, 0.8 s
        assert licks["time_s"].tolist() == pytest.approx([0.6, 0.7, 0.8])

    def test_pre_session_licks_filtered(self, tmp_path: Path):
        """Lick timestamps before t0 (negative session time) are dropped."""
        project = tmp_path / "project"
        root = project / "data"
        raw_dir = project / "data" / "raw" / "exp03"
        raw_dir.mkdir(parents=True)
        (project / "catalogs").mkdir()

        t0 = 5_000_000.0
        # Three lick timestamps: one before t0 (negative), two after
        rows = [
            {
                "trial_start_ts": int(t0),
                "odor_port_on_ts": int(t0 + 50),
                "odor_port_off_ts": int(t0 + 80),
                "tone_on_ts": int(t0 + 100),
                "tone_off_ts": int(t0 + 200),
                "well_on_ts": int(t0 + 500),
                "well_id": "R",
                "L_reward_ts": float("nan"),
                "R_reward_ts": t0 + 510,
                "house_light_on_ts": float("nan"),  # rewarded
                "L_lick_ts": "",
                "R_lick_ts": f"{int(t0 - 1000)} {int(t0 + 600)} {int(t0 + 700)}",
                "error_flg": 0,
            },
            {},
        ]
        csv_path = raw_dir / "P0011_2024_01_01_10_00_00_BEH.csv"
        pd.DataFrame(rows).to_csv(csv_path, index=False)

        cat_path = project / "catalogs" / "exp03.yaml"
        _make_catalog(cat_path, "exp03", ["P0011"])
        _make_tables(root / "tables", [("P0011_S001", "P0011", str(csv_path))])

        df = ingest_events(cat_path, root, project_root=project)
        licks = df[df["event_type"] == "lick"]
        assert len(licks) == 2  # pre-session lick dropped
        assert (licks["time_s"] >= 0).all()


# ---------------------------------------------------------------------------
# Unit tests — idempotency
# ---------------------------------------------------------------------------


class TestIdempotency:
    def test_second_run_no_duplicates(self, synthetic_root):
        root, cat, project = synthetic_root
        ingest_events(cat, root, project_root=project)
        ingest_events(cat, root, project_root=project)
        on_disk = pd.read_parquet(root / "tables" / "events.parquet")
        assert on_disk["event_id"].nunique() == len(on_disk)


# ---------------------------------------------------------------------------
# Integration tests — real clonidine_pilot data
# ---------------------------------------------------------------------------

_REAL_DATA = pytest.mark.skipif(
    not (DATA_ROOT / "raw" / "clonidine_pilot").is_dir(),
    reason="real lab data not present",
)


@_REAL_DATA
def test_integration_event_counts():
    """Clonidine pilot: exactly 1 cue per trial; responses ≤ trials (timeouts allowed)."""
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        df = ingest_events(CLON_CATALOG, DATA_ROOT, project_root=PROJECT_ROOT)

    assert len(df) > 0
    assert df["event_id"].apply(is_event_id).all()
    assert df["event_id"].nunique() == len(df)

    for session_id, grp in df.groupby("session_id"):
        n_trials = grp["trial_number_in_session"].nunique()
        n_nose_pokes = (grp["event_type"] == "nose_poke").sum()
        n_cues = (grp["event_type"] == "cue").sum()
        n_responses = (grp["event_type"] == "response").sum()
        # ADR-017: nose_poke is exactly_one per trial (required).
        assert n_nose_pokes == n_trials, f"{session_id}: {n_nose_pokes} nose_pokes for {n_trials} trials"
        # Cue fires on every trial; response may be absent on timeout trials
        assert n_cues == n_trials, f"{session_id}: {n_cues} cues for {n_trials} trials"
        assert n_responses <= n_trials, f"{session_id}: {n_responses} responses > {n_trials} trials"


@_REAL_DATA
def test_integration_reward_equals_wins():
    """Reward event count per session matches winning trial count from the raw CSV."""
    import warnings
    import mp_analysis.io as mp_io

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        df = ingest_events(CLON_CATALOG, DATA_ROOT, project_root=PROJECT_ROOT)

    # Load session→[CSV paths] from the registry. Merged sessions (ADR-026)
    # have two CSVs per session_id; the per-session win count must be summed
    # across all CSVs to match the events extracted from both halves.
    rf = pd.read_parquet(DATA_ROOT / "tables" / "raw_files.parquet")
    ssf = pd.read_parquet(DATA_ROOT / "tables" / "session_source_files.parquet")
    csv_rows = (
        ssf[ssf["role"] == "primary_behavior"]
        .merge(rf[["raw_file_id", "original_path", "original_filename"]], on="raw_file_id")
        .query("original_filename.str.lower().str.endswith('.csv')", engine="python")
        .sort_values(["session_id", "raw_file_id"])
    )
    csv_map: dict[str, list[str]] = (
        csv_rows.groupby("session_id")["original_path"].apply(list).to_dict()
    )

    for session_id, grp in df.groupby("session_id"):
        paths = csv_map.get(session_id)
        if not paths:
            continue
        # original_path is data-root-relative (ADR-043): resolve under DATA_ROOT.
        n_wins = sum(
            int((mp_io.load_session(DATA_ROOT / p)["error_flg"] == 0).sum())
            for p in paths
        )
        n_rewards = int((grp["event_type"] == "reward").sum())
        assert n_rewards == n_wins, (
            f"{session_id}: {n_rewards} reward events but {n_wins} wins "
            f"across {len(paths)} CSV(s)"
        )


@_REAL_DATA
def test_integration_no_negative_times():
    """No event has a negative session time."""
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        df = ingest_events(CLON_CATALOG, DATA_ROOT, project_root=PROJECT_ROOT)
    assert (df["time_s"] >= 0).all()


# SPEC: ADR-026 "hardware reset" semantic for same-day-double merge
# SPEC: TaskSchemasSchema cardinality_per_interval='exactly_one' contract
#       (DATA_ARCHITECTURE_v0.35.md §"task_schemas.parquet" line 437)
# SPEC: PROGRESS.md journal 2026-05-11 — wall-clock-overlap diagnosis
@_REAL_DATA
def test_integration_no_exactly_one_cardinality_violations():
    """Regression guard: after ingest, no trial in any session has >1 event
    for any task_schema role declared as ``cardinality_per_interval='exactly_one'``.

    Pinned by the 2026-05-11 incident: pre-fix, the merged session P3319_S003
    had 61 trials with multiple nose_poke events because the wall-clock-gap
    offset placed CSV B inside CSV A's recording window. The new
    ``_compute_merge_offset_s`` puts CSV B strictly after CSV A's last
    activity; this test fails if that invariant ever regresses.
    """
    tables_dir = DATA_ROOT / "tables"
    events = pd.read_parquet(tables_dir / "events.parquet")
    relations = pd.read_parquet(tables_dir / "entity_relations.parquet")
    task_schemas = pd.read_parquet(tables_dir / "task_schemas.parquet")

    child = relations[
        (relations["relation_type"] == "child_of")
        & (relations["source_kind"] == "event")
    ][["source_id", "target_id"]].rename(
        columns={"source_id": "event_id", "target_id": "trial_id"}
    )
    events_with_trial = events.merge(child, on="event_id", how="inner")

    exactly_one_types = task_schemas.loc[
        task_schemas["cardinality_per_interval"] == "exactly_one",
        "event_type",
    ].unique().tolist()

    for et in exactly_one_types:
        counts = (
            events_with_trial[events_with_trial["event_type"] == et]
            .groupby("trial_id")
            .size()
        )
        violators = counts[counts > 1]
        assert violators.empty, (
            f"event_type={et!r} declares cardinality_per_interval='exactly_one' "
            f"but {len(violators)} trial(s) have multiple {et} events. "
            f"Sample violators: {violators.index.tolist()[:5]}"
        )


# SPEC: ARGUS_v0.35_DECISIONS.md §ADR-029 — well_off event role
# SPEC: task_schemas/matching_pennies.yaml — well_off cardinality_per_trial=many
@_REAL_DATA
def test_integration_well_off_events_emitted():
    """well_off events fire for both L and R wells, with valid timestamps."""
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        df = ingest_events(CLON_CATALOG, DATA_ROOT, project_root=PROJECT_ROOT)
    well_off = df[df["event_type"] == "well_off"]
    assert len(well_off) > 0, "ingest emitted no well_off events"
    labels = set(well_off["label"].dropna().unique())
    assert labels == {"L", "R"}, f"unexpected well_off labels: {labels}"
    assert (well_off["time_s"] >= 0).all(), "well_off events have negative time_s"
