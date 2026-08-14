"""Tests for the in-memory registry and dataclasses in :mod:`argus.features`.

# SPEC: DATA_ARCHITECTURE_v0.35.md §"feature_registry.parquet" lines 480-495
# SPEC: DATA_ARCHITECTURE_v0.35.md §"entity_features.parquet" lines 497-515
#       (single-value-column invariant at line 515)
# SPEC: ROADMAP §5 Phase 6 line 296 — version resolution
#       (Required test #4: "Feature version resolution is deterministic")
"""

from __future__ import annotations

import pandas as pd
import pytest

from argus.errors import FeatureVersionError
from argus.features import (
    EntityFeatureRow,
    FeatureRecord,
    clear_registry,
    get_feature,
    is_registered,
    list_features,
    load_registry,
    persist_registry,
    register_feature,
    resolve_feature_version,
)


@pytest.fixture(autouse=True)
def _clean_registry():
    clear_registry()
    yield
    clear_registry()


def _win_stay_record() -> FeatureRecord:
    return FeatureRecord(
        feature_name="win_stay",
        entity_kind="interval",
        public_alias_kind="trial",
        feature_class="observed",
        dtype="bool",
        units=None,
        description="Animal repeats prior choice after a win.",
        default_view="default_view_v1",
        requires_run_record=False,
        active=True,
    )


# ---------------------------------------------------------------------------
# FeatureRecord
# ---------------------------------------------------------------------------


def test_feature_record_is_frozen():
    rec = _win_stay_record()
    with pytest.raises(Exception):  # dataclasses raises FrozenInstanceError
        rec.feature_name = "lose_switch"  # type: ignore[misc]


# ---------------------------------------------------------------------------
# EntityFeatureRow — single-value-column invariant (DATA_ARCHITECTURE:515)
# ---------------------------------------------------------------------------


def test_entity_feature_row_accepts_value_bool_only():
    row = EntityFeatureRow(
        entity_kind="interval",
        entity_id="INT_001",
        feature_name="win_stay",
        feature_version="v1",
        value_bool=True,
        created_at="2026-05-19T12:00:00Z",
    )
    assert row.value_bool is True
    assert row.value_num is None and row.value_text is None


def test_entity_feature_row_rejects_two_value_columns():
    with pytest.raises(ValueError, match="exactly one"):
        EntityFeatureRow(
            entity_kind="interval",
            entity_id="INT_001",
            feature_name="win_stay",
            feature_version="v1",
            value_bool=True,
            value_num=1.0,
            created_at="2026-05-19T12:00:00Z",
        )


def test_entity_feature_row_rejects_all_value_columns_null():
    with pytest.raises(ValueError, match="exactly one"):
        EntityFeatureRow(
            entity_kind="interval",
            entity_id="INT_001",
            feature_name="win_stay",
            feature_version="v1",
            created_at="2026-05-19T12:00:00Z",
        )


# ---------------------------------------------------------------------------
# Registry — register / get / idempotency / conflicts
# ---------------------------------------------------------------------------


def test_register_then_get_round_trips():
    rec = _win_stay_record()
    register_feature(rec)
    assert get_feature("win_stay") == rec


def test_register_is_idempotent_on_identical_content():
    rec = _win_stay_record()
    register_feature(rec)
    register_feature(rec)  # no-op
    assert list_features() == ["win_stay"]


def test_register_rejects_conflicting_content_same_name():
    rec_v1 = _win_stay_record()
    rec_v2 = FeatureRecord(
        feature_name="win_stay",
        entity_kind="interval",
        public_alias_kind="trial",
        feature_class="observed",
        dtype="float",  # different dtype
        units=None,
        description="...",
        default_view="default_view_v1",
        requires_run_record=False,
        active=True,
    )
    register_feature(rec_v1)
    with pytest.raises(ValueError, match="already registered"):
        register_feature(rec_v2)


def test_get_feature_raises_keyerror_when_absent():
    with pytest.raises(KeyError, match="not registered"):
        get_feature("nonexistent_feature")


def test_is_registered_and_list_features():
    assert is_registered("win_stay") is False
    register_feature(_win_stay_record())
    assert is_registered("win_stay") is True
    lose_switch = FeatureRecord(
        feature_name="lose_switch",
        entity_kind="interval",
        public_alias_kind="trial",
        feature_class="observed",
        dtype="bool",
        units=None,
        description="...",
        default_view="default_view_v1",
        requires_run_record=False,
        active=True,
    )
    register_feature(lose_switch)
    assert list_features() == ["lose_switch", "win_stay"]


# ---------------------------------------------------------------------------
# resolve_feature_version — Required test #4 (deterministic resolution)
# ---------------------------------------------------------------------------


def _entity_features_df(rows: list[dict]) -> pd.DataFrame:
    return pd.DataFrame(rows)


def test_resolve_returns_latest_when_version_none():
    df = _entity_features_df(
        [
            {"feature_name": "win_stay", "feature_version": "v1", "created_at": "2026-04-01T00:00:00Z"},
            {"feature_name": "win_stay", "feature_version": "v2", "created_at": "2026-05-01T00:00:00Z"},
        ]
    )
    assert resolve_feature_version(df, "win_stay") == "v2"


def test_resolve_returns_pinned_version_when_present():
    df = _entity_features_df(
        [
            {"feature_name": "win_stay", "feature_version": "v1", "created_at": "2026-04-01T00:00:00Z"},
            {"feature_name": "win_stay", "feature_version": "v2", "created_at": "2026-05-01T00:00:00Z"},
        ]
    )
    assert resolve_feature_version(df, "win_stay", version="v1") == "v1"


def test_resolve_is_deterministic_across_calls():
    """Required test #4: same input → same output, regardless of call order."""
    df = _entity_features_df(
        [
            {"feature_name": "win_stay", "feature_version": "v1", "created_at": "2026-04-01T00:00:00Z"},
            {"feature_name": "win_stay", "feature_version": "v2", "created_at": "2026-05-01T00:00:00Z"},
            {"feature_name": "win_stay", "feature_version": "v3", "created_at": "2026-06-01T00:00:00Z"},
        ]
    )
    results = [resolve_feature_version(df, "win_stay") for _ in range(5)]
    assert results == ["v3"] * 5


def test_resolve_raises_feature_version_error_when_feature_absent():
    df = _entity_features_df(
        [{"feature_name": "lose_switch", "feature_version": "v1", "created_at": "2026-04-01T00:00:00Z"}]
    )
    with pytest.raises(FeatureVersionError, match="No rows for feature"):
        resolve_feature_version(df, "win_stay")


def test_resolve_raises_feature_version_error_when_pinned_version_absent():
    df = _entity_features_df(
        [{"feature_name": "win_stay", "feature_version": "v1", "created_at": "2026-04-01T00:00:00Z"}]
    )
    with pytest.raises(FeatureVersionError, match="no rows at version"):
        resolve_feature_version(df, "win_stay", version="v99")


def test_resolve_ignores_other_features():
    """A rogue 'lose_switch' v9 row must not affect win_stay resolution."""
    df = _entity_features_df(
        [
            {"feature_name": "win_stay", "feature_version": "v1", "created_at": "2026-04-01T00:00:00Z"},
            {"feature_name": "lose_switch", "feature_version": "v9", "created_at": "2026-12-01T00:00:00Z"},
        ]
    )
    assert resolve_feature_version(df, "win_stay") == "v1"


# ---------------------------------------------------------------------------
# persist_registry — append-or-replace by feature_name (never truncate)
# ---------------------------------------------------------------------------


def _lose_switch_record() -> FeatureRecord:
    return FeatureRecord(
        feature_name="lose_switch",
        entity_kind="interval",
        public_alias_kind="trial",
        feature_class="observed",
        dtype="bool",
        units=None,
        description="Animal switches choice after a loss.",
        default_view="default_view_v1",
        requires_run_record=False,
        active=True,
    )


def test_persist_registry_preserves_disk_rows_when_memory_empty(tmp_path):
    """Regression for the register_default_grids -> StaleViewError bug.

    Every AnalysisRunHandle.finish persists the registry. A process that
    opens a run with an empty in-memory registry (e.g.
    register_default_grids, which registers grids, not features) must NOT
    overwrite the on-disk feature_registry with zero rows — doing so erased
    win_stay and made the behavioral trials view stale.
    """
    tables_root = tmp_path / "tables"
    tables_root.mkdir(parents=True)

    # A behavioral process persisted a real registry.
    register_feature(_win_stay_record())
    persist_registry(tables_root)
    before = pd.read_parquet(tables_root / "feature_registry.parquet")
    assert set(before["feature_name"]) == {"win_stay"}

    # A *different* process: nothing registered in memory, then finish().
    clear_registry()
    assert list_features() == []
    persist_registry(tables_root)

    after = pd.read_parquet(tables_root / "feature_registry.parquet")
    assert set(after["feature_name"]) == {"win_stay"}, (
        "persist_registry with an empty in-memory registry truncated the "
        "on-disk table — the register_default_grids staleness bug."
    )


def test_persist_registry_merges_new_features_with_existing(tmp_path):
    """A second process registering a *new* feature appends to — does not
    replace — what a prior process already persisted."""
    tables_root = tmp_path / "tables"
    tables_root.mkdir(parents=True)

    register_feature(_win_stay_record())
    persist_registry(tables_root)

    # Fresh process: only lose_switch in memory.
    clear_registry()
    register_feature(_lose_switch_record())
    persist_registry(tables_root)

    df = pd.read_parquet(tables_root / "feature_registry.parquet")
    assert set(df["feature_name"]) == {"win_stay", "lose_switch"}
    # No duplicate PKs introduced by the merge.
    assert df["feature_name"].is_unique


def test_persist_registry_round_trips_via_load(tmp_path):
    """A populated registry survives persist -> clear -> load unchanged."""
    tables_root = tmp_path / "tables"
    tables_root.mkdir(parents=True)
    register_feature(_win_stay_record())
    register_feature(_lose_switch_record())
    persist_registry(tables_root)

    clear_registry()
    load_registry(tables_root)
    assert list_features() == ["lose_switch", "win_stay"]
    assert get_feature("win_stay") == _win_stay_record()
