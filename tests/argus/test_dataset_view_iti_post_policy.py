"""Tests for ``Dataset.view`` post-policy ITI recompute.

# SPEC: docs/dev/migration_horizon1/ARGUS_v0.35_PROGRESS.md journal 2026-05-22 (round 4) — Q-iti-2
#       answer (a): skip flagged trials when picking previous-trial
#       reinforcement reference.
# SPEC: src/argus/dataset.py Dataset._recompute_iti_post_policy — read-time
#       projection layer; canonical view on disk stays anchored over all
#       canonical trials per ADR-018.
# SPEC: src/argus/views/trials.py _compute_iti_from_reinforcement — shared
#       math between view-build and read-time recompute.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from argus import Dataset


def _make_trials_view_fixture(tmp_path: Path) -> Dataset:
    """Two sessions × 5 trials each, with ITIs spaced for easy assertion.

    Session S1: trial 1 at t=0s, trial 2 at t=10s, trial 3 at t=20s,
                trial 4 at t=30s, trial 5 at t=40s.
    Reinforcement at t = nose_poke + 1s for each trial.

    With no flags, iti_s = [NaN, 9, 9, 9, 9] per session
        (trial K nose_poke - trial K-1 reinforcement = 10 - 1 = 9).
    """
    tables = tmp_path / "tables"
    views = tmp_path / "views"
    tables.mkdir(parents=True, exist_ok=True)
    views.mkdir(parents=True, exist_ok=True)

    rows: list[dict] = []
    uid = 0
    for sess in ("S1", "S2"):
        for k in range(1, 6):  # trial_number_in_session: 1..5
            uid += 1
            nose_poke_s = float((k - 1) * 10)        # 0, 10, 20, 30, 40
            reinforcement_s = nose_poke_s + 1.0     # 1, 11, 21, 31, 41
            rows.append({
                "trial_id": f"T_{sess}_{k:03d}",
                "session_id": sess,
                "block_id": f"{sess}_B1",
                "trial_number_in_session": k,
                "trial_number_in_block": k,
                "animal_id": "A",
                "group_id": "synth/exp",
                "task_id": "matching_pennies",
                "condition": "none",
                "trial_number_in_animal": uid,
                "session_number_in_animal": 1 if sess == "S1" else 2,
                "block_number_in_session": 1,
                "trials_since_block_start": k - 1,
                "session_elapsed_time_s": nose_poke_s,
                "reinforcement_time_s": reinforcement_s,
                # Canonical iti_s = nose_poke[k] - reinforcement[k-1]
                # = 10*(k-1) - (10*(k-2) + 1) = 9 for k>=2, NaN for k==1.
                "iti_s": np.nan if k == 1 else 9.0,
                "log_iti_s": np.nan if k == 1 else float(np.log10(9.0)),
                "nose_poke_time_s": nose_poke_s,
                "np_delay_time_s": 0.5,
                "reward_delay_time_s": 0.3,
                "response_time_s": 1.0,
                "reward_delivered": True,
                "choice": "L" if k % 2 == 0 else "R",
                "sampled_both_wells": 0.0,
                "trial_flags": tuple(),
            })

    trials = pd.DataFrame(rows)
    for c in ("trial_number_in_session", "trial_number_in_animal",
              "session_number_in_animal", "block_number_in_session",
              "trial_number_in_block", "trials_since_block_start"):
        trials[c] = trials[c].astype("Int64")
    trials.to_parquet(views / "trials.parquet", index=False)

    pd.DataFrame([{
        "view_name": "trials",
        "view_build_id": "VIEW_iti_post_policy_001",
        "schema_version": "trials_view_v1",
        "source_table_hashes_json": json.dumps({}),
        "feature_versions_json": None,
        "flag_policy_id": "default_view_v1",
        "built_at": "2026-05-22T00:00:00Z",
        "built_by": "test",
        "notes": None,
    }]).to_parquet(tables / "view_manifest.parquet", index=False)

    return Dataset(tmp_path)


def _write_flags(ds: Dataset, flags: list[dict]) -> None:
    path = ds.tables_dir / "entity_flags.parquet"
    pd.DataFrame(flags).to_parquet(path, index=False)


# ---------------------------------------------------------------------------
# No flags → policy-aware view matches canonical bit-for-bit
# ---------------------------------------------------------------------------


def test_iti_unchanged_when_no_flagged_trials(tmp_path: Path) -> None:
    ds = _make_trials_view_fixture(tmp_path)
    # No entity_flags.parquet → policy is a no-op on iti recompute.
    canonical = ds.view("trials", assert_fresh=False, flag_policy=None)
    filtered = ds.view("trials", assert_fresh=False, flag_policy="default_view_v1")
    pd.testing.assert_series_equal(
        canonical["iti_s"].reset_index(drop=True),
        filtered["iti_s"].reset_index(drop=True),
        check_names=False,
    )
    pd.testing.assert_series_equal(
        canonical["log_iti_s"].reset_index(drop=True),
        filtered["log_iti_s"].reset_index(drop=True),
        check_names=False,
    )


def test_iti_unchanged_when_flag_policy_None(tmp_path: Path) -> None:
    """``flag_policy=None`` returns canonical iti even when flags exist."""
    ds = _make_trials_view_fixture(tmp_path)
    _write_flags(ds, [{
        "flag_id": "F_1",
        "entity_kind": "interval",
        "entity_id": "T_S1_002",
        "flag_type": "exclude",
        "flag_subtype": "no_response_trial",
        "annotation_run_id": None,
        "active": True,
        "annotated_at": "2026-05-22T00:00:00Z",
        "annotated_by": "test",
        "source_run_id": None,
        "created_at": "2026-05-22T00:00:00Z",
        "resolved_at": None,
    }])
    # canonical: all 5 trials per session, iti_s = [NaN, 9, 9, 9, 9].
    canonical = ds.view("trials", assert_fresh=False, flag_policy=None)
    s1 = canonical[canonical["session_id"] == "S1"].sort_values("trial_number_in_session")
    np.testing.assert_array_equal(
        s1["iti_s"].to_numpy(), np.array([np.nan, 9.0, 9.0, 9.0, 9.0])
    )


# ---------------------------------------------------------------------------
# Flagged trial in the middle → next surviving trial's iti references previous
# surviving trial's reinforcement, not the dropped trial's.
# ---------------------------------------------------------------------------


def test_iti_recomputed_after_policy_drops_a_middle_trial(tmp_path: Path) -> None:
    """Drop S1 trial 3. Surviving sequence is [1, 2, 4, 5].
    Trial 4's new iti = nose_poke[4] - reinforcement[2] = 30 - 11 = 19s
    (not 30 - 21 = 9s as in the canonical view)."""
    ds = _make_trials_view_fixture(tmp_path)
    _write_flags(ds, [{
        "flag_id": "F_1",
        "entity_kind": "interval",
        "entity_id": "T_S1_003",
        "flag_type": "exclude",
        "flag_subtype": "no_response_trial",
        "annotation_run_id": None,
        "active": True,
        "annotated_at": "2026-05-22T00:00:00Z",
        "annotated_by": "test",
        "source_run_id": None,
        "created_at": "2026-05-22T00:00:00Z",
        "resolved_at": None,
    }])

    view = ds.view("trials", assert_fresh=False, flag_policy="default_view_v1")
    s1 = view[view["session_id"] == "S1"].sort_values("trial_number_in_session").reset_index(drop=True)
    # 4 surviving trials in S1 (3 was dropped).
    assert len(s1) == 4
    assert s1["trial_number_in_session"].tolist() == [1, 2, 4, 5]
    # iti_s on the surviving sequence:
    #   trial 1: NaN (first surviving)
    #   trial 2: 10 - 1 = 9.0
    #   trial 4: 30 - 11 = 19.0   ← was 9.0 in canonical
    #   trial 5: 40 - 31 = 9.0
    np.testing.assert_array_equal(
        s1["iti_s"].to_numpy(), np.array([np.nan, 9.0, 19.0, 9.0])
    )
    # log_iti_s tracks iti_s.
    np.testing.assert_array_almost_equal(
        s1["log_iti_s"].to_numpy()[1:],
        np.log10([9.0, 19.0, 9.0]),
    )
    # S2 (no flagged trials) is unchanged: iti_s = [NaN, 9, 9, 9, 9].
    s2 = view[view["session_id"] == "S2"].sort_values("trial_number_in_session").reset_index(drop=True)
    np.testing.assert_array_equal(
        s2["iti_s"].to_numpy(), np.array([np.nan, 9.0, 9.0, 9.0, 9.0])
    )


def test_first_surviving_trial_per_session_is_nan(tmp_path: Path) -> None:
    """When trial 1 of a session is flagged, trial 2 becomes the new first
    surviving trial and its iti_s is NaN."""
    ds = _make_trials_view_fixture(tmp_path)
    _write_flags(ds, [{
        "flag_id": "F_1",
        "entity_kind": "interval",
        "entity_id": "T_S1_001",
        "flag_type": "exclude",
        "flag_subtype": "warmup_trial",
        "annotation_run_id": None,
        "active": True,
        "annotated_at": "2026-05-22T00:00:00Z",
        "annotated_by": "test",
        "source_run_id": None,
        "created_at": "2026-05-22T00:00:00Z",
        "resolved_at": None,
    }])
    view = ds.view("trials", assert_fresh=False, flag_policy="default_view_v1")
    s1 = view[view["session_id"] == "S1"].sort_values("trial_number_in_session").reset_index(drop=True)
    assert s1["trial_number_in_session"].tolist() == [2, 3, 4, 5]
    # Trial 2 is now the first surviving → iti_s = NaN. Trials 3, 4, 5 keep
    # their canonical iti (their previous trials weren't dropped).
    np.testing.assert_array_equal(
        s1["iti_s"].to_numpy(), np.array([np.nan, 9.0, 9.0, 9.0])
    )


def test_iti_recomputed_after_dropping_two_consecutive_trials(tmp_path: Path) -> None:
    """Drop S1 trials 2 and 3. Surviving sequence is [1, 4, 5].
    Trial 4's new iti = nose_poke[4] - reinforcement[1] = 30 - 1 = 29s."""
    ds = _make_trials_view_fixture(tmp_path)
    _write_flags(ds, [
        {"flag_id": "F_1", "entity_kind": "interval", "entity_id": "T_S1_002",
         "flag_type": "exclude", "flag_subtype": "no_response_trial",
         "annotation_run_id": None, "active": True,
         "annotated_at": "2026-05-22T00:00:00Z", "annotated_by": "test",
         "source_run_id": None, "created_at": "2026-05-22T00:00:00Z",
         "resolved_at": None},
        {"flag_id": "F_2", "entity_kind": "interval", "entity_id": "T_S1_003",
         "flag_type": "exclude", "flag_subtype": "no_response_trial",
         "annotation_run_id": None, "active": True,
         "annotated_at": "2026-05-22T00:00:00Z", "annotated_by": "test",
         "source_run_id": None, "created_at": "2026-05-22T00:00:00Z",
         "resolved_at": None},
    ])
    view = ds.view("trials", assert_fresh=False, flag_policy="default_view_v1")
    s1 = view[view["session_id"] == "S1"].sort_values("trial_number_in_session").reset_index(drop=True)
    assert s1["trial_number_in_session"].tolist() == [1, 4, 5]
    # iti_s: [NaN, 29, 9]
    np.testing.assert_array_equal(
        s1["iti_s"].to_numpy(), np.array([np.nan, 29.0, 9.0])
    )


# ---------------------------------------------------------------------------
# Non-trial views (no reinforcement_time_s column) are unaffected.
# ---------------------------------------------------------------------------


def test_non_trial_view_is_noop(tmp_path: Path) -> None:
    """Calling _recompute_iti_post_policy on a DataFrame without
    reinforcement_time_s short-circuits (returns input unchanged)."""
    ds = _make_trials_view_fixture(tmp_path)
    df = pd.DataFrame({"some_col": [1, 2, 3]})
    out = ds._recompute_iti_post_policy(df)
    pd.testing.assert_frame_equal(out, df)
