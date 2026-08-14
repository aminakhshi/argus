"""Tests for ``argus.grouping.Grouping`` + subclasses — Phase 5 Block 2.

Includes the Phase 5 ROADMAP-required parity test (line 265):
``Selection.bucket_consecutive(size=20, within='session')`` matches
``mp_analysis.metrics.add_trial_bins(df, bin_size=20)``.

SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Grouping" lines 86-109.
"""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from argus import (
    Dataset,
    EventGrouping,
    Grouping,
    IntervalGrouping,
    Selection,
    TrialGrouping,
)
from argus.errors import GrainMismatchError, OrderedSelectionRequiredError
from argus.grouping import GroupingAuditReport
from mp_analysis.metrics import add_trial_bins


# ---------------------------------------------------------------------------
# Fixtures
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


@pytest.fixture(scope="module")
def trials_df(ds: Dataset) -> pd.DataFrame:
    return ds.view("trials", assert_fresh=False, flag_policy=None)


@pytest.fixture(scope="module")
def trial_sel(ds: Dataset, trials_df: pd.DataFrame) -> Selection:
    return Selection(
        kind="trial",
        ids=trials_df["trial_id"].to_numpy(),
        label="all_trials",
        _dataset=ds,
    )


def _trial_pair(kind: str = "trial") -> tuple[Selection, Selection]:
    """Two same-kind Selections for synthetic Grouping construction."""
    a = Selection(kind=kind, ids=np.array(["X1", "X2"]), label="a")
    b = Selection(kind=kind, ids=np.array(["X3", "X4"]), label="b")
    return a, b


# ---------------------------------------------------------------------------
# Group 1 — Pure-Python tests (no Dataset required)
# ---------------------------------------------------------------------------


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Grouping" line 91
# (`@dataclass(frozen=True)`)
def test_grouping_is_frozen() -> None:
    a, b = _trial_pair()
    g = Grouping(
        kind="trial",
        name="test",
        selections=(a, b),
        labels=("a", "b"),
    )
    with pytest.raises(FrozenInstanceError):
        g.kind = "event"  # type: ignore[misc]


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Grouping" lines 91-98
def test_grouping_field_set_matches_spec() -> None:
    a, b = _trial_pair()
    g = Grouping(
        kind="trial",
        name="test",
        selections=(a, b),
        labels=("a", "b"),
    )
    public_fields = {
        n for n in g.__dataclass_fields__ if not n.startswith("_")
    }
    assert public_fields == {
        "kind",
        "name",
        "selections",
        "labels",
        "description",
        "provenance",
    }


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Grouping" line 88
# ("Ordered collection of selections of the same kind.")
def test_grouping_post_init_rejects_mixed_kinds() -> None:
    trial_sel = Selection(kind="trial", ids=np.array(["T1"]))
    event_sel = Selection(kind="event", ids=np.array(["E1"]))
    with pytest.raises(GrainMismatchError, match="must share"):
        Grouping(
            kind="trial",
            name="bad",
            selections=(trial_sel, event_sel),
            labels=("t", "e"),
        )


def test_grouping_post_init_rejects_label_length_mismatch() -> None:
    a, b = _trial_pair()
    with pytest.raises(ValueError, match="len\\(selections\\) == len\\(labels\\)"):
        Grouping(
            kind="trial",
            name="bad",
            selections=(a, b),
            labels=("only_one",),
        )


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Grouping" lines 104-105
def test_grouping_len_and_iter() -> None:
    a, b = _trial_pair()
    g = Grouping(
        kind="trial",
        name="test",
        selections=(a, b),
        labels=("first", "second"),
    )
    assert len(g) == 2
    items = list(g)
    # Per our documented deviation: iter yields (label, selection) pairs.
    assert items == [("first", a), ("second", b)]


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Grouping" line 107
def test_load_all_signals_stub_phase_8() -> None:
    a, b = _trial_pair()
    g = Grouping(kind="trial", name="t", selections=(a, b), labels=("a", "b"))
    with pytest.raises(NotImplementedError, match="Phase 8"):
        g.load_all_signals(streams=["DA_L"])


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Grouping" line 108
# Phase 6 close-out audit F6: Grouping.audit() implementation landed.
def test_audit_returns_grouping_audit_report() -> None:
    a, b = _trial_pair()
    g = Grouping(kind="trial", name="cohort", selections=(a, b), labels=("a", "b"))
    report = g.audit()
    assert isinstance(report, GroupingAuditReport)
    assert report.name == "cohort"
    assert report.kind == "trial"
    assert report.n_groups == 2
    # 2 IDs in each member; total entities = 4.
    assert report.n_entities == 4
    # Members have no Dataset → animal/session counts can't resolve.
    assert report.n_animals is None
    assert report.n_sessions is None
    assert set(report.per_group) == {"a", "b"}
    assert report.per_group["a"].n_entities == 2
    assert report.per_group["b"].n_entities == 2


def test_audit_reports_mixed_flag_policy_when_members_disagree() -> None:
    a = Selection(
        kind="trial", ids=np.array(["X1"]), label="a",
        flag_policy="default_view_v1",
    )
    b = Selection(
        kind="trial", ids=np.array(["X2"]), label="b",
        flag_policy="strict_qc_v1",
    )
    g = Grouping(kind="trial", name="t", selections=(a, b), labels=("a", "b"))
    report = g.audit()
    assert report.flag_policy == "mixed"


def test_audit_passes_through_uniform_flag_policy() -> None:
    a, b = _trial_pair()
    g = Grouping(kind="trial", name="t", selections=(a, b), labels=("a", "b"))
    report = g.audit()
    assert report.flag_policy == "default_view_v1"


# ROADMAP §5 Phase 5 line 250 (type-tagged subclasses)
class TestTypeTaggedSubclasses:
    def test_trial_grouping_accepts_trial(self) -> None:
        a, b = _trial_pair("trial")
        g = TrialGrouping(
            kind="trial",
            name="t",
            selections=(a, b),
            labels=("a", "b"),
        )
        assert g.kind == "trial"

    def test_trial_grouping_rejects_wrong_kind(self) -> None:
        a, b = _trial_pair("event")
        with pytest.raises(ValueError, match="kind='trial'"):
            TrialGrouping(
                kind="event",
                name="t",
                selections=(a, b),
                labels=("a", "b"),
            )

    def test_interval_grouping_rejects_wrong_kind(self) -> None:
        a, b = _trial_pair("trial")
        with pytest.raises(ValueError, match="kind='interval'"):
            IntervalGrouping(
                kind="trial",
                name="t",
                selections=(a, b),
                labels=("a", "b"),
            )

    def test_event_grouping_rejects_wrong_kind(self) -> None:
        a, b = _trial_pair("trial")
        with pytest.raises(ValueError, match="kind='event'"):
            EventGrouping(
                kind="trial",
                name="t",
                selections=(a, b),
                labels=("a", "b"),
            )


# ---------------------------------------------------------------------------
# Group 2 — Real-data tests
# ---------------------------------------------------------------------------


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Grouping" line 106
@_REAL_DATA
def test_load_all_table_returns_dict_keyed_by_label(
    trial_sel: Selection,
) -> None:
    result = trial_sel.bucket_consecutive(
        size=20, within="session", order_by="trial_number_in_session"
    )
    tables = result.load_all_table()
    assert isinstance(tables, dict)
    assert set(tables.keys()) == set(result.labels)
    # Per-bucket row count matches that bucket's Selection length.
    for label, sel in zip(result.labels, result.selections):
        assert len(tables[label]) == len(sel)


# ROADMAP §5 Phase 5 line 265 — REQUIRED parity test:
# "Selection.bucket_consecutive(size=20, within='session') matches
#  mp_analysis.metrics.add_trial_bins(df, bin_size=20)."
@_REAL_DATA
def test_bucket_consecutive_matches_add_trial_bins(
    trial_sel: Selection, trials_df: pd.DataFrame
) -> None:
    """Row-wise bucket-assignment parity, not just per-bucket set equality.

    Previous version checked per-bucket set equality, which would miss a
    permutation bug *inside* one bucket (e.g. swapping two trials between
    bucket 1 and bucket 2 of different parents). This version maps every
    trial_id → its bucket number under each system and asserts row-wise
    equality across the joined frame.

    The legacy ``add_trial_bins`` reads a ``trial_number`` column; the
    trials view exposes the same 1-indexed-within-session semantics under
    the name ``trial_number_in_session`` (see DATA_ARCHITECTURE §"trials.parquet"
    line 738-744 — the rename is canonical, not a workaround).
    """
    result = trial_sel.bucket_consecutive(
        size=20, within="session", order_by="trial_number_in_session"
    )

    # Build the ARGUS → bucket_number mapping (one row per trial_id).
    argus_assignment = {}
    for label, sel in zip(result.labels, result.selections):
        bucket_n = int(label.split("_")[1])
        for tid in sel.ids.tolist():
            argus_assignment[tid] = bucket_n

    # Build the legacy mapping with add_trial_bins on the renamed column.
    legacy_input = trials_df[["trial_id", "trial_number_in_session"]].rename(
        columns={"trial_number_in_session": "trial_number"}
    )
    legacy_bins = add_trial_bins(legacy_input, bin_size=20)
    legacy_assignment = dict(zip(legacy_input["trial_id"], legacy_bins.values))

    # Same trial-id set (no trial silently dropped on either side).
    assert set(argus_assignment) == set(legacy_assignment), (
        f"Trial-id set diff: only ARGUS = "
        f"{set(argus_assignment) - set(legacy_assignment)}; "
        f"only legacy = {set(legacy_assignment) - set(argus_assignment)}"
    )

    # Row-wise: each trial_id gets the same bucket number under both systems.
    mismatches = [
        (tid, argus_assignment[tid], legacy_assignment[tid])
        for tid in argus_assignment
        if int(argus_assignment[tid]) != int(legacy_assignment[tid])
    ]
    assert not mismatches, (
        f"{len(mismatches)} trial(s) assigned to different buckets by ARGUS "
        f"vs legacy. First few (trial_id, argus_bucket, legacy_bucket): "
        f"{mismatches[:5]}"
    )


# Subclass dispatch
@_REAL_DATA
def test_bucket_consecutive_returns_trial_grouping(
    trial_sel: Selection,
) -> None:
    result = trial_sel.bucket_consecutive(
        size=20, within="session", order_by="trial_number_in_session"
    )
    assert isinstance(result, TrialGrouping)


@_REAL_DATA
def test_bucket_consecutive_bucket_labels_are_1_indexed(
    trial_sel: Selection,
) -> None:
    result = trial_sel.bucket_consecutive(
        size=20, within="session", order_by="trial_number_in_session"
    )
    assert "bucket_1" in result.labels
    assert "bucket_0" not in result.labels


@_REAL_DATA
def test_bucket_consecutive_preserves_kind(trial_sel: Selection) -> None:
    result = trial_sel.bucket_consecutive(
        size=20, within="session", order_by="trial_number_in_session"
    )
    assert result.kind == trial_sel.kind == "trial"
    for sel in result.selections:
        assert sel.kind == "trial"


def test_bucket_consecutive_raises_without_order() -> None:
    """Unordered Selection + no order_by → OrderedSelectionRequiredError.

    Pure-Python: doesn't require real data because the error is raised
    before any source-table lookup.
    """
    sel = Selection(kind="trial", ids=np.array(["T1", "T2", "T3"]))
    with pytest.raises(OrderedSelectionRequiredError, match="order_by"):
        sel.bucket_consecutive(size=20, within="session")
