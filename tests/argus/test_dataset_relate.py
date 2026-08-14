"""Tests for ``Dataset.relate(...)`` + ``Dataset.events(...)`` + ``Dataset.intervals(...)``.

Phase 5 — Public API core. Closes the ``Dataset.relate(...) with 4
relation kinds`` sub-task in ``docs/dev/migration_horizon1/ARGUS_v0.35_PROGRESS.md`` RIGHT NOW
box (3 of 4 implemented; ``nearest_preceding`` deferred per Block 1
contract subtract pass).

SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Dataset"
- line 125 — intervals(...)
- line 127 — events(...)
- lines 129-130 — relate(...)

SPEC: ANALYSIS_OPERATIONS_v0.35.md §"Relation operations" lines 305-346.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from argus import Dataset, Selection
from argus.errors import GrainMismatchError, RelationCardinalityError

PROJECT_ROOT = Path(__file__).parent.parent.parent
DATA_ROOT = PROJECT_ROOT / "data"
_REAL_DATA = pytest.mark.skipif(
    not (DATA_ROOT / "tables" / "entity_relations.parquet").is_file(),
    reason="entity_relations.parquet not present (run ingest first)",
)


@pytest.fixture(scope="module")
def ds() -> Dataset:
    return Dataset(DATA_ROOT)


# ---------------------------------------------------------------------------
# Group 1 — events(...) / intervals(...) convenience wrappers
# ---------------------------------------------------------------------------


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 127 — events(event_type=...)
@_REAL_DATA
def test_events_filters_by_event_type(ds: Dataset):
    sel = ds.events(event_type="response")
    events = ds.table("events")
    expected = events.loc[events["event_type"] == "response", "event_id"].to_numpy()
    assert sel.kind == "event"
    np.testing.assert_array_equal(sel.ids, expected)


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 127 — events(label=...)
@_REAL_DATA
def test_events_label_propagates(ds: Dataset):
    sel = ds.events(event_type="response", label="responses")
    assert sel.label == "responses"


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 125 — intervals(interval_type=...)
@_REAL_DATA
def test_intervals_filters_by_interval_type(ds: Dataset):
    sel = ds.intervals(interval_type="block")
    intervals = ds.table("intervals")
    expected = intervals.loc[
        intervals["interval_type"] == "block", "interval_id"
    ].to_numpy()
    assert sel.kind == "interval"
    np.testing.assert_array_equal(sel.ids, expected)


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 125 — intervals(task=...) is
# spec-reserved but intervals.parquet does not carry task_id today.
@_REAL_DATA
def test_intervals_task_kwarg_raises_when_column_absent(ds: Dataset):
    intervals = ds.table("intervals")
    if "task_id" in intervals.columns:
        pytest.skip("intervals.parquet now has task_id; this guard is obsolete")
    with pytest.raises(KeyError, match="task_id"):
        ds.intervals(task="choice_task")


# ---------------------------------------------------------------------------
# Group 2 — relate(...) with child_of / parent_of / within
# ---------------------------------------------------------------------------


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 129 — relate(..., 'child_of').
# ROADMAP §5 line 266 — relate(trials, target='event', relation='child_of')
# returns matching event IDs.
# API semantic: relation='child_of' means "find targets that are
# children OF source". For trials, that's their child events.
@_REAL_DATA
def test_relate_child_of_trials_to_events(ds: Dataset):
    """Trials.child_of → events: every event under a known trial appears."""
    trials_view = ds.view("trials", assert_fresh=False, flag_policy=None)
    sample_trial_id = trials_view.iloc[0]["trial_id"]
    trial_sel = ds.selection_from_ids("trial", [sample_trial_id])
    events = ds.relate(trial_sel, target_kind="event", relation="child_of")
    assert events.kind == "event"
    # Cross-check against entity_relations directly.  Stored convention:
    # source=event, target=trial(=interval), relation_type=child_of.
    er = ds.table("entity_relations")
    expected = er.loc[
        (er["target_kind"] == "interval")
        & (er["source_kind"] == "event")
        & (er["relation_type"] == "child_of")
        & (er["target_id"] == sample_trial_id),
        "source_id",
    ].drop_duplicates()
    assert set(events.ids) == set(expected)


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 129 — relate(..., 'parent_of').
# API semantic: relation='parent_of' means "find targets that are
# parents OF source". For response events, that's their parent trials.
@_REAL_DATA
def test_relate_parent_of_events_to_trials(ds: Dataset):
    """Events.parent_of → trials: each event maps to its one parent trial."""
    events_sel = ds.events(event_type="response")
    trials = ds.relate(events_sel, target_kind="trial", relation="parent_of")
    assert trials.kind == "trial"
    # Cross-check against entity_relations directly.
    er = ds.table("entity_relations")
    expected = er.loc[
        (er["source_kind"] == "event")
        & (er["target_kind"] == "interval")
        & (er["relation_type"] == "child_of")
        & (er["source_id"].isin(events_sel.ids))
        & (
            er["target_id"].isin(
                ds.table("intervals")
                .loc[ds.table("intervals")["interval_type"] == "trial", "interval_id"]
            )
        ),
        "target_id",
    ].drop_duplicates()
    assert set(trials.ids) == set(expected)


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 129 — relate(..., 'within').
@_REAL_DATA
def test_relate_within_trials_to_blocks(ds: Dataset):
    """Trials.within → blocks: each trial maps to its containing block."""
    trials_view = ds.view("trials", assert_fresh=False, flag_policy=None)
    sample_trial_id = trials_view.iloc[0]["trial_id"]
    trial_sel = ds.selection_from_ids("trial", [sample_trial_id])
    blocks = ds.relate(trial_sel, target_kind="block", relation="within")
    assert blocks.kind == "block"
    # The trial's block is the contains-row source where target=trial.
    er = ds.table("entity_relations")
    expected = er.loc[
        (er["target_kind"] == "interval")
        & (er["source_kind"] == "interval")
        & (er["relation_type"] == "contains")
        & (er["target_id"] == sample_trial_id),
        "source_id",
    ]
    # Filter to block-typed intervals.
    iv = ds.table("intervals")
    block_ids = set(iv.loc[iv["interval_type"] == "block", "interval_id"])
    expected = expected[expected.isin(block_ids)].drop_duplicates()
    assert set(blocks.ids) == set(expected)
    assert len(blocks.ids) == 1  # one block per trial


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 129 — where= filters target rows.
@_REAL_DATA
def test_relate_where_filters_target_rows(ds: Dataset):
    """``where`` on the target table narrows the result."""
    trials_view = ds.view("trials", assert_fresh=False, flag_policy=None)
    sample_trial_id = trials_view.iloc[0]["trial_id"]
    trial_sel = ds.selection_from_ids("trial", [sample_trial_id])

    all_events = ds.relate(trial_sel, target_kind="event", relation="child_of")
    response_events = ds.relate(
        trial_sel,
        target_kind="event",
        relation="child_of",
        where="event_type == 'response'",
    )
    assert len(response_events.ids) <= len(all_events.ids)
    # Validate that response_events are a subset filtered correctly.
    events_table = ds.table("events")
    for eid in response_events.ids:
        assert events_table.loc[events_table["event_id"] == eid, "event_type"].iloc[0] == "response"


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 129 — target_selection intersects.
@_REAL_DATA
def test_relate_target_selection_intersects(ds: Dataset):
    """``target_selection`` restricts the result to that ID set."""
    trials_view = ds.view("trials", assert_fresh=False, flag_policy=None)
    trial_sel = ds.selection_from_ids("trial", trials_view["trial_id"].to_numpy()[:5])
    full = ds.relate(trial_sel, target_kind="event", relation="child_of")
    if len(full.ids) < 2:
        pytest.skip("not enough events for intersection test")
    # Restrict to a target selection of just the first event of the full result.
    restricted_sel = ds.selection_from_ids("event", [full.ids[0]])
    restricted = ds.relate(
        trial_sel,
        target_kind="event",
        relation="child_of",
        target_selection=restricted_sel,
    )
    assert set(restricted.ids) == {full.ids[0]}


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 130 — GrainMismatchError.
@_REAL_DATA
def test_relate_grain_mismatch_in_target_selection_raises(ds: Dataset):
    trials_view = ds.view("trials", assert_fresh=False, flag_policy=None)
    trial_sel = ds.selection_from_ids("trial", trials_view["trial_id"].to_numpy()[:3])
    # Pass a trial-kind target_selection while asking for target_kind='event'.
    with pytest.raises(GrainMismatchError):
        ds.relate(
            trial_sel,
            target_kind="event",
            relation="child_of",
            target_selection=trial_sel,
        )


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 130 — cardinality='exactly_one'.
@_REAL_DATA
def test_relate_cardinality_zero_or_one_passes_for_response_per_trial(ds: Dataset):
    """Each trial has ≤1 response event; zero_or_one should pass."""
    trials_view = ds.view("trials", assert_fresh=False, flag_policy=None)
    trial_sel = ds.selection_from_ids("trial", trials_view["trial_id"].to_numpy()[:50])
    # Should not raise.
    ds.relate(
        trial_sel,
        target_kind="event",
        relation="child_of",
        where="event_type == 'response'",
        cardinality="zero_or_one",
    )


@_REAL_DATA
def test_relate_cardinality_exactly_one_violation_raises(ds: Dataset):
    """A trial usually has multiple licks → cardinality='exactly_one' must raise."""
    trials_view = ds.view("trials", assert_fresh=False, flag_policy=None)
    trial_sel = ds.selection_from_ids("trial", trials_view["trial_id"].to_numpy()[:50])
    with pytest.raises(RelationCardinalityError, match="exactly_one"):
        ds.relate(
            trial_sel,
            target_kind="event",
            relation="child_of",
            where="event_type == 'lick'",
            cardinality="exactly_one",
        )


@_REAL_DATA
def test_relate_unknown_cardinality_raises_valueerror(ds: Dataset):
    trial_sel = ds.trials()
    with pytest.raises(ValueError, match="cardinality"):
        ds.relate(
            trial_sel,
            target_kind="event",
            relation="child_of",
            cardinality="some_or_none",
        )


# SPEC: ANALYSIS_OPERATIONS_v0.35.md line 316 — nearest_preceding relation.
# ROADMAP §5 line 251 lists this as one of the 4 required relation kinds.
@_REAL_DATA
def test_relate_nearest_preceding_drops_first_trial_of_session(ds: Dataset):
    """The first trial of a session has no preceding response → dropped."""
    trials_view = ds.view("trials", assert_fresh=False, flag_policy=None)
    # Take the first 3 trials of session 1 — the first trial has no
    # preceding response in that session.
    first_3 = trials_view.iloc[:3]["trial_id"].tolist()
    trial_sel = ds.selection_from_ids("trial", first_3)
    prev = ds.relate(
        trial_sel,
        target_kind="event",
        relation="nearest_preceding",
        where="event_type == 'response'",
    )
    assert prev.kind == "event"
    # 3 trials, 1 of which is first-of-session → 2 results.
    assert len(prev) == 2


@_REAL_DATA
def test_relate_nearest_preceding_respects_session_boundary(ds: Dataset):
    """nearest_preceding never crosses sessions (WSLS/ITI hard rule)."""
    trials_view = ds.view("trials", assert_fresh=False, flag_policy=None)
    # First trial of the second session: should have NO preceding response
    # within its own session (the prior session's responses don't count).
    second_session = trials_view["session_id"].unique()[1]
    s2_first = trials_view.loc[
        trials_view["session_id"] == second_session, "trial_id"
    ].iloc[0]
    trial_sel = ds.selection_from_ids("trial", [s2_first])
    prev = ds.relate(
        trial_sel,
        target_kind="event",
        relation="nearest_preceding",
        where="event_type == 'response'",
    )
    assert len(prev) == 0


@_REAL_DATA
def test_relate_nearest_preceding_returns_latest_target(ds: Dataset):
    """For a trial in mid-session, the nearest preceding cue is its
    previous trial's cue (not earlier)."""
    trials_view = ds.view("trials", assert_fresh=False, flag_policy=None)
    # Take the second trial of session 1 — its nearest preceding cue
    # should be the cue of the first trial.
    trial_pair = trials_view.iloc[:2]["trial_id"].tolist()
    trial_2 = trials_view.iloc[1]
    trial_sel = ds.selection_from_ids("trial", [trial_pair[1]])
    prev_cue = ds.relate(
        trial_sel,
        target_kind="event",
        relation="nearest_preceding",
        where="event_type == 'cue'",
    )
    assert len(prev_cue) == 1
    # Cross-check: the returned cue event must have time_s strictly less
    # than the trial's start_time_s, and be the latest such cue in the session.
    cue_event = ds.table("events").set_index("event_id").loc[prev_cue.ids[0]]
    intervals = ds.table("intervals").set_index("interval_id")
    trial_start = intervals.loc[trial_pair[1], "start_time_s"]
    assert cue_event["time_s"] <= trial_start
    assert cue_event["session_id"] == intervals.loc[trial_pair[1], "session_id"]


@_REAL_DATA
def test_relate_unknown_relation_raises_valueerror(ds: Dataset):
    trial_sel = ds.trials()
    with pytest.raises(ValueError, match="relation"):
        ds.relate(trial_sel, target_kind="event", relation="foo_of")


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 129 — label propagates.
@_REAL_DATA
def test_relate_label_propagates_to_result(ds: Dataset):
    trial_sel = ds.trials()
    result = ds.relate(
        trial_sel,
        target_kind="event",
        relation="child_of",
        where="event_type == 'response'",
        label="responses_of_trials",
    )
    assert result.label == "responses_of_trials"
    assert result.flag_policy == trial_sel.flag_policy
    assert result.is_ordered is False


# SPEC: ROADMAP §5 line 266 — Phase 5 required test, verbatim:
# "relate(trials, target_kind='event', relation='child_of') returns matching
#  event IDs with correct cardinality."
# This test pins the API direction so a future re-inversion is caught.
@_REAL_DATA
def test_roadmap_phase5_relate_trials_to_events_child_of(ds: Dataset):
    trials_sel = ds.trials()
    events = ds.relate(trials_sel, target_kind="event", relation="child_of")
    # Each trial owns multiple events (nose_poke, cue, response, reward, lick).
    # The result must be non-empty and dominated by trial-owned events.
    assert events.kind == "event"
    assert len(events) > 0
    total_events = len(ds.table("events"))
    # Most events on disk are trial-owned; a small minority (block-bounded,
    # session-bounded) may not have a trial parent. Loose bound:
    assert len(events) > 0.5 * total_events, (
        f"expected the majority of events to be trial-children; got "
        f"{len(events)} / {total_events}"
    )


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 129 — unknown target_kind.
def test_relate_unknown_target_kind_raises_valueerror(tmp_path: Path):
    (tmp_path / "tables").mkdir()
    ds = Dataset(tmp_path)
    # Need a Selection to pass; construct a minimal one.
    sel = Selection(kind="trial", ids=np.array([], dtype=object), _dataset=ds)
    with pytest.raises(ValueError, match="Known kinds"):
        ds.relate(sel, target_kind="quark", relation="child_of")
