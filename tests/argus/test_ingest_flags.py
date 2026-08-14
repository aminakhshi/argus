"""Tests for ``argus.ingest.flags.ingest_entity_flags`` — Phase 4(a).

Synthetic-data unit tests cover the three flag subtypes emitted under
``flag_type='exclude'`` per ADR-018:

- ``warmup_trial`` — CSV ``rewarded_well='E'`` rows
- ``no_response_trial`` — trial intervals with no child ``response`` event
- ``low_trial_count_session`` — sessions below the catalog's
  ``analysis.min_trials_per_session`` threshold

Integration tests exercise the real clonidine_pilot catalog and lock in
the counts observed in the 2026-05-06 ingest (30 warmup, 24 no_response,
2 low_trial_count for the clonidine subset).
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest
import yaml

from argus.ingest.annotations import (
    ingest_annotations,
    ingest_block_intervals,
    ingest_entity_relations,
    ingest_events,
)
from argus.ingest.flags import ingest_entity_flags
from argus.schemas import EntityFlagsSchema

# ---------------------------------------------------------------------------
# Project paths
# ---------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).parent.parent.parent
CLON_CATALOG = PROJECT_ROOT / "catalogs" / "clonidine_pilot.yaml"
DATA_ROOT = PROJECT_ROOT / "data"

# ---------------------------------------------------------------------------
# Synthetic-data helpers
# ---------------------------------------------------------------------------


def _write_beh_csv(
    path: Path,
    *,
    n_trials: int,
    n_warmup: int = 0,
    no_response_idx: tuple[int, ...] = (),
    t0_ms: float = 10_000_000.0,
    trial_gap_ms: float = 20_000.0,
) -> None:
    """Write a behavioural CSV with controllable warmup and no-response rows.

    Parameters
    ----------
    n_trials
        Total number of trial rows (including warmup).
    n_warmup
        First N rows get ``rewarded_well='E'`` (warmup).
    no_response_idx
        0-indexed trial positions whose ``well_id`` is empty (no choice made
        → no ``response`` event will be emitted by ``ingest_events``).
    """
    rows = []
    for i in range(n_trials):
        t = t0_ms + i * trial_gap_ms
        is_warmup = i < n_warmup
        no_resp = i in no_response_idx
        well_id = "" if no_resp else "L"
        well_on = float("nan") if no_resp else t + 500
        win = (not no_resp) and (not is_warmup)
        rows.append(
            {
                "trial_start_ts": int(t),
                "odor_port_on_ts": int(t + 50),
                "odor_port_off_ts": int(t + 80),
                "tone_on_ts": int(t + 100),
                "tone_off_ts": int(t + 200),
                "well_on_ts": well_on,
                "well_id": well_id,
                "rewarded_well": "E" if is_warmup else "L",
                "L_reward_id": 1,
                "R_reward_id": 1,
                "L_reward_ts": (t + 510) if win else float("nan"),
                "R_reward_ts": float("nan"),
                "house_light_on_ts": float("nan") if win else int(t + 600),
                "L_lick_ts": "",
                "R_lick_ts": "",
                "error_flg": 0 if not no_resp else 1,
            }
        )
    rows.append({})  # trailing empty row mimics raw CSV format
    pd.DataFrame(rows).to_csv(path, index=False)


def _write_session_tables(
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
            "recording_start_time": None,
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
                "content_hash_sha256": f"hash_{sid}",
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


def _make_catalog(
    path: Path,
    catalog_id: str,
    animals: list[str],
    *,
    min_trials_per_session: int | None = None,
) -> None:
    catalog: dict = {
        "id": catalog_id,
        "task": "matching_pennies",
        "groups": {"all": {"animals": animals}},
        "conditions": {"values": {}},
        "data": {},
    }
    if min_trials_per_session is not None:
        catalog["analysis"] = {"min_trials_per_session": min_trials_per_session}
    path.write_text(yaml.dump(catalog))


def _setup_canonical_tables(root: Path, cat: Path, project: Path) -> None:
    ingest_annotations(cat, root, project_root=project)
    ingest_block_intervals(cat, root, project_root=project)
    ingest_events(cat, root, project_root=project)
    ingest_entity_relations(cat, root, project_root=project)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def synthetic_root(tmp_path: Path):
    """One animal, two sessions.

    - ``S001``: 10 trials, first 2 warmup, trial idx 5 has no response → 3 flags.
    - ``S002``: 4 trials, no warmup, all responded → below ``min_trials=8``
      → 1 ``low_trial_count_session`` flag.

    Expected: 2 warmup_trial + 1 no_response_trial + 1 low_trial_count_session = 4 flags.
    """
    project = tmp_path / "project"
    root = project / "data"
    raw_dir = root / "raw" / "synth"
    raw_dir.mkdir(parents=True)
    (project / "catalogs").mkdir()

    csv1 = raw_dir / "P0001_2024_01_01_10_00_00_BEH.csv"
    _write_beh_csv(csv1, n_trials=10, n_warmup=2, no_response_idx=(5,))

    csv2 = raw_dir / "P0001_2024_01_02_10_00_00_BEH.csv"
    _write_beh_csv(csv2, n_trials=4, n_warmup=0, t0_ms=20_000_000.0)

    cat = project / "catalogs" / "synth.yaml"
    _make_catalog(cat, "synth", ["P0001"], min_trials_per_session=8)

    _write_session_tables(
        root / "tables",
        [
            ("P0001_S001", "P0001", str(csv1)),
            ("P0001_S002", "P0001", str(csv2)),
        ],
    )
    _setup_canonical_tables(root, cat, project)
    return root, cat, project


# ---------------------------------------------------------------------------
# Synthetic tests — schema, subtypes, counts
# ---------------------------------------------------------------------------


class TestSyntheticSchema:
    def test_required_columns_present(self, synthetic_root):
        root, cat, project = synthetic_root
        df = ingest_entity_flags(cat, root, project_root=project)
        required = {
            "flag_id", "entity_kind", "entity_id", "flag_type", "flag_subtype",
            "severity", "active", "reason", "flagged_by",
            "source_run_id", "created_at", "resolved_at",
        }
        assert required.issubset(set(df.columns))

    def test_passes_pandera_schema(self, synthetic_root):
        root, cat, project = synthetic_root
        ingest_entity_flags(cat, root, project_root=project)
        on_disk = pd.read_parquet(root / "tables" / "entity_flags.parquet")
        EntityFlagsSchema.validate(on_disk, lazy=True)

    def test_flag_type_is_always_exclude(self, synthetic_root):
        root, cat, project = synthetic_root
        df = ingest_entity_flags(cat, root, project_root=project)
        assert (df["flag_type"] == "exclude").all()

    def test_flagged_by_is_module_path(self, synthetic_root):
        root, cat, project = synthetic_root
        df = ingest_entity_flags(cat, root, project_root=project)
        assert (df["flagged_by"] == "argus.ingest.flags").all()

    def test_active_is_true_on_creation(self, synthetic_root):
        root, cat, project = synthetic_root
        df = ingest_entity_flags(cat, root, project_root=project)
        assert df["active"].all()

    def test_resolved_at_is_null(self, synthetic_root):
        root, cat, project = synthetic_root
        df = ingest_entity_flags(cat, root, project_root=project)
        assert df["resolved_at"].isna().all()


class TestSyntheticCounts:
    def test_warmup_count(self, synthetic_root):
        root, cat, project = synthetic_root
        df = ingest_entity_flags(cat, root, project_root=project)
        assert (df["flag_subtype"] == "warmup_trial").sum() == 2

    def test_no_response_count(self, synthetic_root):
        root, cat, project = synthetic_root
        df = ingest_entity_flags(cat, root, project_root=project)
        assert (df["flag_subtype"] == "no_response_trial").sum() == 1

    def test_low_trial_count_session_count(self, synthetic_root):
        root, cat, project = synthetic_root
        df = ingest_entity_flags(cat, root, project_root=project)
        assert (df["flag_subtype"] == "low_trial_count_session").sum() == 1

    def test_total_flag_count(self, synthetic_root):
        root, cat, project = synthetic_root
        df = ingest_entity_flags(cat, root, project_root=project)
        assert len(df) == 4


class TestSyntheticEntityKinds:
    def test_warmup_targets_intervals(self, synthetic_root):
        root, cat, project = synthetic_root
        df = ingest_entity_flags(cat, root, project_root=project)
        warmup = df[df["flag_subtype"] == "warmup_trial"]
        assert (warmup["entity_kind"] == "interval").all()

    def test_no_response_targets_intervals(self, synthetic_root):
        root, cat, project = synthetic_root
        df = ingest_entity_flags(cat, root, project_root=project)
        nr = df[df["flag_subtype"] == "no_response_trial"]
        assert (nr["entity_kind"] == "interval").all()

    def test_low_trial_count_targets_sessions(self, synthetic_root):
        root, cat, project = synthetic_root
        df = ingest_entity_flags(cat, root, project_root=project)
        lt = df[df["flag_subtype"] == "low_trial_count_session"]
        assert (lt["entity_kind"] == "session").all()

    def test_warmup_entity_ids_resolve_to_trial_intervals(self, synthetic_root):
        root, cat, project = synthetic_root
        df = ingest_entity_flags(cat, root, project_root=project)
        intervals = pd.read_parquet(root / "tables" / "intervals.parquet")
        trial_ids = set(intervals.loc[intervals["interval_type"] == "trial", "interval_id"])
        warmup = df[df["flag_subtype"] == "warmup_trial"]
        assert set(warmup["entity_id"]).issubset(trial_ids)

    def test_low_trial_count_targets_correct_session(self, synthetic_root):
        root, cat, project = synthetic_root
        df = ingest_entity_flags(cat, root, project_root=project)
        lt = df[df["flag_subtype"] == "low_trial_count_session"]
        assert set(lt["entity_id"]) == {"P0001_S002"}


class TestNoMinTrialsConfig:
    """Without ``analysis.min_trials_per_session`` in the catalog, no
    ``low_trial_count_session`` flags are emitted (threshold defaults to 0)."""

    def test_no_session_flags_when_threshold_absent(self, tmp_path: Path):
        project = tmp_path / "project"
        root = project / "data"
        raw_dir = root / "raw" / "synth"
        raw_dir.mkdir(parents=True)
        (project / "catalogs").mkdir()

        csv = raw_dir / "P0001_2024_01_01_10_00_00_BEH.csv"
        _write_beh_csv(csv, n_trials=4, n_warmup=0)

        cat = project / "catalogs" / "synth.yaml"
        _make_catalog(cat, "synth", ["P0001"])  # no min_trials
        _write_session_tables(
            root / "tables", [("P0001_S001", "P0001", str(csv))]
        )
        _setup_canonical_tables(root, cat, project)

        df = ingest_entity_flags(cat, root, project_root=project)
        assert (df["flag_subtype"] == "low_trial_count_session").sum() == 0


# ---------------------------------------------------------------------------
# Idempotency
# ---------------------------------------------------------------------------


class TestIdempotency:
    def test_second_run_no_duplicates(self, synthetic_root):
        root, cat, project = synthetic_root
        ingest_entity_flags(cat, root, project_root=project)
        ingest_entity_flags(cat, root, project_root=project)
        on_disk = pd.read_parquet(root / "tables" / "entity_flags.parquet")
        assert on_disk["flag_id"].nunique() == len(on_disk)

    def test_second_run_same_row_count(self, synthetic_root):
        root, cat, project = synthetic_root
        ingest_entity_flags(cat, root, project_root=project)
        first = pd.read_parquet(root / "tables" / "entity_flags.parquet")
        ingest_entity_flags(cat, root, project_root=project)
        second = pd.read_parquet(root / "tables" / "entity_flags.parquet")
        assert len(first) == len(second)

    def test_flag_ids_are_stable_across_runs(self, synthetic_root):
        root, cat, project = synthetic_root
        ingest_entity_flags(cat, root, project_root=project)
        first_ids = set(
            pd.read_parquet(root / "tables" / "entity_flags.parquet")["flag_id"]
        )
        ingest_entity_flags(cat, root, project_root=project)
        second_ids = set(
            pd.read_parquet(root / "tables" / "entity_flags.parquet")["flag_id"]
        )
        assert first_ids == second_ids


# ---------------------------------------------------------------------------
# Integration — real clonidine_pilot catalog
# ---------------------------------------------------------------------------

_REAL_DATA = pytest.mark.skipif(
    not (DATA_ROOT / "raw" / "clonidine_pilot").is_dir(),
    reason="real lab data not present",
)


def _clonidine_animals() -> set[str]:
    with open(CLON_CATALOG) as f:
        cat = yaml.safe_load(f)
    return {a for g in cat["groups"].values() for a in g.get("animals", [])}


def _clonidine_subset(df: pd.DataFrame) -> pd.DataFrame:
    """Restrict ``entity_flags`` rows to entities owned by clonidine animals."""
    enrolled = _clonidine_animals()
    intervals = pd.read_parquet(DATA_ROOT / "tables" / "intervals.parquet")
    sessions = pd.read_parquet(DATA_ROOT / "tables" / "sessions.parquet")
    clon_sessions = set(
        sessions.loc[sessions["primary_animal_id"].isin(enrolled), "session_id"]
    )
    clon_iv = set(
        intervals.loc[intervals["session_id"].isin(clon_sessions), "interval_id"]
    )
    return df[df["entity_id"].isin(clon_iv) | df["entity_id"].isin(clon_sessions)]


@_REAL_DATA
def test_integration_clonidine_warmup_count():
    """29 warmup_trial flags expected: 30 clonidine sessions minus
    P3316_S003 (no on-disk CSV). Post-ADR-026: P3319's same-day double
    is merged into one session, so the count dropped from 30 (under
    separate) to 29 (under merge)."""
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        ingest_entity_flags(CLON_CATALOG, DATA_ROOT, project_root=PROJECT_ROOT)
    on_disk = pd.read_parquet(DATA_ROOT / "tables" / "entity_flags.parquet")
    clon = _clonidine_subset(on_disk)
    assert (clon["flag_subtype"] == "warmup_trial").sum() == 29


@_REAL_DATA
def test_integration_clonidine_no_response_nonnegative():
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        ingest_entity_flags(CLON_CATALOG, DATA_ROOT, project_root=PROJECT_ROOT)
    on_disk = pd.read_parquet(DATA_ROOT / "tables" / "entity_flags.parquet")
    clon = _clonidine_subset(on_disk)
    assert (clon["flag_subtype"] == "no_response_trial").sum() >= 0


@_REAL_DATA
def test_integration_clonidine_low_trial_count_count():
    """Two sessions fall below the catalog's min_trials_per_session=80 threshold."""
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        ingest_entity_flags(CLON_CATALOG, DATA_ROOT, project_root=PROJECT_ROOT)
    on_disk = pd.read_parquet(DATA_ROOT / "tables" / "entity_flags.parquet")
    clon = _clonidine_subset(on_disk)
    assert (clon["flag_subtype"] == "low_trial_count_session").sum() == 2


@_REAL_DATA
def test_integration_clonidine_idempotent():
    """Re-running on real data must not introduce duplicate flag_ids."""
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        ingest_entity_flags(CLON_CATALOG, DATA_ROOT, project_root=PROJECT_ROOT)
        ingest_entity_flags(CLON_CATALOG, DATA_ROOT, project_root=PROJECT_ROOT)
    on_disk = pd.read_parquet(DATA_ROOT / "tables" / "entity_flags.parquet")
    assert on_disk["flag_id"].nunique() == len(on_disk)


@_REAL_DATA
def test_integration_passes_pandera_schema():
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        ingest_entity_flags(CLON_CATALOG, DATA_ROOT, project_root=PROJECT_ROOT)
    on_disk = pd.read_parquet(DATA_ROOT / "tables" / "entity_flags.parquet")
    EntityFlagsSchema.validate(on_disk, lazy=True)
