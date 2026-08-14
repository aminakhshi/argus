"""``Selection`` — typed immutable subset of entity IDs.

SPEC: docs/dev/ARGUS_Design_v0.35_MD/FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Selection"
lines 41-84. Phase 5 deliverable per ``docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md`` §5
Phase 5 (lines 243-272).

Invariants (ROADMAP lines 255-259):

- Selection stores entity IDs only — never copied DataFrame rows.
- Set operations across kinds raise :class:`GrainMismatchError`.
- Every operation returns a new Selection; no mutation.
- Selection order is preserved through every transformation.

A Selection carries a hidden reference to the originating
:class:`Dataset` (stored as a dataclass field with ``repr=False,
compare=False``) so that methods like :meth:`where`, :meth:`order`,
and :meth:`table` can resolve column values from the canonical source
table. The 7 SPEC-listed public fields are exactly as
``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` lines 49-56 declare; the
hidden ``_dataset`` field is an implementation detail outside the
public field set and is excluded from equality / repr.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from dataclasses import replace as _dc_replace
from typing import TYPE_CHECKING, Any, Callable, Iterable, Optional, Union

import numpy as np
import pandas as pd

from .errors import GrainMismatchError, OrderedSelectionRequiredError

if TYPE_CHECKING:
    from .dataset import Dataset

__all__ = ["AuditReport", "Selection"]


@dataclass(frozen=True)
class AuditReport:
    """Structured audit of a :class:`Selection`.

    SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §"Selection" line 66 +
    ``ANALYSIS_OPERATIONS_v0.35.md`` §"Audit behavior" lines 276-301.

    Phase 5 ships a minimal version with the counts and policy fields
    that don't require the flag-policy resolver. Phase 6 will extend
    with ``dropped_by_flags`` (per active flag policy), and Phase 8
    will add ``missing_required_anchor`` and ``view_build_id``.
    """

    label: str
    kind: str
    n_entities: int
    n_animals: int | None
    n_sessions: int | None
    n_blocks: int | None
    flag_policy: str
    dropped_by_flags: int | None = None
    missing_required_anchor: int | None = None
    view_build_id: str | None = None

    def __str__(self) -> str:
        lines = [
            f"Selection: {self.label or '(unlabeled)'}",
            f"kind: {self.kind}",
            f"n_entities: {self.n_entities}",
        ]
        if self.n_animals is not None:
            lines.append(f"n_animals: {self.n_animals}")
        if self.n_sessions is not None:
            lines.append(f"n_sessions: {self.n_sessions}")
        if self.n_blocks is not None:
            lines.append(f"n_blocks: {self.n_blocks}")
        lines.append(f"flag_policy: {self.flag_policy}")
        if self.dropped_by_flags is not None:
            lines.append(f"dropped_by_flags: {self.dropped_by_flags}")
        if self.missing_required_anchor is not None:
            lines.append(f"missing_required_anchor: {self.missing_required_anchor}")
        if self.view_build_id is not None:
            lines.append(f"view_build_id: {self.view_build_id}")
        return "\n".join(lines)


# Canonical kind → ID column on the source table. Used by every
# Selection method that resolves values from the underlying data.
_KIND_ID_COLUMN: dict[str, str] = {
    "trial": "trial_id",
    "event": "event_id",
    "interval": "interval_id",
    "block": "interval_id",  # blocks live in intervals.parquet
    "session": "session_id",
    "animal": "animal_id",
}


@dataclass(frozen=True)
class Selection:
    """Typed immutable subset of entity IDs.

    SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §"Selection" lines 41-84.

    Public fields are exactly the 7 declared in the spec (lines 49-56).
    The trailing ``_dataset`` field is hidden implementation state
    (``repr=False, compare=False``) and does not appear in the spec
    field set — see module docstring.
    """

    kind: str
    ids: np.ndarray
    label: str = ""
    order_by: Optional[tuple] = None
    is_ordered: bool = False
    flag_policy: str = "default_view_v1"
    provenance: dict = field(default_factory=dict)
    _dataset: Optional["Dataset"] = field(default=None, repr=False, compare=False)

    # ---- Basic protocol ----

    def __len__(self) -> int:
        return int(len(self.ids))

    def __iter__(self) -> Iterable:
        return iter(self.ids)

    # ---- Set operations (SPEC §"Selection" lines 76-84) ----
    #
    # Allowed only when kinds match. Cross-kind operations raise
    # GrainMismatchError; route through Dataset.relate(...) instead.

    def __and__(self, other: "Selection") -> "Selection":
        self._require_same_kind(other, op="&")
        keep = np.isin(self.ids, other.ids)
        new_ids = self.ids[keep]
        return self._replace(
            ids=new_ids,
            label=_combine_labels(self.label, other.label, op="&"),
        )

    def __or__(self, other: "Selection") -> "Selection":
        self._require_same_kind(other, op="|")
        extra_mask = ~np.isin(other.ids, self.ids)
        new_ids = np.concatenate([self.ids, other.ids[extra_mask]])
        return self._replace(
            ids=new_ids,
            label=_combine_labels(self.label, other.label, op="|"),
            is_ordered=False,
            order_by=None,
        )

    def __sub__(self, other: "Selection") -> "Selection":
        self._require_same_kind(other, op="-")
        keep = ~np.isin(self.ids, other.ids)
        new_ids = self.ids[keep]
        return self._replace(
            ids=new_ids,
            label=_combine_labels(self.label, other.label, op="-"),
        )

    # Named-method aliases per ROADMAP §5 line 249.
    def intersect(self, other: "Selection") -> "Selection":
        """Named alias for ``self & other``. ROADMAP §5 line 249."""
        return self.__and__(other)

    def union(self, other: "Selection") -> "Selection":
        """Named alias for ``self | other``. ROADMAP §5 line 249."""
        return self.__or__(other)

    def setdiff(self, other: "Selection") -> "Selection":
        """Named alias for ``self - other``. ROADMAP §5 line 249."""
        return self.__sub__(other)

    def _require_same_kind(self, other: "Selection", *, op: str) -> None:
        if not isinstance(other, Selection):
            raise TypeError(
                f"Set operation {op!r} requires another Selection; got "
                f"{type(other).__name__}."
            )
        if self.kind != other.kind:
            raise GrainMismatchError(
                f"Cross-kind set operation {op!r} is not permitted between "
                f"Selection(kind={self.kind!r}) and "
                f"Selection(kind={other.kind!r}). Cross-grain joins must "
                f"go through Dataset.relate(...)."
            )

    # ---- Predicate filtering (SPEC lines 67-69) ----

    def where(self, **equalities: Any) -> "Selection":
        """Filter by equality predicates on the source table or features.

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §"Selection" line 67
        + ``ANALYSIS_OPERATIONS_v0.35.md`` §"Features" lines 436-454 (the
        features fall-through path).

        Each ``column=value`` kwarg is matched first against the source
        table; columns not present there fall through to
        ``Dataset.features(self, [name])``, which scans
        ``entity_features.parquet`` partitions and returns the resolved
        latest value per entity. Undefined (NaN) feature values fail
        the equality and the entity is dropped.

        Selection order is preserved: returned IDs appear in the same
        order as ``self.ids``, with non-matching IDs dropped.
        """
        if not equalities:
            return self
        source = self._resolve_source()
        id_col = self._id_column()
        subset = source.loc[source[id_col].isin(self.ids)]

        # Split kwargs into source-table columns vs. feature names.
        source_preds = {k: v for k, v in equalities.items() if k in subset.columns}
        feature_preds = {k: v for k, v in equalities.items() if k not in subset.columns}

        # Apply source-column filters first.
        for col, val in source_preds.items():
            subset = subset.loc[subset[col] == val]

        # Feature fall-through (ANALYSIS_OPERATIONS:436-454).
        if feature_preds:
            if self._dataset is None:
                raise KeyError(
                    f"where(): columns {sorted(feature_preds)} not on "
                    f"{self.kind!r} source table and no Dataset attached "
                    f"for entity_features fall-through."
                )
            current_ids = subset[id_col].astype(str).tolist()
            sub_for_lookup = self._replace(
                ids=np.array(current_ids, dtype=self.ids.dtype)
            )
            feat_df = self._dataset.features(
                sub_for_lookup, list(feature_preds.keys())
            ).set_index("entity_id")

            keep_mask = pd.Series(True, index=range(len(current_ids)))
            for col, val in feature_preds.items():
                if col not in feat_df.columns:
                    # No rows for this feature anywhere -> nothing matches.
                    keep_mask &= False
                    continue
                col_series = feat_df[col].reindex(current_ids)
                # NaN never equals anything (incl. False / pd.NA) -> drop.
                # `.eq(val)` on a nullable Boolean / Float64 Series returns
                # pd.NA for null cells; coerce to plain bool with notna mask.
                match = col_series.eq(val) & col_series.notna()
                keep_mask &= match.fillna(False).astype(bool).values
            kept_ids = [
                cid for cid, keep in zip(current_ids, keep_mask) if bool(keep)
            ]
            subset = subset.loc[subset[id_col].astype(str).isin(kept_ids)]

        matched = set(subset[id_col].tolist())
        new_ids = np.array(
            [i for i in self.ids if i in matched],
            dtype=self.ids.dtype,
        )
        return self._replace(ids=new_ids)

    def filter(
        self,
        where: Callable[[pd.Series], bool],
        label: Optional[str] = None,
    ) -> "Selection":
        """Filter rows by a callable predicate.

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §"Selection" line 68
        (``filter(where, label=None) -> Selection``).

        The first argument receives one row (``pd.Series``) at a time
        and must return a truthy / falsy value. Selection order is
        preserved.

        .. note::

            The parameter is named ``where`` to match the SPEC verbatim,
            even though :meth:`Selection.where` is a separate
            equality-filter method. They are distinct operations:
            ``where(**equalities)`` filters by column-value equality;
            ``filter(where=callable)`` filters by an arbitrary callable.
        """
        source = self._resolve_source()
        id_col = self._id_column()
        subset = source.loc[source[id_col].isin(self.ids)]
        if len(subset) == 0:
            mask = pd.Series([], dtype=bool)
        else:
            mask = subset.apply(where, axis=1).astype(bool)
        matched = set(subset.loc[mask, id_col].tolist())
        new_ids = np.array(
            [i for i in self.ids if i in matched],
            dtype=self.ids.dtype,
        )
        changes: dict[str, Any] = {"ids": new_ids}
        if label is not None:
            changes["label"] = label
        return self._replace(**changes)

    def order(self, order_by: Union[str, Iterable[str]]) -> "Selection":
        """Sort IDs by source-table column values.

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §"Selection" line 69.

        Returns a new Selection with ``is_ordered=True`` and
        ``order_by`` set to the supplied column tuple.
        """
        order_tuple = (
            (order_by,) if isinstance(order_by, str) else tuple(order_by)
        )
        source = self._resolve_source()
        id_col = self._id_column()
        subset = source.loc[source[id_col].isin(self.ids)].copy()
        subset = subset.sort_values(list(order_tuple), kind="stable")
        new_ids = subset[id_col].to_numpy()
        return self._replace(
            ids=new_ids,
            order_by=order_tuple,
            is_ordered=True,
        )

    # ---- Within-parent operations (SPEC lines 70-72) ----

    def rank_within(
        self,
        parent: str,
        by: str,
        where: Optional[dict] = None,
    ) -> "Selection":
        """Order entities by their rank within each parent group.

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §"Selection" line 70.

        Within each parent (identified by the ``{parent}_id`` column on
        the entity table), entities are sorted ascending by *by*. The
        returned Selection's overall order is by parent natural order,
        with each parent's children in rank order. ``is_ordered=True``;
        ``order_by`` reflects the (parent_id_col, by) tuple.
        """
        parent_col = f"{parent}_id"
        source = self._resolve_source()
        id_col = self._id_column()
        subset = source.loc[source[id_col].isin(self.ids)].copy()
        if parent_col not in subset.columns:
            raise KeyError(
                f"rank_within(parent={parent!r}): column {parent_col!r} not "
                f"on {self.kind!r} source table."
            )
        if where:
            for col, val in where.items():
                subset = subset.loc[subset[col] == val]
        subset = subset.sort_values([parent_col, by], kind="stable")
        new_ids = subset[id_col].to_numpy()
        return self._replace(
            ids=new_ids,
            order_by=(parent_col, by),
            is_ordered=True,
        )

    def nth_within(
        self,
        parent: str,
        n: int,
        order_by: Optional[str] = None,
        where: Optional[dict] = None,
    ) -> "Selection":
        """Take the *n*-th entity within each parent group (1-based).

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §"Selection" line 71.

        Within each parent (identified by the ``{parent}_id`` column on
        the entity table), entities are sorted ascending by *order_by*
        and the *n*-th (1-based) is selected. Parents with fewer than
        *n* entities contribute no row.

        Phase 5 flagship gate case: ``trials.nth_within(parent='block',
        n=3, order_by='trial_number_in_block')`` returns the third
        trial of each block.

        Raises
        ------
        OrderedSelectionRequiredError
            If *order_by* is not supplied and the Selection is not
            already ordered.
        """
        if order_by is None:
            if not self.is_ordered or not self.order_by:
                raise OrderedSelectionRequiredError(
                    f"nth_within(parent={parent!r}, n={n}) requires an "
                    f"explicit order_by argument when the Selection is "
                    f"not already ordered."
                )
            order_by = self.order_by[-1]
        parent_col = f"{parent}_id"
        source = self._resolve_source()
        id_col = self._id_column()
        subset = source.loc[source[id_col].isin(self.ids)].copy()
        if parent_col not in subset.columns:
            raise KeyError(
                f"nth_within(parent={parent!r}): column {parent_col!r} not "
                f"on {self.kind!r} source table."
            )
        if where:
            for col, val in where.items():
                subset = subset.loc[subset[col] == val]
        subset = subset.sort_values([parent_col, order_by], kind="stable")
        picked = subset.groupby(parent_col, sort=False).nth(n - 1)
        new_ids = picked[id_col].to_numpy()
        return self._replace(
            ids=new_ids,
            order_by=(parent_col, order_by),
            is_ordered=True,
        )

    def bucket_consecutive(
        self,
        size: int,
        within: str,
        order_by: Optional[str] = None,
    ):
        """Bucket consecutive entities into fixed-size buckets within each parent.

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §"Selection" line 72.

        Each entity is assigned ``bucket = (order_by_value - 1) // size + 1``,
        where ``order_by_value`` is the value of the *order_by* column on
        the entity table. The *order_by* column **must be 1-indexed
        integer-valued** (e.g. ``trial_number_in_session``). Entities are
        then grouped **across parents** by bucket — so bucket 1 of the
        returned Grouping collects every parent's first *size* entities
        (by *order_by* value), bucket 2 collects the next *size*, etc.

        **Value-based, not position-based.** A trial dropped from the
        Selection (e.g. by a flag policy or a ``where`` filter) does NOT
        shift subsequent trials' bucket assignments — a trial with
        ``trial_number_in_session=21`` always lands in bucket_2 (for
        ``size=20``), regardless of whether trials 1-20 are present in
        the Selection. This is the contract that closes ROADMAP §5
        Phase 5 line 265 (parity with ``add_trial_bins``).

        Returns a :class:`~argus.grouping.TrialGrouping` /
        ``IntervalGrouping`` / ``EventGrouping`` matching ``self.kind``
        (generic :class:`~argus.grouping.Grouping` for other kinds).
        Labels are ``"bucket_1"``, ``"bucket_2"``, ….

        Raises
        ------
        OrderedSelectionRequiredError
            If *order_by* is not supplied and the Selection is not
            already ordered.
        """
        if order_by is None:
            if not self.is_ordered or not self.order_by:
                raise OrderedSelectionRequiredError(
                    f"bucket_consecutive(size={size}, within={within!r}) "
                    f"requires an explicit order_by argument when the "
                    f"Selection is not already ordered."
                )
            order_by = self.order_by[-1]
        parent_col = f"{within}_id"
        source = self._resolve_source()
        id_col = self._id_column()
        subset = source.loc[source[id_col].isin(self.ids)].copy()
        if parent_col not in subset.columns:
            raise KeyError(
                f"bucket_consecutive(within={within!r}): column "
                f"{parent_col!r} not on {self.kind!r} source table."
            )
        subset = subset.sort_values([parent_col, order_by], kind="stable")
        # Value-based: bucket = (order_by_value - 1) // size + 1.
        # Matches mp_analysis.metrics.add_trial_bins(df, size) exactly.
        bucket = ((subset[order_by] - 1) // size + 1).astype(int)
        subset = subset.assign(_bucket=bucket)

        selections: list = []
        labels: list[str] = []
        for bucket_index in sorted(subset["_bucket"].unique()):
            bucket_ids = subset.loc[
                subset["_bucket"] == bucket_index, id_col
            ].to_numpy()
            label = f"bucket_{int(bucket_index)}"
            selections.append(
                self._replace(
                    ids=bucket_ids,
                    label=label,
                    order_by=(parent_col, order_by),
                    is_ordered=True,
                )
            )
            labels.append(label)

        # Pick the right Grouping subclass by kind. Lazy import avoids
        # a circular dependency at module load (grouping.py declares
        # Selection only as a TYPE_CHECKING hint).
        from .grouping import (
            EventGrouping,
            Grouping,
            IntervalGrouping,
            TrialGrouping,
        )

        cls = {
            "trial": TrialGrouping,
            "interval": IntervalGrouping,
            "event": EventGrouping,
        }.get(self.kind, Grouping)

        return cls(
            kind=self.kind,
            name=f"bucket_consecutive(size={size}, within={within!r})",
            selections=tuple(selections),
            labels=tuple(labels),
        )

    # ---- Table access (SPEC line 64) ----

    def table(self, columns: Optional[Iterable[str]] = None) -> pd.DataFrame:
        """Return source-table rows for this Selection's IDs.

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §"Selection" line 64.

        Rows are returned in **selection order** (the order of
        ``self.ids``), not source-table order — per Phase 5 ROADMAP
        line 259: "Selection order is preserved through every
        transformation."
        """
        source = self._resolve_source()
        id_col = self._id_column()
        indexed = source.set_index(id_col, drop=False)
        rows = indexed.loc[list(self.ids)].reset_index(drop=True)
        if columns is not None:
            rows = rows.loc[:, list(columns)]
        return rows

    # ---- Stubs for later phases ----

    def features(self, names, *, version=None) -> pd.DataFrame:
        """Resolve scalar features for this Selection.

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §"Selection" line 65 +
        ``ANALYSIS_OPERATIONS_v0.35.md`` §"Features" lines 436-454.

        Thin delegate to :meth:`argus.dataset.Dataset.features` — the
        wide-format reader of ``entity_features.parquet`` with version
        resolution. See :meth:`Dataset.features` for parameter semantics.
        """
        if self._dataset is None:
            raise RuntimeError(
                f"Selection(kind={self.kind!r}) has no Dataset reference; "
                f"cannot resolve features. Construct via Dataset.select(...) "
                f"or pass _dataset= explicitly."
            )
        return self._dataset.features(self, names, version=version)

    def audit(self) -> "AuditReport":
        """Return a structured :class:`AuditReport` describing this Selection.

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §"Selection" line 66 +
        ``ANALYSIS_OPERATIONS_v0.35.md`` §"Audit behavior" lines 276-301.

        Phase 5 ships the counts and policy fields that resolve from
        source-table columns alone (``n_entities``, ``n_animals``,
        ``n_sessions``, ``n_blocks`` where applicable, ``flag_policy``),
        plus ``view_build_id`` for trial selections (read from
        ``view_manifest.parquet``'s latest ``trials`` build).
        The survivor counts above (``n_entities`` / ``n_animals`` /
        ``n_sessions`` / ``n_blocks``) are the authoritative "how many
        entities did I actually use" figures. ``dropped_by_flags`` and
        ``missing_required_anchor`` are not yet populated (they remain
        ``None``); per-policy exclusion accounting is a tracked known gap.
        """
        n_entities = len(self.ids)
        n_animals: Optional[int] = None
        n_sessions: Optional[int] = None
        n_blocks: Optional[int] = None
        view_build_id: Optional[str] = None

        # Audit is best-effort metadata: never raise from here. Catch the
        # narrow set of errors that can plausibly come from source-table
        # resolution (missing file, missing column, schema validation,
        # ARGUS-internal errors). A bare ``except Exception`` would also
        # swallow programmer bugs like NameError / AttributeError, which
        # we want to surface during development. SchemaValidationError
        # is raised via pandera; FileNotFoundError comes from a missing
        # canonical table; KeyError comes from missing ID column.
        _AUDIT_SUPPRESSED = (
            FileNotFoundError,
            KeyError,
            ValueError,
            RuntimeError,
        )
        if self._dataset is not None and n_entities > 0:
            try:
                rows = self._resolve_source()
                id_col = self._id_column()
                rows = rows.loc[rows[id_col].isin(self.ids)]
                if "animal_id" in rows.columns:
                    n_animals = int(rows["animal_id"].nunique())
                if "session_id" in rows.columns:
                    n_sessions = int(rows["session_id"].nunique())
                if "block_id" in rows.columns:
                    n_blocks = int(rows["block_id"].nunique())
            except _AUDIT_SUPPRESSED:
                pass

        if self._dataset is not None and self.kind == "trial":
            try:
                view_build_id = _latest_view_build_id(self._dataset, "trials")
            except (FileNotFoundError, KeyError, ValueError):
                pass

        return AuditReport(
            label=self.label,
            kind=self.kind,
            n_entities=n_entities,
            n_animals=n_animals,
            n_sessions=n_sessions,
            n_blocks=n_blocks,
            flag_policy=self.flag_policy,
            view_build_id=view_build_id,
        )

    def signals(self, streams, anchor=None, window=None, mode: str = "snippet"):
        """SPEC line 73 — lands in Phase 8.

        Signal loaders require clocks, alignment, streams, grids, and
        projections, all of which arrive in Phase 8.
        """
        raise NotImplementedError(
            "Selection.signals(...) lands in Phase 8 (clocks + alignment "
            "+ session store + photometry loaders). See "
            "docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md §5 Phase 8."
        )

    # ---- Internals ----

    def _replace(self, **changes: Any) -> "Selection":
        """Copy self with *changes*; preserves the hidden ``_dataset``."""
        return _dc_replace(self, **changes)

    def _resolve_source(self) -> pd.DataFrame:
        """Resolve this Selection's kind to its source DataFrame.

        Reads through public ``Dataset`` accessors; never touches a
        backend file directly (hard rule #4 in
        ``.claude/rules/argus-migration.md``). Trial selections read the
        unfiltered trials view (``flag_policy=None``); flag-policy
        filtering happens at the ``Dataset.select(...)`` boundary, not
        inside Selection methods. ``assert_fresh=False`` because the
        freshness check belongs at the Selection-construction boundary,
        not on every read.
        """
        if self._dataset is None:
            raise RuntimeError(
                f"Selection(kind={self.kind!r}) has no Dataset reference; "
                f"cannot resolve source table. Construct via "
                f"Dataset.select(...) or pass _dataset= explicitly."
            )
        if self.kind == "trial":
            return self._dataset.view(
                "trials", assert_fresh=False, flag_policy=None
            )
        if self.kind == "block":
            intervals = self._dataset.table("intervals")
            return intervals.loc[
                intervals["interval_type"] == "block"
            ].reset_index(drop=True)
        if self.kind == "interval":
            return self._dataset.table("intervals")
        if self.kind == "event":
            return self._dataset.table("events")
        if self.kind == "session":
            return self._dataset.table("sessions")
        if self.kind == "animal":
            return self._dataset.table("animals")
        raise NotImplementedError(
            f"Selection kind {self.kind!r} has no source-table resolution. "
            f"Known kinds: {sorted(_KIND_ID_COLUMN)}."
        )

    def _id_column(self) -> str:
        try:
            return _KIND_ID_COLUMN[self.kind]
        except KeyError as exc:
            raise NotImplementedError(
                f"Selection kind {self.kind!r} has no ID-column mapping. "
                f"Known kinds: {sorted(_KIND_ID_COLUMN)}."
            ) from exc


def _combine_labels(a: str, b: str, *, op: str) -> str:
    if not a and not b:
        return ""
    return f"({a or '?'} {op} {b or '?'})"


def _latest_view_build_id(dataset: "Dataset", view_name: str) -> Optional[str]:
    """Latest ``view_build_id`` for *view_name* from ``view_manifest.parquet``.

    Returns ``None`` if the manifest is absent or has no rows for the
    given view (best-effort; ``Selection.audit`` swallows any error).
    """
    manifest_path = dataset.tables_dir / "view_manifest.parquet"
    if not manifest_path.is_file():
        return None
    manifest = pd.read_parquet(manifest_path)
    rows = manifest.loc[manifest["view_name"] == view_name]
    if rows.empty:
        return None
    return str(rows.iloc[-1]["view_build_id"])
