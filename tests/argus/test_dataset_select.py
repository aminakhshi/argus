"""Tests for ``Dataset.select(...)`` and ``Dataset.trials(...)``.

Phase 5 — Public API core. Closes the "user-facing Selection construction"
sub-task in ``docs/dev/migration_horizon1/ARGUS_v0.35_PROGRESS.md`` RIGHT NOW box.

SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Dataset" lines 119-124.

Test groups:

1. **Pure-Python error paths** — unknown kind, view= on non-trial kind,
   subset= deferred path. No real data required.
2. **Real-data tests** — trials/select against the project's
   ``data/views/trials.parquet``. Mirror the skip pattern used in
   ``test_selection.py`` so CI without data still passes.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from argus import Dataset, Selection

# ---------------------------------------------------------------------------
# Real-data fixture (same pattern as tests/argus/test_selection.py)
# ---------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).parent.parent.parent
DATA_ROOT = PROJECT_ROOT / "data"
_REAL_DATA = pytest.mark.skipif(
    not (DATA_ROOT / "views" / "trials.parquet").is_file(),
    reason="trials view not present (run build_trials_view first)",
)


@pytest.fixture(scope="module")
def ds() -> Dataset:
    return Dataset(DATA_ROOT)


# ---------------------------------------------------------------------------
# Group 1 — Pure-Python error paths (no data required)
# ---------------------------------------------------------------------------


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 119 — Dataset.select(kind, ...)
def test_select_unknown_kind_raises_valueerror(tmp_path: Path):
    """Unknown kinds list the 6 known kinds in the error message."""
    (tmp_path / "tables").mkdir()
    ds = Dataset(tmp_path)
    with pytest.raises(ValueError, match="Known kinds"):
        ds.select("quark")


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 119 — subset= reserved.
def test_select_subset_kwarg_raises_notimplemented(tmp_path: Path):
    """``subset=`` is in the public signature but deferred until a caller arrives."""
    (tmp_path / "tables").mkdir()
    ds = Dataset(tmp_path)
    fake_sel = Selection(kind="trial", ids=np.array([], dtype=object))
    with pytest.raises(NotImplementedError, match="subset"):
        ds.select("trial", subset=fake_sel)


# ---------------------------------------------------------------------------
# Group 2 — Real-data tests against data/views/trials.parquet + canonical tables
# ---------------------------------------------------------------------------


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 123 — Dataset.trials(...)
@_REAL_DATA
def test_trials_returns_trial_selection_backed_by_trials_view(ds: Dataset):
    """``ds.trials()`` IDs equal the default-policy trials view's row IDs."""
    sel = ds.trials()
    expected = ds.view("trials", assert_fresh=False, flag_policy="default_view_v1")
    assert isinstance(sel, Selection)
    assert sel.kind == "trial"
    assert sel.flag_policy == "default_view_v1"
    assert sel.is_ordered is False
    assert sel.order_by is None
    assert len(sel) == len(expected)
    np.testing.assert_array_equal(sel.ids, expected["trial_id"].to_numpy())


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 123 — trials(where=...)
@_REAL_DATA
def test_trials_with_where_string_filters_rows(ds: Dataset):
    """Query-string ``where`` filters the trials view via pd.DataFrame.query."""
    view = ds.view("trials", assert_fresh=False, flag_policy="default_view_v1")
    expected_ids = view.loc[view["reward_delivered"], "trial_id"].to_numpy()
    sel = ds.trials(where="reward_delivered == True")
    np.testing.assert_array_equal(sel.ids, expected_ids)
    assert sel.kind == "trial"


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md lines 67, 123 — Selection.where chains.
@_REAL_DATA
def test_trials_chains_with_selection_where_keyword(ds: Dataset):
    """``ds.trials().where(reward_delivered=True)`` matches the query-string form."""
    via_string = ds.trials(where="reward_delivered == True")
    via_chain = ds.trials().where(reward_delivered=True)
    np.testing.assert_array_equal(
        sorted(via_string.ids), sorted(via_chain.ids)
    )


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 123 — trials(order_by=...).
@_REAL_DATA
def test_trials_order_by_sets_is_ordered_true(ds: Dataset):
    """``order_by`` produces a stable-sorted Selection with is_ordered=True."""
    sel = ds.trials(order_by="trial_number_in_session")
    assert sel.is_ordered is True
    assert sel.order_by == ("trial_number_in_session",)
    # Sorted order matches stable sort of the view.
    view = ds.view("trials", assert_fresh=False, flag_policy="default_view_v1")
    expected = (
        view.sort_values("trial_number_in_session", kind="stable")["trial_id"]
        .to_numpy()
    )
    np.testing.assert_array_equal(sel.ids, expected)


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 123 — trials(task=...) AND-joins task_id.
@_REAL_DATA
def test_trials_task_kwarg_filters_to_task_id(ds: Dataset):
    """``task='choice_task'`` filters the trials view to that task only."""
    view = ds.view("trials", assert_fresh=False, flag_policy="default_view_v1")
    if "task_id" not in view.columns:  # defensive — verified at contract time
        pytest.skip("task_id column not present on trials view")
    tasks = view["task_id"].dropna().unique().tolist()
    if not tasks:
        pytest.skip("no task_id values to filter on")
    task = tasks[0]
    sel = ds.trials(task=task)
    expected_ids = view.loc[view["task_id"] == task, "trial_id"].to_numpy()
    np.testing.assert_array_equal(sel.ids, expected_ids)


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 119 — select('event', where=...).
@_REAL_DATA
def test_select_event_reads_events_table(ds: Dataset):
    """``ds.select('event', ...)`` reads ``events.parquet`` and returns event IDs."""
    events = ds.table("events")
    types = events["event_type"].dropna().unique().tolist()
    if not types:
        pytest.skip("no event rows in events.parquet")
    target = types[0]
    sel = ds.select("event", where=f"event_type == {target!r}")
    expected = events.loc[events["event_type"] == target, "event_id"].to_numpy()
    assert sel.kind == "event"
    np.testing.assert_array_equal(sel.ids, expected)


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 119 — select('interval').
@_REAL_DATA
def test_select_interval_reads_intervals_table(ds: Dataset):
    """``ds.select('interval')`` returns every row's ``interval_id`` from intervals.parquet."""
    intervals = ds.table("intervals")
    sel = ds.select("interval")
    assert sel.kind == "interval"
    np.testing.assert_array_equal(sel.ids, intervals["interval_id"].to_numpy())


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 119 — select('block') is intervals
# filtered to interval_type == 'block'.
@_REAL_DATA
def test_select_block_filters_to_block_intervals(ds: Dataset):
    """``ds.select('block')`` returns only block-type interval rows."""
    intervals = ds.table("intervals")
    expected = intervals.loc[
        intervals["interval_type"] == "block", "interval_id"
    ].to_numpy()
    sel = ds.select("block")
    assert sel.kind == "block"
    np.testing.assert_array_equal(sel.ids, expected)


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 119 — kinds 'session' and 'animal'.
@_REAL_DATA
@pytest.mark.parametrize(
    "kind, table_name, id_col",
    [
        ("session", "sessions", "session_id"),
        ("animal", "animals", "animal_id"),
    ],
)
def test_select_session_and_animal_kinds(
    ds: Dataset, kind: str, table_name: str, id_col: str
):
    """``ds.select('session' | 'animal')`` reads the matching canonical table."""
    table = ds.table(table_name)
    sel = ds.select(kind)
    assert sel.kind == kind
    np.testing.assert_array_equal(sel.ids, table[id_col].to_numpy())


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 119 — view= is trial-only today.
@_REAL_DATA
def test_select_view_kwarg_rejected_for_non_trial_kind(ds: Dataset):
    """``view=`` on a non-trial kind raises with a kind-specific message."""
    with pytest.raises(ValueError, match="kind='trial'"):
        ds.select("event", view="events")


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 121 — selection_from_ids.
# Lifted from deferred per contract §5(b): the B2 parity rewrite is the
# first flagship caller (needs to build a trial Selection over the
# survivors of add_wsls + condition.notna + max_trial filters, which
# cannot be expressed as a single pandas.query string).
@_REAL_DATA
def test_selection_from_ids_constructs_trial_selection(ds: Dataset):
    view = ds.view("trials", assert_fresh=False, flag_policy="default_view_v1")
    sample_ids = view["trial_id"].to_numpy()[:50]
    sel = ds.selection_from_ids("trial", sample_ids, label="sample")
    assert isinstance(sel, Selection)
    assert sel.kind == "trial"
    assert sel.label == "sample"
    assert sel.flag_policy == "default_view_v1"
    assert sel.is_ordered is False
    np.testing.assert_array_equal(sel.ids, sample_ids)


def test_selection_from_ids_unknown_kind_raises(tmp_path: Path):
    (tmp_path / "tables").mkdir()
    ds = Dataset(tmp_path)
    with pytest.raises(ValueError, match="Known kinds"):
        ds.selection_from_ids("quark", [])


# N2 — view freshness at the public Selection-construction boundary.
# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Required validation checks"
# item 5: view freshness for view-backed selections.
def test_select_trial_raises_stale_view_after_source_mutation(tmp_path: Path):
    """``ds.select('trial')`` and ``ds.trials()`` assert freshness by default.

    Same fixture shape as
    ``tests/argus/views/test_trials_view.py::test_assert_fresh_raises_after_source_mutation``,
    but the failure must surface through the *public* Selection
    construction path — previously these calls used
    ``assert_fresh=False`` and silently read a stale trials view.
    """
    import hashlib
    import json

    from argus.errors import StaleViewError

    tables_dir = tmp_path / "tables"
    tables_dir.mkdir(parents=True)

    pd.DataFrame({"x": [1, 2, 3]}).to_parquet(
        tables_dir / "intervals.parquet", index=False
    )
    stale_hash = "f" * 64  # intentionally wrong

    pd.DataFrame(
        [
            {
                "view_name": "trials",
                "view_build_id": "VIEW_n2_stale_0001",
                "schema_version": "trials_view_v1",
                "source_table_hashes_json": json.dumps({"intervals": stale_hash}),
                "feature_versions_json": None,
                "flag_policy_id": "default_view_v1",
                "built_at": "2026-05-15T00:00:00+00:00",
                "built_by": "test",
                "notes": None,
            }
        ]
    ).to_parquet(tables_dir / "view_manifest.parquet", index=False)

    ds = Dataset(tmp_path)
    with pytest.raises(StaleViewError, match="trials.*stale"):
        ds.trials()
    with pytest.raises(StaleViewError, match="trials.*stale"):
        ds.select("trial")


# ROADMAP §5 Phase 5 line 263 — "Set operations across kinds raise
# GrainMismatchError." The unit-side version is pinned in
# tests/argus/test_selection.py with ad-hoc ``Selection(...)`` constructors.
# This version pins the invariant through the *public* construction path
# (``ds.select(...)`` / ``ds.trials(...)``) so a regression that breaks the
# constructor path can't slip past the invariant tests.
@_REAL_DATA
def test_cross_kind_setop_raises_through_public_construction(ds: Dataset):
    """Cross-kind set ops via ``ds.select(...)`` raise GrainMismatchError."""
    from argus.errors import GrainMismatchError

    trials = ds.select("trial")
    events = ds.select("event")
    assert trials.kind == "trial"
    assert events.kind == "event"
    with pytest.raises(GrainMismatchError, match="Cross-kind"):
        _ = trials & events
    with pytest.raises(GrainMismatchError, match="Cross-kind"):
        _ = trials | events
    with pytest.raises(GrainMismatchError, match="Cross-kind"):
        _ = trials - events


# ROADMAP §5 Phase 5 line 270 — acceptance-gate case 2 verbatim:
# "20-trial buckets across sessions" — ``ANALYSIS_OPERATIONS_v0.35.md:251-254``.
# The unit-side `bucket_consecutive` test in test_grouping.py runs on a
# pre-built ``trial_sel`` fixture; this version pins the canonical
# three-liner starting from ``ds.trials(task=...)`` end-to-end.
@_REAL_DATA
def test_acceptance_gate_case2_three_liner_end_to_end(ds: Dataset):
    """Canonical case-2 three-liner from ANALYSIS_OPERATIONS_v0.35.md:251-254."""
    from argus import TrialGrouping

    # The literal three-liner. The trials view's task_id column carries
    # 'matching_pennies' for both production catalogs (per ADR-015).
    bins = (
        ds.trials(task="matching_pennies")
          .bucket_consecutive(size=20, within="session", order_by="trial_number_in_session")
    )
    assert isinstance(bins, TrialGrouping)
    assert len(bins) >= 1
    # Labels are bucket_N, 1-indexed.
    assert bins.labels[0] == "bucket_1"
    # Bucket size: every full bucket should hold trials whose
    # trial_number_in_session falls in the same size-20 window.
    bucket_1_rows = bins.selections[0].table()
    tns = bucket_1_rows["trial_number_in_session"]
    # Every trial in bucket_1 has trial_number_in_session in [1, 20]
    assert tns.between(1, 20).all(), (
        f"bucket_1 contains trial_number_in_session values outside [1,20]: "
        f"{sorted(tns.unique())[:5]}..."
    )
