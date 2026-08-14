"""Entity flags + flag policies (Phase 6).

# SPEC: DATA_ARCHITECTURE_v0.35.md §"entity_flags.parquet" lines 567-582
# SPEC: DATA_ARCHITECTURE_v0.35.md §"flag_policies.parquet" lines 584-604
#       (default-action table at lines 598-604)
# SPEC: ROADMAP §5 Phase 6 line 295 — "Selection.aggregate(...) consults the
#       active flag_policy and reports dropped entity counts"
# SPEC: TODO_v0.35.md line 205 — rules stored as JSON in flag_policies.parquet

Three pieces:

1. :class:`FlagRow` — frozen dataclass mirroring one row of
   ``entity_flags.parquet``.
2. :class:`FlagPolicy` — frozen dataclass mirroring one row of
   ``flag_policies.parquet``; deserializes ``rules_json`` lazily into a
   ``rules`` dict.
3. :func:`default_view_v1` factory + :func:`apply_flag_policy` — the
   pure-function entry point that ROADMAP:295 requires
   ``Selection.aggregate`` to consult.

Default-action set per DATA_ARCHITECTURE:598-604:

=================================== ==========================
Flag type                           Default action
=================================== ==========================
``exclude``                         ``drop``
``artifact``                        ``drop``   (signal loading;
                                    metadata retain happens at
                                    a different layer)
``low_quality``                     ``warn``
``manual_review_required``          ``warn``
``provisional_annotation``          ``drop_for_inferential``
=================================== ==========================

In Phase 6 the only effective policy is ``default_view_v1``, which is
the inferential view — so ``drop_for_inferential`` resolves to ``drop``
here. Other policies (e.g. a metadata-only view that retains artifacts)
arrive in later phases.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from typing import Optional

import pandas as pd

__all__ = [
    "FlagRow",
    "FlagPolicy",
    "default_view_v1",
    "apply_flag_policy",
    "persist_policies",
    "load_policies",
    "policies_to_dataframe",
    "flag_entity",
    "resolve_flag",
    "DROP",
    "WARN",
    "RETAIN",
    "DROP_FOR_INFERENTIAL",
]


# Action vocabulary used by FlagPolicy.rules and apply_flag_policy.
DROP = "drop"
WARN = "warn"
RETAIN = "retain"
DROP_FOR_INFERENTIAL = "drop_for_inferential"

_VALID_ACTIONS = frozenset({DROP, WARN, RETAIN, DROP_FOR_INFERENTIAL})


# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FlagRow:
    """One row of ``entity_flags.parquet``.

    Mirrors the 10 spec fields at DATA_ARCHITECTURE:571-582 plus the two
    codebase extensions present in :class:`argus.schemas.EntityFlagsSchema`
    (``flag_id`` PK, ``flag_subtype``). Spec-required fields come first;
    the two extensions trail with sensible defaults so old call sites
    that don't supply them still work.
    """

    entity_kind: str
    entity_id: str
    flag_type: str  # 'exclude' | 'artifact' | 'low_quality' | 'manual_review_required' | 'provisional_annotation'
    severity: str  # 'info' | 'warning' | 'error'
    active: bool
    reason: Optional[str]
    flagged_by: str
    source_run_id: Optional[str] = None
    created_at: str = ""
    resolved_at: Optional[str] = None
    flag_id: str = ""  # codebase extension; nullable per EntityFlagsSchema
    flag_subtype: Optional[str] = None


@dataclass(frozen=True)
class FlagPolicy:
    """One row of ``flag_policies.parquet`` with a lazily-decoded rules map.

    Mirrors the 5 spec fields at DATA_ARCHITECTURE:588-594. ``rules_json``
    stays as a JSON string for Parquet round-trip; ``.rules`` returns the
    decoded dict on access.
    """

    policy_id: str
    description: str
    rules_json: str
    created_at: str
    active: bool

    # Cached decoded mapping; populated on first access to ``rules``.
    _rules_cache: dict = field(default_factory=dict, repr=False, compare=False, hash=False)

    @property
    def rules(self) -> dict[str, str]:
        """Decoded ``flag_type -> action`` mapping from ``rules_json``."""
        if not self._rules_cache:
            decoded = json.loads(self.rules_json)
            for k, v in decoded.items():
                if v not in _VALID_ACTIONS:
                    raise ValueError(
                        f"FlagPolicy {self.policy_id!r} has unknown action "
                        f"{v!r} for flag_type {k!r}. Valid actions: "
                        f"{sorted(_VALID_ACTIONS)}."
                    )
            # frozen dataclass: write to the dict in-place (mutable container).
            self._rules_cache.update(decoded)
        return self._rules_cache


# ---------------------------------------------------------------------------
# Policy factories
# ---------------------------------------------------------------------------


def policies_to_dataframe(policies) -> pd.DataFrame:
    """Materialize a list of FlagPolicy as a schema-conformant DataFrame.

    Columns match :class:`argus.schemas.FlagPoliciesSchema`. Sorted by
    ``policy_id`` for deterministic output.
    """
    policies = sorted(policies, key=lambda p: p.policy_id)
    if not policies:
        return pd.DataFrame(
            {
                "policy_id": pd.Series([], dtype="object"),
                "description": pd.Series([], dtype="object"),
                "rules_json": pd.Series([], dtype="object"),
                "created_at": pd.Series([], dtype="object"),
                "active": pd.Series([], dtype="bool"),
            }
        )
    return pd.DataFrame(
        {
            "policy_id": [p.policy_id for p in policies],
            "description": [p.description for p in policies],
            "rules_json": [p.rules_json for p in policies],
            "created_at": [p.created_at for p in policies],
            "active": [p.active for p in policies],
        }
    )


def persist_policies(tables_root, policies) -> None:
    """Merge *policies* into ``tables_root/flag_policies.parquet``.

    Per ROADMAP §5 Phase 6 line 287. Schema-validated before write.

    The write is **append-or-replace by ``policy_id``** (the table's primary
    key), matching :func:`argus.features.persist_registry`. Policies already
    on disk that this call did not pass in are preserved — never truncated.

    Why a merge and not an overwrite: every :meth:`~argus.runs.AnalysisRunHandle.finish`
    persists policies, and it does so with only the canonical
    ``[default_view_v1()]`` (it never loads the on-disk set first). A plain
    overwrite would mean any non-default policy persisted by another run is
    silently dropped on the next finish(). The merge closes that
    truncation-on-finish foot-gun — the same bug class that
    ``register_default_grids`` hit via ``persist_registry``. (Latent today:
    no public API creates non-default policies yet, but the safe write costs
    nothing and is byte-identical for the default-only case.)

    Idempotent: rewriting an unchanged set produces identical content.
    """
    from pathlib import Path

    from .schemas import FlagPoliciesSchema

    new_df = policies_to_dataframe(policies)
    out = Path(tables_root) / "flag_policies.parquet"
    out.parent.mkdir(parents=True, exist_ok=True)

    if new_df.empty and out.is_file():
        # Nothing passed in: never erase policies already on disk.
        return

    if out.is_file():
        existing = pd.read_parquet(out)
        if not existing.empty:
            keep = existing[~existing["policy_id"].isin(set(new_df["policy_id"]))]
            new_df = pd.concat([keep, new_df], ignore_index=True)

    new_df = new_df.sort_values("policy_id", ignore_index=True)
    FlagPoliciesSchema.validate(new_df)
    new_df.to_parquet(out, index=False)


def load_policies(tables_root) -> list["FlagPolicy"]:
    """Read ``tables_root/flag_policies.parquet`` and return FlagPolicy objects."""
    from pathlib import Path

    from .schemas import FlagPoliciesSchema

    p = Path(tables_root) / "flag_policies.parquet"
    if not p.exists():
        return []
    df = pd.read_parquet(p)
    FlagPoliciesSchema.validate(df)
    return [
        FlagPolicy(
            policy_id=str(row["policy_id"]),
            description=str(row["description"]),
            rules_json=str(row["rules_json"]),
            created_at=str(row["created_at"]),
            active=bool(row["active"]),
        )
        for _, row in df.iterrows()
    ]


# Canonical creation date for default_view_v1, fixed so the policy's
# row in flag_policies.parquet is byte-identical across runs (important
# for parquet diffability and reproducible builds). Bumped only when the
# policy's rules_json content changes; the next version (``default_view_v2``)
# gets a fresh constant.
_DEFAULT_VIEW_V1_CREATED_AT = "2026-05-15T00:00:00Z"  # Phase 5 close-out date


def default_view_v1(created_at: str = _DEFAULT_VIEW_V1_CREATED_AT) -> FlagPolicy:
    """Build the canonical ``default_view_v1`` policy.

    Encodes the action table at DATA_ARCHITECTURE:598-604. This is the
    inferential default — ``provisional_annotation`` resolves to ``drop``
    when ``apply_flag_policy`` runs against it.

    ``created_at`` defaults to a fixed canonical date so the policy is
    byte-identical across runs (necessary for parquet diffability and
    deterministic ``persist_policies`` output). Pass a different value
    only when you genuinely need a different timestamp on the row.

    Returns
    -------
    FlagPolicy
        ``policy_id='default_view_v1'``, with ``rules_json`` matching the
        spec's default action table.
    """
    rules = {
        "exclude": DROP,
        "artifact": DROP,
        "low_quality": WARN,
        "manual_review_required": WARN,
        "provisional_annotation": DROP_FOR_INFERENTIAL,
    }
    return FlagPolicy(
        policy_id="default_view_v1",
        description=(
            "Default inferential view. Drops excluded and artifact entities; "
            "drops provisional annotations under inferential workflows; "
            "warns on low-quality and manual-review-required entities."
        ),
        rules_json=json.dumps(rules, sort_keys=True),
        created_at=created_at,
        active=True,
    )


# ---------------------------------------------------------------------------
# apply_flag_policy — required tests #2 and #3
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# flag_entity / resolve_flag — FW-2: experimenter-triggered exclusion
# ---------------------------------------------------------------------------
#
# Source: OPEN_QUESTIONS.md Q4 (Aaron, 2026-05-07) — "experimenter-triggered
# exclusion mechanism" deferred to Phase 6+. Builds on entity_flags +
# AnalysisRun, lets a researcher mark a session/animal/trial excluded
# with reason post-hoc, without editing the catalog YAML.


def flag_entity(
    ds,
    *,
    entity_kind: str,
    entity_id: str,
    flag_type: str,
    reason: str,
    flagged_by: str,
    severity: str = "warning",
    flag_subtype: Optional[str] = None,
    source_run_id: Optional[str] = None,
    created_at: Optional[str] = None,
) -> str:
    """Append an active flag row to ``entity_flags.parquet``.

    FW-2 per OPEN_QUESTIONS.md Q4. Used to record a post-hoc exclusion or
    QC decision without editing the catalog YAML. The new row gets a
    fresh ``flag_id`` and is written ``active=True``; downstream queries
    consulting ``default_view_v1`` will see it on the next read.

    Parameters
    ----------
    ds
        :class:`~argus.dataset.Dataset` whose ``tables/entity_flags.parquet``
        is appended to.
    entity_kind, entity_id
        The canonical entity being flagged. ``entity_kind`` must be a
        canonical kind (e.g. ``'interval'``, ``'session'``, ``'animal'``)
        — public aliases like ``'trial'`` must be canonicalized first.
    flag_type
        One of the spec-canonical values per DATA_ARCHITECTURE:575:
        ``'exclude'``, ``'artifact'``, ``'low_quality'``,
        ``'manual_review_required'``, ``'provisional_annotation'``.
    reason
        Human-readable explanation. Required — the whole point of FW-2
        is that exclusions carry a reason.
    flagged_by
        Who/what added the flag (e.g. ``'navid'``, ``'qc_pipeline_v3'``).
    severity
        ``'info'`` | ``'warning'`` | ``'error'``. Default ``'warning'``.
    flag_subtype, source_run_id
        Optional refinements per DATA_ARCHITECTURE:567-582.
    created_at
        ISO-8601 timestamp. Defaults to UTC now.

    Returns
    -------
    str
        The generated ``flag_id`` of the new row.
    """
    import uuid
    from datetime import datetime, timezone
    from pathlib import Path

    from .schemas import EntityFlagsSchema

    # Defensive validation: empty / None / whitespace entity_id is a
    # programmer-error signal — silently stringifying ``None`` to
    # ``"None"`` produces a flag that targets the literal string entity
    # and never matches anything.
    if entity_id is None or str(entity_id).strip() == "":
        raise ValueError(
            f"flag_entity: entity_id must be a non-empty string; got "
            f"{entity_id!r}. The flag would target no real entity."
        )
    if entity_kind is None or str(entity_kind).strip() == "":
        raise ValueError(
            f"flag_entity: entity_kind must be a non-empty canonical kind; got "
            f"{entity_kind!r}."
        )
    if reason is None or str(reason).strip() == "":
        raise ValueError(
            f"flag_entity: reason is required (FW-2 contract — every "
            f"experimenter-triggered exclusion carries a reason)."
        )

    if created_at is None:
        created_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    flag_id = f"FLAG_{uuid.uuid4().hex[:12]}"

    new_row = pd.DataFrame(
        [
            {
                "flag_id": flag_id,
                "entity_kind": entity_kind,
                "entity_id": entity_id,
                "flag_type": flag_type,
                "flag_subtype": flag_subtype,
                "severity": severity,
                "active": True,
                "reason": reason,
                "flagged_by": flagged_by,
                "source_run_id": source_run_id,
                "created_at": created_at,
                "resolved_at": None,
            }
        ]
    )
    EntityFlagsSchema.validate(new_row)

    path = Path(ds.tables_dir) / "entity_flags.parquet"
    if path.is_file():
        existing = pd.read_parquet(path)
        combined = pd.concat([existing, new_row], ignore_index=True)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        combined = new_row
    EntityFlagsSchema.validate(combined)
    combined.to_parquet(path, index=False)
    return flag_id


def resolve_flag(
    ds,
    *,
    flag_id: str,
    resolved_by: str,
    resolved_at: Optional[str] = None,
) -> None:
    """Mark an existing flag inactive (resolved) by setting ``active=False``.

    Counterpart to :func:`flag_entity` — lets researchers undo an
    earlier flag once the situation is resolved. Sets ``active=False``,
    writes ``resolved_at`` per DATA_ARCHITECTURE:582, and appends
    ``resolved_by`` to the row's ``reason`` (the canonical
    EntityFlagsSchema has no separate ``resolved_by`` column, so the
    audit trail lives in the prose field — *"resolved by <whom>:
    <original reason>"*).
    """
    from datetime import datetime, timezone
    from pathlib import Path

    from .schemas import EntityFlagsSchema

    if resolved_at is None:
        resolved_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    path = Path(ds.tables_dir) / "entity_flags.parquet"
    if not path.is_file():
        raise FileNotFoundError(f"No entity_flags.parquet at {path!s}")
    df = pd.read_parquet(path)
    mask = df["flag_id"].astype(str) == flag_id
    if not mask.any():
        raise KeyError(f"flag_id={flag_id!r} not found in entity_flags.")
    df.loc[mask, "active"] = False
    df.loc[mask, "resolved_at"] = resolved_at
    # Audit trail: prefix the original reason with the resolver's
    # identity + resolution timestamp. The canonical schema doesn't
    # carry a separate `resolved_by` column (DATA_ARCHITECTURE:567-582),
    # so this is the least-lossy place to record it.
    for idx in df.index[mask]:
        original_reason = df.at[idx, "reason"]
        prefix = f"[resolved by {resolved_by} @ {resolved_at}]"
        if original_reason and not str(original_reason).startswith(prefix):
            df.at[idx, "reason"] = f"{prefix} {original_reason}"
        elif not original_reason:
            df.at[idx, "reason"] = prefix
    EntityFlagsSchema.validate(df)
    df.to_parquet(path, index=False)


def apply_flag_policy(
    entities: pd.DataFrame,
    flags: pd.DataFrame,
    policy: FlagPolicy,
    *,
    inferential: bool = True,
) -> tuple[pd.DataFrame, dict[str, int]]:
    """Drop entities whose active flags resolve to ``drop`` under *policy*.

    Required by ROADMAP §5 Phase 6 line 295: "Selection.aggregate(...)
    consults the active flag_policy and reports dropped entity counts."

    Parameters
    ----------
    entities
        DataFrame with at least ``entity_kind`` and ``entity_id`` columns
        — the entities the caller wants to keep or drop.
    flags
        DataFrame matching :class:`argus.schemas.EntityFlagsSchema`. Only
        rows with ``active=True`` are consulted; resolved/inactive rows
        are skipped.
    policy
        The :class:`FlagPolicy` whose ``rules`` map ``flag_type`` to an
        action.
    inferential
        When ``True`` (default), ``drop_for_inferential`` resolves to
        ``drop``. When ``False`` (e.g. a metadata-only view), it
        resolves to ``retain``. Phase 6 only exercises the
        ``inferential=True`` path; the kwarg exists so later phases
        don't need a wider API change.

    Returns
    -------
    kept_entities, dropped_counts
        ``kept_entities`` is *entities* with dropped rows removed.
        ``dropped_counts`` is a ``flag_type -> n_dropped`` mapping
        across the entities that were dropped. Flag types absent from
        the drops do not appear in the dict.
    """
    rules = policy.rules
    active = flags[flags["active"].astype(bool)] if not flags.empty else flags

    drops_by_entity: dict[tuple[str, str], list[str]] = {}
    for _, row in active.iterrows():
        action = rules.get(row["flag_type"], RETAIN)
        if action == DROP or (action == DROP_FOR_INFERENTIAL and inferential):
            key = (str(row["entity_kind"]), str(row["entity_id"]))
            drops_by_entity.setdefault(key, []).append(str(row["flag_type"]))

    if not drops_by_entity:
        return entities.copy(), {}

    entity_key_pairs = list(
        zip(
            entities["entity_kind"].astype(str),
            entities["entity_id"].astype(str),
        )
    )
    entity_set = set(entity_key_pairs)  # one O(n) build
    drop_set = set(drops_by_entity.keys())
    keep_mask = [k not in drop_set for k in entity_key_pairs]
    kept = entities.loc[keep_mask].copy()

    # Per-flag-type drop counts. If an entity carries two active flags
    # both of which would drop it, we count both — the caller is asking
    # "how many drops per flag type" and "this entity is doubly flagged"
    # is itself useful diagnostic info.
    dropped_counts: Counter[str] = Counter()
    for entity_key, flag_types in drops_by_entity.items():
        if entity_key in entity_set:  # O(1) membership lookup
            for ft in flag_types:
                dropped_counts[ft] += 1

    return kept, dict(dropped_counts)
