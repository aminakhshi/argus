"""``AggregatedMeasure`` + ``aggregate()`` — hierarchical group statistics.

SPEC: docs/dev/ARGUS_Design_v0.35_MD/FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md
§"Dataset" line 136-137 (``aggregate(...)``) and §"AggregatedMeasure"
lines 184-203. Phase 5 deliverable per ``docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md`` §5
Phase 5 (lines 252, 267-268, 270).

The math layer is unchanged (hard rule #1): the hierarchical-mean
computation delegates to ``mp_analysis.metrics._hierarchical_means``
which is the same path ``compute_trial_bin_means`` already uses. This
module's job is to translate a ``Selection`` or ``Grouping`` (plus a
metric column or pre-computed Series) into the DataFrame shape that
the math layer wants, run it, and repackage the result as an
``AggregatedMeasure``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Union

import numpy as np
import pandas as pd

from .errors import FlagPolicyError
from .grouping import Grouping
from .selection import _KIND_ID_COLUMN, Selection

__all__ = [
    "AggregatedMeasure",
    "aggregate",
    "AggregatedTrace",
    "aggregate_trace",
    "summarize_epochs",
]


# ---------------------------------------------------------------------------
# AggregatedMeasure  (SPEC §"AggregatedMeasure" lines 184-203)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AggregatedMeasure:
    """Result of an :func:`aggregate` call.

    SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §"AggregatedMeasure"
    lines 184-203. Public fields are exactly the 6 spec-declared
    (``entity_kind``, ``data``, ``metric_names``, ``counts``,
    ``dropped``, ``provenance``).

    - ``data`` carries the per-group metric statistics; for Phase 5 the
      columns are ``[<group cols>, 'mean', 'sem']``.
    - ``counts`` carries the auxiliary per-group cardinalities per
      ROADMAP §5 Phase 5 line 267: ``[<group cols>, 'n_trials',
      'n_sessions', 'n_animals']``.
    - ``dropped`` is an empty DataFrame in Phase 5; flag-policy drop
      reporting lands in Phase 6 alongside the resolver upgrade.
    """

    entity_kind: str
    data: pd.DataFrame
    metric_names: tuple
    counts: pd.DataFrame
    dropped: pd.DataFrame
    provenance: dict = field(default_factory=dict)

    # ---- SPEC method: to_dataframe (line 202) ----

    def to_dataframe(self, include_counts: bool = True) -> pd.DataFrame:
        """Flat join of ``data`` and ``counts``.

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §"AggregatedMeasure"
        line 202.
        """
        if not include_counts or self.counts is None or self.counts.empty:
            return self.data.copy()
        metric_cols = {"mean", "sem"}
        on_cols = [c for c in self.data.columns if c not in metric_cols]
        if not on_cols:
            return self.data.copy()
        return pd.merge(self.data, self.counts, on=on_cols, how="left")

    # ---- SPEC method: merge (line 200) ----

    def merge(self, other: "AggregatedMeasure") -> "AggregatedMeasure":
        """Vertical concat of two same-kind AggregatedMeasures.

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §"AggregatedMeasure"
        line 200.
        """
        if self.entity_kind != other.entity_kind:
            raise ValueError(
                f"AggregatedMeasure.merge: entity_kind mismatch "
                f"({self.entity_kind!r} vs {other.entity_kind!r})."
            )
        return AggregatedMeasure(
            entity_kind=self.entity_kind,
            data=pd.concat([self.data, other.data], ignore_index=True),
            metric_names=tuple(sorted(set(self.metric_names + other.metric_names))),
            counts=pd.concat([self.counts, other.counts], ignore_index=True),
            dropped=pd.concat([self.dropped, other.dropped], ignore_index=True),
            provenance={
                "merged": True,
                "left": dict(self.provenance),
                "right": dict(other.provenance),
            },
        )

    # ---- SPEC method: join_metadata (line 201) ----

    def join_metadata(self, columns=None) -> pd.DataFrame:
        """Join ``data`` with downstream metadata columns.

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §"AggregatedMeasure"
        line 201.

        The ``columns=None`` (no-op) form returns a copy of ``data``.
        The non-None form is **deferred** per
        ``docs/dev/ARGUS_v0.35_DEFERRED.md`` row 12 — needs a ``Dataset``
        back-reference on the frozen dataclass that no current caller
        justifies. Lifts when a registered analysis function emits an
        ``AggregatedMeasure`` whose downstream notebook needs
        animal-level metadata joined on.
        """
        if columns is None:
            return self.data.copy()
        raise NotImplementedError(
            "AggregatedMeasure.join_metadata(columns=...) is deferred per "
            "docs/dev/ARGUS_v0.35_DEFERRED.md row 12. The columns=None form is "
            "available and covers all current callers."
        )


# ---------------------------------------------------------------------------
# aggregate()  (SPEC §"Dataset" line 136-137)
# ---------------------------------------------------------------------------


def aggregate(
    selection_or_grouping: Union[Selection, Grouping],
    metric: Union[str, pd.Series],
    *,
    by: Union[str, list] = "animal",
    hierarchy: Optional[list] = None,
    missing: str = "drop",
    flag_policy: str = "default_view_v1",
) -> AggregatedMeasure:
    """Hierarchical group statistics over a Selection or Grouping.

    SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §"Dataset" line 136-137.

    Math layer delegated to ``mp_analysis.metrics._hierarchical_means``
    (hard rule #1: don't rewrite math). The hierarchy chain
    ``['trial','session','animal']`` produces trial → session-mean →
    animal-mean → across-animal-mean+SEM, matching
    ``compute_trial_bin_means`` exactly when the inputs align.

    Parameters
    ----------
    selection_or_grouping
        Input grain. A ``Grouping`` adds a ``'group'`` column to the
        output, one row per (group_label, by-value) combination. A
        ``Selection`` produces one row per by-value combination.
    metric
        One of:

        * **Column name** (``str`` matching a source-table column,
          e.g. ``'reward_delivered'``) — used directly.
        * **Registered feature_name** (``str`` matching a
          :func:`argus.features.register_feature` entry, e.g.
          ``'win_stay'``) — resolved via :meth:`Dataset.features`
          against ``entity_features.parquet``. This is the Phase-7 path
          that lets B1/B2/B5 round through registered analysis
          functions (ROADMAP §5 Phase 7 line 311). The resolved
          ``feature_version`` is recorded in
          ``AggregatedMeasure.provenance['feature_versions']``.
        * **Pre-computed ``pd.Series``** indexed by the entity's ID —
          merged on ``id_col``. Useful for ad-hoc metrics that aren't
          (yet) registered features.
    by
        Output groupby column(s). Default ``'animal'``.
    hierarchy
        Averaging chain. ``['trial','session','animal']`` collapses
        trials → sessions → animals before computing the final
        groupby. SEM is computed across the deepest level not in
        ``by``. Default ``None`` = direct groupby on ``by``.
    missing
        Phase 5 supports only ``'drop'`` (NaN metric values excluded
        from means and counts).
    flag_policy
        Reserved for Phase 6 flag-policy resolution at aggregate level;
        Phase 5 stashes the value in ``provenance`` only.

    Returns
    -------
    AggregatedMeasure
        ``data`` has columns ``[<group cols>, 'mean', 'sem']``.
        ``counts`` has columns ``[<group cols>, 'n_trials',
        'n_sessions', 'n_animals']`` (ROADMAP §5 Phase 5 line 267).
    """
    if missing != "drop":
        raise NotImplementedError(
            f"aggregate(missing={missing!r}): only 'drop' is wired today. "
            f"'warn' and 'raise' are deferred — no current B1/B2/B5 caller "
            f"needs them; trigger: first registered analysis function that "
            f"wants to warn/raise on NaN metrics. See "
            f"docs/dev/ARGUS_v0.35_DEFERRED.md."
        )
    # Phase 6 close-out audit F3: aggregate() previously accepted any
    # flag_policy string and silently substituted default_view_v1, which
    # is dishonest — the provenance row would record `flag_policy=X` but
    # the run actually applied default_view_v1. Reject unknown names
    # explicitly. Named-policy lookup (strict_qc_v1, etc.) lands when
    # those policies are implemented.
    if flag_policy not in (None, "default_view_v1"):
        # SPEC: IMPLEMENTATION_CONTRACT_v0.35.md:145 — "Missing or invalid
        # flag policy → FlagPolicyError" (typed error, not bare ValueError).
        raise FlagPolicyError(
            f"aggregate(flag_policy={flag_policy!r}): unknown policy. "
            f"Known policies: 'default_view_v1', None. Named-policy "
            f"lookup (strict_qc_v1, exploratory_include_review_v1) is "
            f"deferred — see docs/dev/ARGUS_v0.35_DEFERRED.md."
        )
    if isinstance(metric, dict):
        raise NotImplementedError(
            "aggregate(metric=dict[...]): the dict form (multi-metric "
            "simultaneous aggregation) is deferred. No current caller "
            "aggregates ≥2 metrics in one call; trigger: first registered "
            "function that does. See docs/dev/ARGUS_v0.35_DEFERRED.md. Pass "
            "metric as str (column name or registered feature_name) or "
            "pd.Series."
        )

    by_list: list = [by] if isinstance(by, str) else list(by)
    hierarchy_list: list = list(hierarchy) if hierarchy else []

    # Only two hierarchies are wired today (the only two the math layer
    # actually applies via _hierarchical_means / grouped_summary):
    #
    #   - None  → direct groupby on `by`; no session/animal averaging
    #             beyond what column presence forces.
    #   - ['trial','session','animal']  → trial → session-mean →
    #             animal-mean → across-animal-mean+SEM (the canonical
    #             SPEC chain used by every B1/B2/B5 caller).
    #
    # Custom chains (e.g. ['trial','animal'] skipping session,
    # ['event','session','animal'] for event aggregation, ADR-031-style
    # `['trial','session','animal','group']` chains from CODE_EXAMPLES)
    # require the math layer to accept a configurable cascade. The Phase
    # 7 audit (2026-05-21) verified that no B1/B2/B5 path uses a chain
    # outside the wired pair — `mp_analysis.iti_analysis._binning.py`
    # lines 190-220 hardcodes session→animal→bin (which IS
    # `['trial','session','animal']` in ARGUS terms). So configurable
    # chains are deferred; trigger: first parity test or catalog that
    # requires a chain outside the wired pair. See
    # docs/dev/ARGUS_v0.35_DEFERRED.md.
    _ALLOWED_HIERARCHIES = (
        tuple(),
        ("trial", "session", "animal"),
    )
    if tuple(hierarchy_list) not in _ALLOWED_HIERARCHIES:
        raise NotImplementedError(
            f"aggregate(hierarchy={hierarchy_list!r}): only `None` and "
            f"`['trial','session','animal']` are wired. Configurable "
            f"hierarchy chains are deferred — no current B1/B2/B5 caller "
            f"requires another chain (verified 2026-05-21 against "
            f"mp_analysis.iti_analysis). Trigger: first parity test or "
            f"catalog needing a different chain. See "
            f"docs/dev/ARGUS_v0.35_DEFERRED.md."
        )

    # Normalize input to (kind, list[(label, selection)], has_explicit_grouping)
    if isinstance(selection_or_grouping, Grouping):
        kind = selection_or_grouping.kind
        pairs = list(selection_or_grouping)  # iter yields (label, selection)
        has_explicit_grouping = True
    elif isinstance(selection_or_grouping, Selection):
        kind = selection_or_grouping.kind
        pairs = [(selection_or_grouping.label or "all", selection_or_grouping)]
        has_explicit_grouping = False
    else:
        raise TypeError(
            f"aggregate() expected Selection or Grouping; got "
            f"{type(selection_or_grouping).__name__}."
        )

    id_col = _KIND_ID_COLUMN.get(kind)
    if id_col is None:
        raise NotImplementedError(
            f"aggregate(): no ID-column mapping for kind {kind!r}. "
            f"Known kinds: {sorted(_KIND_ID_COLUMN)}."
        )

    # ---- Build the master DataFrame with a '_group' column ----
    frames = []
    ds_ref = None  # captured for flag-policy lookup
    for label, sel in pairs:
        rows = sel.table().copy()
        rows["_group"] = label
        frames.append(rows)
        if ds_ref is None:
            ds_ref = getattr(sel, "_dataset", None)
    df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()

    # ---- Flag-policy resolution (ROADMAP §5 Phase 6 line 295) ----
    # `Selection.aggregate(...) consults the active flag_policy and
    # reports dropped entity counts`. Aggregate re-applies the policy to
    # the entities currently in `df`; if upstream filtering already
    # dropped exclude-flagged trials at view-read time
    # (Dataset.view(flag_policy='default_view_v1')), this pass drops
    # zero additional rows and the dropped frame is empty — that is the
    # correct report. When the caller passes `flag_policy=None`, the
    # policy step is skipped entirely.
    dropped_df = pd.DataFrame(columns=["flag_type", "n_dropped"])
    if flag_policy is not None and ds_ref is not None and not df.empty:
        from .flags import apply_flag_policy as _apply_flag_policy
        from .flags import default_view_v1
        from .runs import _canonical_entity_kind

        flags_path = ds_ref.tables_dir / "entity_flags.parquet"
        if flags_path.is_file():
            flags_df = pd.read_parquet(flags_path)
            canon = _canonical_entity_kind(str(kind))
            entities = pd.DataFrame(
                {
                    "entity_kind": [canon] * len(df),
                    "entity_id": df[id_col].astype(str).tolist(),
                }
            )
            # Phase 6 ships only default_view_v1; named-policy lookup
            # arrives when flag_policies.parquet authoring is wired.
            policy = default_view_v1()
            kept_entities, counts = _apply_flag_policy(entities, flags_df, policy)
            kept_ids = set(kept_entities["entity_id"].astype(str).tolist())
            df = df[df[id_col].astype(str).isin(kept_ids)].copy()
            if counts:
                dropped_df = pd.DataFrame(
                    {
                        "flag_type": list(counts.keys()),
                        "n_dropped": list(counts.values()),
                    }
                )

    # ---- Resolve metric ----
    # Three resolution modes for ``metric``:
    #   (1) str matching a source DataFrame column → use directly.
    #   (2) str matching a registered feature_name → resolve via
    #       ``Dataset.features(...)`` and merge on id_col. This is the
    #       Phase-7 path that lets B1/B2/B5 round through registered
    #       analysis functions (ROADMAP §5 Phase 7 line 311).
    #   (3) pre-computed ``pd.Series`` indexed by entity_id → merge.
    metric_kind: str
    feature_versions_resolved: dict = {}
    if isinstance(metric, str):
        if metric in df.columns:
            metric_col_name = metric
            metric_kind = "column"
        else:
            # Feature-registry fallback. Load any persisted registry rows
            # so a feature baked by a prior session is visible.
            from .features import is_registered, list_features, load_registry

            if ds_ref is not None:
                load_registry(ds_ref.tables_dir)

            if ds_ref is None or not is_registered(metric):
                known = list_features() if ds_ref is not None else []
                raise KeyError(
                    f"aggregate(metric={metric!r}): not a column on the "
                    f"{kind!r} source table, AND not registered as a "
                    f"feature. Available source columns include: "
                    f"{list(df.columns)[:15]}. Registered features: "
                    f"{known[:15] if known else '(none)'}. Either pass a "
                    f"column name, register the feature via "
                    f"argus.features.register_feature(...) and bake it, or "
                    f"pass metric as a pre-computed pd.Series."
                )

            # Resolve via Dataset.features against the post-flag-policy
            # entity_ids in df, so we only fetch what we're aggregating.
            from .selection import Selection as _Selection
            entity_ids_for_features = df[id_col].astype(str).to_numpy()
            feat_sel = _Selection(
                kind=kind,
                ids=entity_ids_for_features,
                label=f"aggregate_{metric}",
                _dataset=ds_ref,
            )
            feature_df = ds_ref.features(feat_sel, metric, version=None)
            # feature_df: ['entity_id', metric]. Rows that have no baked
            # row for that entity (undefined trials, e.g. first-of-session
            # for win_stay) come back as NaN.
            metric_col_name = "_metric"
            df = df.merge(
                feature_df.rename(
                    columns={"entity_id": id_col, metric: metric_col_name}
                ),
                on=id_col,
                how="left",
            )
            metric_kind = "feature"
            # Provenance: which feature_version did ds.features resolve?
            # Use the same resolver Dataset.features uses internally.
            from .features import resolve_feature_version
            ef_root = ds_ref.tables_dir / "entity_features"
            try:
                parts = (
                    sorted(ef_root.glob("run_id=*/part-*.parquet"))
                    if ef_root.exists() else []
                )
                if parts:
                    ef_index = pd.concat(
                        [
                            pd.read_parquet(
                                p,
                                columns=[
                                    "feature_name",
                                    "feature_version",
                                    "created_at",
                                ],
                            )
                            for p in parts
                        ],
                        ignore_index=True,
                    )
                    feature_versions_resolved[metric] = resolve_feature_version(
                        ef_index, metric, version=None
                    )
                else:
                    feature_versions_resolved[metric] = None
            except Exception:
                feature_versions_resolved[metric] = None
    elif isinstance(metric, pd.Series):
        metric_col_name = "_metric"
        series_df = metric.rename(metric_col_name).to_frame()
        series_df.index.name = id_col
        series_df = series_df.reset_index()
        df = df.merge(series_df, on=id_col, how="left")
        metric_kind = "series"
    else:
        raise TypeError(
            f"aggregate(metric=...): expected str or pd.Series, got "
            f"{type(metric).__name__}."
        )

    # ---- Group columns for the math layer ----
    group_cols: list = (["_group"] + by_list) if has_explicit_grouping else list(by_list)
    if not group_cols:
        raise ValueError(
            "aggregate(): nothing to group by. Pass a Grouping, or provide "
            "non-empty `by=...`."
        )
    missing_by = [c for c in by_list if c not in df.columns]
    if missing_by:
        raise KeyError(
            f"aggregate(by={by_list}): column(s) {missing_by} not on "
            f"{kind!r} source table."
        )

    # ---- Hierarchy-aware means via the math layer (hard rule #1) ----
    from mp_analysis.metrics import _hierarchical_means

    means_df = _hierarchical_means(df, metric_col_name, group_cols)
    # means_df columns: [*group_cols, 'mean', 'sem', 'count']

    # ---- Build the data DataFrame (mean + sem only; counts is separate) ----
    data_df = means_df[group_cols + ["mean", "sem"]].copy()
    if has_explicit_grouping:
        data_df = data_df.rename(columns={"_group": "group"})

    # ---- Build the counts DataFrame: n_trials, n_sessions, n_animals ----
    counts_groupby = list(group_cols)  # same as means
    df_for_counts = df[df[metric_col_name].notna()].copy()

    agg_kwargs = {"n_trials": (id_col, "count")}
    if "session_id" in df.columns:
        agg_kwargs["n_sessions"] = ("session_id", "nunique")
    if "animal_id" in df.columns:
        agg_kwargs["n_animals"] = ("animal_id", "nunique")

    counts_df = (
        df_for_counts.groupby(counts_groupby, as_index=False, dropna=False)
        .agg(**agg_kwargs)
    )
    if has_explicit_grouping:
        counts_df = counts_df.rename(columns={"_group": "group"})

    return AggregatedMeasure(
        entity_kind=kind,
        data=data_df.reset_index(drop=True),
        metric_names=(metric_col_name,),
        counts=counts_df.reset_index(drop=True),
        dropped=dropped_df.reset_index(drop=True),
        provenance={
            "by": tuple(by_list),
            "hierarchy": tuple(hierarchy_list),
            "missing": missing,
            "flag_policy": flag_policy,
            "metric_kind": metric_kind,
            "feature_versions": dict(feature_versions_resolved),
        },
    )


# ---------------------------------------------------------------------------
# AggregatedTrace + aggregate_trace()  (Phase 9.5 S4, gap G2)
# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 1042
#       aggregate_trace(ds, batch, by, hierarchy, reducer, policy=None)
# SPEC: docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md §5 line 82 (group_mean -> ds.aggregate trace)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AggregatedTrace:
    """Result of :func:`aggregate_trace` — a group-reduced signal *trace*.

    SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` line 919 names
    ``AggregatedTrace`` in the object inventory but does **not** define its
    fields. This mirrors the defined sibling :class:`AggregatedMeasure`
    (``ANALYSIS_OPERATIONS_v0.35.md`` lines 178-191) field-for-field, with
    ``data`` holding a per-timepoint trace instead of a scalar — so the two
    aggregation outputs read the same to a reviewer.

    Attributes
    ----------
    entity_kind
        Grain of the reduced entities. ``'event'`` in Horizon 1 (snippets are
        event-anchored, ``loaders.py`` subtract-pass).
    data
        Per-timepoint trace with columns ``['time_s', 'mean', 'sem']`` (a
        ``'group'`` column is added once ``Grouping`` support lands).
    metric_names
        The reduced stream id(s), e.g. ``('green_dff',)`` — the trace analog of
        :attr:`AggregatedMeasure.metric_names`.
    counts
        One row ``['n_groups', 'n_trials', 'n_sessions']``: the cardinalities
        the reducer averaged over. ``group_mean`` computes SEM across
        ``n_groups``.
    dropped
        Flag/edge drops, mirroring :attr:`AggregatedMeasure.dropped`. Empty in
        Horizon 1 (no event flags authored; the adapter's ``drop_entity``
        edge drop is reported via ``provenance['missing_policy']`` + the
        ``n_trials`` delta, not here).
    provenance
        Resolved call parameters + grid/projection/alignment + counts.
    """

    entity_kind: str
    data: pd.DataFrame
    metric_names: tuple
    counts: pd.DataFrame
    dropped: pd.DataFrame
    provenance: dict = field(default_factory=dict)

    def to_dataframe(self) -> pd.DataFrame:
        """Return a copy of the per-timepoint trace (``['time_s','mean','sem']``).

        SPEC parity with :meth:`AggregatedMeasure.to_dataframe` (line 202).
        Counts are per-group scalars that do not join onto the time axis, so
        they are exposed via :attr:`counts` / :attr:`provenance` rather than
        merged here.
        """
        return self.data.copy()


_BY_TO_GROUP_COL = {"animal": "animal_id", "session": "session_id"}
_TRACE_ALLOWED_HIERARCHIES = (tuple(), ("trial", "session", "animal"))


def aggregate_trace(
    batch,
    *,
    by: Union[str, list] = "animal",
    hierarchy: Optional[list] = None,
    reducer: str = "group_mean",
    flag_policy: str = "default_view_v1",
    dataset=None,
) -> AggregatedTrace:
    """Hierarchical group reduction of a photometry ``SnippetBatch`` to a trace.

    SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` line 1042 —
    ``aggregate_trace(ds, batch, by, hierarchy, reducer, policy=None)``. As with
    :func:`aggregate`, ``ds`` is surfaced via the bound
    :meth:`argus.dataset.Dataset.aggregate_trace` method (which passes itself as
    ``dataset``); the free function needs ``dataset`` only when ``by`` references
    a grouping column absent from the batch (``by='animal'`` → ``animal_id``).

    Math layer delegated to ``photometry_analysis.epochs.group_mean`` (hard
    rule #1). The ``SnippetBatch → EpochData`` adaptation goes through the S3
    keystone :func:`argus._trace_adapter._snippetbatch_to_epochdata`, then the
    frozen reducer does trial → session → ``group_col`` averaging + SEM across
    the final groups. No signal math is reimplemented here.

    **Baseline-free (spec-faithful).** The spec signature has no baseline
    parameter and snippet examples reduce ``batch.data`` directly
    (``CODE_EXAMPLES_v0.35.md:233``). Per-epoch baseline normalization — the
    legacy ``extract_epochs(baseline=...)`` step — is a separate preprocessing
    concern the caller applies to the batch beforehand. See
    ``tests/regression_v035/test_argus_parity.py`` for the canonical B3 recipe.

    Parameters
    ----------
    batch
        A single-stream :class:`~argus.loaders.SnippetBatch` from
        :meth:`~argus.dataset.Dataset.snippets`. Multi-stream batches are
        deferred (call once per stream); a >1-stream batch raises
        ``NotImplementedError``.
    by
        Final grouping level for SEM. ``'animal'`` → ``group_col='animal_id'``
        (canonical trial→session→animal, ``ROADMAP §5`` line 82); ``'session'``
        → ``group_col='session_id'`` (trial→session, SEM across sessions — the
        single-animal B3 case).
    hierarchy
        Averaging chain; ``None`` or ``['trial','session','animal']``. The
        frozen ``group_mean`` always cascades trial→session→``group_col``, so
        this is recorded in provenance and validated against the wired pair
        (mirrors :func:`aggregate`); other chains are deferred.
    reducer
        Trace reducer. Only ``'group_mean'`` is wired in Horizon 1.
        ``'epoch_summary'`` produces per-trial *scalars*, not a trace — it
        belongs on the scalar :func:`aggregate` surface (``ROADMAP §5`` line 80;
        Phase-9.5 step S4b). Unknown reducers raise ``NotImplementedError``.
    flag_policy
        Mirrors :func:`aggregate`: ``None`` or ``'default_view_v1'``; any other
        value raises :class:`~argus.errors.FlagPolicyError`. Event-entity flag
        dropping is a no-op in Horizon 1 (no event flags authored) and recorded
        in provenance.
    dataset
        The owning :class:`~argus.dataset.Dataset`, used only to resolve a
        grouping column absent from the batch (``by='animal'`` → ``animal_id``
        via the ``sessions`` table). Optional when ``by='session'``.

    Returns
    -------
    AggregatedTrace
        ``data`` columns ``['time_s', 'mean', 'sem']``; ``counts`` one row
        ``['n_groups', 'n_trials', 'n_sessions']``.

    Raises
    ------
    NotImplementedError
        Unwired ``reducer``, ``hierarchy``, ``by``, or a multi-stream batch.
    FlagPolicyError
        Unknown ``flag_policy``.
    ValueError
        ``by='animal'`` without a ``dataset`` to resolve ``animal_id``.
    """
    # ---- reducer (Horizon 1: trace reducer only) ----
    if reducer != "group_mean":
        raise NotImplementedError(
            f"aggregate_trace(reducer={reducer!r}): only 'group_mean' (the "
            f"trace reducer) is wired in Horizon 1. 'epoch_summary' produces "
            f"per-trial scalars, not a trace — use the scalar aggregate surface "
            f"(ROADMAP §5 line 80; Phase-9.5 step S4b). Other trace reducers "
            f"are deferred — see docs/dev/ARGUS_v0.35_DEFERRED.md."
        )

    # ---- flag policy (mirror aggregate.py: typed error, not bare ValueError) ----
    if flag_policy not in (None, "default_view_v1"):
        # SPEC: IMPLEMENTATION_CONTRACT_v0.35.md:145 — invalid flag policy -> FlagPolicyError.
        raise FlagPolicyError(
            f"aggregate_trace(flag_policy={flag_policy!r}): unknown policy. "
            f"Known: 'default_view_v1', None. Named-policy lookup is deferred — "
            f"see docs/dev/ARGUS_v0.35_DEFERRED.md."
        )

    # ---- single-stream (subtract pass; multi-stream deferred) ----
    stream_ids = list(batch.stream_ids)
    if len(stream_ids) != 1:
        raise NotImplementedError(
            f"aggregate_trace: single-stream batches only in Horizon 1; got "
            f"streams={stream_ids}. Call once per stream (the S3 adapter is "
            f"per-stream by design). Multi-stream reduction is deferred."
        )
    stream = stream_ids[0]

    # ---- by -> group_col ----
    by_list: list = [by] if isinstance(by, str) else list(by)
    if len(by_list) != 1 or by_list[0] not in _BY_TO_GROUP_COL:
        raise NotImplementedError(
            f"aggregate_trace(by={by!r}): only 'animal' or 'session' are wired "
            f"in Horizon 1 (→ group_col animal_id / session_id). Multi-key or "
            f"other grouping levels are deferred."
        )
    group_col = _BY_TO_GROUP_COL[by_list[0]]

    # ---- hierarchy (group_mean cascades trial->session->group_col internally) ----
    hierarchy_list: list = list(hierarchy) if hierarchy else []
    if tuple(hierarchy_list) not in _TRACE_ALLOWED_HIERARCHIES:
        raise NotImplementedError(
            f"aggregate_trace(hierarchy={hierarchy_list!r}): only None and "
            f"['trial','session','animal'] are wired. See "
            f"docs/dev/ARGUS_v0.35_DEFERRED.md."
        )

    # ---- adapt SnippetBatch -> EpochData (S3 keystone), then frozen reducer ----
    from photometry_analysis.epochs import group_mean

    from ._trace_adapter import _snippetbatch_to_epochdata

    ed = _snippetbatch_to_epochdata(batch, stream)  # drop_entity (B3/B4 parity)
    n_trials = int(ed.epochs.shape[0])
    n_sessions = int(ed.trial_info["session_id"].nunique())

    # ---- enrich trial_info with group_col when absent (by='animal') ----
    if group_col not in ed.trial_info.columns:
        if group_col != "animal_id":
            raise ValueError(
                f"aggregate_trace: grouping column {group_col!r} not in batch "
                f"trial_info {list(ed.trial_info.columns)} and no enrichment "
                f"path is defined for it."
            )
        if dataset is None:
            raise ValueError(
                "aggregate_trace(by='animal') needs the owning Dataset to "
                "resolve animal_id from session_id. Call "
                "ds.aggregate_trace(batch, by='animal') (the method passes the "
                "dataset), or use by='session'."
            )
        from photometry_analysis.epochs import EpochData

        from .tables import read_table

        sessions = read_table(dataset.root, "sessions")[["session_id", "animal_id"]]
        info = ed.trial_info.merge(
            sessions, on="session_id", how="left", validate="m:1"
        )
        if info["animal_id"].isna().any():
            missing = sorted(info.loc[info["animal_id"].isna(), "session_id"].unique())
            raise ValueError(
                f"aggregate_trace(by='animal'): session(s) {missing} have no "
                f"row in the sessions table; cannot resolve animal_id."
            )
        ed = EpochData(epochs=ed.epochs, time=ed.time, trial_info=info)

    # ---- reduction math (frozen leaf; hard rule #1) ----
    gm = group_mean(ed, group_col=group_col)

    data_df = pd.DataFrame(
        {
            "time_s": np.asarray(gm["time"]),
            "mean": np.asarray(gm["mean"]),
            "sem": np.asarray(gm["sem"]),
        }
    )
    counts_df = pd.DataFrame(
        {"n_groups": [int(gm["n"])], "n_trials": [n_trials], "n_sessions": [n_sessions]}
    )
    dropped_df = pd.DataFrame(columns=["flag_type", "n_dropped"])

    batch_prov = dict(getattr(batch, "provenance", {}) or {})
    provenance = {
        "reducer": reducer,
        "by": tuple(by_list),
        "group_col": group_col,
        "hierarchy": tuple(hierarchy_list),
        "stream": stream,
        "flag_policy": flag_policy,
        "missing_policy": "drop_entity",
        "grid_id": getattr(batch, "grid_id", None),
        "projection_id": getattr(batch, "projection_id", None),
        "alignment_policy": batch_prov.get("alignment_policy"),
        "n_groups": int(gm["n"]),
        "n_trials": n_trials,
        "n_sessions": n_sessions,
    }

    return AggregatedTrace(
        entity_kind="event",  # H1 snippets are event-anchored (loaders.py subtract-pass)
        data=data_df,
        metric_names=(stream,),
        counts=counts_df,
        dropped=dropped_df,
        provenance=provenance,
    )


# ---------------------------------------------------------------------------
# summarize_epochs()  (Phase 9.5 S4b — the scalar counterpart to aggregate_trace)
# SPEC: docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md §5 line 80 (epoch_summary -> ds.aggregate by='trial')
# ---------------------------------------------------------------------------


def summarize_epochs(batch, *, window=None) -> pd.DataFrame:
    """Per-trial scalar epoch metrics from a photometry ``SnippetBatch`` (S4b).

    The *scalar* counterpart to :func:`aggregate_trace`: where ``aggregate_trace``
    reduces a batch to a group **trace** (``group_mean``), this reduces each
    entity's window to per-trial **scalars** via the frozen
    ``photometry_analysis.epochs.epoch_summary`` (hard rule #1) —
    ``peak_amplitude``, ``peak_latency``, ``mean_in_window``, ``auc``.

    Per ``docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md`` §5 line 80, ``epoch_summary`` maps onto
    the scalar aggregate surface (``by='trial'``); the returned per-entity table
    is the input you feed to :func:`aggregate` / :class:`AggregatedMeasure` for
    animal-level rollups. This is the Phase-9.5 **S4b** deliverable, split from
    S4 because per-trial scalars are not a trace (so they do not belong in
    :class:`AggregatedTrace`).

    Baseline-free, same contract as :func:`aggregate_trace`: apply any per-epoch
    baseline normalization to ``batch`` before calling (the spec snippet path
    carries none).

    Parameters
    ----------
    batch
        A single-stream :class:`~argus.loaders.SnippetBatch` from
        :meth:`~argus.dataset.Dataset.snippets`. Multi-stream batches raise
        ``NotImplementedError`` (call once per stream).
    window
        Optional ``(start_s, end_s)`` over which metrics are computed; ``None``
        (default) uses the entire epoch. Passed verbatim to the frozen
        ``epoch_summary``.

    Returns
    -------
    pd.DataFrame
        One row per kept entity (``drop_entity`` edge policy), carrying the
        batch identity keys ``entity_id`` + ``session_id`` plus the four metric
        columns ``peak_amplitude``, ``peak_latency``, ``mean_in_window``,
        ``auc``.

    Raises
    ------
    NotImplementedError
        For a multi-stream batch.
    """
    stream_ids = list(batch.stream_ids)
    if len(stream_ids) != 1:
        raise NotImplementedError(
            f"summarize_epochs: single-stream batches only in Horizon 1; got "
            f"streams={stream_ids}. Call once per stream (the S3 adapter is "
            f"per-stream by design)."
        )

    from photometry_analysis.epochs import epoch_summary

    from ._trace_adapter import _snippetbatch_to_epochdata

    ed = _snippetbatch_to_epochdata(batch, stream_ids[0])
    return epoch_summary(ed, window=window)
