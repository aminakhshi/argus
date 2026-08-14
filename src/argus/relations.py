"""``relate(...)`` — cross-grain relation lookups.

SPEC: docs/dev/ARGUS_Design_v0.35_MD/FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md
§"Dataset" lines 129-130 and docs/dev/ARGUS_Design_v0.35_MD/ANALYSIS_OPERATIONS_v0.35.md
§"Relation operations" lines 305-346.

Phase 5 ROADMAP §5 line 251 requires this module exist with four
relation kinds: ``within``, ``child_of``, ``parent_of``,
``nearest_preceding``. ``contains``, ``overlaps``, ``nearest_following``,
``paired_with`` are deferred per ``docs/dev/ARGUS_v0.35_DEFERRED.md`` rows
7-10.

``Dataset.relate`` is a one-line delegator to :func:`relate`; the
underlying constants (`_KIND_SOURCE`, `_KIND_ID_COLUMN`,
`_RELATIONS_KIND_NORMALIZED`, etc.) live in :mod:`argus.dataset` because
they are also used by `select` / `selection_from_ids` / `_resolve_kind_rows`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Optional

import numpy as np
import pandas as pd

from .errors import GrainMismatchError, RelationCardinalityError

if TYPE_CHECKING:
    from .dataset import Dataset
    from .selection import Selection

__all__ = ["relate", "event_trial_features"]


def relate(
    ds: "Dataset",
    source: "Selection",
    target_kind: str,
    relation: str,
    *,
    where: Optional[str] = None,
    target_selection: Optional["Selection"] = None,
    cardinality: str = "many",
    label: Optional[str] = None,
) -> "Selection":
    """Cross-grain relation lookup against ``entity_relations``.

    See :meth:`argus.dataset.Dataset.relate` for the full docstring;
    this function is the implementation that the method delegates to.
    """
    from .dataset import (
        _CARDINALITY_VOCAB,
        _DEFERRED_RELATIONS,
        _KIND_ID_COLUMN,
        _KIND_SOURCE,
        _SUPPORTED_RELATIONS,
        _normalize_kind_for_relations,
    )
    from .selection import Selection as _Selection

    # ---- Argument validation ----
    if target_kind not in _KIND_SOURCE:
        known = sorted(_KIND_SOURCE)
        raise ValueError(
            f"Dataset.relate(target_kind={target_kind!r}): unknown kind. "
            f"Known kinds: {known}."
        )
    if cardinality not in _CARDINALITY_VOCAB:
        raise ValueError(
            f"Dataset.relate(cardinality={cardinality!r}): unknown. "
            f"Known: {sorted(_CARDINALITY_VOCAB)}."
        )
    if target_selection is not None and target_selection.kind != target_kind:
        raise GrainMismatchError(
            f"Dataset.relate(target_selection.kind={target_selection.kind!r}) "
            f"does not match target_kind={target_kind!r}."
        )

    # ---- Deferred relation kinds ----
    if relation in _DEFERRED_RELATIONS:
        raise NotImplementedError(_DEFERRED_RELATIONS[relation])
    if relation not in _SUPPORTED_RELATIONS:
        raise ValueError(
            f"Dataset.relate(relation={relation!r}): unknown relation. "
            f"Supported in this step: {sorted(_SUPPORTED_RELATIONS)}. "
            f"Deferred: {sorted(_DEFERRED_RELATIONS)}."
        )

    # ---- Time-based relation kinds (no entity_relations involvement) ----
    if relation == "nearest_preceding":
        return _nearest_preceding(
            ds=ds,
            source=source,
            target_kind=target_kind,
            where=where,
            target_selection=target_selection,
            cardinality=cardinality,
            label=label,
        )

    # ---- Relation lookup against entity_relations ----
    er = ds.table("entity_relations")
    # 'trial' and 'block' are stored on disk as kind='interval'.
    normalized_target = _normalize_kind_for_relations(target_kind)
    normalized_source = _normalize_kind_for_relations(source.kind)
    source_ids = np.asarray(source.ids)

    # API semantic (per ANALYSIS_OPERATIONS_v0.35.md:323-330 example +
    # ROADMAP §5 line 266 required test): `relation='child_of'` means
    # "find targets that are children of source". The on-disk
    # entity_relations rows are stored with the convention
    # "source IS child_of target"; therefore the API's `child_of`
    # query reads rows in the *inverse* direction (target side of
    # the stored row matches the API source).
    if relation == "child_of":
        # API: targets are children OF source. Stored row: (child, child_of, parent).
        # → match where target_kind=source.kind, target_id ∈ source.ids,
        #   source_kind=requested target_kind. Return source_id (the child).
        mask = (
            (er["target_kind"] == normalized_source)
            & (er["source_kind"] == normalized_target)
            & (er["relation_type"] == "child_of")
            & (er["target_id"].isin(source_ids))
        )
        rows = er.loc[mask]
        target_id_col = "source_id"
        source_id_col = "target_id"
    elif relation == "parent_of":
        # API: targets are parents OF source. Stored row: (child, child_of, parent).
        # → match where source_kind=source.kind, source_id ∈ source.ids,
        #   target_kind=requested target_kind. Return target_id (the parent).
        mask = (
            (er["source_kind"] == normalized_source)
            & (er["target_kind"] == normalized_target)
            & (er["relation_type"] == "child_of")
            & (er["source_id"].isin(source_ids))
        )
        rows = er.loc[mask]
        target_id_col = "target_id"
        source_id_col = "source_id"
    elif relation == "within":
        mask = (
            (er["target_kind"] == normalized_source)
            & (er["source_kind"] == normalized_target)
            & (er["relation_type"] == "contains")
            & (er["target_id"].isin(source_ids))
        )
        rows = er.loc[mask]
        target_id_col = "source_id"
        source_id_col = "target_id"
    else:  # pragma: no cover — guarded above.
        raise AssertionError(relation)

    # ---- Sub-kind filter for trial / block targets ----
    # entity_relations stores all interval-typed entities under
    # kind='interval'. If the user asked for kind='trial' or
    # kind='block', restrict to that interval_type.
    if target_kind in ("trial", "block"):
        iv = ds.table("intervals")
        wanted_subkind = "trial" if target_kind == "trial" else "block"
        valid_ids = set(
            iv.loc[iv["interval_type"] == wanted_subkind, "interval_id"]
        )
        rows = rows.loc[rows[target_id_col].isin(valid_ids)]

    # ---- where filter on the target table ----
    if where is not None:
        target_source_name = _KIND_SOURCE[target_kind]
        if target_source_name == "__view:trials__":
            target_table = ds.view(
                "trials", assert_fresh=False, flag_policy=source.flag_policy
            )
        else:
            target_table = ds.table(target_source_name)
            if target_kind == "block":
                target_table = target_table.loc[
                    target_table["interval_type"] == "block"
                ]
        id_col = _KIND_ID_COLUMN[target_kind]
        filtered_ids = set(target_table.query(where)[id_col])
        rows = rows.loc[rows[target_id_col].isin(filtered_ids)]

    # ---- target_selection intersection ----
    if target_selection is not None:
        allowed = set(target_selection.ids)
        rows = rows.loc[rows[target_id_col].isin(allowed)]

    # ---- Cardinality check (per source row) ----
    if cardinality != "many":
        counts = rows.groupby(source_id_col)[target_id_col].nunique()
        # Source IDs with zero matches don't appear in the groupby.
        zero_count_sources = set(source_ids) - set(counts.index)
        _check_cardinality(
            cardinality=cardinality,
            counts=counts,
            zero_count_sources=zero_count_sources,
            relation=relation,
            source_kind=source.kind,
            target_kind=target_kind,
            exc=RelationCardinalityError,
        )

    # ---- Build target IDs in first-appearance order, deduplicated ----
    target_ids = pd.unique(rows[target_id_col].to_numpy())

    return _Selection(
        kind=target_kind,
        ids=np.asarray(target_ids),
        label=label or "",
        order_by=None,
        is_ordered=False,
        flag_policy=source.flag_policy,
        provenance={"relation": relation, "source_kind": source.kind},
        _dataset=ds,
    )


def _nearest_preceding(
    *,
    ds: "Dataset",
    source: "Selection",
    target_kind: str,
    where: Optional[str],
    target_selection: Optional["Selection"],
    cardinality: str,
    label: Optional[str],
) -> "Selection":
    """Per-source: the target with the latest endpoint at or before the source anchor.

    Same-session boundary is enforced (WSLS/ITI rule) via
    ``pd.merge_asof(..., by='session_id')``. Sources with no preceding
    target in their session contribute no row.
    """
    from .dataset import (
        _KIND_ID_COLUMN,
        _NEAREST_SOURCE_ANCHOR,
        _NEAREST_TARGET_ENDPOINT,
    )
    from .selection import Selection as _Selection

    if source.kind not in _NEAREST_SOURCE_ANCHOR:
        raise ValueError(
            f"Dataset.relate(relation='nearest_preceding'): source kind "
            f"{source.kind!r} has no time anchor. Supported source kinds: "
            f"{sorted(_NEAREST_SOURCE_ANCHOR)}."
        )
    if target_kind not in _NEAREST_TARGET_ENDPOINT:
        raise ValueError(
            f"Dataset.relate(relation='nearest_preceding'): target_kind "
            f"{target_kind!r} has no time endpoint. Supported target kinds: "
            f"{sorted(_NEAREST_TARGET_ENDPOINT)}."
        )

    anchor_col = _NEAREST_SOURCE_ANCHOR[source.kind]
    endpoint_col = _NEAREST_TARGET_ENDPOINT[target_kind]

    # Resolve source rows (time + session for the asof scan).
    source_rows = ds._resolve_kind_rows(source.kind)
    source_id_col = _KIND_ID_COLUMN[source.kind]
    source_rows = source_rows.loc[
        source_rows[source_id_col].isin(source.ids),
        [source_id_col, "session_id", anchor_col],
    ].copy()
    source_rows = source_rows.dropna(subset=[anchor_col])
    source_rows = source_rows.rename(columns={anchor_col: "_anchor_time"})

    # Resolve target rows with optional where + target_selection filters.
    target_rows = ds._resolve_kind_rows(target_kind)
    target_id_col = _KIND_ID_COLUMN[target_kind]
    if where is not None:
        target_rows = target_rows.query(where)
    if target_selection is not None:
        target_rows = target_rows.loc[
            target_rows[target_id_col].isin(target_selection.ids)
        ]
    target_rows = target_rows.loc[
        :, [target_id_col, "session_id", endpoint_col]
    ].copy()
    target_rows = target_rows.dropna(subset=[endpoint_col])
    target_rows = target_rows.rename(columns={endpoint_col: "_endpoint_time"})

    # merge_asof requires both sides sorted by the time key.
    source_sorted = source_rows.sort_values("_anchor_time", kind="stable")
    target_sorted = target_rows.sort_values("_endpoint_time", kind="stable")

    merged = pd.merge_asof(
        source_sorted,
        target_sorted,
        left_on="_anchor_time",
        right_on="_endpoint_time",
        by="session_id",
        direction="backward",
        allow_exact_matches=True,
    )

    matched = merged.dropna(subset=[target_id_col])
    # Cardinality check (per source row count).
    if cardinality != "many":
        counts = matched.groupby(source_id_col)[target_id_col].nunique()
        zero_count_sources = set(source.ids) - set(counts.index)
        _check_cardinality(
            cardinality=cardinality,
            counts=counts,
            zero_count_sources=zero_count_sources,
            relation="nearest_preceding",
            source_kind=source.kind,
            target_kind=target_kind,
            exc=RelationCardinalityError,
        )

    target_ids = pd.unique(matched[target_id_col].to_numpy())

    return _Selection(
        kind=target_kind,
        ids=np.asarray(target_ids),
        label=label or "",
        order_by=None,
        is_ordered=False,
        flag_policy=source.flag_policy,
        provenance={
            "relation": "nearest_preceding",
            "source_kind": source.kind,
        },
        _dataset=ds,
    )


def _check_cardinality(
    *,
    cardinality: str,
    counts,
    zero_count_sources,
    relation: str,
    source_kind: str,
    target_kind: str,
    exc,
) -> None:
    """Raise *exc* if per-source-row target counts violate *cardinality*.

    *counts* is a pandas Series indexed by source ID with target-count
    values (so source IDs that produced zero targets are absent — those
    are passed separately as *zero_count_sources*).
    """
    has_zero = bool(zero_count_sources)
    too_many = counts[counts > 1]

    def _err(reason: str) -> None:
        raise exc(
            f"Cardinality {cardinality!r} violated for relation "
            f"{relation!r} ({source_kind!r} → {target_kind!r}): {reason}."
        )

    if cardinality == "zero_or_one":
        if len(too_many) > 0:
            _err(f"{len(too_many)} source row(s) produced >1 target")
    elif cardinality == "one_or_more":
        if has_zero:
            _err(f"{len(zero_count_sources)} source row(s) produced 0 targets")
    elif cardinality == "exactly_one":
        if has_zero:
            _err(f"{len(zero_count_sources)} source row(s) produced 0 targets")
        if len(too_many) > 0:
            _err(f"{len(too_many)} source row(s) produced >1 target")


def event_trial_features(
    ds: "Dataset",
    events: "Selection",
    feature_names,
    *,
    require_one: bool = True,
) -> pd.DataFrame:
    """Attach each event's parent-trial behavioral features by typed ID (S7 / G5).

    The ARGUS, relation-based replacement for
    ``photometry_analysis.integration.enrich_events(..., merge_on='trial_number')``
    (``ROADMAP §5`` line 83): for every event entity, resolve its parent trial
    through ``entity_relations`` (``child_of``, restricted to
    ``interval_type == 'trial'`` exactly as :func:`relate` does), then attach the
    requested trial-level feature column(s) from the ``trials`` view. **Every
    join is on a typed ``event_id`` / ``trial_id`` — never ``trial_number``**
    (hard rule #3). This is the bridge that lets a photometry ``SnippetBatch``
    (anchored on events) be split or correlated by a behavioral label such as
    ``win_stay``.

    No math is computed here and no relations are written — the ``child_of``
    rows are produced at ingest; this is pure typed-ID lookup + a feature join.

    Parameters
    ----------
    ds
        Open :class:`~argus.dataset.Dataset`.
    events
        An event-kind :class:`~argus.selection.Selection` (e.g. cue anchors).
    feature_names
        Trial-level column name(s) on the ``trials`` view to attach (e.g.
        ``['win_stay']`` or ``'win_stay'``).
    require_one
        If ``True`` (default), raise when any event resolves to ≠1 parent trial.

    Returns
    -------
    pd.DataFrame
        One row per input event, columns ``['event_id', 'trial_id', *feature_names]``,
        in the input ``events`` order. Events with no parent trial are dropped
        (and, if ``require_one``, raise instead).

    Raises
    ------
    GrainMismatchError
        If *events* is not an event-kind Selection.
    KeyError
        If a requested feature is absent from the ``trials`` view.
    RelationCardinalityError
        If ``require_one`` and some event maps to ≠1 trial.
    """
    if getattr(events, "kind", None) != "event":
        raise GrainMismatchError(
            f"event_trial_features: expected an event-kind Selection; got "
            f"kind={getattr(events, 'kind', None)!r}."
        )
    names = [feature_names] if isinstance(feature_names, str) else list(feature_names)
    event_ids = np.asarray(events.ids)

    # ---- event -> parent trial via entity_relations (typed IDs only) ----
    er = ds.table("entity_relations")
    intervals = ds.table("intervals")
    trial_ids = set(
        intervals.loc[intervals["interval_type"] == "trial", "interval_id"]
    )
    mask = (
        (er["relation_type"] == "child_of")
        & (er["source_kind"] == "event")
        & (er["target_kind"] == "interval")
        & (er["source_id"].isin(event_ids))
        & (er["target_id"].isin(trial_ids))
    )
    mapping = (
        er.loc[mask, ["source_id", "target_id"]]
        .rename(columns={"source_id": "event_id", "target_id": "trial_id"})
    )

    # ---- cardinality: each event should resolve to exactly one trial ----
    if require_one:
        per_event = mapping.groupby("event_id")["trial_id"].nunique()
        too_many = per_event[per_event > 1]
        missing = set(map(str, event_ids)) - set(mapping["event_id"].astype(str))
        if len(too_many) > 0 or missing:
            raise RelationCardinalityError(
                f"event_trial_features: {len(too_many)} event(s) map to >1 trial "
                f"and {len(missing)} event(s) map to 0 trials via entity_relations "
                f"child_of. Pass require_one=False to keep the resolvable subset."
            )
    mapping = mapping.drop_duplicates("event_id")

    # ---- attach trial features from the trials view (join on typed trial_id) ----
    trials = ds.view("trials", assert_fresh=False, flag_policy=events.flag_policy)
    missing_cols = [c for c in names if c not in trials.columns]
    if missing_cols:
        raise KeyError(
            f"event_trial_features: feature(s) {missing_cols} not on the trials "
            f"view. Available (subset): {[c for c in trials.columns][:20]}."
        )
    out = mapping.merge(trials[["trial_id", *names]], on="trial_id", how="left")

    # ---- preserve input event order ----
    order = pd.Series(np.arange(len(event_ids)), index=pd.Index(event_ids, name="event_id"))
    out["_order"] = out["event_id"].map(order)
    out = out.sort_values("_order").drop(columns="_order").reset_index(drop=True)
    return out
