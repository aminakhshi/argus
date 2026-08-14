"""``Grouping`` — ordered collection of same-kind Selections.

SPEC: docs/dev/ARGUS_Design_v0.35_MD/FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Grouping"
lines 86-109. Phase 5 deliverable per ``docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md`` §5
Phase 5 (lines 250, 253, 265).

Invariants:

- All ``selections`` share ``self.kind`` (enforced in ``__post_init__``;
  mixed kinds raise :class:`GrainMismatchError`).
- ``len(selections) == len(labels)`` (enforced).
- Frozen: every transformation returns a new Grouping.

Type-tagged subclasses (``TrialGrouping``, ``IntervalGrouping``,
``EventGrouping``) enforce a specific ``kind`` via ``__post_init__``.
Callers do not construct these directly — ``Selection.bucket_consecutive``
and (Phase 5 next step) ``Dataset.select(...).group_by(...)`` return the
matching subclass.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Iterable, Optional

import pandas as pd

from .errors import GrainMismatchError

if TYPE_CHECKING:
    from .selection import Selection

__all__ = [
    "Grouping",
    "GroupingAuditReport",
    "TrialGrouping",
    "IntervalGrouping",
    "EventGrouping",
]


@dataclass(frozen=True)
class Grouping:
    """Ordered collection of selections of the same kind.

    SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §"Grouping" lines 86-109.

    Public fields are exactly the 6 declared by the spec (lines 91-98).
    """

    kind: str
    name: str
    selections: tuple
    labels: tuple
    description: str = ""
    provenance: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        if len(self.selections) != len(self.labels):
            raise ValueError(
                f"Grouping requires len(selections) == len(labels); got "
                f"{len(self.selections)} vs {len(self.labels)}."
            )
        # All selections share self.kind (SPEC §"Grouping" line 88).
        for i, sel in enumerate(self.selections):
            if getattr(sel, "kind", None) != self.kind:
                raise GrainMismatchError(
                    f"Grouping(kind={self.kind!r}) cannot contain a "
                    f"Selection(kind={getattr(sel, 'kind', '?')!r}) at "
                    f"position {i}. All members must share the Grouping's "
                    f"kind. Use a separate Grouping (or route through "
                    f"Dataset.relate(...))."
                )

    # ---- Basic protocol (SPEC lines 104-105) ----

    def __len__(self) -> int:
        return len(self.selections)

    def __iter__(self):
        """Iterate over ``(label, selection)`` pairs in declaration order.

        SPEC line 105 (``__iter__()``) is silent on what is yielded.
        We yield label/selection pairs because every aggregation loop
        needs both; iterating just over selections would require the
        caller to track an index to reach ``self.labels[i]``.
        """
        return iter(zip(self.labels, self.selections))

    # ---- Table access (SPEC line 106) ----

    def load_all_table(
        self,
        columns: Optional[Iterable[str]] = None,
    ) -> dict:
        """Load each member selection's rows; return ``{label: DataFrame}``.

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §"Grouping" line 106.
        """
        cols = None if columns is None else list(columns)
        return {
            label: sel.table(cols)
            for label, sel in zip(self.labels, self.selections)
        }

    # ---- Stubs for later phases ----

    def load_all_signals(
        self,
        streams,
        anchor=None,
        window=None,
        mode: str = "snippet",
    ):
        """SPEC line 107 — lands in Phase 8.

        Returns ``dict[str, SnippetBatch | SegmentBatch]``; both batch
        types arrive in Phase 8 alongside clocks, alignment, and the
        photometry loader.
        """
        raise NotImplementedError(
            "Grouping.load_all_signals(...) lands in Phase 8 (SnippetBatch "
            "+ SegmentBatch return shapes). See "
            "docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md §5 Phase 8."
        )

    def audit(self) -> "GroupingAuditReport":
        """Return a structured audit report covering every member selection.

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §"Grouping" line 108
        + ``ANALYSIS_OPERATIONS_v0.35.md`` §"Audit behavior" lines 276-301.

        Each member's ``Selection.audit()`` is invoked, the per-group
        reports stored under ``per_group``, and totals folded into the
        report's top-level fields. ``n_entities`` is the sum across
        groups; ``n_animals`` / ``n_sessions`` are the cardinalities of
        the *union* across groups when every member's audit resolved
        them, otherwise ``None``.
        """
        per_group: dict[str, "AuditReport"] = {
            label: sel.audit() for label, sel in zip(self.labels, self.selections)
        }

        n_entities = sum(r.n_entities for r in per_group.values())

        def _union_count(attr: str, source_attr: str) -> Optional[int]:
            # Sum the IDs across member selections, then dedupe.
            # Skip the rollup if any member couldn't resolve its count.
            if any(getattr(r, attr) is None for r in per_group.values()):
                return None
            unique_ids: set = set()
            for sel in self.selections:
                ds = getattr(sel, "_dataset", None)
                if ds is None:
                    return None
                try:
                    rows = sel._resolve_source()
                except Exception:
                    return None
                id_col = sel._id_column()
                rows = rows.loc[rows[id_col].isin(sel.ids)]
                if source_attr not in rows.columns:
                    return None
                unique_ids.update(rows[source_attr].dropna().astype(str).tolist())
            return len(unique_ids)

        n_animals = _union_count("n_animals", "animal_id")
        n_sessions = _union_count("n_sessions", "session_id")

        # Flag policy: report a single value if every member agrees,
        # otherwise the literal string 'mixed' so the caller knows the
        # Grouping is not policy-uniform.
        policies = {r.flag_policy for r in per_group.values()}
        flag_policy = policies.pop() if len(policies) == 1 else "mixed"

        return GroupingAuditReport(
            name=self.name,
            kind=self.kind,
            n_groups=len(self.selections),
            n_entities=n_entities,
            n_animals=n_animals,
            n_sessions=n_sessions,
            flag_policy=flag_policy,
            per_group=per_group,
        )


@dataclass(frozen=True)
class GroupingAuditReport:
    """Audit report for a :class:`Grouping`.

    SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §"Grouping" line 108
    + ``ANALYSIS_OPERATIONS_v0.35.md`` §"Audit behavior" lines 276-301.

    Top-level fields summarize the Grouping; ``per_group`` carries the
    per-member :class:`~argus.selection.AuditReport` keyed by label.
    """

    name: str
    kind: str
    n_groups: int
    n_entities: int
    n_animals: Optional[int]
    n_sessions: Optional[int]
    flag_policy: str
    per_group: dict

    def __str__(self) -> str:
        lines = [
            f"Grouping: {self.name or '(unnamed)'}",
            f"kind: {self.kind}",
            f"n_groups: {self.n_groups}",
            f"n_entities: {self.n_entities}",
        ]
        if self.n_animals is not None:
            lines.append(f"n_animals: {self.n_animals}")
        if self.n_sessions is not None:
            lines.append(f"n_sessions: {self.n_sessions}")
        lines.append(f"flag_policy: {self.flag_policy}")
        for label, r in self.per_group.items():
            lines.append(f"  {label}: n_entities={r.n_entities}")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Type-tagged subclasses (ROADMAP §5 Phase 5 line 250)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TrialGrouping(Grouping):
    """Grouping invariant: ``kind == 'trial'``."""

    def __post_init__(self) -> None:
        if self.kind != "trial":
            raise ValueError(
                f"TrialGrouping requires kind='trial'; got {self.kind!r}."
            )
        super().__post_init__()


@dataclass(frozen=True)
class IntervalGrouping(Grouping):
    """Grouping invariant: ``kind == 'interval'``."""

    def __post_init__(self) -> None:
        if self.kind != "interval":
            raise ValueError(
                f"IntervalGrouping requires kind='interval'; got {self.kind!r}."
            )
        super().__post_init__()


@dataclass(frozen=True)
class EventGrouping(Grouping):
    """Grouping invariant: ``kind == 'event'``."""

    def __post_init__(self) -> None:
        if self.kind != "event":
            raise ValueError(
                f"EventGrouping requires kind='event'; got {self.kind!r}."
            )
        super().__post_init__()
