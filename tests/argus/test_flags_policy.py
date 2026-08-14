"""Tests for :mod:`argus.flags` — flag policies + apply_flag_policy.

# SPEC: DATA_ARCHITECTURE_v0.35.md §"flag_policies.parquet" lines 584-604
# SPEC: ROADMAP §5 Phase 6 line 287 — default-action set
# SPEC: ROADMAP §5 Phase 6 line 300 (Required test #2: active exclude flag
#       drops entities under default_view_v1)
# SPEC: ROADMAP §5 Phase 6 line 301 (Required test #3: flag policy records
#       dropped entity counts)
"""

from __future__ import annotations

import json

import pandas as pd
import pytest

from argus.flags import (
    DROP,
    DROP_FOR_INFERENTIAL,
    WARN,
    FlagPolicy,
    apply_flag_policy,
    default_view_v1,
    load_policies,
    persist_policies,
)


def _flag_row(
    entity_id: str,
    flag_type: str,
    *,
    active: bool = True,
    entity_kind: str = "interval",
    severity: str = "error",
) -> dict:
    return {
        "flag_id": f"FLAG_{entity_id}_{flag_type}",
        "entity_kind": entity_kind,
        "entity_id": entity_id,
        "flag_type": flag_type,
        "flag_subtype": None,
        "severity": severity,
        "active": active,
        "reason": "test",
        "flagged_by": "test",
        "source_run_id": None,
        "created_at": "2026-05-19T00:00:00Z",
        "resolved_at": None,
    }


def _entities(*ids: str, entity_kind: str = "interval") -> pd.DataFrame:
    return pd.DataFrame({"entity_kind": [entity_kind] * len(ids), "entity_id": list(ids)})


# ---------------------------------------------------------------------------
# default_view_v1 factory
# ---------------------------------------------------------------------------


def test_default_view_v1_has_canonical_policy_id():
    policy = default_view_v1()
    assert policy.policy_id == "default_view_v1"


def test_default_view_v1_rules_match_spec_table():
    """SPEC DATA_ARCHITECTURE:598-604 default-action table."""
    policy = default_view_v1()
    assert policy.rules == {
        "exclude": DROP,
        "artifact": DROP,
        "low_quality": WARN,
        "manual_review_required": WARN,
        "provisional_annotation": DROP_FOR_INFERENTIAL,
    }


def test_default_view_v1_is_active():
    assert default_view_v1().active is True


def test_default_view_v1_rules_json_round_trips():
    policy = default_view_v1()
    decoded = json.loads(policy.rules_json)
    assert decoded == policy.rules


def test_flag_policy_rejects_unknown_action_on_access():
    policy = FlagPolicy(
        policy_id="bad_v1",
        description="bad",
        rules_json=json.dumps({"exclude": "obliterate"}),
        created_at="2026-05-19T00:00:00Z",
        active=True,
    )
    with pytest.raises(ValueError, match="unknown action"):
        _ = policy.rules


# ---------------------------------------------------------------------------
# Required test #2 — active exclude flag drops under default_view_v1
# ---------------------------------------------------------------------------


def test_active_exclude_flag_drops_entity_under_default_view_v1():
    entities = _entities("INT_001", "INT_002", "INT_003")
    flags = pd.DataFrame([_flag_row("INT_002", "exclude")])
    kept, dropped = apply_flag_policy(entities, flags, default_view_v1())
    assert list(kept["entity_id"]) == ["INT_001", "INT_003"]
    assert "INT_002" not in set(kept["entity_id"])


def test_inactive_exclude_flag_does_not_drop_entity():
    entities = _entities("INT_001", "INT_002")
    flags = pd.DataFrame([_flag_row("INT_002", "exclude", active=False)])
    kept, dropped = apply_flag_policy(entities, flags, default_view_v1())
    assert list(kept["entity_id"]) == ["INT_001", "INT_002"]
    assert dropped == {}


# ---------------------------------------------------------------------------
# Required test #3 — flag policy records dropped entity counts
# ---------------------------------------------------------------------------


def test_dropped_counts_records_per_flag_type():
    entities = _entities("INT_001", "INT_002", "INT_003", "INT_004")
    flags = pd.DataFrame(
        [
            _flag_row("INT_002", "exclude"),
            _flag_row("INT_003", "exclude"),
            _flag_row("INT_004", "artifact"),
        ]
    )
    kept, dropped = apply_flag_policy(entities, flags, default_view_v1())
    assert dropped == {"exclude": 2, "artifact": 1}
    assert list(kept["entity_id"]) == ["INT_001"]


def test_dropped_counts_empty_when_nothing_dropped():
    entities = _entities("INT_001", "INT_002")
    flags = pd.DataFrame(
        [_flag_row("INT_001", "low_quality")]  # WARN action — does not drop
    )
    kept, dropped = apply_flag_policy(entities, flags, default_view_v1())
    assert list(kept["entity_id"]) == ["INT_001", "INT_002"]
    assert dropped == {}


def test_warn_action_does_not_drop():
    entities = _entities("INT_001")
    flags = pd.DataFrame([_flag_row("INT_001", "manual_review_required")])
    kept, _ = apply_flag_policy(entities, flags, default_view_v1())
    assert list(kept["entity_id"]) == ["INT_001"]


def test_provisional_annotation_drops_under_inferential_default():
    entities = _entities("INT_001", "INT_002")
    flags = pd.DataFrame([_flag_row("INT_002", "provisional_annotation")])
    kept, dropped = apply_flag_policy(
        entities, flags, default_view_v1(), inferential=True
    )
    assert list(kept["entity_id"]) == ["INT_001"]
    assert dropped == {"provisional_annotation": 1}


def test_provisional_annotation_retained_when_not_inferential():
    entities = _entities("INT_001", "INT_002")
    flags = pd.DataFrame([_flag_row("INT_002", "provisional_annotation")])
    kept, dropped = apply_flag_policy(
        entities, flags, default_view_v1(), inferential=False
    )
    assert list(kept["entity_id"]) == ["INT_001", "INT_002"]
    assert dropped == {}


def test_apply_with_empty_flags_returns_all_entities():
    entities = _entities("INT_001", "INT_002")
    flags = pd.DataFrame(
        columns=[
            "flag_id", "entity_kind", "entity_id", "flag_type", "flag_subtype",
            "severity", "active", "reason", "flagged_by", "source_run_id",
            "created_at", "resolved_at",
        ]
    )
    kept, dropped = apply_flag_policy(entities, flags, default_view_v1())
    assert list(kept["entity_id"]) == ["INT_001", "INT_002"]
    assert dropped == {}


# ---------------------------------------------------------------------------
# persist_policies — append-or-replace by policy_id (never truncate)
# ---------------------------------------------------------------------------


def _custom_policy(policy_id: str) -> FlagPolicy:
    return FlagPolicy(
        policy_id=policy_id,
        description="custom test policy",
        rules_json='{"exclude": "drop"}',
        created_at="2026-06-08T00:00:00Z",
        active=True,
    )


def test_persist_policies_preserves_disk_rows_when_passed_empty(tmp_path):
    """A finish() persisting policies must not erase rows already on disk.

    Same truncation-on-finish bug class as persist_registry: every finish()
    persists policies with only the canonical default, never loading the
    on-disk set first.
    """
    persist_policies(tmp_path, [default_view_v1()])
    persist_policies(tmp_path, [])  # nothing passed in — must not truncate
    df = pd.read_parquet(tmp_path / "flag_policies.parquet")
    assert set(df["policy_id"]) == {"default_view_v1"}


def test_persist_policies_merges_without_dropping_custom_policies(tmp_path):
    """Persisting the default does not clobber a custom policy on disk."""
    persist_policies(tmp_path, [_custom_policy("lab_strict_v1")])
    # A later run persists only the canonical default (what finish() does).
    persist_policies(tmp_path, [default_view_v1()])
    df = pd.read_parquet(tmp_path / "flag_policies.parquet")
    assert set(df["policy_id"]) == {"lab_strict_v1", "default_view_v1"}
    assert df["policy_id"].is_unique


def test_persist_policies_round_trips_via_load(tmp_path):
    persist_policies(tmp_path, [default_view_v1()])
    loaded = load_policies(tmp_path)
    assert [p.policy_id for p in loaded] == ["default_view_v1"]
