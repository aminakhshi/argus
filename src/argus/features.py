"""Feature registry and entity-feature row contracts (Phase 6).

# SPEC: DATA_ARCHITECTURE_v0.35.md §"feature_registry.parquet" lines 480-495
# SPEC: DATA_ARCHITECTURE_v0.35.md §"entity_features.parquet" lines 497-515
# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"FeatureRegistry" line 847
# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"FeatureVersionError" line 443
# SPEC: ROADMAP §5 Phase 6 line 296 ("Feature version resolution: requesting
#        win_stay returns the latest version unless a version is pinned")

Three pieces live here:

1. :class:`FeatureRecord` — frozen dataclass mirroring one row of
   ``feature_registry.parquet`` (10 fields).
2. :class:`EntityFeatureRow` — frozen dataclass mirroring one row of
   ``entity_features.parquet`` (11 fields).
3. **Registry functions** — module-level :func:`register_feature`,
   :func:`get_feature`, and :func:`resolve_feature_version`. The registry
   itself is an in-memory dict in this phase; persistence to
   ``feature_registry.parquet`` lands when
   :class:`argus.runs.AnalysisRunHandle` writes its first row in chunk 3.

The registry is keyed by ``feature_name`` (unique per
DATA_ARCHITECTURE:486). Versioning lives on individual rows of
``entity_features.parquet`` (``feature_version``, line 506), not on
registry entries — re-registering the same ``feature_name`` with
conflicting metadata raises ``ValueError`` rather than creating a second
row.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
import re
from typing import TYPE_CHECKING, Optional

import numpy as np
import pandas as pd

from .errors import FeatureVersionError

if TYPE_CHECKING:
    from .dataset import Dataset
    from .runs import AnalysisRunHandle
    from .selection import Selection

__all__ = [
    "FeatureRecord",
    "EntityFeatureRow",
    "register_feature",
    "get_feature",
    "is_registered",
    "list_features",
    "clear_registry",
    "resolve_feature_version",
    "compute_win_stay",
    "WIN_STAY_REGISTRY_RECORD",
    "compute_lose_switch",
    "LOSE_SWITCH_REGISTRY_RECORD",
    "LICKS_TOTAL_REGISTRY_RECORD",
    "LICKS_BEFORE_REWARD_REGISTRY_RECORD",
    "NUM_PRE_TRIAL_POKES_REGISTRY_RECORD",
    "TOTAL_POKES_REGISTRY_RECORD",
    "compute_subject_iti_mediation",
    "SUBJECT_ITI_OBSERVED_REGISTRY_RECORD",
    "SUBJECT_ITI_PREDICTED_REGISTRY_RECORD",
    "SUBJECT_ITI_DIRECT_EFFECT_REGISTRY_RECORD",
    "compute_subject_iti_auc_pct_change",
    "SUBJECT_ITI_AUC_PCT_CHANGE_REGISTRY_RECORD",
    "compute_condition_iti_binned",
    "compute_condition_iti_regression",
    "persist_registry",
    "load_registry",
    "registry_to_dataframe",
]


# ---------------------------------------------------------------------------
# Dataclasses mirroring the canonical Parquet rows
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FeatureRecord:
    """One row of ``feature_registry.parquet``.

    Mirrors DATA_ARCHITECTURE:484-495 column-for-column. The
    :class:`argus.schemas.FeatureRegistrySchema` validates DataFrames
    materialized from these records.

    Fields are typed for in-memory ergonomics; the persisted Parquet row
    coerces ``Optional[str]`` fields to nullable string columns.
    """

    feature_name: str
    entity_kind: str
    public_alias_kind: Optional[str]
    feature_class: str  # 'observed' | 'derived' | 'model'
    dtype: str  # 'float' | 'int' | 'bool' | 'text'
    units: Optional[str]
    description: str
    default_view: Optional[str]
    requires_run_record: bool
    active: bool


@dataclass(frozen=True)
class EntityFeatureRow:
    """One row of ``entity_features.parquet``.

    Mirrors DATA_ARCHITECTURE:501-513 column-for-column plus the
    invariant at line 515: exactly one of ``value_num`` / ``value_text``
    / ``value_bool`` must be non-``None``. The constructor enforces this
    invariant — the schema's ``@dataframe_check`` re-checks it at
    DataFrame-level write time.
    """

    entity_kind: str
    entity_id: str
    feature_name: str
    feature_version: str
    value_num: Optional[float] = None
    value_text: Optional[str] = None
    value_bool: Optional[bool] = None
    units: Optional[str] = None
    source_run_id: Optional[str] = None
    quality_status: str = "ok"
    created_at: str = ""  # ISO-8601 timestamp; AnalysisRunHandle fills this

    def __post_init__(self) -> None:
        populated = sum(
            v is not None
            for v in (self.value_num, self.value_text, self.value_bool)
        )
        if populated != 1:
            raise ValueError(
                "EntityFeatureRow requires exactly one of value_num / "
                f"value_text / value_bool to be non-None (got {populated}). "
                "Per DATA_ARCHITECTURE:515."
            )


# ---------------------------------------------------------------------------
# In-memory feature registry
# ---------------------------------------------------------------------------


# Process-level registry. Reset by tests via :func:`clear_registry`.
_REGISTRY: dict[str, FeatureRecord] = {}


def _normalize_description_path(description: str) -> str:
    """Ignore a project-brand directory rename in otherwise identical metadata."""
    return re.sub(
        r"docs/dev/[^/\s]+_Design_v",
        "docs/dev/PROJECT_Design_v",
        description,
    )


def register_feature(record: FeatureRecord) -> None:
    """Register *record* under its ``feature_name``.

    Idempotent on identical content: re-registering the same record is a
    no-op. Re-registering a different record under the same name raises
    ``ValueError`` — the registry has a unique ``feature_name`` PK
    (DATA_ARCHITECTURE:486), and silent overwrites would erase
    provenance.
    """
    existing = _REGISTRY.get(record.feature_name)
    if existing is None:
        _REGISTRY[record.feature_name] = record
        return
    if existing == record:
        return
    if replace(existing, description=_normalize_description_path(existing.description)) == replace(
        record, description=_normalize_description_path(record.description)
    ):
        # A renamed project may open a registry written by the previous
        # package. Upgrade the in-memory row; the next persisted run will
        # replace the old branded description transactionally.
        _REGISTRY[record.feature_name] = record
        return
    raise ValueError(
        f"Feature {record.feature_name!r} is already registered with "
        f"different metadata. Existing: {existing}. New: {record}. "
        "The feature_registry PK is feature_name (DATA_ARCHITECTURE:486); "
        "re-registering with conflicting content is not allowed."
    )


def get_feature(name: str) -> FeatureRecord:
    """Return the registered :class:`FeatureRecord` for *name*.

    Raises :class:`KeyError` if no registration exists.
    """
    if name not in _REGISTRY:
        raise KeyError(
            f"Feature {name!r} is not registered. Call register_feature(...) first."
        )
    return _REGISTRY[name]


def is_registered(name: str) -> bool:
    """Return True if *name* has been registered."""
    return name in _REGISTRY


def list_features() -> list[str]:
    """Return the registered feature names, sorted for determinism."""
    return sorted(_REGISTRY)


def clear_registry() -> None:
    """Reset the in-memory registry. Test-only helper."""
    _REGISTRY.clear()


# ---------------------------------------------------------------------------
# Registry persistence — Phase 6 deliverable per ROADMAP §5 line 284
# ---------------------------------------------------------------------------


def registry_to_dataframe() -> pd.DataFrame:
    """Materialize the in-memory registry as a schema-conformant DataFrame.

    Columns and dtypes match :class:`argus.schemas.FeatureRegistrySchema`.
    Sorted by ``feature_name`` for deterministic output.
    """
    if not _REGISTRY:
        # Empty DataFrame with the right columns for round-trip consistency.
        return pd.DataFrame(
            {
                "feature_name": pd.Series([], dtype="object"),
                "entity_kind": pd.Series([], dtype="object"),
                "public_alias_kind": pd.Series([], dtype="object"),
                "feature_class": pd.Series([], dtype="object"),
                "dtype": pd.Series([], dtype="object"),
                "units": pd.Series([], dtype="object"),
                "description": pd.Series([], dtype="object"),
                "default_view": pd.Series([], dtype="object"),
                "requires_run_record": pd.Series([], dtype="bool"),
                "active": pd.Series([], dtype="bool"),
            }
        )
    rows = [r for _, r in sorted(_REGISTRY.items())]
    return pd.DataFrame(
        {
            "feature_name": [r.feature_name for r in rows],
            "entity_kind": [r.entity_kind for r in rows],
            "public_alias_kind": [r.public_alias_kind for r in rows],
            "feature_class": [r.feature_class for r in rows],
            "dtype": [r.dtype for r in rows],
            "units": [r.units for r in rows],
            "description": [r.description for r in rows],
            "default_view": [r.default_view for r in rows],
            "requires_run_record": [r.requires_run_record for r in rows],
            "active": [r.active for r in rows],
        }
    )


def persist_registry(tables_root) -> None:
    """Merge the in-memory registry into ``tables_root/feature_registry.parquet``.

    Per ROADMAP §5 Phase 6 line 284 — ``feature_registry.parquet`` is a
    Phase 6 deliverable table. Phase 6 keeps the registry primarily
    in-memory; this helper materializes it whenever a caller (typically
    :meth:`argus.runs.AnalysisRunHandle.finish`) wants to persist current
    state.

    The write is **append-or-replace by ``feature_name``** (the registry's
    primary key, DATA_ARCHITECTURE:486), mirroring ``argus.grids._append_dedup``
    and the entity_features / streams writers. Records held in memory add or
    update their own rows; feature rows already on disk that *this process
    never loaded* are preserved — never truncated.

    Why a merge and not an overwrite: **every** ``AnalysisRunHandle.finish``
    persists the registry, but a process can legitimately open and finish a
    run with an *empty* in-memory ``_REGISTRY`` — e.g.
    ``argus.grids.register_default_grids``, which registers grids, not
    features, and need never call :func:`load_registry`. A plain overwrite
    there would write zero rows over the whole table, silently invalidating
    the behavioral trials view (its baked ``win_stay`` feature reads back as
    ``<missing>`` → :class:`~argus.errors.StaleViewError`). The merge makes
    such a finish a no-op on the registry instead.

    The merged frame is sorted by ``feature_name`` for deterministic output
    and schema-validated before write; rewriting an unchanged registry
    produces identical content (idempotent).
    """
    from pathlib import Path

    from .schemas import FeatureRegistrySchema

    new_df = registry_to_dataframe()
    out_path = Path(tables_root) / "feature_registry.parquet"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    if new_df.empty and out_path.is_file():
        # Nothing in memory to persist: a finish() from a process that never
        # loaded the registry must never erase the rows already on disk.
        return

    if out_path.is_file():
        existing = pd.read_parquet(out_path)
        if not existing.empty:
            # Drop the rows this process is re-registering, then append its
            # current records (append-or-replace by the feature_name PK).
            keep = existing[
                ~existing["feature_name"].isin(set(new_df["feature_name"]))
            ]
            new_df = pd.concat([keep, new_df], ignore_index=True)

    new_df = new_df.sort_values("feature_name", ignore_index=True)
    FeatureRegistrySchema.validate(new_df)
    new_df.to_parquet(out_path, index=False)


def load_registry(tables_root) -> None:
    """Populate the in-memory registry from ``feature_registry.parquet``.

    Inverse of :func:`persist_registry`. Idempotent: loading the same
    file twice has no further effect. Existing in-memory entries that
    don't appear in the file are left untouched (additive load).
    """
    from pathlib import Path

    from .schemas import FeatureRegistrySchema

    p = Path(tables_root) / "feature_registry.parquet"
    if not p.exists():
        return
    df = pd.read_parquet(p)
    FeatureRegistrySchema.validate(df)
    for _, row in df.iterrows():
        rec = FeatureRecord(
            feature_name=str(row["feature_name"]),
            entity_kind=str(row["entity_kind"]),
            public_alias_kind=(
                None if pd.isna(row["public_alias_kind"]) else str(row["public_alias_kind"])
            ),
            feature_class=str(row["feature_class"]),
            dtype=str(row["dtype"]),
            units=None if pd.isna(row["units"]) else str(row["units"]),
            description=str(row["description"]),
            default_view=(
                None if pd.isna(row["default_view"]) else str(row["default_view"])
            ),
            requires_run_record=bool(row["requires_run_record"]),
            active=bool(row["active"]),
        )
        register_feature(rec)


# ---------------------------------------------------------------------------
# Feature version resolution
# ---------------------------------------------------------------------------


def resolve_feature_version(
    entity_features: pd.DataFrame,
    feature_name: str,
    version: Optional[str] = None,
) -> str:
    """Resolve the requested feature version against an entity_features table.

    Implements ROADMAP §5 Phase 6 line 296: "Feature version resolution:
    requesting ``win_stay`` returns the latest version unless a version
    is pinned."

    Parameters
    ----------
    entity_features
        DataFrame with at least ``feature_name``, ``feature_version``,
        and ``created_at`` columns (the columns of
        ``entity_features.parquet``).
    feature_name
        The feature whose version we are resolving.
    version
        If ``None``, returns the latest version (by ``created_at``) for
        *feature_name*. If a concrete version string, returns that
        version verbatim provided at least one row with that version
        exists for *feature_name*.

    Returns
    -------
    str
        The resolved version string.

    Raises
    ------
    FeatureVersionError
        If no rows exist for *feature_name*, or if a pinned *version* is
        not present in *entity_features*.
    """
    rows = entity_features[entity_features["feature_name"] == feature_name]
    if rows.empty:
        raise FeatureVersionError(
            f"No rows for feature {feature_name!r} in entity_features."
        )
    if version is None:
        # Latest by created_at. Stable across calls because pandas idxmax
        # returns the first match on tie.
        latest_idx = rows["created_at"].idxmax()
        return str(rows.loc[latest_idx, "feature_version"])
    if version in set(rows["feature_version"].astype(str)):
        return version
    raise FeatureVersionError(
        f"Feature {feature_name!r} has no rows at version {version!r}. "
        f"Available versions: {sorted(set(rows['feature_version'].astype(str)))}."
    )


# ---------------------------------------------------------------------------
# compute_win_stay — first registered analysis function (ROADMAP:290)
# ---------------------------------------------------------------------------


WIN_STAY_REGISTRY_RECORD = FeatureRecord(
    feature_name="win_stay",
    entity_kind="interval",
    public_alias_kind="trial",
    feature_class="observed",
    dtype="bool",
    units=None,
    description=(
        "Boolean: animal repeated its choice after a winning previous trial. "
        "Undefined (no row written) when the previous trial was a loss or "
        "this is the first trial of the session. Math layer: "
        "mp_analysis.metrics.add_wsls. The Matlab Trial.computeWSLS variant "
        "(one of: 'all', 'NoMultWellResp', 'BasedOnOutOfTrialResp') is "
        "encoded in feature_version as 'v1+<variant>' (Phase 6 close-out "
        "audit Blocker 1) so an 'all' bake cannot silently masquerade as a "
        "catalog-NoMultWellResp bake. The catalog's analysis.wsls_variant "
        "selects which variant is canonical per experiment."
    ),
    default_view="default_view_v1",
    requires_run_record=False,
    active=True,
)


_VALID_WS_VARIANTS = frozenset({"all", "NoMultWellResp", "BasedOnOutOfTrialResp"})

_VARIANT_REQUIRED_SENTINEL = object()


def compute_win_stay(
    ds: "Dataset",
    selection: "Selection",
    *,
    run: "AnalysisRunHandle",
    variant=_VARIANT_REQUIRED_SENTINEL,
    version: Optional[str] = None,
) -> str:
    """Compute ``win_stay`` per trial in *selection* and write via *run*.

    First registered analysis function per ROADMAP §5 Phase 6 line 290.
    Math delegates to :func:`mp_analysis.metrics.win_stay` — no math
    rewrite (argus-migration.md hard rule #1).

    Trials where ``win_stay`` is undefined (first of session, or previous
    trial was a loss, or — under ``variant='NoMultWellResp'`` — a trial
    where the animal sampled both wells) get **no row written** in
    ``entity_features``; :meth:`argus.dataset.Dataset.features` returns
    ``NaN`` for those entries, matching the spec's "missing feature
    values are reported" rule (ANALYSIS_OPERATIONS:453).

    Phase-6 close-out audit Blocker 1: ``variant`` is now **required**
    (no default). The previous silent ``variant='all'`` default produced
    216 extra defined rows on `sampled_both_wells` trials for the
    clonidine_pilot catalog (which sets ``wsls_variant: NoMultWellResp``).
    Variant is also baked into the persisted ``feature_version`` as
    ``f"v1+{variant}"`` so the (entity_id, feature_name, feature_version)
    tuple uniquely identifies which Matlab variant produced each row.

    Parameters
    ----------
    ds
        The :class:`~argus.dataset.Dataset` whose trials view backs
        *selection*.
    selection
        Trial :class:`~argus.selection.Selection`. Must have ``kind ==
        'trial'``.
    run
        An open :class:`~argus.runs.AnalysisRunHandle` from
        :meth:`~argus.dataset.Dataset.begin_run`.
    variant
        **Required.** One of ``'all'``, ``'NoMultWellResp'``, or
        ``'BasedOnOutOfTrialResp'``. Mirrors the Matlab
        ``Trial.computeWSLS`` variant set exposed by
        :func:`mp_analysis.metrics.win_stay`. The catalog's
        ``analysis.wsls_variant`` is the canonical choice per
        experiment; callers should read it from there rather than
        hard-code.
    version
        Override the persisted ``feature_version`` string. Default
        ``None`` resolves to ``f"v1+{variant}"`` — variant is baked
        into the row's identity. Pass an explicit string only when
        overriding the default version naming (e.g. for migration
        scripts).

    Returns
    -------
    str
        The resolved feature_version written (``f"v1+{variant}"``
        unless *version* was overridden).
    """
    if selection.kind != "trial":
        raise ValueError(
            f"compute_win_stay requires kind='trial'; got {selection.kind!r}."
        )
    if variant is _VARIANT_REQUIRED_SENTINEL:
        raise TypeError(
            "compute_win_stay: 'variant' is a required keyword argument. "
            "Pass one of "
            f"{sorted(_VALID_WS_VARIANTS)}. Read the canonical value from "
            "the catalog's analysis.wsls_variant field — silent defaults "
            "were the silent-wrong-answer mode that Phase 6 close-out "
            "Blocker 1 closed."
        )
    if variant not in _VALID_WS_VARIANTS:
        raise ValueError(
            f"compute_win_stay variant={variant!r} not in "
            f"{sorted(_VALID_WS_VARIANTS)}. Mirrors "
            f"mp_analysis.metrics.win_stay variant set."
        )
    if version is None:
        version = f"v1+{variant}"

    # Local import to avoid a circular dependency on the math layer at
    # module-import time (mp_analysis is heavier than argus.features).
    from mp_analysis.metrics import win_stay as _win_stay_math

    register_feature(WIN_STAY_REGISTRY_RECORD)

    trials_view = ds.view("trials", assert_fresh=False, flag_policy=None)
    selected = trials_view[trials_view["trial_id"].isin(selection.ids)].copy()
    if selected.empty:
        # Selection is empty (or none of its IDs match the view). Warn
        # loudly — silent zero-write is a common misconfiguration
        # symptom (wrong trials view, stale Selection, typo in
        # task=). Return the version so callers can still finalize.
        import warnings as _warnings
        _warnings.warn(
            f"compute_win_stay: no trial_ids in the selection match the "
            f"trials view (selection had {len(selection.ids)} ids; view "
            f"has {len(trials_view)} rows). No rows written for run "
            f"{run.run_id!r}. Check that the selection was built against "
            f"this Dataset's trials view.",
            UserWarning,
            stacklevel=2,
        )
        return version

    selected = selected.sort_values(
        ["session_id", "trial_number_in_session"], kind="stable"
    )

    # add_wsls/win_stay want columns ``well_id`` (choice L/R), ``error_flg``
    # (0 = win, 1 = loss). The trials view exposes ``choice`` and
    # ``reward_delivered``; rename/derive.
    selected = selected.rename(columns={"choice": "well_id"})
    selected["error_flg"] = (~selected["reward_delivered"].astype(bool)).astype(int)

    ws_float = _win_stay_math(selected, variant=variant)  # 0.0/1.0/NaN per trial

    # Skip undefined trials — no row written, schema's exactly-one-value
    # invariant rules out null-valued rows.
    defined_mask = ws_float.notna()
    defined_trial_ids = selected.loc[defined_mask, "trial_id"].astype(str).tolist()
    defined_values = [bool(v == 1.0) for v in ws_float.loc[defined_mask].tolist()]

    if not defined_trial_ids:
        return version

    # Build a trial-Selection scoped to the defined-win_stay trials. The
    # writer canonicalizes 'trial' -> 'interval' for entity_kind storage.
    from .selection import Selection  # local import to avoid module cycle

    sub_selection = Selection(
        kind="trial",
        ids=np.array(defined_trial_ids),
        label=f"{selection.label}_win_stay_defined",
        _dataset=ds,
    )

    return run.write_features(
        sub_selection,
        "win_stay",
        defined_values,
        feature_class="observed",
        version=version,
    )


# ---------------------------------------------------------------------------
# compute_lose_switch — second registered analysis function (ROADMAP §5
# Phase 7 line 314, post-Blocker-1 shape mirror of compute_win_stay)
# ---------------------------------------------------------------------------


LOSE_SWITCH_REGISTRY_RECORD = FeatureRecord(
    feature_name="lose_switch",
    entity_kind="interval",
    public_alias_kind="trial",
    feature_class="observed",
    dtype="bool",
    units=None,
    description=(
        "Boolean: animal switched its choice after a losing previous trial. "
        "Undefined (no row written) when the previous trial was a win or "
        "this is the first trial of the session. Math layer: "
        "mp_analysis.metrics.add_wsls. The Matlab Trial.computeWSLS variant "
        "(one of: 'all', 'NoMultWellResp', 'BasedOnOutOfTrialResp') is "
        "encoded in feature_version as 'v1+<variant>' (Phase 6 close-out "
        "audit Blocker 1) so an 'all' bake cannot silently masquerade as a "
        "catalog-NoMultWellResp bake. The catalog's analysis.wsls_variant "
        "selects which variant is canonical per experiment. "
        "Naming note: the canonical docs/dev/ARGUS_Design_v0.35_MD/ spec uses "
        "'lose_shift' for this same quantity. This implementation tracks "
        "the math layer's 'lose_switch' name (see PROGRESS.md journal "
        "entry 2026-05-20 for the divergence record)."
    ),
    default_view="default_view_v1",
    requires_run_record=False,
    active=True,
)


# ---------------------------------------------------------------------------
# Lick + poke aggregate features (MIGRATION_PLAN_v0.35 line 144: "many-event
# roles such as licks require reduction or aggregate features"; stored per
# DATA_ARCHITECTURE_v0.35 §"entity_features").
#
# Unlike WSLS (a reduction of the canonical view), these reduce the RAW
# per-trial arrays (`L_lick_ts`/`R_lick_ts`/`odor_port_all_on_ts`), which exist
# only at ingest and are then exploded/dropped. So they are baked from the raw
# frame by ``argus.ingest.pipeline._bake_lick_poke_features`` via the validated
# ``mp_analysis.io._derived`` leaf — NOT recomputed from the view, and NOT
# reconstructed from the events table (the event→trial reassignment diverges
# from the leaf's per-row counting; see the analysis-code §8 tier rule). They
# are trial-grain ``entity_features`` read via ``ds.features(...)``; they are
# deliberately NOT folded into the trials view (additive — no schema change).
# ---------------------------------------------------------------------------

LICKS_TOTAL_REGISTRY_RECORD = FeatureRecord(
    feature_name="licks_total",
    entity_kind="interval",
    public_alias_kind="trial",
    feature_class="observed",
    dtype="int",
    units="count",
    description=(
        "Total feeder licks in the trial (L + R lick timestamps). Reduction of "
        "the raw L_lick_ts/R_lick_ts arrays via "
        "mp_analysis.io._derived._compute_lick_metrics. No row written (ds.features "
        "returns NaN) on trials with no recorded licks. Baked at build time from "
        "the raw frame because the lick arrays are not surfaced in the trials view."
    ),
    default_view="default_view_v1",
    requires_run_record=False,
    active=True,
)

LICKS_BEFORE_REWARD_REGISTRY_RECORD = FeatureRecord(
    feature_name="licks_before_reward",
    entity_kind="interval",
    public_alias_kind="trial",
    feature_class="observed",
    dtype="int",
    units="count",
    description=(
        "Feeder licks before the trial's reward delivery (min(L_reward_ts, "
        "R_reward_ts)); 0 on un-rewarded trials (no reward to precede). Reduction "
        "of the raw lick/reward arrays via _compute_lick_metrics (no-reward rule "
        "fixed 2026-06-17). No row written (NaN) on no-lick trials. NOTE: Matlab "
        "applies a *global* mean+4*std outlier cap; this column stores the RAW "
        "per-trial count, so apply that cap at aggregation to reproduce Matlab "
        "(see the notebook lick cell + catalog notes)."
    ),
    default_view="default_view_v1",
    requires_run_record=False,
    active=True,
)

NUM_PRE_TRIAL_POKES_REGISTRY_RECORD = FeatureRecord(
    feature_name="num_pre_trial_pokes",
    entity_kind="interval",
    public_alias_kind="trial",
    feature_class="observed",
    dtype="int",
    units="count",
    description=(
        "Odor-port poke onsets (odor_port_all_on_ts) before the trial-initiating "
        "valid poke (odor_port_on_ts). Reduction via "
        "mp_analysis.io._derived._compute_poke_metrics. Reproduces the Matlab "
        "metric faithfully, but is DEBOUNCE-DOMINATED: ~94.5% are double-"
        "detections of the same physical poke (median gap ~1 ms); only ~5% of "
        "trials have a genuine extra poke — interpret with care. No row written "
        "when the poke array is absent."
    ),
    default_view="default_view_v1",
    requires_run_record=False,
    active=True,
)

TOTAL_POKES_REGISTRY_RECORD = FeatureRecord(
    feature_name="total_pokes",
    entity_kind="interval",
    public_alias_kind="trial",
    feature_class="observed",
    dtype="int",
    units="count",
    description=(
        "Total odor-port poke onsets in the trial (entries in "
        "odor_port_all_on_ts). Reduction via _compute_poke_metrics. Debounce-"
        "dominated like num_pre_trial_pokes. No row written when the poke array "
        "is absent."
    ),
    default_view="default_view_v1",
    requires_run_record=False,
    active=True,
)


def compute_lose_switch(
    ds: "Dataset",
    selection: "Selection",
    *,
    run: "AnalysisRunHandle",
    variant=_VARIANT_REQUIRED_SENTINEL,
    version: Optional[str] = None,
) -> str:
    """Compute ``lose_switch`` per trial in *selection* and write via *run*.

    Second registered analysis function per ROADMAP §5 Phase 7 line 314.
    Direct shape-mirror of :func:`compute_win_stay` — same variant
    contract (required, no default), same variant-in-version encoding
    (``f"v1+{variant}"``), same defined-only-rows write contract. Math
    delegates to :func:`mp_analysis.metrics.lose_switch` — no math
    rewrite (argus-migration.md hard rule #1).

    Trials where ``lose_switch`` is undefined (first of session, or
    previous trial was a win, or — under ``variant='NoMultWellResp'`` —
    a trial where the animal sampled both wells) get **no row written**
    in ``entity_features``; :meth:`argus.dataset.Dataset.features` returns
    ``NaN`` for those entries.

    Parameters
    ----------
    ds
        The :class:`~argus.dataset.Dataset` whose trials view backs
        *selection*.
    selection
        Trial :class:`~argus.selection.Selection`. Must have ``kind ==
        'trial'``.
    run
        An open :class:`~argus.runs.AnalysisRunHandle` from
        :meth:`~argus.dataset.Dataset.begin_run`.
    variant
        **Required.** One of ``'all'``, ``'NoMultWellResp'``, or
        ``'BasedOnOutOfTrialResp'``. Mirrors the Matlab
        ``Trial.computeWSLS`` variant set exposed by
        :func:`mp_analysis.metrics.lose_switch`. The catalog's
        ``analysis.wsls_variant`` is the canonical choice per
        experiment; callers should read it from there rather than
        hard-code.
    version
        Override the persisted ``feature_version`` string. Default
        ``None`` resolves to ``f"v1+{variant}"``.

    Returns
    -------
    str
        The resolved feature_version written.
    """
    if selection.kind != "trial":
        raise ValueError(
            f"compute_lose_switch requires kind='trial'; got {selection.kind!r}."
        )
    if variant is _VARIANT_REQUIRED_SENTINEL:
        raise TypeError(
            "compute_lose_switch: 'variant' is a required keyword argument. "
            "Pass one of "
            f"{sorted(_VALID_WS_VARIANTS)}. Read the canonical value from "
            "the catalog's analysis.wsls_variant field — silent defaults "
            "were the silent-wrong-answer mode that Phase 6 close-out "
            "Blocker 1 closed."
        )
    if variant not in _VALID_WS_VARIANTS:
        raise ValueError(
            f"compute_lose_switch variant={variant!r} not in "
            f"{sorted(_VALID_WS_VARIANTS)}. Mirrors "
            f"mp_analysis.metrics.lose_switch variant set."
        )
    if version is None:
        version = f"v1+{variant}"

    from mp_analysis.metrics import lose_switch as _lose_switch_math

    register_feature(LOSE_SWITCH_REGISTRY_RECORD)

    trials_view = ds.view("trials", assert_fresh=False, flag_policy=None)
    selected = trials_view[trials_view["trial_id"].isin(selection.ids)].copy()
    if selected.empty:
        import warnings as _warnings
        _warnings.warn(
            f"compute_lose_switch: no trial_ids in the selection match the "
            f"trials view (selection had {len(selection.ids)} ids; view "
            f"has {len(trials_view)} rows). No rows written for run "
            f"{run.run_id!r}. Check that the selection was built against "
            f"this Dataset's trials view.",
            UserWarning,
            stacklevel=2,
        )
        return version

    selected = selected.sort_values(
        ["session_id", "trial_number_in_session"], kind="stable"
    )

    selected = selected.rename(columns={"choice": "well_id"})
    selected["error_flg"] = (~selected["reward_delivered"].astype(bool)).astype(int)

    ls_float = _lose_switch_math(selected, variant=variant)  # 0.0/1.0/NaN per trial

    defined_mask = ls_float.notna()
    defined_trial_ids = selected.loc[defined_mask, "trial_id"].astype(str).tolist()
    defined_values = [bool(v == 1.0) for v in ls_float.loc[defined_mask].tolist()]

    if not defined_trial_ids:
        return version

    from .selection import Selection  # local import to avoid module cycle

    sub_selection = Selection(
        kind="trial",
        ids=np.array(defined_trial_ids),
        label=f"{selection.label}_lose_switch_defined",
        _dataset=ds,
    )

    return run.write_features(
        sub_selection,
        "lose_switch",
        defined_values,
        feature_class="observed",
        version=version,
    )


# ---------------------------------------------------------------------------
# Session-grain behavior features — bundle of five ports per ROADMAP §5 Phase
# 7 line 314, naming policy per ADR-031 (math-layer names win).
#
# All five delegate to mp_analysis.metrics.add_session_metrics. The math
# layer broadcasts per-session metrics as columns on a trial-level
# DataFrame; the helper below filters trials to the selection's sessions,
# calls add_session_metrics once, and returns a per-session DataFrame
# indexed by session_id. Each compute_* function pulls its own column
# and writes via run.write_features.
# ---------------------------------------------------------------------------


_SESSION_METRIC_FEATURES = (
    "session_performance",
    "session_entropy",
    "session_prob_r",
    "session_prob_win_stay",
    "session_prob_lose_switch",
)


def _session_metrics_table(
    ds: "Dataset",
    selection: "Selection",
    *,
    entropy_window: int = 4,
) -> pd.DataFrame:
    """Compute the five session-grain metrics for *selection*'s sessions.

    Internal helper for the five public ``compute_session_*`` functions.
    Delegates to :func:`mp_analysis.metrics.add_session_metrics` — no math
    rewrite (argus-migration.md hard rule #1). Returns a DataFrame indexed
    by ``session_id`` with one column per metric in
    :data:`_SESSION_METRIC_FEATURES`.

    Parameters
    ----------
    ds
        Dataset whose trials view we read.
    selection
        Session :class:`~argus.selection.Selection`; ``kind == 'session'``
        required.
    entropy_window
        Pattern length for response entropy. Only affects
        ``session_entropy``; the other four metrics are window-invariant.
        Default 4 (the Matlab default).

    Returns
    -------
    pandas.DataFrame
        One row per session in *selection*, indexed by ``session_id``,
        with columns matching :data:`_SESSION_METRIC_FEATURES`. May
        contain ``NaN`` for sessions with too few trials or all-``NaN``
        ``error_flg``.
    """
    if selection.kind != "session":
        raise ValueError(
            f"_session_metrics_table requires kind='session'; got "
            f"{selection.kind!r}."
        )

    from mp_analysis.metrics import add_session_metrics as _add_session_metrics

    # Aggregate over the analysis-ready (flag-filtered) view, NOT the raw
    # ingested set. Session metrics (entropy, performance, prob_*) must be
    # computed over the same trials the analysis uses — no-response and
    # warmup ('rewarded_well=E') trials removed, sub-threshold sessions
    # excluded — to match the original Matlab pipeline. Reading flag_policy=None
    # here was a bug: it folded those excluded trials into the per-session
    # entropy / WSLS counts, diverging from the leaf bridge and Matlab by
    # ~3.5% (entropy) / ~9% (lose-switch). Cross-validated 2026-06.
    trials_view = ds.view("trials", assert_fresh=False, flag_policy="default_view_v1")
    selected_session_ids = set(str(s) for s in selection.ids)
    selected = trials_view[
        trials_view["session_id"].astype(str).isin(selected_session_ids)
    ].copy()

    if selected.empty:
        # No trials for any selected session. Return an empty per-session
        # frame with the right columns so callers can ``.loc`` without
        # branching.
        return pd.DataFrame(
            {col: pd.Series(dtype="float64") for col in _SESSION_METRIC_FEATURES}
        )

    selected = selected.sort_values(
        ["session_id", "trial_number_in_session"], kind="stable"
    )
    # add_session_metrics needs columns ``well_id`` (L/R) and ``error_flg``
    # (0=win, 1=loss); the trials view exposes ``choice`` and
    # ``reward_delivered``. Rename + derive, same shape as
    # compute_win_stay / compute_lose_switch.
    selected = selected.rename(columns={"choice": "well_id"})
    selected["error_flg"] = (
        (~selected["reward_delivered"].astype(bool)).astype(int)
    )

    # wsls_variant='all' here is the math layer's parameter, but
    # add_session_metrics's session-level ProbWinStay / ProbLoseSwitch
    # formulas (lines 360-390) use raw err/ch and do not consume ws/ls.
    # The kwarg is effectively dead on this code path; recorded in the
    # 2026-05-21 PROGRESS journal entry. Pass 'all' for now (matches the
    # default downstream callers use); a math-layer follow-up may
    # remove the dead branch.
    enriched = _add_session_metrics(
        selected, entropy_window=entropy_window, wsls_variant="all"
    )

    per_session = (
        enriched.groupby("session_id", sort=False)[list(_SESSION_METRIC_FEATURES)]
        .first()
    )
    return per_session


def _write_session_metric(
    ds: "Dataset",
    selection: "Selection",
    *,
    run: "AnalysisRunHandle",
    metric_name: str,
    registry_record: FeatureRecord,
    version: str,
    entropy_window: int = 4,
) -> str:
    """Shared writer for the five compute_session_* functions.

    Computes *metric_name*'s column from :func:`_session_metrics_table`,
    filters out sessions whose value is NaN (defined-only rows, matching
    compute_win_stay/compute_lose_switch precedent), and writes via
    ``run.write_features``. Returns the resolved feature_version.
    """
    if selection.kind != "session":
        # Each public function validates kind, but the helper double-
        # checks because it might be called directly in tests.
        raise ValueError(
            f"_write_session_metric requires kind='session'; got "
            f"{selection.kind!r}."
        )

    register_feature(registry_record)

    if len(selection.ids) == 0:
        return version

    metrics = _session_metrics_table(
        ds, selection, entropy_window=entropy_window
    )

    if metrics.empty:
        import warnings as _warnings
        _warnings.warn(
            f"compute_{metric_name}: no session_ids in the selection match "
            f"any trial in the trials view (selection had "
            f"{len(selection.ids)} session_ids). No rows written for run "
            f"{run.run_id!r}. Check that the selection was built against "
            f"this Dataset's trials view.",
            UserWarning,
            stacklevel=3,
        )
        return version

    values = metrics[metric_name]
    defined_mask = values.notna()
    defined_session_ids = [str(sid) for sid in values.index[defined_mask]]
    defined_values = [float(v) for v in values[defined_mask].tolist()]

    if not defined_session_ids:
        return version

    from .selection import Selection  # local import to avoid module cycle

    sub_selection = Selection(
        kind="session",
        ids=np.array(defined_session_ids),
        label=f"{selection.label}_{metric_name}_defined",
        _dataset=ds,
    )

    return run.write_features(
        sub_selection,
        metric_name,
        defined_values,
        feature_class="observed",
        version=version,
    )


# ---- compute_session_performance ------------------------------------------


SESSION_PERFORMANCE_REGISTRY_RECORD = FeatureRecord(
    feature_name="session_performance",
    entity_kind="session",
    public_alias_kind=None,
    feature_class="observed",
    dtype="float",
    units=None,
    description=(
        "Per-session fraction of correct trials: 1 - mean(error_flg). "
        "No spec name; ROADMAP §5 line 314 names only the math-layer "
        "term (see ADR-031). Math layer: "
        "mp_analysis.metrics.add_session_metrics."
    ),
    default_view="default_view_v1",
    requires_run_record=False,
    active=True,
)


def compute_session_performance(
    ds: "Dataset",
    selection: "Selection",
    *,
    run: "AnalysisRunHandle",
    version: Optional[str] = None,
) -> str:
    """Compute ``session_performance`` per session in *selection*.

    Third registered analysis function per ROADMAP §5 Phase 7 line 314.
    No variant kwarg — performance is a single defined formula.
    """
    if selection.kind != "session":
        raise ValueError(
            f"compute_session_performance requires kind='session'; got "
            f"{selection.kind!r}."
        )
    if version is None:
        version = "v1"
    return _write_session_metric(
        ds, selection, run=run,
        metric_name="session_performance",
        registry_record=SESSION_PERFORMANCE_REGISTRY_RECORD,
        version=version,
    )


# ---- compute_session_entropy ----------------------------------------------


SESSION_ENTROPY_REGISTRY_RECORD = FeatureRecord(
    feature_name="session_entropy",
    entity_kind="session",
    public_alias_kind=None,
    feature_class="observed",
    dtype="float",
    units=None,
    description=(
        "Shannon entropy of choice patterns over a sliding window of "
        "length entropy_window (default 4). Canonical spec uses "
        "'response_entropy' for this same quantity (see ADR-031). "
        "Window length is baked into feature_version as "
        "'v1+w{entropy_window}' so bakes at different windows coexist "
        "on disk rather than overwriting. Math layer: "
        "mp_analysis.metrics.add_session_metrics → response_entropy."
    ),
    default_view="default_view_v1",
    requires_run_record=False,
    active=True,
)


def compute_session_entropy(
    ds: "Dataset",
    selection: "Selection",
    *,
    run: "AnalysisRunHandle",
    entropy_window: int = 4,
    version: Optional[str] = None,
) -> str:
    """Compute ``session_entropy`` per session in *selection*.

    ``entropy_window`` is baked into ``feature_version`` as
    ``f"v1+w{entropy_window}"`` so two bakes at different windows do not
    overwrite (same Blocker-1-shape protection as the WSLS variant
    encoding on win_stay/lose_switch).
    """
    if selection.kind != "session":
        raise ValueError(
            f"compute_session_entropy requires kind='session'; got "
            f"{selection.kind!r}."
        )
    if not isinstance(entropy_window, (int, np.integer)) or entropy_window <= 0:
        raise ValueError(
            f"compute_session_entropy: entropy_window must be a positive "
            f"int; got {entropy_window!r}."
        )
    entropy_window = int(entropy_window)
    if version is None:
        version = f"v1+w{entropy_window}"
    return _write_session_metric(
        ds, selection, run=run,
        metric_name="session_entropy",
        registry_record=SESSION_ENTROPY_REGISTRY_RECORD,
        version=version,
        entropy_window=entropy_window,
    )


# ---- compute_session_prob_r -----------------------------------------------


SESSION_PROB_R_REGISTRY_RECORD = FeatureRecord(
    feature_name="session_prob_r",
    entity_kind="session",
    public_alias_kind=None,
    feature_class="observed",
    dtype="float",
    units=None,
    description=(
        "Per-session P(R) = fraction of right-well choices, skipping "
        "trial 1 (Matlab convention: PR = sum(R)/numel(R) over "
        "well_id(2:end)). No spec name (see ADR-031). Math layer: "
        "mp_analysis.metrics.add_session_metrics."
    ),
    default_view="default_view_v1",
    requires_run_record=False,
    active=True,
)


def compute_session_prob_r(
    ds: "Dataset",
    selection: "Selection",
    *,
    run: "AnalysisRunHandle",
    version: Optional[str] = None,
) -> str:
    """Compute ``session_prob_r`` per session in *selection*."""
    if selection.kind != "session":
        raise ValueError(
            f"compute_session_prob_r requires kind='session'; got "
            f"{selection.kind!r}."
        )
    if version is None:
        version = "v1"
    return _write_session_metric(
        ds, selection, run=run,
        metric_name="session_prob_r",
        registry_record=SESSION_PROB_R_REGISTRY_RECORD,
        version=version,
    )


# ---- compute_session_prob_win_stay ----------------------------------------


SESSION_PROB_WIN_STAY_REGISTRY_RECORD = FeatureRecord(
    feature_name="session_prob_win_stay",
    entity_kind="session",
    public_alias_kind=None,
    feature_class="observed",
    dtype="float",
    units=None,
    description=(
        "Per-session win-stay probability under the Matlab session-level "
        "formula: sum(~err[:-1] & ~del_ch) / sum(~err). NOT the per-trial "
        "mean of the 'win_stay' feature — the denominator counts ALL "
        "session wins, not just the N-1 trials used in the numerator. "
        "Canonical spec uses 'p_win_stay' (see ADR-031). Math layer: "
        "mp_analysis.metrics.add_session_metrics. The math function "
        "takes a wsls_variant kwarg that is dead on this code path "
        "(lines 322-330 precompute ws/ls but never use them); recorded "
        "in PROGRESS journal entry 2026-05-21."
    ),
    default_view="default_view_v1",
    requires_run_record=False,
    active=True,
)


def compute_session_prob_win_stay(
    ds: "Dataset",
    selection: "Selection",
    *,
    run: "AnalysisRunHandle",
    version: Optional[str] = None,
) -> str:
    """Compute ``session_prob_win_stay`` per session in *selection*.

    No variant kwarg — the Matlab session-level formula uses raw err/ch
    directly and does not depend on the WSLS variant (see registry
    record description for the dead-kwarg note on the math layer).
    """
    if selection.kind != "session":
        raise ValueError(
            f"compute_session_prob_win_stay requires kind='session'; got "
            f"{selection.kind!r}."
        )
    if version is None:
        version = "v1"
    return _write_session_metric(
        ds, selection, run=run,
        metric_name="session_prob_win_stay",
        registry_record=SESSION_PROB_WIN_STAY_REGISTRY_RECORD,
        version=version,
    )


# ---- compute_session_prob_lose_switch -------------------------------------


SESSION_PROB_LOSE_SWITCH_REGISTRY_RECORD = FeatureRecord(
    feature_name="session_prob_lose_switch",
    entity_kind="session",
    public_alias_kind=None,
    feature_class="observed",
    dtype="float",
    units=None,
    description=(
        "Per-session lose-switch probability under the Matlab "
        "session-level formula: sum(err[:-1] & del_ch) / sum(err). NOT "
        "the per-trial mean of the 'lose_switch' feature — the "
        "denominator counts ALL session losses. Canonical spec uses "
        "'p_lose_shift' (see ADR-031). Math layer: "
        "mp_analysis.metrics.add_session_metrics. Dead-wsls_variant "
        "kwarg note: same as session_prob_win_stay."
    ),
    default_view="default_view_v1",
    requires_run_record=False,
    active=True,
)


def compute_session_prob_lose_switch(
    ds: "Dataset",
    selection: "Selection",
    *,
    run: "AnalysisRunHandle",
    version: Optional[str] = None,
) -> str:
    """Compute ``session_prob_lose_switch`` per session in *selection*."""
    if selection.kind != "session":
        raise ValueError(
            f"compute_session_prob_lose_switch requires kind='session'; got "
            f"{selection.kind!r}."
        )
    if version is None:
        version = "v1"
    return _write_session_metric(
        ds, selection, run=run,
        metric_name="session_prob_lose_switch",
        registry_record=SESSION_PROB_LOSE_SWITCH_REGISTRY_RECORD,
        version=version,
    )


# ---------------------------------------------------------------------------
# Per-animal ITI-curve AUC — first slice of B1-through-ARGUS (ADR-032 unblocks
# the trials-view iti_s column; this function consumes it).
# ---------------------------------------------------------------------------


SUBJECT_ITI_AUC_REGISTRY_RECORD = FeatureRecord(
    feature_name="subject_iti_auc",
    entity_kind="animal",
    public_alias_kind=None,
    feature_class="derived",
    dtype="float",
    units=None,
    description=(
        "Per-animal area under the ITI-binned regression curve for a given "
        "behavioral metric and experimental condition. Math layer: "
        "mp_analysis.iti_analysis._comparison.compute_subject_auc. The "
        "(metric, condition) pair is baked into feature_version as "
        "'v1+m:{metric}+cond:{condition}' so coexisting bakes for "
        "different (metric, condition) cells do not overwrite — the same "
        "Blocker-1-shape protection used on win_stay/lose_switch "
        "(variant) and session_entropy (window). ADR-032 supersedes the "
        "Q-iti-1 deferral that previously gated this. Naming note: math "
        "layer uses 'subject_auc' (subject = animal); this implementation "
        "keeps 'subject' in the feature_name per ADR-031 (math-layer "
        "names win) while using entity_kind='animal' for the canonical "
        "entity model."
    ),
    default_view="default_view_v1",
    requires_run_record=False,
    active=True,
)


_VALID_AUC_METHODS = frozenset({"trapz", "sum"})


def compute_subject_iti_auc(
    ds: "Dataset",
    selection: "Selection",
    *,
    run: "AnalysisRunHandle",
    metric: str,
    condition: str,
    iti_params: dict,
    auc_method: str = "trapz",
    version: Optional[str] = None,
) -> str:
    """Compute per-animal ITI-curve AUC for one ``(metric, condition)`` cell.

    First slice of the B1-through-ARGUS acceptance gate ([ROADMAP §5 line
    311](docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md)). Math delegates to
    :func:`mp_analysis.iti_analysis._comparison.compute_subject_auc` — no
    math rewrite (argus-migration.md hard rule #1).

    Pre-requisite: the trials view must already have a baked column named
    *metric* (e.g. ``lose_switch`` baked by :func:`compute_lose_switch`).
    The function raises if it is missing.

    Parameters
    ----------
    ds
        Dataset whose trials view we read.
    selection
        Trial :class:`~argus.selection.Selection`. ``kind == 'trial'``
        required. The function reduces over the trials in the selection
        to one row per animal.
    run
        Open :class:`~argus.runs.AnalysisRunHandle`.
    metric
        Behavioral metric column on the trials view (e.g.
        ``"lose_switch"``, ``"win_stay"``). Must be present as a column.
    condition
        Condition label (e.g. ``"none"``, ``"clon"``). Trials are
        filtered to ``df["condition"] == condition`` before the math
        call.
    iti_params
        ITI analysis parameters dict — same shape that
        ``mp_analysis.catalog.get_analysis_defaults(catalog)["iti"][metric]``
        returns: ``bin_start_ms``, ``bin_step_ms``, ``bin_end_ms``,
        ``poly_order``, ``min_trials_per_bin``,
        ``regression_max_time_ms``. The caller reads this from the
        catalog rather than hard-coding (same convention as
        ``compute_win_stay``'s ``variant``).
    auc_method
        Integration method passed through to
        :func:`mp_analysis.iti_analysis._comparison.compute_auc`. One of
        ``"trapz"`` (default) or ``"sum"``. ``"sum"`` matches Matlab's
        ``compute_diffAUC_LogITIstruct.m``; ``"trapz"`` is the
        Python-default trapezoidal rule.
    version
        Override the persisted ``feature_version`` string. Default
        ``None`` resolves to
        ``f"v1+m:{metric}+cond:{condition}"``.

    Returns
    -------
    str
        The resolved feature_version written.

    Notes
    -----
    Animals whose ``compute_subject_auc`` row is NaN (e.g. fewer than
    ``min_trials_per_bin // 3`` trials in enough bins to fit the
    regression) get **no row written** in ``entity_features``;
    :meth:`argus.dataset.Dataset.features` returns ``NaN`` for those
    entries — same convention as ``compute_win_stay`` /
    ``compute_lose_switch`` / the five session-grain features.
    """
    if selection.kind != "trial":
        raise ValueError(
            f"compute_subject_iti_auc requires kind='trial'; got "
            f"{selection.kind!r}."
        )
    if auc_method not in _VALID_AUC_METHODS:
        raise ValueError(
            f"compute_subject_iti_auc auc_method={auc_method!r} not in "
            f"{sorted(_VALID_AUC_METHODS)}. Mirrors "
            f"mp_analysis.iti_analysis._comparison.compute_auc method set."
        )
    if not isinstance(metric, str) or not metric:
        raise TypeError("compute_subject_iti_auc: 'metric' must be a non-empty str.")
    if not isinstance(condition, str) or not condition:
        raise TypeError("compute_subject_iti_auc: 'condition' must be a non-empty str.")
    if version is None:
        version = f"v1+m:{metric}+cond:{condition}"

    from mp_analysis.iti_analysis._comparison import (
        compute_subject_auc as _compute_subject_auc_math,
    )

    register_feature(SUBJECT_ITI_AUC_REGISTRY_RECORD)

    # Read with the selection's flag_policy so iti_s reflects the post-policy
    # "skip flagged trials" recompute (Q-iti-2 ruling, Aaron 2026-05-22). The
    # selection's ids were built under the same policy, so the trial_id filter
    # is a noop on the rows but ensures the iti_s column reflects the
    # policy-aware anchoring rather than the canonical all-trials anchoring.
    trials_view = ds.view(
        "trials", assert_fresh=False, flag_policy=selection.flag_policy
    )
    selected = trials_view[trials_view["trial_id"].isin(selection.ids)].copy()
    if selected.empty:
        import warnings as _warnings
        _warnings.warn(
            f"compute_subject_iti_auc: no trial_ids in the selection match "
            f"the trials view (selection had {len(selection.ids)} ids; view "
            f"has {len(trials_view)} rows). No rows written for run "
            f"{run.run_id!r}.",
            UserWarning,
            stacklevel=2,
        )
        return version

    if metric not in selected.columns:
        raise ValueError(
            f"compute_subject_iti_auc: trials view has no {metric!r} column. "
            f"This metric must be baked into the trials view by a prior "
            f"compute_*({metric!r}) call (e.g. compute_lose_switch for "
            f"'lose_switch') before compute_subject_iti_auc can read it. "
            f"Available columns: {sorted(selected.columns)[:30]}..."
        )

    # Math layer expects `iti` in milliseconds (its bin_edges are in ms).
    # Trials view holds `iti_s` in seconds (ADR-032). Convert here.
    #
    # Rounding to nearest integer ms is intentional: legacy CSV `iti` is
    # always integer ms, and the s→ms round-trip via float64 introduces
    # ~1e-10 noise at typical session timestamps (~1e6 ms scale). Without
    # this round, ~1 trial per ~1000 with iti exactly on a bin-edge
    # integer (e.g. 2101 ms) lands in the neighbouring bin vs legacy,
    # which silently shifts AUCs by ~0.001. The math layer was written
    # against integer-ms data; we preserve that invariant.
    selected["iti"] = np.round(selected["iti_s"] * 1000.0)

    # Filter to the requested condition before the math call. Math layer's
    # `conditions=[condition]` kwarg would do the same, but doing it here
    # makes the (animal_id, condition) intent explicit in the trace.
    cond_df = selected[selected["condition"] == condition].copy()
    if cond_df.empty:
        import warnings as _warnings
        _warnings.warn(
            f"compute_subject_iti_auc: no trials in selection have "
            f"condition={condition!r}. Check the selection scope and the "
            f"sessions.parquet condition column. No rows written for run "
            f"{run.run_id!r}.",
            UserWarning,
            stacklevel=2,
        )
        return version

    auc_df = _compute_subject_auc_math(
        cond_df,
        metric_col=metric,
        iti_params=iti_params,
        conditions=[condition],
        method=auc_method,
    )  # columns: ['animal_id', 'condition', 'auc']

    defined_mask = auc_df["auc"].notna()
    defined_animal_ids = auc_df.loc[defined_mask, "animal_id"].astype(str).tolist()
    defined_values = [float(v) for v in auc_df.loc[defined_mask, "auc"].tolist()]

    if not defined_animal_ids:
        return version

    from .selection import Selection  # local import to avoid module cycle

    sub_selection = Selection(
        kind="animal",
        ids=np.array(defined_animal_ids),
        label=f"{selection.label}_subject_iti_auc_{metric}_{condition}_defined",
        _dataset=ds,
    )

    return run.write_features(
        sub_selection,
        "subject_iti_auc",
        defined_values,
        feature_class="derived",
        version=version,
    )


# ---------------------------------------------------------------------------
# Per-animal ITI-mediated treatment-effect decomposition — second slice of
# B1-through-ARGUS. Closes B1's frozen `mediation_subject_data.parquet`.
#
# SPEC NOTES
# ----------
# The canonical home for this analysis per the spec is Stage 11 / Phase 10
# (MIGRATION_PLAN_v0.35.md lines 246-266: "Modeling and artifact layer",
# initial modeling targets include "lose-shift residualized for ITI"; see
# also CODE_EXAMPLES_v0.35.md §14 — `ResidualModelSpec` +
# `ds.fit_residual_model`). Phase 10 is currently DEFERRED per ADR-007.
# This Phase-7 form bakes the four-column legacy `subject_data` table from
# `mp_analysis.iti_analysis._comparison.iti_mediated_effect` as registered
# EntityFeatures, using the canonical `feature_class='model'` vocabulary
# (DATA_ARCHITECTURE:489, FUNCTIONS_AND_OBJECTS_SPEC:223) for the predicted
# slot. When Phase 10 lifts, the eventual canonical form is a single
# `ResidualModelSpec(fit_scope='global', score_scope='animal',
# output_feature='subject_iti_direct_effect_<metric>')` and this function
# becomes a deprecation candidate.
# ---------------------------------------------------------------------------


SUBJECT_ITI_OBSERVED_REGISTRY_RECORD = FeatureRecord(
    feature_name="subject_iti_observed",
    entity_kind="animal",
    public_alias_kind=None,
    feature_class="derived",
    dtype="float",
    units=None,
    description=(
        "Per-animal observed mean of a behavioral metric within a given "
        "condition (e.g. mean lose_switch on saline trials). This is the "
        "'observed' slot of mp_analysis.iti_analysis._comparison."
        "iti_mediated_effect — math-layer column names are 'baseline_observed'"
        " and 'treatment_observed' (one per condition). Both collapse into "
        "this one feature_name; the condition is baked into feature_version "
        "as 'v1+m:{metric}+cond:{condition}', the same shape used by "
        "subject_iti_auc, so coexisting bakes for different (metric, "
        "condition) cells do not overwrite. feature_class='derived' because "
        "the per-animal mean is a reduction, not a model output. Naming "
        "per ADR-031 (math-layer names win): the 'observed' stem is the "
        "math layer's own word."
    ),
    default_view="default_view_v1",
    requires_run_record=False,
    active=True,
)


SUBJECT_ITI_PREDICTED_REGISTRY_RECORD = FeatureRecord(
    feature_name="subject_iti_predicted",
    entity_kind="animal",
    public_alias_kind=None,
    feature_class="model",
    dtype="float",
    units=None,
    description=(
        "Per-animal model-predicted mean of a behavioral metric on the "
        "treatment condition, computed by fitting an ITI-binned polynomial "
        "regression on the baseline condition's trials (pooled across "
        "animals) and evaluating the fit at the per-animal treatment-"
        "condition ITIs. Math layer: mp_analysis.iti_analysis._comparison."
        "iti_mediated_effect, column 'treatment_predicted'. "
        "feature_class='model' (DATA_ARCHITECTURE:489 controlled vocabulary, "
        "FUNCTIONS_AND_OBJECTS_SPEC:223 — first feature in the codebase to "
        "use this class) because the value comes from a fitted regression. "
        "feature_version encodes the full triple "
        "'v1+m:{metric}+base:{baseline_condition}+treat:{treatment_condition}'"
        " because the predicted value depends on both. Canonical long-term "
        "home is Stage-11 ResidualModelSpec (MIGRATION_PLAN line 246-266); "
        "this Phase-7 form bakes the legacy four-column table per ADR-007's "
        "deferral of Phase 10."
    ),
    default_view="default_view_v1",
    requires_run_record=False,
    active=True,
)


SUBJECT_ITI_DIRECT_EFFECT_REGISTRY_RECORD = FeatureRecord(
    feature_name="subject_iti_direct_effect",
    entity_kind="animal",
    public_alias_kind=None,
    feature_class="derived",
    dtype="float",
    units=None,
    description=(
        "Per-animal direct (non-ITI-mediated) treatment effect: the "
        "residual treatment_observed - treatment_predicted. Math layer: "
        "mp_analysis.iti_analysis._comparison.iti_mediated_effect, column "
        "'direct_effect'. feature_class='derived' (not 'model') because "
        "it is an algebraic transform of an observed mean and a model "
        "output — per AI_DESIGN_CONTEXT:123 ('treat modeled features as "
        "observed measurements'), the upstream model output is consumed "
        "as data and the residual is a downstream reduction. "
        "feature_version encodes the full triple "
        "'v1+m:{metric}+base:{baseline_condition}+treat:{treatment_condition}'"
        " because the residual depends on both conditions through the "
        "predicted slot."
    ),
    default_view="default_view_v1",
    requires_run_record=False,
    active=True,
)


def _flatten_paired_ttest_to_df(ttest_dict: dict) -> pd.DataFrame:
    """Flatten an :func:`mp_analysis.stats.paired_ttest` dict into a 1-row DataFrame.

    The math layer returns ``ci_95`` as a tuple; parquet has no native
    tuple dtype, so we split it into ``ci_95_low`` / ``ci_95_high``.
    """
    ci_lo, ci_hi = ttest_dict["ci_95"]
    return pd.DataFrame(
        [
            {
                "t_stat":     float(ttest_dict["t_stat"]),
                "p_value":    float(ttest_dict["p_value"]),
                "n":          int(ttest_dict["n"]),
                "mean_diff":  float(ttest_dict["mean_diff"]),
                "sem_diff":   float(ttest_dict["sem_diff"]),
                "ci_95_low":  float(ci_lo),
                "ci_95_high": float(ci_hi),
            }
        ]
    )


def _flatten_one_sample_ttest_to_df(ttest_dict: dict) -> pd.DataFrame:
    """Flatten an :func:`mp_analysis.stats.one_sample_ttest` dict into a 1-row DataFrame."""
    ci_lo, ci_hi = ttest_dict["ci_95"]
    return pd.DataFrame(
        [
            {
                "t_stat":     float(ttest_dict["t_stat"]),
                "p_value":    float(ttest_dict["p_value"]),
                "n":          int(ttest_dict["n"]),
                "mean":       float(ttest_dict["mean"]),
                "sem":        float(ttest_dict["sem"]),
                "ci_95_low":  float(ci_lo),
                "ci_95_high": float(ci_hi),
            }
        ]
    )


def compute_subject_iti_mediation(
    ds: "Dataset",
    selection: "Selection",
    *,
    run: "AnalysisRunHandle",
    metric: str,
    baseline_condition: str,
    treatment_condition: str,
    iti_params: dict,
    version: Optional[str] = None,
) -> dict[str, "str | Path | None"]:
    """Per-animal ITI-mediated treatment-effect decomposition.

    Second slice of the B1-through-ARGUS acceptance gate ([ROADMAP §5 line
    311](docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md)). Closes B1's frozen
    ``mediation_subject_data.parquet`` by re-expressing its four columns
    (``baseline_observed``, ``treatment_observed``, ``treatment_predicted``,
    ``direct_effect``) as three registered EntityFeatures.

    Math delegates to
    :func:`mp_analysis.iti_analysis._comparison.iti_mediated_effect` — no
    math rewrite (argus-migration.md hard rule #1).

    Per-feature row semantics:

    +----------------------------------+-----------------+-------------------+
    | feature_name                     | feature_class   | value per animal  |
    +==================================+=================+===================+
    | ``subject_iti_observed``         | ``derived``     | mean of           |
    | (2 versions per call)            |                 | df[metric] for    |
    |                                  |                 | (animal,          |
    |                                  |                 | condition)        |
    +----------------------------------+-----------------+-------------------+
    | ``subject_iti_predicted``        | ``model``       | baseline-fitted   |
    | (1 version per call)             |                 | regression        |
    |                                  |                 | evaluated at      |
    |                                  |                 | treatment ITIs,   |
    |                                  |                 | meaned per animal |
    +----------------------------------+-----------------+-------------------+
    | ``subject_iti_direct_effect``    | ``derived``     | treatment_observed|
    | (1 version per call)             |                 | - predicted       |
    +----------------------------------+-----------------+-------------------+

    Selection contract
    ------------------
    ``selection.kind == 'trial'``. The trials view is read with
    ``flag_policy=selection.flag_policy`` so the post-policy ``iti_s``
    recompute (Q-iti-2 ruling, ADR-032) reaches this path. The
    prerequisite metric column (e.g. ``lose_switch``) must already be
    baked into the trials view — same precondition as
    :func:`compute_subject_iti_auc`.

    Parameters
    ----------
    ds
        Dataset whose trials view we read.
    selection
        Trial :class:`~argus.selection.Selection`. ``kind == 'trial'``
        required. Reduces over the trials in the selection to one row
        per animal per (feature_name, feature_version) slot.
    run
        Open :class:`~argus.runs.AnalysisRunHandle`. Required for the
        ``subject_iti_predicted`` write because ``feature_class='model'``
        is rejected on a finalized run (SPEC §6 #9).
    metric
        Behavioral metric column on the trials view (e.g.
        ``"lose_switch"``, ``"win_stay"``). Must be present as a column.
    baseline_condition
        Condition label whose trials parameterize the baseline ITI
        regression and whose per-animal mean fills the
        ``subject_iti_observed`` rows under
        ``v1+m:{metric}+cond:{baseline_condition}``.
    treatment_condition
        Condition label whose per-animal ITIs feed the baseline
        regression for the predicted slot and whose per-animal mean
        fills the ``subject_iti_observed`` rows under
        ``v1+m:{metric}+cond:{treatment_condition}``.
    iti_params
        Same shape that
        ``mp_analysis.catalog.get_analysis_defaults(catalog)["iti"][metric]``
        returns: ``bin_start_ms``, ``bin_step_ms``, ``bin_end_ms``,
        ``poly_order``, ``min_trials_per_bin``, ``regression_max_time_ms``.
    version
        Optional override of the four resolved feature_version strings.
        When provided, it replaces the prefix; the per-slot suffixes
        (``+cond:...`` / ``+base:...+treat:...``) are still appended.
        Default ``None`` resolves to ``"v1"`` as the prefix.

    Returns
    -------
    dict[str, str]
        Maps the four written slots to their resolved feature_version
        strings::

            {
                "subject_iti_observed_baseline":  "v1+m:{metric}+cond:{baseline_condition}",
                "subject_iti_observed_treatment": "v1+m:{metric}+cond:{treatment_condition}",
                "subject_iti_predicted":          "v1+m:{metric}+base:{baseline_condition}+treat:{treatment_condition}",
                "subject_iti_direct_effect":      "v1+m:{metric}+base:{baseline_condition}+treat:{treatment_condition}",
            }

        Note that ``subject_iti_observed_baseline`` and
        ``subject_iti_observed_treatment`` map to the same
        *feature_name* (``"subject_iti_observed"``) — the slot keys
        differ to disambiguate the two versions within the return
        value.

    Notes
    -----
    Animals whose math-layer row has a NaN value in a given slot get
    **no row written** for that slot; :meth:`argus.dataset.Dataset.features`
    returns NaN for those entries — same convention as
    :func:`compute_subject_iti_auc` / :func:`compute_win_stay`.

    The math layer's ``iti_mediated_effect`` also returns three pooled
    t-test dicts (``observed_ttest``, ``predicted_ttest``,
    ``direct_effect_ttest``). Those are pooled statistics, not per-animal
    scalars, and don't fit the EntityFeature shape — they belong with
    the pooled regression slice that follows in B1 (will be addressed
    when ``condition_iti_binned`` + ``condition_iti_regression`` are
    ported).
    """
    if selection.kind != "trial":
        raise ValueError(
            f"compute_subject_iti_mediation requires kind='trial'; got "
            f"{selection.kind!r}."
        )
    if not isinstance(metric, str) or not metric:
        raise TypeError(
            "compute_subject_iti_mediation: 'metric' must be a non-empty str."
        )
    if not isinstance(baseline_condition, str) or not baseline_condition:
        raise TypeError(
            "compute_subject_iti_mediation: 'baseline_condition' must be a "
            "non-empty str."
        )
    if not isinstance(treatment_condition, str) or not treatment_condition:
        raise TypeError(
            "compute_subject_iti_mediation: 'treatment_condition' must be a "
            "non-empty str."
        )
    if baseline_condition == treatment_condition:
        raise ValueError(
            f"compute_subject_iti_mediation: baseline_condition and "
            f"treatment_condition must differ; both were "
            f"{baseline_condition!r}. A self-vs-self comparison has no "
            f"meaningful 'direct effect'."
        )

    prefix = version if version is not None else "v1"
    v_obs_baseline = f"{prefix}+m:{metric}+cond:{baseline_condition}"
    v_obs_treatment = f"{prefix}+m:{metric}+cond:{treatment_condition}"
    v_paired = (
        f"{prefix}+m:{metric}+base:{baseline_condition}+treat:{treatment_condition}"
    )

    from mp_analysis.iti_analysis._comparison import (
        iti_mediated_effect as _iti_mediated_effect_math,
    )

    register_feature(SUBJECT_ITI_OBSERVED_REGISTRY_RECORD)
    register_feature(SUBJECT_ITI_PREDICTED_REGISTRY_RECORD)
    register_feature(SUBJECT_ITI_DIRECT_EFFECT_REGISTRY_RECORD)

    # Read with the selection's flag_policy so iti_s reflects the post-policy
    # "skip flagged trials" recompute (Q-iti-2 ruling). The selection's ids
    # were built under the same policy.
    trials_view = ds.view(
        "trials", assert_fresh=False, flag_policy=selection.flag_policy
    )
    selected = trials_view[trials_view["trial_id"].isin(selection.ids)].copy()
    if selected.empty:
        import warnings as _warnings
        _warnings.warn(
            f"compute_subject_iti_mediation: no trial_ids in the selection "
            f"match the trials view (selection had {len(selection.ids)} ids; "
            f"view has {len(trials_view)} rows). No rows written for run "
            f"{run.run_id!r}.",
            UserWarning,
            stacklevel=2,
        )
        return {
            "subject_iti_observed_baseline": v_obs_baseline,
            "subject_iti_observed_treatment": v_obs_treatment,
            "subject_iti_predicted": v_paired,
            "subject_iti_direct_effect": v_paired,
            "observed_ttest_path": None,
            "direct_effect_ttest_path": None,
        }

    if metric not in selected.columns:
        raise ValueError(
            f"compute_subject_iti_mediation: trials view has no {metric!r} "
            f"column. This metric must be baked into the trials view by a "
            f"prior compute_*({metric!r}) call (e.g. compute_lose_switch "
            f"for 'lose_switch') before compute_subject_iti_mediation can "
            f"read it. Available columns: {sorted(selected.columns)[:30]}..."
        )

    present_conditions = set(selected["condition"].dropna().unique())
    if baseline_condition not in present_conditions:
        import warnings as _warnings
        _warnings.warn(
            f"compute_subject_iti_mediation: baseline_condition="
            f"{baseline_condition!r} not present in the selection's "
            f"conditions {sorted(present_conditions)!r}. No rows written "
            f"for run {run.run_id!r}.",
            UserWarning,
            stacklevel=2,
        )
        return {
            "subject_iti_observed_baseline": v_obs_baseline,
            "subject_iti_observed_treatment": v_obs_treatment,
            "subject_iti_predicted": v_paired,
            "subject_iti_direct_effect": v_paired,
            "observed_ttest_path": None,
            "direct_effect_ttest_path": None,
        }
    if treatment_condition not in present_conditions:
        import warnings as _warnings
        _warnings.warn(
            f"compute_subject_iti_mediation: treatment_condition="
            f"{treatment_condition!r} not present in the selection's "
            f"conditions {sorted(present_conditions)!r}. No rows written "
            f"for run {run.run_id!r}.",
            UserWarning,
            stacklevel=2,
        )
        return {
            "subject_iti_observed_baseline": v_obs_baseline,
            "subject_iti_observed_treatment": v_obs_treatment,
            "subject_iti_predicted": v_paired,
            "subject_iti_direct_effect": v_paired,
            "observed_ttest_path": None,
            "direct_effect_ttest_path": None,
        }

    # Math layer expects `iti` in milliseconds; trials view holds `iti_s`
    # in seconds (ADR-032). Round to nearest integer ms — same rationale
    # as compute_subject_iti_auc:1296-1306 (legacy CSV iti is integer ms;
    # the s→ms float round-trip introduces ~1e-10 noise that can shift
    # ~1 trial per ~1000 across a bin edge).
    selected["iti"] = np.round(selected["iti_s"] * 1000.0)

    math_result = _iti_mediated_effect_math(
        selected,
        metric_col=metric,
        iti_params=iti_params,
        baseline_condition=baseline_condition,
        treatment_condition=treatment_condition,
    )
    subject_data: pd.DataFrame = math_result["subject_data"]

    from .selection import Selection  # local import to avoid module cycle

    def _write_slot(
        column: str,
        feature_name: str,
        feature_version: str,
        feature_class: str,
        slot_label: str,
    ) -> None:
        """Write one slot of subject_data as an EntityFeature partition.

        NaN values in *column* are filtered out; the resulting Selection
        only contains animals whose value for this slot is defined.
        """
        defined_mask = subject_data[column].notna()
        defined_animal_ids = (
            subject_data.loc[defined_mask, "animal_id"].astype(str).tolist()
        )
        defined_values = [
            float(v) for v in subject_data.loc[defined_mask, column].tolist()
        ]
        if not defined_animal_ids:
            return
        sub_selection = Selection(
            kind="animal",
            ids=np.array(defined_animal_ids),
            label=f"{selection.label}_{feature_name}_{slot_label}_defined",
            _dataset=ds,
        )
        run.write_features(
            sub_selection,
            feature_name,
            defined_values,
            feature_class=feature_class,
            version=feature_version,
        )

    _write_slot(
        column="baseline_observed",
        feature_name="subject_iti_observed",
        feature_version=v_obs_baseline,
        feature_class="derived",
        slot_label=f"cond_{baseline_condition}",
    )
    _write_slot(
        column="treatment_observed",
        feature_name="subject_iti_observed",
        feature_version=v_obs_treatment,
        feature_class="derived",
        slot_label=f"cond_{treatment_condition}",
    )
    _write_slot(
        column="treatment_predicted",
        feature_name="subject_iti_predicted",
        feature_version=v_paired,
        feature_class="model",
        slot_label=f"base_{baseline_condition}_treat_{treatment_condition}",
    )
    _write_slot(
        column="direct_effect",
        feature_name="subject_iti_direct_effect",
        feature_version=v_paired,
        feature_class="derived",
        slot_label=f"base_{baseline_condition}_treat_{treatment_condition}",
    )

    # Phase 7 (β) closeout, ROADMAP line 317 — also persist the two cohort
    # t-tests that iti_mediated_effect returned, via the placeholder
    # mechanism shipped 2026-05-23 (save_table). These are 1-row tables
    # because the t-tests are cohort-level scalars, not per-entity values.
    # Phase 10 will lift them to analysis_artifacts.parquet rows.
    observed_ttest_rel = (
        f"mediation_observed_ttest__{metric}"
        f"__{baseline_condition}_to_{treatment_condition}.parquet"
    )
    direct_effect_ttest_rel = (
        f"mediation_direct_effect_ttest__{metric}"
        f"__{baseline_condition}_to_{treatment_condition}.parquet"
    )
    _common_ttest_params = {
        "metric": metric,
        "baseline_condition": baseline_condition,
        "treatment_condition": treatment_condition,
        "iti_params": dict(iti_params),
    }
    observed_ttest_path = run.save_table(
        observed_ttest_rel,
        _flatten_paired_ttest_to_df(math_result["observed_ttest"]),
        function_id="compute_subject_iti_mediation",
        parameters={**_common_ttest_params, "ttest_kind": "observed_paired"},
    )
    direct_effect_ttest_path = run.save_table(
        direct_effect_ttest_rel,
        _flatten_one_sample_ttest_to_df(math_result["direct_effect_ttest"]),
        function_id="compute_subject_iti_mediation",
        parameters={**_common_ttest_params, "ttest_kind": "direct_effect_one_sample"},
    )

    return {
        "subject_iti_observed_baseline": v_obs_baseline,
        "subject_iti_observed_treatment": v_obs_treatment,
        "subject_iti_predicted": v_paired,
        "subject_iti_direct_effect": v_paired,
        "observed_ttest_path": observed_ttest_path,
        "direct_effect_ttest_path": direct_effect_ttest_path,
    }


# ---------------------------------------------------------------------------
# Per-animal percent change in ITI-curve AUC — third slice of B1-through-ARGUS.
# Closes B1's frozen `pct_change.parquet` (1 row for P3318).
# ---------------------------------------------------------------------------


SUBJECT_ITI_AUC_PCT_CHANGE_REGISTRY_RECORD = FeatureRecord(
    feature_name="subject_iti_auc_pct_change",
    entity_kind="animal",
    public_alias_kind=None,
    feature_class="derived",
    dtype="float",
    units="percent",
    description=(
        "Per-animal percent change in ITI-curve AUC between two "
        "conditions: (treatment_auc - baseline_auc) / baseline_auc * 100. "
        "Math layer: mp_analysis.iti_analysis._comparison."
        "auc_comparison (hard rule #1 — no rewrite). Only animals "
        "whose subject_auc is defined in BOTH conditions get a row; "
        "math layer's .dropna(subset=[baseline, treatment]) filter "
        "(_comparison.py:210) is preserved bit-for-bit. "
        "feature_class='derived' because pct_change is an algebraic "
        "transform of two subject_iti_auc values, themselves 'derived'. "
        "feature_version encodes 'v1+m:{metric}+base:{baseline_condition}"
        "+treat:{treatment_condition}' (depends on both conditions). "
        "units='percent' because the math layer multiplies by 100. The "
        "pooled t-test that auc_comparison also returns is NOT "
        "persisted here — it's a pooled scalar (not per-animal) and "
        "doesn't fit the EntityFeature shape; it belongs with "
        "condition_iti_regression in Phase 10's analysis_artifacts."
    ),
    default_view="default_view_v1",
    requires_run_record=False,
    active=True,
)


def compute_subject_iti_auc_pct_change(
    ds: "Dataset",
    selection: "Selection",
    *,
    run: "AnalysisRunHandle",
    metric: str,
    baseline_condition: str,
    treatment_condition: str,
    iti_params: dict,
    auc_method: str = "trapz",
    version: Optional[str] = None,
) -> str:
    """Per-animal percent change in ITI-curve AUC across two conditions.

    Third slice of the B1-through-ARGUS acceptance gate ([ROADMAP §5 line
    311](docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md)). Closes B1's frozen ``pct_change.parquet``.
    Math delegates to
    :func:`mp_analysis.iti_analysis._comparison.auc_comparison`
    (argus-migration.md hard rule #1 — no math rewrite).

    Per-animal value: ``(treatment_auc - baseline_auc) / baseline_auc * 100``.
    Only animals defined in *both* conditions get a row written; this
    mirrors the math layer's
    ``valid = wide.dropna(subset=[baseline_condition, treatment_condition])``
    filter ([src/mp_analysis/iti_analysis/_comparison.py:210](src/mp_analysis/iti_analysis/_comparison.py#L210)).

    Parameters
    ----------
    ds
        Dataset whose trials view we read.
    selection
        Trial :class:`~argus.selection.Selection`. ``kind == 'trial'``.
    run
        Open :class:`~argus.runs.AnalysisRunHandle`.
    metric
        Behavioral metric column on the trials view (e.g. ``"lose_switch"``).
        Must be present as a column.
    baseline_condition, treatment_condition
        Condition labels. ``pct_change`` is computed as treatment relative
        to baseline. Must differ.
    iti_params
        ITI analysis parameters dict — same shape that
        ``mp_analysis.catalog.get_analysis_defaults(catalog)["iti"][metric]``
        returns.
    auc_method
        Integration method, ``"trapz"`` (default) or ``"sum"``. Forwarded
        to :func:`mp_analysis.iti_analysis._comparison.compute_subject_auc`
        through the math layer.
    version
        Override the persisted ``feature_version`` string. Default
        resolves to
        ``f"v1+m:{metric}+base:{baseline_condition}+treat:{treatment_condition}"``.

    Returns
    -------
    str
        The resolved ``feature_version`` written.
    """
    if selection.kind != "trial":
        raise ValueError(
            f"compute_subject_iti_auc_pct_change requires kind='trial'; "
            f"got {selection.kind!r}."
        )
    if auc_method not in _VALID_AUC_METHODS:
        raise ValueError(
            f"compute_subject_iti_auc_pct_change auc_method={auc_method!r} "
            f"not in {sorted(_VALID_AUC_METHODS)}. Mirrors "
            f"mp_analysis.iti_analysis._comparison.compute_auc method set."
        )
    if not isinstance(metric, str) or not metric:
        raise TypeError(
            "compute_subject_iti_auc_pct_change: 'metric' must be a "
            "non-empty str."
        )
    if not isinstance(baseline_condition, str) or not baseline_condition:
        raise TypeError(
            "compute_subject_iti_auc_pct_change: 'baseline_condition' "
            "must be a non-empty str."
        )
    if not isinstance(treatment_condition, str) or not treatment_condition:
        raise TypeError(
            "compute_subject_iti_auc_pct_change: 'treatment_condition' "
            "must be a non-empty str."
        )
    if baseline_condition == treatment_condition:
        raise ValueError(
            f"compute_subject_iti_auc_pct_change: baseline_condition and "
            f"treatment_condition must differ; both were "
            f"{baseline_condition!r}. A self-vs-self comparison always "
            f"yields 0%."
        )
    if version is None:
        version = (
            f"v1+m:{metric}+base:{baseline_condition}+treat:{treatment_condition}"
        )

    from mp_analysis.iti_analysis._comparison import (
        auc_comparison as _auc_comparison_math,
    )

    register_feature(SUBJECT_ITI_AUC_PCT_CHANGE_REGISTRY_RECORD)

    # Read with the selection's flag_policy so iti_s reflects the post-policy
    # recompute (Q-iti-2 ruling).
    trials_view = ds.view(
        "trials", assert_fresh=False, flag_policy=selection.flag_policy
    )
    selected = trials_view[trials_view["trial_id"].isin(selection.ids)].copy()
    if selected.empty:
        import warnings as _warnings
        _warnings.warn(
            f"compute_subject_iti_auc_pct_change: no trial_ids in the "
            f"selection match the trials view (selection had "
            f"{len(selection.ids)} ids; view has {len(trials_view)} rows). "
            f"No rows written for run {run.run_id!r}.",
            UserWarning,
            stacklevel=2,
        )
        return version

    if metric not in selected.columns:
        raise ValueError(
            f"compute_subject_iti_auc_pct_change: trials view has no "
            f"{metric!r} column. Bake it via a prior compute_*({metric!r}) "
            f"call (e.g. compute_lose_switch for 'lose_switch') first. "
            f"Available columns: {sorted(selected.columns)[:30]}..."
        )

    # Math layer expects integer-ms iti; trials view holds iti_s in seconds.
    # See compute_subject_iti_auc:1296-1306 for the rounding rationale.
    selected["iti"] = np.round(selected["iti_s"] * 1000.0)

    math_result = _auc_comparison_math(
        selected,
        metric_col=metric,
        iti_params=iti_params,
        baseline_condition=baseline_condition,
        treatment_condition=treatment_condition,
        method=auc_method,
    )
    pct_series: pd.Series = math_result["pct_change"]

    # The math layer returns pct_change indexed by animal_id, only for
    # animals defined in BOTH conditions. NaN values can still appear if
    # base_auc == 0 (divide-by-zero). Filter to finite values only.
    defined_mask = pct_series.notna()
    defined_animal_ids = [str(a) for a in pct_series.index[defined_mask]]
    defined_values = [float(v) for v in pct_series[defined_mask].tolist()]

    if not defined_animal_ids:
        return version

    from .selection import Selection  # local import to avoid module cycle

    sub_selection = Selection(
        kind="animal",
        ids=np.array(defined_animal_ids),
        label=(
            f"{selection.label}_subject_iti_auc_pct_change_"
            f"{metric}_{baseline_condition}_to_{treatment_condition}_defined"
        ),
        _dataset=ds,
    )

    return run.write_features(
        sub_selection,
        "subject_iti_auc_pct_change",
        defined_values,
        feature_class="derived",
        version=version,
    )


# ---------------------------------------------------------------------------
# Per-condition ITI-binned summary table — fourth slice of B1-through-ARGUS.
# Closes B1's frozen ``condition_iti_binned.parquet`` (22 rows × 8 cols).
#
# SPEC NOTES
# ----------
# This is a **placeholder mechanism** per ROADMAP §5 Phase 7 line 316:
# "Port the ITI-binning machinery (`make_iti_bins`, `iti_binned_summary`,
# `iti_regression`) — fits become `EntityFeature` rows for per-subject
# coefficients + an `AnalysisArtifact` placeholder for the binned table
# (full artifact support comes in Phase 10)."
#
# The output is per-(condition, bin_idx) — it cannot fit EntityFeature's
# scalar-per-entity shape (condition is canonically a grouping concept,
# not an entity_kind; DATA_ARCHITECTURE:487 + FUNCTIONS_AND_OBJECTS_SPEC:312).
# So the binned table is persisted via ``run.save_table(...)`` into
# ``data/draft_artifacts/<run_id>/<rel_path>`` with manifest tracking.
# Phase 10 will retrofit these placeholders into canonical
# ``analysis_artifacts.parquet`` rows with ``parent_artifact_ids`` and
# ``source_function_id`` resolved from the MANIFEST.json.
# ---------------------------------------------------------------------------


def compute_condition_iti_binned(
    ds: "Dataset",
    selection: "Selection",
    *,
    run: "AnalysisRunHandle",
    metric: str,
    condition: str,
    iti_params: dict,
    rel_path: Optional[str] = None,
):
    """Compute per-(condition, bin_idx) ITI-binned summary for one condition.

    Fourth slice of the B1-through-ARGUS acceptance gate ([ROADMAP §5 line
    316](docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md)). Math delegates to
    :func:`mp_analysis.iti_analysis._binning.iti_binned_summary` and
    :func:`mp_analysis.iti_analysis._binning.make_iti_bins` — no math
    rewrite (argus-migration.md hard rule #1).

    Pre-requisite: the trials view must already have a baked column named
    *metric* (e.g. ``lose_switch`` baked by :func:`compute_lose_switch`).

    Parameters
    ----------
    ds
        Dataset whose trials view we read.
    selection
        Trial :class:`~argus.selection.Selection`. ``kind == 'trial'``.
    run
        Open :class:`~argus.runs.AnalysisRunHandle`. The output is persisted
        via :meth:`~argus.runs.AnalysisRunHandle.save_table` (Phase 7
        placeholder; Phase 10 retrofits to ``analysis_artifacts.parquet``).
    metric
        Behavioral metric column on the trials view (e.g. ``"lose_switch"``).
    condition
        Condition label (e.g. ``"none"``, ``"clon"``). Trials are filtered
        to ``df["condition"] == condition`` before binning.
    iti_params
        ITI parameters dict — same shape that
        ``mp_analysis.catalog.get_analysis_defaults(catalog)["iti"][metric]``
        returns. Reads ``bin_start_ms``, ``bin_step_ms``, ``bin_end_ms``,
        ``min_trials_per_bin``.
    rel_path
        Override the persisted relative path. Default
        ``f"condition_iti_binned__{metric}__{condition}.parquet"``.

    Returns
    -------
    pathlib.Path
        Absolute path of the written Parquet file.
    """
    if selection.kind != "trial":
        raise ValueError(
            f"compute_condition_iti_binned requires kind='trial'; got "
            f"{selection.kind!r}."
        )
    if not isinstance(metric, str) or not metric:
        raise TypeError(
            "compute_condition_iti_binned: 'metric' must be a non-empty str."
        )
    if not isinstance(condition, str) or not condition:
        raise TypeError(
            "compute_condition_iti_binned: 'condition' must be a non-empty str."
        )
    for key in ("bin_start_ms", "bin_step_ms", "bin_end_ms", "min_trials_per_bin"):
        if key not in iti_params:
            raise KeyError(
                f"compute_condition_iti_binned: iti_params missing required "
                f"key {key!r}. Required: bin_start_ms, bin_step_ms, "
                f"bin_end_ms, min_trials_per_bin."
            )

    if rel_path is None:
        rel_path = f"condition_iti_binned__{metric}__{condition}.parquet"

    from mp_analysis.iti_analysis._binning import (
        iti_binned_summary as _iti_binned_summary_math,
        make_iti_bins as _make_iti_bins_math,
    )

    # Read with the selection's flag_policy so iti_s reflects the post-policy
    # recompute (Q-iti-2 ruling; same convention as compute_subject_iti_auc).
    trials_view = ds.view(
        "trials", assert_fresh=False, flag_policy=selection.flag_policy
    )
    selected = trials_view[trials_view["trial_id"].isin(selection.ids)].copy()
    if selected.empty:
        import warnings as _warnings
        _warnings.warn(
            f"compute_condition_iti_binned: no trial_ids in the selection "
            f"match the trials view (selection had {len(selection.ids)} "
            f"ids; view has {len(trials_view)} rows). Empty placeholder "
            f"table written for run {run.run_id!r}.",
            UserWarning,
            stacklevel=2,
        )
        empty_df = pd.DataFrame(
            {
                "condition": pd.Series([], dtype="object"),
                "bin_idx": pd.Series([], dtype="int64"),
                "right_edge_ms": pd.Series([], dtype="float64"),
                "x": pd.Series([], dtype="float64"),
                "mean": pd.Series([], dtype="float64"),
                "sem": pd.Series([], dtype="float64"),
                "count": pd.Series([], dtype="int64"),
                "n_total": pd.Series([], dtype="int64"),
            }
        )
        return run.save_table(
            rel_path,
            empty_df,
            function_id="compute_condition_iti_binned",
            parameters={
                "metric": metric,
                "condition": condition,
                "iti_params": dict(iti_params),
            },
        )

    if metric not in selected.columns:
        raise ValueError(
            f"compute_condition_iti_binned: trials view has no {metric!r} "
            f"column. Bake it via a prior compute_*({metric!r}) call (e.g. "
            f"compute_lose_switch for 'lose_switch') first. Available "
            f"columns: {sorted(selected.columns)[:30]}..."
        )

    # Math layer expects integer-ms iti; trials view holds iti_s in seconds.
    selected["iti"] = np.round(selected["iti_s"] * 1000.0)

    cond_df = selected[selected["condition"] == condition].copy()
    if cond_df.empty:
        import warnings as _warnings
        _warnings.warn(
            f"compute_condition_iti_binned: no trials in selection have "
            f"condition={condition!r}. Empty placeholder table written for "
            f"run {run.run_id!r}.",
            UserWarning,
            stacklevel=2,
        )

    bin_edges = _make_iti_bins_math(
        float(iti_params["bin_start_ms"]),
        float(iti_params["bin_step_ms"]),
        float(iti_params["bin_end_ms"]),
    )
    binned = _iti_binned_summary_math(
        cond_df,
        metric_col=metric,
        bin_edges=bin_edges,
        min_trials=int(iti_params["min_trials_per_bin"]),
        hierarchical=False,
    )
    # Insert the condition column at position 0 to match B1's frozen
    # baseline shape (condition, bin_idx, right_edge_ms, x, mean, sem,
    # count, n_total).
    binned.insert(0, "condition", condition)

    return run.save_table(
        rel_path,
        binned,
        function_id="compute_condition_iti_binned",
        parameters={
            "metric": metric,
            "condition": condition,
            "iti_params": dict(iti_params),
        },
    )


# ---------------------------------------------------------------------------
# Per-condition pooled ITI regression — fifth slice of B1-through-ARGUS.
# Closes B1's frozen ``condition_iti_regression.parquet`` (2 rows × 6 cols).
#
# SPEC NOTES
# ----------
# Same placeholder mechanism as compute_condition_iti_binned. The output
# is per-condition (one row per condition); each row carries the pooled
# (across-subject) linear fit coefficients of binned-mean vs log10(ITI).
# Math delegates to
# :func:`mp_analysis.iti_analysis._regression.iti_regression`.
# ---------------------------------------------------------------------------


def compute_condition_iti_regression(
    ds: "Dataset",
    selection: "Selection",
    *,
    run: "AnalysisRunHandle",
    metric: str,
    conditions: "list[str] | tuple[str, ...]",
    iti_params: dict,
    rel_path: Optional[str] = None,
):
    """Compute per-condition pooled ITI regression coefficients.

    Fifth slice of the B1-through-ARGUS acceptance gate ([ROADMAP §5 line
    316](docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md)). Math delegates to
    :func:`mp_analysis.iti_analysis._regression.iti_regression`.

    For each condition in *conditions*, runs the same binning as
    :func:`compute_condition_iti_binned` and then fits the regression
    described in :func:`~mp_analysis.iti_analysis._regression.iti_regression`.
    Produces a per-condition DataFrame matching B1's frozen schema
    ``(condition, slope, intercept, r2, r2_adj, n_bins)``.

    Parameters
    ----------
    ds
        Dataset whose trials view we read.
    selection
        Trial :class:`~argus.selection.Selection`. ``kind == 'trial'``.
    run
        Open :class:`~argus.runs.AnalysisRunHandle`.
    metric
        Behavioral metric column on the trials view.
    conditions
        Ordered sequence of condition labels (e.g. ``("none", "clon")``).
        Output row order matches this sequence.
    iti_params
        ITI parameters dict (see :func:`compute_condition_iti_binned`).
        Reads additional keys ``poly_order``, ``regression_max_time_ms``.
    rel_path
        Override the persisted relative path. Default
        ``f"condition_iti_regression__{metric}.parquet"``.

    Returns
    -------
    pathlib.Path
        Absolute path of the written Parquet file.
    """
    if selection.kind != "trial":
        raise ValueError(
            f"compute_condition_iti_regression requires kind='trial'; got "
            f"{selection.kind!r}."
        )
    if not isinstance(metric, str) or not metric:
        raise TypeError(
            "compute_condition_iti_regression: 'metric' must be a non-empty str."
        )
    if not isinstance(conditions, (list, tuple)) or not conditions:
        raise TypeError(
            "compute_condition_iti_regression: 'conditions' must be a "
            "non-empty list or tuple of condition labels."
        )
    for c in conditions:
        if not isinstance(c, str) or not c:
            raise TypeError(
                f"compute_condition_iti_regression: each entry in conditions "
                f"must be a non-empty str; got {c!r}."
            )
    for key in (
        "bin_start_ms", "bin_step_ms", "bin_end_ms",
        "min_trials_per_bin", "poly_order", "regression_max_time_ms",
    ):
        if key not in iti_params:
            raise KeyError(
                f"compute_condition_iti_regression: iti_params missing "
                f"required key {key!r}. Required: bin_start_ms, bin_step_ms, "
                f"bin_end_ms, min_trials_per_bin, poly_order, "
                f"regression_max_time_ms."
            )

    if rel_path is None:
        rel_path = f"condition_iti_regression__{metric}.parquet"

    from mp_analysis.iti_analysis._binning import (
        iti_binned_summary as _iti_binned_summary_math,
        make_iti_bins as _make_iti_bins_math,
    )
    from mp_analysis.iti_analysis._regression import (
        iti_regression as _iti_regression_math,
    )

    trials_view = ds.view(
        "trials", assert_fresh=False, flag_policy=selection.flag_policy
    )
    selected = trials_view[trials_view["trial_id"].isin(selection.ids)].copy()
    if selected.empty:
        import warnings as _warnings
        _warnings.warn(
            f"compute_condition_iti_regression: no trial_ids in the "
            f"selection match the trials view. Empty placeholder table "
            f"written for run {run.run_id!r}.",
            UserWarning,
            stacklevel=2,
        )
        empty_df = pd.DataFrame(
            {
                "condition": pd.Series([], dtype="object"),
                "slope": pd.Series([], dtype="float64"),
                "intercept": pd.Series([], dtype="float64"),
                "r2": pd.Series([], dtype="float64"),
                "r2_adj": pd.Series([], dtype="float64"),
                "n_bins": pd.Series([], dtype="int64"),
            }
        )
        return run.save_table(
            rel_path,
            empty_df,
            function_id="compute_condition_iti_regression",
            parameters={
                "metric": metric,
                "conditions": list(conditions),
                "iti_params": dict(iti_params),
            },
        )

    if metric not in selected.columns:
        raise ValueError(
            f"compute_condition_iti_regression: trials view has no "
            f"{metric!r} column. Bake it via a prior compute_*({metric!r}) "
            f"call first."
        )

    selected["iti"] = np.round(selected["iti_s"] * 1000.0)

    bin_edges = _make_iti_bins_math(
        float(iti_params["bin_start_ms"]),
        float(iti_params["bin_step_ms"]),
        float(iti_params["bin_end_ms"]),
    )
    min_trials = int(iti_params["min_trials_per_bin"])
    poly_order = int(iti_params["poly_order"])
    max_time_ms = float(iti_params["regression_max_time_ms"])
    # Match legacy run_iti_analysis (src/mp_analysis/iti_analysis/_regression.py:303):
    # poly_order > 0 → weighted fitnlm (w = n_total / 10^x), per Matlab
    # logITIvsParam_v2.m line 179. poly_order == 0 → unweighted OLS.
    weighted = poly_order > 0

    rows: list[dict] = []
    for cond in conditions:
        cond_df = selected[selected["condition"] == cond].copy()
        if cond_df.empty:
            rows.append(
                {
                    "condition": cond,
                    "slope": float("nan"),
                    "intercept": float("nan"),
                    "r2": float("nan"),
                    "r2_adj": float("nan"),
                    "n_bins": 0,
                }
            )
            continue
        binned = _iti_binned_summary_math(
            cond_df,
            metric_col=metric,
            bin_edges=bin_edges,
            min_trials=min_trials,
            hierarchical=False,
        )
        reg = _iti_regression_math(
            binned,
            poly_order=poly_order,
            max_time_ms=max_time_ms,
            weighted=weighted,
        )
        # iti_regression returns coef as [slope, intercept] for linear OLS
        # (poly_order=0) and [a_n, ..., a_1, a_0] for poly_order > 0. B1's
        # frozen schema has columns (slope, intercept) regardless of
        # poly_order — pick the highest-power term as slope and the
        # constant term as intercept, matching the legacy export shape.
        coef = reg["coef"]
        if len(coef) >= 2:
            slope = float(coef[0])      # highest-power term (linear coeff for order=1)
            intercept = float(coef[-1])  # constant term
        elif len(coef) == 1:
            slope = float("nan")
            intercept = float(coef[0])
        else:
            slope = float("nan")
            intercept = float("nan")
        rows.append(
            {
                "condition": cond,
                "slope": slope,
                "intercept": intercept,
                "r2": float(reg["r2"]),
                "r2_adj": float(reg["r2_adj"]),
                "n_bins": int(reg["n_bins"]),
            }
        )

    regression_df = pd.DataFrame(
        rows,
        columns=["condition", "slope", "intercept", "r2", "r2_adj", "n_bins"],
    )

    return run.save_table(
        rel_path,
        regression_df,
        function_id="compute_condition_iti_regression",
        parameters={
            "metric": metric,
            "conditions": list(conditions),
            "iti_params": dict(iti_params),
        },
    )
