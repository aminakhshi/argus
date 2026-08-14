"""Tests for ``argus.selection.Selection`` — Phase 5 Block 1.

Two test groups:

1. **Pure-Python tests** — frozen-ness, len/iter, set ops, stubs.
   No Dataset / no real data required.
2. **Real-data tests** — where / filter / order / table / nth_within
   / rank_within. Run against the project's ``data/views/trials.parquet``
   via the existing _REAL_DATA skip pattern (same idiom as
   ``tests/argus/views/test_trials_view.py``).

SPEC references:
- FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Selection" lines 41-84.
- ROADMAP §5 Phase 5 lines 243-272 (Selection behaviour rules).
"""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from argus import Dataset, Selection
from argus.errors import GrainMismatchError, OrderedSelectionRequiredError


# ---------------------------------------------------------------------------
# Real-data fixture (same pattern as tests/argus/views/test_trials_view.py)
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
    """Raw, unfiltered trials view — same dataframe Selection sees."""
    return ds.view("trials", assert_fresh=False, flag_policy=None)


@pytest.fixture(scope="module")
def trial_sel(ds: Dataset, trials_df: pd.DataFrame) -> Selection:
    """A Selection over all trials in the canonical trials view."""
    return Selection(
        kind="trial",
        ids=trials_df["trial_id"].to_numpy(),
        label="all_trials",
        _dataset=ds,
    )


# ---------------------------------------------------------------------------
# Group 1 — Pure-Python tests
# ---------------------------------------------------------------------------


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Selection" line 48
# (`@dataclass(frozen=True)`)
def test_selection_is_frozen() -> None:
    sel = Selection(kind="trial", ids=np.array(["T1", "T2"]))
    with pytest.raises(FrozenInstanceError):
        sel.kind = "event"  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        sel.ids = np.array(["T3"])  # type: ignore[misc]


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Selection" line 51 (ids field)
# ROADMAP §5 Phase 5 line 256 ("Selection stores IDs only — never copied
# DataFrame rows.")
def test_selection_stores_ids_only() -> None:
    """Introspection: no DataFrame attribute on the dataclass."""
    sel = Selection(kind="trial", ids=np.array(["T1", "T2", "T3"]))
    field_types = {f.name: f.type for f in sel.__dataclass_fields__.values()}
    # Public spec fields: 7 from SPEC §"Selection" lines 49-56. Plus one
    # hidden _dataset (impl detail; documented in selection.py module
    # docstring).
    public_fields = {n for n in field_types if not n.startswith("_")}
    assert public_fields == {
        "kind",
        "ids",
        "label",
        "order_by",
        "is_ordered",
        "flag_policy",
        "provenance",
    }
    # Critically: there is no "rows" or "data" DataFrame field. Selection
    # is IDs only.
    for forbidden in ("rows", "data", "df", "trials", "table_rows"):
        assert forbidden not in field_types


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Selection" lines 62-63
def test_len_and_iter() -> None:
    ids = np.array(["T1", "T2", "T3", "T4"])
    sel = Selection(kind="trial", ids=ids)
    assert len(sel) == 4
    assert list(sel) == ["T1", "T2", "T3", "T4"]


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Selection" lines 78-80
# (set operations a & b, a | b, a - b)
class TestSetOperations:
    """Set operations on Selections of the same kind."""

    def _make(self, ids: list[str], kind: str = "trial") -> Selection:
        return Selection(kind=kind, ids=np.array(ids))

    def test_intersect_same_kind(self) -> None:
        a = self._make(["T1", "T2", "T3"])
        b = self._make(["T2", "T3", "T4"])
        result = a & b
        assert result.kind == "trial"
        # Order of self preserved; only IDs present in both kept.
        assert list(result.ids) == ["T2", "T3"]

    def test_union_same_kind(self) -> None:
        a = self._make(["T1", "T2"])
        b = self._make(["T2", "T3"])
        result = a | b
        assert result.kind == "trial"
        # Self order first, then unique extras from other.
        assert list(result.ids) == ["T1", "T2", "T3"]
        # Union resets ordering invariant — combined order is no longer
        # guaranteed to satisfy either input's order_by.
        assert result.is_ordered is False

    def test_setdiff_same_kind(self) -> None:
        a = self._make(["T1", "T2", "T3"])
        b = self._make(["T2", "T4"])
        result = a - b
        assert list(result.ids) == ["T1", "T3"]

    # SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Selection" line 84
    # ("Allowed only when `kind` matches.")
    # ROADMAP §5 Phase 5 line 257 ("Set operations work only across the
    # same `kind`; cross-kind operations must go through `relate(...)`
    # and raise GrainMismatchError otherwise.")
    def test_cross_kind_intersect_raises(self) -> None:
        trial_sel = self._make(["T1", "T2"], kind="trial")
        event_sel = self._make(["E1", "E2"], kind="event")
        with pytest.raises(GrainMismatchError, match="Cross-kind"):
            _ = trial_sel & event_sel

    def test_cross_kind_union_raises(self) -> None:
        a = self._make(["T1"], kind="trial")
        b = self._make(["I1"], kind="interval")
        with pytest.raises(GrainMismatchError):
            _ = a | b

    def test_cross_kind_setdiff_raises(self) -> None:
        a = self._make(["T1"], kind="trial")
        b = self._make(["B1"], kind="block")
        with pytest.raises(GrainMismatchError):
            _ = a - b


# ---------------------------------------------------------------------------
# Stub-method tests (Phase 5 declares these methods exist but the
# bodies land in Phase 6/8 or in the next Phase 5 step.)
# ---------------------------------------------------------------------------


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Selection" line 65
def test_features_without_dataset_raises_runtime() -> None:
    """Selection.features requires a Dataset reference."""
    sel = Selection(kind="trial", ids=np.array(["T1"]))
    with pytest.raises(RuntimeError, match="no Dataset reference"):
        sel.features(["win_stay"])


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Selection" line 65
def test_features_delegates_to_dataset_features(tmp_path) -> None:
    """Selection.features is a thin delegate to Dataset.features."""
    from pathlib import Path

    import pandas as pd

    from argus import Dataset
    from argus.features import WIN_STAY_REGISTRY_RECORD, clear_registry, register_feature

    tables = tmp_path / "tables"
    tables.mkdir()
    pd.DataFrame(
        {"animal_id": ["P3316"], "group_id": ["test/exp"], "species": ["rat"],
         "sex": ["male"], "date_of_birth": ["2023-06-01"],
         "age_at_start_days": [180.0], "weight_at_start_g": [320.0],
         "genotype": [None], "surgery_date": [None], "notes": [None]}
    ).to_parquet(tables / "animals.parquet", index=False)

    clear_registry()
    register_feature(WIN_STAY_REGISTRY_RECORD)
    try:
        ds = Dataset(tmp_path)
        sel = Selection(kind="interval", ids=np.array(["I1", "I2"]), _dataset=ds)
        df = sel.features("win_stay")  # No partitions, but registered → NaN frame.
        assert list(df.columns) == ["entity_id", "win_stay"]
        assert len(df) == 2
    finally:
        clear_registry()


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Selection" line 66 +
# ANALYSIS_OPERATIONS_v0.35.md §"Audit behavior" lines 276-301.
# ROADMAP §5 line 249 lists audit as a Phase 5 deliverable.
def test_audit_returns_minimal_report_without_dataset() -> None:
    from argus import AuditReport
    sel = Selection(kind="trial", ids=np.array(["T1", "T2"]), label="test")
    report = sel.audit()
    assert isinstance(report, AuditReport)
    assert report.kind == "trial"
    assert report.label == "test"
    assert report.n_entities == 2
    assert report.flag_policy == "default_view_v1"
    # Without _dataset, source-table-derived counts stay None.
    assert report.n_animals is None
    assert report.n_sessions is None
    # Phase 6 fills these in.
    assert report.dropped_by_flags is None
    assert report.missing_required_anchor is None


@_REAL_DATA
def test_audit_resolves_counts_with_dataset(ds: "Dataset", trial_sel: Selection) -> None:
    """Audit should fill in n_animals / n_sessions / n_blocks from the trials view."""
    report = trial_sel.audit()
    assert report.kind == "trial"
    assert report.n_entities == len(trial_sel)
    assert report.n_animals is not None and report.n_animals > 0
    assert report.n_sessions is not None and report.n_sessions > 0
    assert report.n_blocks is not None and report.n_blocks > 0
    # __str__ should produce the recommended report shape.
    text = str(report)
    assert "kind: trial" in text
    assert "n_entities:" in text
    assert "flag_policy:" in text


# N5 — Phase 5 close-out wires view_build_id into trial audits.
# SPEC: ANALYSIS_OPERATIONS_v0.35.md §"Audit behavior" line 298.
@_REAL_DATA
def test_audit_populates_view_build_id_for_trial_selection(
    ds: "Dataset", trial_sel: Selection
) -> None:
    """Trial selections carry the latest ``view_build_id`` in audit output."""
    report = trial_sel.audit()
    assert report.view_build_id is not None
    # Cross-check against view_manifest's latest 'trials' row.
    manifest = pd.read_parquet(ds.tables_dir / "view_manifest.parquet")
    latest = manifest.loc[manifest["view_name"] == "trials"].iloc[-1]
    assert report.view_build_id == str(latest["view_build_id"])
    assert "view_build_id:" in str(report)


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Selection" line 73
def test_signals_raises_NotImplementedError_phase_8() -> None:
    sel = Selection(kind="trial", ids=np.array(["T1"]))
    with pytest.raises(NotImplementedError, match="Phase 8"):
        sel.signals(streams=["DA_L"])


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Selection" line 72
# Smoke test: bucket_consecutive now returns a Grouping. Full parity
# against mp_analysis.metrics.add_trial_bins is verified in
# tests/argus/test_grouping.py::test_bucket_consecutive_matches_add_trial_bins.
@_REAL_DATA
def test_bucket_consecutive_returns_grouping(trial_sel: Selection) -> None:
    from argus import Grouping

    result = trial_sel.bucket_consecutive(
        size=20, within="session", order_by="trial_number_in_session"
    )
    assert isinstance(result, Grouping)
    assert result.kind == "trial"
    # At least one bucket exists.
    assert len(result) >= 1


# ---------------------------------------------------------------------------
# Group 2 — Real-data tests against data/views/trials.parquet
# ---------------------------------------------------------------------------


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Selection" line 67
# (`where(**equalities) -> Selection`)
@_REAL_DATA
def test_where_filters_by_equality(trial_sel: Selection, trials_df: pd.DataFrame) -> None:
    expected_n = int((trials_df["condition"] == "clon").sum())
    result = trial_sel.where(condition="clon")
    assert isinstance(result, Selection)
    assert result.kind == "trial"
    assert len(result) == expected_n
    # Cross-check: every returned ID maps to a row with condition='clon'.
    returned_rows = trials_df.set_index("trial_id").loc[list(result.ids)]
    assert (returned_rows["condition"] == "clon").all()


# ROADMAP §5 Phase 5 line 259 ("Selection order is preserved through
# every transformation.")
@_REAL_DATA
def test_where_preserves_selection_order(trial_sel: Selection) -> None:
    """``where`` keeps IDs in input order, dropping non-matches in place."""
    # Take a slice in deliberate order, then where(); the result should
    # be a subsequence of the input order (not re-sorted).
    head = Selection(
        kind="trial",
        ids=trial_sel.ids[:200],
        is_ordered=True,
        order_by=("trial_number_in_session",),
        _dataset=trial_sel._dataset,
    )
    result = head.where(reward_delivered=True)
    # Each id in result.ids appears in head.ids in the same order.
    head_index = {tid: i for i, tid in enumerate(head.ids)}
    positions = [head_index[t] for t in result.ids]
    assert positions == sorted(positions), (
        "where() reordered IDs; selection order must be preserved."
    )


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Selection" line 68
@_REAL_DATA
def test_filter_applies_callable(trial_sel: Selection, trials_df: pd.DataFrame) -> None:
    # Filter to short response-time trials (response_time_s < 1.0 s).
    result = trial_sel.filter(
        lambda row: pd.notna(row["response_time_s"]) and row["response_time_s"] < 1.0
    )
    rt = trials_df["response_time_s"]
    expected_n = int(((rt < 1.0) & rt.notna()).sum())
    assert len(result) == expected_n


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Selection" line 69
@_REAL_DATA
def test_order_sets_is_ordered_true(trial_sel: Selection) -> None:
    # Take a small slice so the sort is observable.
    head = Selection(
        kind="trial",
        ids=trial_sel.ids[:50],
        _dataset=trial_sel._dataset,
    )
    result = head.order("trial_number_in_session")
    assert result.is_ordered is True
    assert result.order_by == ("trial_number_in_session",)
    # IDs are now in ascending trial_number_in_session order.
    rows = result.table()
    seq = rows["trial_number_in_session"].to_list()
    assert seq == sorted(seq)


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Selection" line 64
@_REAL_DATA
def test_table_returns_rows_in_selection_order(trial_sel: Selection) -> None:
    # Reverse the ID order; table() should respect the reversed order.
    reversed_ids = trial_sel.ids[::-1][:30]
    reversed_sel = Selection(
        kind="trial",
        ids=reversed_ids,
        _dataset=trial_sel._dataset,
    )
    rows = reversed_sel.table()
    assert len(rows) == 30
    # Row IDs match the selection's ID order, not the source-table order.
    assert list(rows["trial_id"]) == list(reversed_ids)


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Selection" line 71
# Phase 5 ROADMAP line 264 ("Selection.nth_within(parent='block', n=3,
# order_by='trial_number_in_block') returns the third trial of each block.")
@_REAL_DATA
def test_nth_within_block_returns_third_trial(
    trial_sel: Selection, trials_df: pd.DataFrame
) -> None:
    result = trial_sel.nth_within(
        parent="block",
        n=3,
        order_by="trial_number_in_block",
    )
    assert isinstance(result, Selection)
    assert result.kind == "trial"
    assert result.is_ordered is True
    # Cross-check by direct pandas pull: number of blocks with ≥3 trials.
    has_block = trials_df["block_id"].notna()
    third_per_block = (
        trials_df.loc[has_block]
        .sort_values(["block_id", "trial_number_in_block"], kind="stable")
        .groupby("block_id", sort=False)
        .nth(2)["trial_id"]
        .to_numpy()
    )
    assert len(result) == len(third_per_block)
    # Every returned ID is in the expected set.
    assert set(result.ids) == set(third_per_block)
    # Each returned row has trial_number_in_block == 3 (when a block has
    # ≥3 trials and the trial_number_in_block sequence is contiguous,
    # which is the canonical case for matching pennies).
    returned_rows = trials_df.set_index("trial_id").loc[list(result.ids)]
    assert (returned_rows["trial_number_in_block"] == 3).all()


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Selection" line 70
@_REAL_DATA
def test_rank_within_block_assigns_per_block_rank(
    trial_sel: Selection, trials_df: pd.DataFrame
) -> None:
    result = trial_sel.rank_within(parent="block", by="trial_number_in_block")
    assert result.kind == "trial"
    assert result.is_ordered is True
    assert result.order_by == ("block_id", "trial_number_in_block")
    # Cardinality: rank_within filters nothing — only the trials whose
    # block_id is non-null end up in the result (NaN block_ids are
    # silently dropped by pandas sort).
    has_block = trials_df["block_id"].notna().sum()
    assert len(result) == int(has_block)
    # Returned rows, in result order, must be sorted ascending by
    # (block_id, trial_number_in_block).
    rows = result.table()
    sorted_rows = rows.sort_values(
        ["block_id", "trial_number_in_block"], kind="stable"
    ).reset_index(drop=True)
    assert rows["trial_id"].tolist() == sorted_rows["trial_id"].tolist()


# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Selection" line 71
# (OrderedSelectionRequiredError per argus.errors line 148)
@_REAL_DATA
def test_nth_within_without_order_raises(trial_sel: Selection) -> None:
    """Unordered Selection + no order_by argument → typed error."""
    unordered = Selection(
        kind="trial",
        ids=trial_sel.ids[:50],
        _dataset=trial_sel._dataset,
    )
    with pytest.raises(OrderedSelectionRequiredError, match="order_by"):
        unordered.nth_within(parent="block", n=3)


# ROADMAP §5 Phase 5 line 259 verbatim: "Selection order is preserved
# through every transformation." `test_where_preserves_selection_order`
# pins `where`; the tests below pin the rest.
#
# Semantics per operation (read from src/argus/selection.py):
# - filter  : subsequence of input order, like where.
# - order   : re-sorts; the order-claim is "order_by is honored",
#             pinned by `test_order_sets_is_ordered_true`. The relevant
#             order-preservation check here is the round-trip via table().
# - &       : intersect keeps LEFT operand's order.
# - |       : union concatenates; explicitly clears is_ordered=False
#             (the result has no order claim).
# - -       : setdiff keeps LEFT operand's order.
@_REAL_DATA
def test_filter_preserves_selection_order(trial_sel: Selection) -> None:
    head = Selection(
        kind="trial",
        ids=trial_sel.ids[:200],
        is_ordered=True,
        order_by=("trial_number_in_session",),
        _dataset=trial_sel._dataset,
    )
    result = head.filter(lambda row: bool(row["reward_delivered"]))
    head_index = {tid: i for i, tid in enumerate(head.ids)}
    positions = [head_index[t] for t in result.ids]
    assert positions == sorted(positions), (
        "filter() reordered IDs; selection order must be preserved."
    )


@_REAL_DATA
def test_intersect_preserves_left_order(trial_sel: Selection) -> None:
    a = Selection(
        kind="trial",
        ids=trial_sel.ids[:100],
        is_ordered=True,
        order_by=("trial_number_in_session",),
        _dataset=trial_sel._dataset,
    )
    # b is in shuffled order — must not influence the result order.
    shuffled = list(trial_sel.ids[:80])
    rng = np.random.default_rng(0)
    rng.shuffle(shuffled)
    b = Selection(
        kind="trial",
        ids=np.array(shuffled),
        _dataset=trial_sel._dataset,
    )
    result = a & b
    a_index = {tid: i for i, tid in enumerate(a.ids)}
    positions = [a_index[t] for t in result.ids]
    assert positions == sorted(positions), (
        "intersect (&) must preserve the LEFT operand's order."
    )


@_REAL_DATA
def test_setdiff_preserves_left_order(trial_sel: Selection) -> None:
    a = Selection(
        kind="trial",
        ids=trial_sel.ids[:100],
        is_ordered=True,
        order_by=("trial_number_in_session",),
        _dataset=trial_sel._dataset,
    )
    b = Selection(
        kind="trial",
        ids=trial_sel.ids[50:80],
        _dataset=trial_sel._dataset,
    )
    result = a - b
    a_index = {tid: i for i, tid in enumerate(a.ids)}
    positions = [a_index[t] for t in result.ids]
    assert positions == sorted(positions), (
        "setdiff (-) must preserve the LEFT operand's order."
    )


def test_union_clears_is_ordered() -> None:
    """``|`` concatenates → result has no single source-order claim.

    Implementation explicitly sets ``is_ordered=False, order_by=None``
    in src/argus/selection.py:148-151; this test pins that contract so a
    future refactor can't quietly start claiming an order it can't
    guarantee.
    """
    a = Selection(
        kind="trial",
        ids=np.array(["T1", "T2"]),
        is_ordered=True,
        order_by=("trial_number_in_session",),
    )
    b = Selection(
        kind="trial",
        ids=np.array(["T3"]),
        is_ordered=True,
        order_by=("trial_number_in_session",),
    )
    result = a | b
    assert result.is_ordered is False
    assert result.order_by is None


@_REAL_DATA
def test_rank_within_is_block_then_by_order(
    trial_sel: Selection, trials_df: pd.DataFrame
) -> None:
    """``rank_within`` sets is_ordered=True with order_by=(parent_col, by)."""
    result = trial_sel.rank_within(parent="block", by="trial_number_in_block")
    assert result.is_ordered is True
    assert result.order_by == ("block_id", "trial_number_in_block")
    rows = result.table()
    sorted_rows = rows.sort_values(
        ["block_id", "trial_number_in_block"], kind="stable"
    )
    assert list(rows["trial_id"]) == list(sorted_rows["trial_id"])


# Named-method aliases (ROADMAP §5 Phase 5 line 249) — operator forms are
# already covered above; these pin the named-method shape.
def test_named_intersect_matches_operator() -> None:
    a = Selection(kind="trial", ids=np.array(["T1", "T2", "T3"]))
    b = Selection(kind="trial", ids=np.array(["T2", "T4"]))
    op = a & b
    named = a.intersect(b)
    np.testing.assert_array_equal(op.ids, named.ids)


def test_named_union_matches_operator() -> None:
    a = Selection(kind="trial", ids=np.array(["T1", "T2"]))
    b = Selection(kind="trial", ids=np.array(["T2", "T3"]))
    op = a | b
    named = a.union(b)
    np.testing.assert_array_equal(op.ids, named.ids)


def test_named_setdiff_matches_operator() -> None:
    a = Selection(kind="trial", ids=np.array(["T1", "T2", "T3"]))
    b = Selection(kind="trial", ids=np.array(["T2"]))
    op = a - b
    named = a.setdiff(b)
    np.testing.assert_array_equal(op.ids, named.ids)


# Order preservation for the remaining transformations (ROADMAP §5 line 259
# "Selection order is preserved through every transformation"). Earlier
# tests pin `where`, `filter`, `&`, `-`, `|`, `rank_within`. The cases
# below pin `order`, `nth_within`, `bucket_consecutive`.
@_REAL_DATA
def test_order_is_subsequence_of_sort_key(trial_sel: Selection) -> None:
    """`order(col)` returns IDs sorted ascending by `col`."""
    head = Selection(
        kind="trial",
        ids=trial_sel.ids[:80],
        _dataset=trial_sel._dataset,
    )
    result = head.order("trial_number_in_session")
    rows = result.table()
    values = rows["trial_number_in_session"].tolist()
    assert values == sorted(values)


@_REAL_DATA
def test_nth_within_returned_ids_in_parent_natural_order(
    trial_sel: Selection,
) -> None:
    """`nth_within` yields one ID per parent, in parent-natural order."""
    result = trial_sel.nth_within(
        parent="block", n=1, order_by="trial_number_in_block"
    )
    rows = result.table()
    # Returned rows are one per block_id, in block_id ascending order
    # (stable sort guarantees that).
    block_ids = rows["block_id"].dropna().tolist()
    assert block_ids == sorted(block_ids)


@_REAL_DATA
def test_bucket_consecutive_each_bucket_in_parent_then_order(
    trial_sel: Selection,
) -> None:
    """Within each bucket-N selection, IDs are sorted by (session_id, tns)."""
    grouping = trial_sel.bucket_consecutive(
        size=20, within="session", order_by="trial_number_in_session"
    )
    for label, sel in zip(grouping.labels, grouping.selections):
        rows = sel.table()
        # The bucket's rows, in selection order, must equal those rows
        # stable-sorted by (session_id, trial_number_in_session).
        expected = rows.sort_values(
            ["session_id", "trial_number_in_session"], kind="stable"
        )["trial_id"].tolist()
        actual = rows["trial_id"].tolist()
        assert actual == expected, (
            f"bucket {label!r}: rows are not in (session_id, "
            f"trial_number_in_session) order."
        )
