"""Trials view — Phase 4 (B2 acceptance gate).

The trials view is the canonical "one row per trial" table for behavioural
analysis. It is *built* from canonical tables (``intervals``, ``events``,
``entity_relations``, ``intervals[block]``, ``sessions``, ``animals``,
``task_schemas``) and *resolved* against ``entity_flags`` at query time
through a named ``flag_policy``.

Pass 1 (this module) implements the in-memory builder: schema-driven event
pivot, identity joins, block columns, counters, and event-time arithmetic.
Pass 2 added ``view_manifest.parquet`` writeout and on-disk persistence;
Pass 3 wires ``Dataset.view('trials')`` and ``Dataset.assert_fresh('trials')``;
Pass 4 Stage A added the canonical ``house_light_on`` event role + bundled
``odor_port_off`` / ``tone_off`` roles; Pass 4 Stage B (this commit) wires
the derived ``reinforcement_time_s`` column and ``iti_s`` / ``log_iti_s``,
mirroring the legacy ``mp_analysis.io._derived._compute_iti`` formula
bit-for-bit per Aaron's 2026-05-21 ruling on Q-iti-1.

Canonical references
--------------------
- ``docs/dev/ARGUS_Design_v0.35_MD/FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` line 1071:
  ``build_trials_view(ds, task_schema, run)``
- ``docs/dev/ARGUS_Design_v0.35_MD/DATA_ARCHITECTURE_v0.35.md`` §"trials.parquet"
  lines 724-753: trials view structure (intervals where
  ``interval_type == 'trial'`` + schema-pivoted events + block columns
  + scalar trial features).
- ``argus.schemas.TrialsViewSchema`` lines 629-691: authoritative column
  list including downstream-useful augmentations.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from importlib import metadata as _ilm
from typing import TYPE_CHECKING, Any

import numpy as np
import pandas as pd

from argus.schemas import TrialsViewSchema, ViewManifestSchema

if TYPE_CHECKING:
    from argus.dataset import Dataset

__all__ = ["build_trials_view"]


# Source tables whose hashes go into the trials-view build_id and the
# view_manifest.source_table_hashes_json field. Order is sorted in the JSON
# payload so build_id is deterministic across runs.
_TRIALS_SOURCE_TABLES: tuple[str, ...] = (
    "intervals",
    "events",
    "entity_relations",
    "sessions",
    "animals",
    "interventions",
    "session_subjects",
    "task_schemas",
    # ADR-018 / Pass 7: trial_flags column is derived from entity_flags,
    # so the view is stale if entity_flags mutates.
    "entity_flags",
)

# Trials-view schema version — bump when TrialsViewSchema changes
# meaningfully (adds, removes, or reshapes a column).
_TRIALS_VIEW_SCHEMA_VERSION: str = "trials_view_v1"
_DEFAULT_FLAG_POLICY_ID: str = "default_view_v1"


# Final column order — identity → counters → time anchors → derived → outcome.
# Matches the conceptual grouping in TrialsViewSchema lines 660-687.
_OUTPUT_COLUMNS: list[str] = [
    "trial_id",
    "animal_id",
    "session_id",
    "group_id",
    "task_id",
    "condition",
    "trial_number_in_session",
    "trial_number_in_animal",
    "session_number_in_animal",
    "block_id",
    "block_number_in_session",
    "trial_number_in_block",
    "trials_since_block_start",
    "session_elapsed_time_s",
    "reinforcement_time_s",
    "iti_s",
    "log_iti_s",
    "np_delay_time_s",
    "reward_delay_time_s",
    "response_time_s",
    "reward_delivered",
    "choice",
    "sampled_both_wells",
    "trial_flags",
]


def build_trials_view(
    ds: "Dataset",
    task_schema: pd.DataFrame,
    run: Any = None,
) -> pd.DataFrame:
    """Build the trials view from canonical tables.

    Signature matches ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` line 1071:
    ``build_trials_view(ds, task_schema, run)``.

    Parameters
    ----------
    ds
        :class:`argus.dataset.Dataset` rooted at the directory containing
        the canonical ``tables/`` subdirectory.
    task_schema
        Task-schema rows (a DataFrame matching ``TaskSchemasSchema``).
        Typically the subset of ``task_schemas.parquet`` for a single
        ``task_id`` — rows where ``trial_interval_type == 'trial'`` drive
        the event-role pivot.
    run
        Provenance handle. Pass 1 does not use ``run`` (no disk writes;
        the in-memory builder is pure). Pass 2 will use ``run.run_id``
        when writing ``view_manifest.parquet``. Typed ``Any`` until
        Phase 6 lands ``AnalysisRunHandle``
        (``ANALYSIS_OPERATIONS_v0.35.md`` line 198) — the spec already
        pins that class's shape, so we wait for the real import rather
        than invent a stub Protocol.

    Returns
    -------
    pd.DataFrame
        The trials view — one row per canonical trial, *all* trials, no
        flag-based filtering. Validated against
        :class:`argus.schemas.TrialsViewSchema` before return. The
        ``flag_policy='default_view_v1'`` resolution happens at query
        time (Phase 5 ``Dataset.view`` loader); this builder emits the
        raw materialisation.

    Notes
    -----
    Pass 1 scope (this implementation):

    - Reads canonical tables via :meth:`Dataset.table` (never direct
      backend access).
    - Filters ``intervals`` to ``interval_type == 'trial'``; one output
      row per canonical trial.
    - Joins identity columns from ``sessions``, ``animals``,
      ``interventions``.
    - Pivots events per ``task_schema`` row using
      ``entity_relations[relation_type='child_of']``; emits one
      ``*_s`` column per ``event_role`` named per ``anchor_name``.
    - Joins ``block_id`` / ``block_number_in_session`` /
      ``trial_number_in_block`` / ``trials_since_block_start`` via
      ``entity_relations[relation_type='contains']``.
    - Computes ``session_elapsed_time_s``, ``np_delay_time_s``,
      ``reward_delay_time_s``, ``reward_delivered``, ``choice``,
      ``trial_number_in_animal``.

    Pass 4 Stage B (post-Q-iti-1):

    - ``reinforcement_time_s`` per trial = max of this trial's
      ``house_light_on_time_s`` and ``reward_time_s`` (with NaN/0 → -inf
      semantics, then -inf → NaN at the output boundary).
    - ``iti_s[k] = nose_poke_time_s[k] − reinforcement_time_s[k−1]``
      within session; first trial NaN; non-positive clamped to NaN.
    - ``log_iti_s = log10(iti_s)``.
    """
    intervals = ds.table("intervals")
    events = ds.table("events")
    relations = ds.table("entity_relations")
    sessions = ds.table("sessions")
    animals = ds.table("animals")
    interventions = ds.table("interventions")

    trials = (
        intervals.loc[intervals["interval_type"] == "trial"]
        .rename(columns={"interval_id": "trial_id"})
        .copy()
    )
    if trials.empty:
        return _empty_view()

    out = _join_identity(trials, sessions, animals, interventions)
    out = _pivot_events(out, events, relations, task_schema)
    out = _join_block_columns(out, intervals, relations)
    out = _compute_derived_columns(out)
    out = _compute_animal_counter(out)
    out = _compute_iti_columns(out)

    # Pass 5 / ADR-029: per-trial multi-well detection from well_off events.
    out["sampled_both_wells"] = _compute_sampled_both_wells(out, events)

    # Pass 7 / ADR-018(B): per-trial tuple of active flag subtypes.
    # Interval-level flags directly + session-level flags expanded to all
    # trials of that session. Read at view-load time by
    # Dataset.view(flag_policy=...) to drop or annotate rows.
    out["trial_flags"] = _compute_trial_flags(out, ds.table("entity_flags"))

    out = _finalize_column_order_and_types(out)

    # Phase 6 / DATA_ARCHITECTURE:731 step 4 + IMPLEMENTATION_CONTRACT:160-168
    # step 6 — "Join approved scalar trial features." Reads
    # entity_features.parquet partitions (if any) and LEFT JOINs every
    # registered observed/derived feature on trial_id (= interval_id).
    # When no features exist or none are registered, the join is a no-op
    # and feature_versions is empty.
    out, feature_versions = _join_entity_features(ds, out)

    TrialsViewSchema.validate(out, lazy=True)
    _persist_trials_view(ds, out, task_schema, feature_versions=feature_versions)
    return out


# ---------------------------------------------------------------------------
# Phase 6: scalar trial-feature join (DATA_ARCHITECTURE:731 step 4)
# ---------------------------------------------------------------------------


def _join_entity_features(
    ds: "Dataset", trials_view: pd.DataFrame
) -> tuple[pd.DataFrame, dict[str, str]]:
    """LEFT JOIN registered scalar trial features onto *trials_view*.

    Per IMPLEMENTATION_CONTRACT_v0.35.md §"trials view generation contract"
    step 6: "Join approved scalar trial features." Reads
    ``data/tables/entity_features/run_id=*/part-*.parquet`` partitions,
    filters to ``entity_kind='interval'`` rows for each currently-active
    registered observed/derived feature (skipping model features —
    modeled writes have separate provenance requirements), resolves the
    latest version per feature, pivots, and LEFT JOINs on
    ``trial_id``.

    Returns a tuple ``(joined_df, feature_versions)`` where
    ``feature_versions`` is the ``{feature_name: resolved_version}`` map
    of features actually baked into this build. Recorded by
    :func:`_persist_trials_view` as ``view_manifest.feature_versions_json``.

    Empty inputs (no entity_features partitions, no registered features,
    or no rows for any registered feature) return *trials_view* unchanged
    with an empty feature_versions dict.
    """
    from ..features import (
        get_feature,
        is_registered,
        list_features,
        load_registry,
    )

    # Make persisted registry entries visible (idempotent / additive).
    load_registry(ds.tables_dir)

    registered = [
        name for name in list_features()
        if is_registered(name)
        and get_feature(name).feature_class in ("observed", "derived")
    ]
    if not registered:
        return trials_view, {}

    ef_root = ds.tables_dir / "entity_features"
    if not ef_root.exists():
        return trials_view, {}
    partitions = sorted(ef_root.glob("run_id=*/part-*.parquet"))
    if not partitions:
        return trials_view, {}

    rows = pd.concat(
        [pd.read_parquet(p) for p in partitions], ignore_index=True
    )
    rows = rows[
        rows["feature_name"].isin(registered)
        & rows["entity_kind"].eq("interval")
    ].copy()
    if rows.empty:
        return trials_view, {}

    # Resolve latest version per (entity_id, feature_name) — sort by
    # created_at, keep last. Matches Dataset.features version=None
    # semantics.
    rows = rows.sort_values("created_at", kind="stable").drop_duplicates(
        subset=["entity_id", "feature_name"], keep="last"
    )

    # feature_versions map (one version per feature, the latest seen).
    feature_versions = {
        str(n): str(v)
        for n, v in (
            rows.drop_duplicates(subset=["feature_name"], keep="last")
            [["feature_name", "feature_version"]]
            .itertuples(index=False, name=None)
        )
    }

    # Collapse the three value columns into one ``value`` per row.
    rows["value"] = (
        rows["value_num"]
        .astype(object)
        .combine_first(rows["value_bool"].astype(object))
        .combine_first(rows["value_text"].astype(object))
    )
    wide = rows.pivot_table(
        index="entity_id",
        columns="feature_name",
        values="value",
        aggfunc="first",
    )

    # LEFT JOIN onto trials_view: trial_id (view) == entity_id (features).
    joined = trials_view.merge(
        wide.reset_index(), how="left", left_on="trial_id", right_on="entity_id"
    )
    if "entity_id" in joined.columns:
        joined = joined.drop(columns=["entity_id"])

    return joined, feature_versions


# ---------------------------------------------------------------------------
# Pass 2: persistence + view_manifest writeout
# ---------------------------------------------------------------------------


def _persist_trials_view(
    ds: "Dataset",
    trials_view: pd.DataFrame,
    task_schema: pd.DataFrame,
    *,
    feature_versions: dict[str, str] | None = None,
) -> str:
    """Write the trials view to disk and record a row in ``view_manifest``.

    Returns the generated ``view_build_id``. Idempotent: re-running with
    unchanged source tables produces the same ``view_build_id`` and a
    no-op manifest append (deduplicated on ``view_build_id``).

    Implements DATA_ARCHITECTURE_v0.35.md §"trials.parquet" step 6:
    "recording a view_build_id".
    """
    root = ds.root
    views_dir = root / "views"
    views_dir.mkdir(parents=True, exist_ok=True)

    source_hashes = _compute_source_table_hashes(ds)
    task_schema_hash = _hash_dataframe(task_schema)
    fv = dict(feature_versions or {})
    build_id = _compute_view_build_id(
        view_name="trials",
        schema_version=_TRIALS_VIEW_SCHEMA_VERSION,
        source_hashes=source_hashes,
        task_schema_hash=task_schema_hash,
        flag_policy_id=_DEFAULT_FLAG_POLICY_ID,
        feature_versions=fv,
    )

    # Single flat file per Pass 2 contract (partitioned-by-build_id deferred
    # to Horizon 3). Re-writes the same content idempotently.
    trials_view.to_parquet(views_dir / "trials.parquet", index=False)

    _append_view_manifest_row(
        ds=ds,
        view_name="trials",
        build_id=build_id,
        schema_version=_TRIALS_VIEW_SCHEMA_VERSION,
        source_hashes=source_hashes,
        task_schema_hash=task_schema_hash,
        flag_policy_id=_DEFAULT_FLAG_POLICY_ID,
        feature_versions=fv,
    )
    _update_dataset_manifest_view_build_id(ds, "trials", build_id)
    return build_id


def _compute_source_table_hashes(ds: "Dataset") -> dict[str, str]:
    """Return ``{table_name: sha256_hex}`` for every Phase 4 source table."""
    out: dict[str, str] = {}
    for name in _TRIALS_SOURCE_TABLES:
        path = ds.tables_dir / f"{name}.parquet"
        if not path.is_file():
            raise FileNotFoundError(
                f"Source table {name!r} missing at {path}; cannot build "
                f"the trials view without the canonical input tables."
            )
        out[name] = _sha256_file(path)
    return out


def _sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _hash_dataframe(df: pd.DataFrame) -> str:
    """Stable content hash of *df* — used to fold the in-memory
    ``task_schema`` argument into ``view_build_id``."""
    # pandas.util.hash_pandas_object is per-row; concat to a single digest.
    h = hashlib.sha256()
    h.update(
        pd.util.hash_pandas_object(df, index=True).values.tobytes()
    )
    h.update("|".join(df.columns).encode("utf-8"))
    return h.hexdigest()


def _compute_view_build_id(
    *,
    view_name: str,
    schema_version: str,
    source_hashes: dict[str, str],
    task_schema_hash: str,
    flag_policy_id: str,
    feature_versions: dict[str, str] | None = None,
) -> str:
    """Deterministic content-derived build ID.

    Same inputs → same ID → same persisted artifact and same manifest row.
    Format: ``VIEW_<16-char hex prefix of sha256>``. Includes
    ``feature_versions`` per ROADMAP §5 Phase 6 line 295 so a feature
    update produces a fresh build_id (and ``assert_fresh`` then reports
    the view stale until rebuilt).
    """
    payload = {
        "view_name": view_name,
        "schema_version": schema_version,
        "source_table_hashes": dict(sorted(source_hashes.items())),
        "task_schema_input_hash": task_schema_hash,
        "flag_policy_id": flag_policy_id,
        "feature_versions": dict(sorted((feature_versions or {}).items())),
    }
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True).encode("utf-8")
    ).hexdigest()
    return f"VIEW_{digest[:16]}"


def _append_view_manifest_row(
    *,
    ds: "Dataset",
    view_name: str,
    build_id: str,
    schema_version: str,
    source_hashes: dict[str, str],
    task_schema_hash: str,
    flag_policy_id: str,
    feature_versions: dict[str, str] | None = None,
) -> None:
    """Append (idempotently) one row to ``data/tables/view_manifest.parquet``."""
    manifest_path = ds.tables_dir / "view_manifest.parquet"

    # Fold the task_schema input hash in alongside the on-disk source hashes
    # so future freshness checks can detect a task_schema argument change too.
    hashes_for_json = dict(source_hashes)
    hashes_for_json["__task_schema_input__"] = task_schema_hash

    fv = dict(feature_versions or {})
    feature_versions_json = json.dumps(dict(sorted(fv.items()))) if fv else None

    new_row = pd.DataFrame(
        [
            {
                "view_name": view_name,
                "view_build_id": build_id,
                "schema_version": schema_version,
                "source_table_hashes_json": json.dumps(
                    dict(sorted(hashes_for_json.items()))
                ),
                "feature_versions_json": feature_versions_json,
                "flag_policy_id": flag_policy_id,
                "built_at": datetime.now(timezone.utc).isoformat(),
                "built_by": _builder_version_string(),
                "notes": None,
            }
        ]
    )

    if manifest_path.is_file():
        existing = pd.read_parquet(manifest_path)
        if build_id in set(existing["view_build_id"]):
            return  # idempotent no-op
        merged = pd.concat([existing, new_row], ignore_index=True)
    else:
        merged = new_row

    ViewManifestSchema.validate(merged, lazy=True)
    merged.to_parquet(manifest_path, index=False)


def _builder_version_string() -> str:
    try:
        return f"argus-{_ilm.version('argus')}-phase-4-pass-2"
    except _ilm.PackageNotFoundError:
        return "argus-0.35-dev-phase-4-pass-2"


def _update_dataset_manifest_view_build_id(
    ds: "Dataset", view_name: str, build_id: str
) -> None:
    """Record the latest ``view_build_id`` for *view_name* in
    ``dataset_manifest.json``'s ``view_build_ids`` field per
    DATA_ARCHITECTURE_v0.35.md §"dataset_manifest.json".
    """
    manifest_path = ds.root / "dataset_manifest.json"
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text())
    else:
        manifest = {
            "dataset_id": "gruber_lab_argus",
            "schema_version": "0.35",
            "table_hashes": {},
        }
    manifest.setdefault("view_build_ids", {})
    manifest["view_build_ids"][view_name] = build_id
    manifest["last_built_at"] = datetime.now(timezone.utc).isoformat()
    manifest_path.write_text(json.dumps(manifest, indent=2))


def _empty_view() -> pd.DataFrame:
    """Return an empty DataFrame matching the trials-view shape."""
    return pd.DataFrame({col: pd.Series(dtype="object") for col in _OUTPUT_COLUMNS})


def _join_identity(
    trials: pd.DataFrame,
    sessions: pd.DataFrame,
    animals: pd.DataFrame,
    interventions: pd.DataFrame,
) -> pd.DataFrame:
    """Attach session, animal, group, task, and condition columns.

    Per ADR-028, ``condition`` is read directly from ``sessions.parquet``;
    ``interventions`` is retained in the signature for caller stability but
    no longer participates in the join.
    """
    del interventions  # ADR-028: condition no longer derived from interventions.
    sessions_subset = sessions[
        ["session_id", "session_number_in_animal", "primary_task_id", "condition"]
    ].rename(columns={"primary_task_id": "task_id"})
    out = trials.merge(sessions_subset, on="session_id", how="left", validate="m:1")

    animals_subset = animals[["animal_id", "group_id"]]
    out = out.merge(animals_subset, on="animal_id", how="left", validate="m:1")
    return out


def _pivot_events(
    out: pd.DataFrame,
    events: pd.DataFrame,
    relations: pd.DataFrame,
    task_schema: pd.DataFrame,
) -> pd.DataFrame:
    """Pivot one ``*_s`` column per task_schema event_role.

    Also emits ``choice`` from the ``response`` event's ``label`` column.
    """
    er_child = relations.loc[
        (relations["relation_type"] == "child_of")
        & (relations["source_kind"] == "event")
        & (relations["target_kind"] == "interval"),
        ["source_id", "target_id"],
    ].rename(columns={"source_id": "event_id", "target_id": "trial_id"})

    events_with_trial = events.merge(er_child, on="event_id", how="inner")

    trial_rows = task_schema.loc[task_schema["trial_interval_type"] == "trial"]
    for row in trial_rows.itertuples(index=False):
        # Roles without a surfaced anchor column are consumed elsewhere
        # (e.g. `well_off` feeds `_compute_sampled_both_wells` per ADR-029).
        # Skip the pivot — they don't materialize a *_time_s column.
        if row.anchor_name in (None, "", "null") or pd.isna(row.anchor_name):
            continue
        out = _pivot_one_event_role(out, events_with_trial, row)
    return out


def _pivot_one_event_role(
    out: pd.DataFrame,
    events_with_trial: pd.DataFrame,
    row: Any,
) -> pd.DataFrame:
    """Apply one task_schema row's cardinality + reduction, attach result column."""
    et = row.event_type
    anchor = row.anchor_name
    card = row.cardinality_per_interval
    reduction = row.reduction

    ev = events_with_trial.loc[events_with_trial["event_type"] == et]

    if card in ("exactly_one", "zero_or_one"):
        counts = ev.groupby("trial_id", sort=False).size()
        if card == "exactly_one" and (counts > 1).any():
            bad = counts[counts > 1].index.tolist()
            raise ValueError(
                f"task_schema row event_role={row.event_role!r} declares "
                f"cardinality_per_interval='exactly_one' but trials "
                f"{bad[:5]}{'...' if len(bad) > 5 else ''} have multiple "
                f"{et!r} events."
            )
        picked = ev.sort_values("time_s").drop_duplicates("trial_id", keep="first")
        time_col = picked.set_index("trial_id")["time_s"].rename(anchor)
        out = out.merge(time_col, left_on="trial_id", right_index=True, how="left")

        if row.event_role == "response":
            label_col = picked.set_index("trial_id")["label"].rename("choice")
            out = out.merge(label_col, left_on="trial_id", right_index=True, how="left")
        return out

    if card == "many":
        if reduction == "first_after_anchor":
            # Implicit anchor convention (Pass 1): "after the response event".
            # The task_schemas table does not yet carry a reference-anchor
            # column; matching_pennies' only 'many' event_role is 'lick'
            # whose analytically meaningful first event is post-response.
            # Formalising this is post-Pass-1 work (a small task_schemas
            # extension + ADR). Until then, this is the deviation noted in
            # Block 1 of the per-step contract.
            if "response_time_s" not in out.columns:
                raise ValueError(
                    f"task_schema row event_role={row.event_role!r} uses "
                    f"reduction='first_after_anchor' but the response_time_s "
                    f"anchor (used as the implicit reference) is not yet "
                    f"present. Ensure the 'response' event_role row is "
                    f"earlier in the task_schema."
                )
            anchor_lookup = out.set_index("trial_id")["response_time_s"]
            ev_with_anchor = ev.assign(
                _anchor=ev["trial_id"].map(anchor_lookup),
            )
            after = ev_with_anchor.loc[
                ev_with_anchor["time_s"] >= ev_with_anchor["_anchor"]
            ]
            picked = after.sort_values("time_s").drop_duplicates(
                "trial_id", keep="first"
            )
            time_col = picked.set_index("trial_id")["time_s"].rename(anchor)
            out = out.merge(time_col, left_on="trial_id", right_index=True, how="left")
            return out

        raise NotImplementedError(
            f"task_schema reduction={reduction!r} not implemented in Pass 1."
        )

    raise ValueError(
        f"task_schema row event_role={row.event_role!r} has unknown "
        f"cardinality_per_interval={card!r}."
    )


def _join_block_columns(
    out: pd.DataFrame,
    intervals: pd.DataFrame,
    relations: pd.DataFrame,
) -> pd.DataFrame:
    """Attach block_id, block_number_in_session, trial_number_in_block, trials_since_block_start."""
    blocks = intervals.loc[intervals["interval_type"] == "block"].copy()

    # Block label convention: "N_M" where N is the block ordinal within the
    # session and M is the block-type code. The ingest pipeline emits "1_1"
    # for the single block per session in matching_pennies; the parser is
    # defensive against label drift.
    block_ord = (
        blocks["label"].astype("string").str.split("_", n=1).str[0]
    )
    blocks["block_number_in_session"] = pd.array(
        block_ord, dtype="Int64"
    )  # Int64 is nullable; non-numeric labels -> <NA>
    # Defensive: anything non-int → NA via to_numeric coercion + Int64 cast.
    blocks["block_number_in_session"] = pd.to_numeric(
        block_ord, errors="coerce"
    ).astype("Int64")

    block_subset = blocks[["interval_id", "block_number_in_session"]].rename(
        columns={"interval_id": "block_id"}
    )

    er_contains = relations.loc[
        (relations["relation_type"] == "contains")
        & (relations["source_kind"] == "interval")
        & (relations["target_kind"] == "interval"),
        ["source_id", "target_id"],
    ].rename(columns={"source_id": "block_id", "target_id": "trial_id"})
    er_contains = er_contains.loc[er_contains["block_id"].isin(blocks["interval_id"])]

    # A trial belongs to at most one block. Catch a corrupt/duplicated
    # 'contains' relation with a contextual error instead of the opaque
    # pandas MergeError that validate="1:1" would otherwise raise.
    _dup_trials = er_contains["trial_id"][er_contains["trial_id"].duplicated()].unique()
    if len(_dup_trials):
        raise ValueError(
            f"build_trials_view: {len(_dup_trials)} trial_id(s) map to more than "
            f"one block interval in entity_relations (corrupt or duplicated "
            f"'contains' relations); first offenders: {list(_dup_trials[:5])}. "
            f"Each trial must belong to at most one block."
        )
    out = out.merge(er_contains, on="trial_id", how="left", validate="1:1")
    out = out.merge(block_subset, on="block_id", how="left", validate="m:1")

    # trial_number_in_block: rank by start_time_s within (session_id, block_id).
    # Skip rows where block_id is null (cumcount would produce nonsense).
    has_block = out["block_id"].notna()
    if has_block.any():
        sub = out.loc[has_block].sort_values(["session_id", "block_id", "start_time_s"])
        ranks = sub.groupby(["session_id", "block_id"], sort=False).cumcount() + 1
        out.loc[ranks.index, "trial_number_in_block"] = ranks
    if "trial_number_in_block" not in out.columns:
        out["trial_number_in_block"] = pd.array([pd.NA] * len(out), dtype="Int64")
    else:
        out["trial_number_in_block"] = out["trial_number_in_block"].astype("Int64")
    out["trials_since_block_start"] = (out["trial_number_in_block"] - 1).astype("Int64")
    return out


def _compute_derived_columns(out: pd.DataFrame) -> pd.DataFrame:
    """Event-time arithmetic: session_elapsed_time_s, np_delay_time_s, etc."""
    # session_elapsed_time_s: per-session, anchored at the first nose_poke.
    if "nose_poke_time_s" not in out.columns:
        raise ValueError(
            "Pivot did not produce 'nose_poke_time_s'; matching_pennies "
            "task_schema requires a 'nose_poke' event_role."
        )
    out = out.sort_values(["session_id", "trial_number_in_session"])
    session_t0 = out.groupby("session_id", sort=False)["nose_poke_time_s"].transform("min")
    out["session_elapsed_time_s"] = out["nose_poke_time_s"] - session_t0

    out["np_delay_time_s"] = out.get("cue_time_s", np.nan) - out["nose_poke_time_s"]
    out["reward_delay_time_s"] = out.get("reward_time_s", np.nan) - out.get(
        "response_time_s", np.nan
    )

    out["reward_delivered"] = out.get("reward_time_s").notna() if "reward_time_s" in out.columns else False
    if "choice" not in out.columns:
        out["choice"] = pd.Series(pd.NA, index=out.index, dtype="object")
    return out


def _compute_animal_counter(out: pd.DataFrame) -> pd.DataFrame:
    """``trial_number_in_animal``: cumulative across sessions, ordered by session_number_in_animal."""
    out = out.sort_values(
        ["animal_id", "session_number_in_animal", "trial_number_in_session"]
    ).reset_index(drop=True)
    out["trial_number_in_animal"] = (
        out.groupby("animal_id", sort=False).cumcount() + 1
    )
    return out


# Reward-side columns the legacy formula uses. In the canonical events table
# L/R rewards collapse into one ``reward`` event per trial (see
# ``ingest_events`` lines 819-825), so the pivot emits a single
# ``reward_time_s`` column. If a future task schema re-introduces split
# columns (e.g. ``L_reward_time_s``), they will be picked up automatically.
_REINFORCEMENT_ANCHOR_COLS: tuple[str, ...] = (
    "house_light_on_time_s",
    "reward_time_s",
    "L_reward_time_s",
    "R_reward_time_s",
)


def _compute_reinforcement_time_s(out: pd.DataFrame) -> pd.DataFrame:
    """Add the ``reinforcement_time_s`` column.

    Formula::

        reinforcement_time_s[k] = max(safe(house_light_on_time_s[k]),
                                      safe(reward_time_s[k]))

    where ``safe(x) = x if (x is non-NaN and x != 0) else -inf``. Trials
    where neither anchor fired get ``NaN`` (the ``-inf`` max is cleaned at
    the output boundary). Aaron 2026-05-21 ruling on Q-iti-1.

    Sorts *out* by ``(session_id, trial_number_in_session)`` and returns
    a fresh index. Build-time only; read-time consumers already have this
    column on the canonical view and call :func:`_compute_iti_from_reinforcement`
    directly.
    """
    out = out.sort_values(["session_id", "trial_number_in_session"]).reset_index(drop=True)

    def _safe_col(col: str) -> pd.Series:
        """Return ``col`` with NaN/0 replaced by -inf; missing → all -inf."""
        if col not in out.columns:
            return pd.Series(-np.inf, index=out.index, dtype=float)
        s = pd.to_numeric(out[col], errors="coerce")
        return s.where(s.notna() & (s != 0), other=-np.inf)

    safe_cols = [_safe_col(c) for c in _REINFORCEMENT_ANCHOR_COLS]
    reinforcement = pd.concat(safe_cols, axis=1).max(axis=1)
    # Replace -inf with NaN at the output boundary so the column is clean.
    reinforcement = reinforcement.where(np.isfinite(reinforcement), other=np.nan)
    out["reinforcement_time_s"] = reinforcement.astype("float64")
    return out


def _compute_iti_from_reinforcement(out: pd.DataFrame) -> pd.DataFrame:
    """Add/replace ``iti_s`` + ``log_iti_s`` from an existing
    ``reinforcement_time_s`` column.

    Shared between (a) build-time computation in :func:`build_trials_view`
    over the canonical trial sequence, and (b) read-time recompute in
    :meth:`argus.dataset.Dataset.view`'s post-policy hook (Q-iti-2 ruling,
    Aaron 2026-05-22: skip over flag-policy-dropped trials when picking
    the previous-trial reinforcement reference).

    Formula::

        iti_s[k] = nose_poke_time_s[k] - reinforcement_time_s[k-1]
                   (within session, in trial-number order)
        log_iti_s = log10(iti_s)

    The first trial of each session gets ``iti_s = NaN``. Non-positive
    ITIs are clamped to NaN (physically impossible). Sorts *out* by
    ``(session_id, trial_number_in_session)`` and returns a fresh index
    so the within-session shift is well-defined regardless of caller's
    input order.

    Requires columns: ``session_id``, ``trial_number_in_session``,
    ``nose_poke_time_s``, ``reinforcement_time_s``. Raises ``KeyError``
    if any are missing.
    """
    out = out.sort_values(["session_id", "trial_number_in_session"]).reset_index(drop=True)
    # Shifting the cleaned (-inf → NaN) column means "no previous reinforcement"
    # propagates as NaN through to iti_s, instead of the legacy +inf artefact
    # (which never occurs on real data thanks to the reward/house_light_on
    # dichotomy, but would otherwise survive the >0 clamp).
    prev_reinf = out.groupby("session_id", sort=False)["reinforcement_time_s"].shift(1)
    is_first = out.groupby("session_id", sort=False).cumcount() == 0
    iti = (out["nose_poke_time_s"] - prev_reinf).where(~is_first, other=np.nan)
    iti = iti.where(iti.isna() | (iti > 0), other=np.nan)
    out["iti_s"] = iti.astype("float64")
    out["log_iti_s"] = np.log10(out["iti_s"]).astype("float64")
    return out


def _compute_iti_columns(out: pd.DataFrame) -> pd.DataFrame:
    """Build-time composition of :func:`_compute_reinforcement_time_s` and
    :func:`_compute_iti_from_reinforcement`. Computes
    ``reinforcement_time_s`` first, then ``iti_s`` + ``log_iti_s`` over
    the canonical trial sequence. Called by :func:`build_trials_view`.
    """
    out = _compute_reinforcement_time_s(out)
    out = _compute_iti_from_reinforcement(out)
    return out


def _compute_trial_flags(
    out: pd.DataFrame,
    entity_flags: pd.DataFrame,
) -> pd.Series:
    """Per-trial tuple of active flag subtypes (ADR-018(B)).

    Reads ``entity_flags.parquet`` and returns one tuple per trial in
    ``out``, populated by:

    1. Interval-level flags whose ``entity_id == trial_id`` (direct match).
    2. Session-level flags transitively expanded to every trial of that
       session.

    Only ``active=True`` flags participate. Trials with no flags get an
    empty tuple ``()`` — never ``NaN``.

    Sort order inside each tuple is alphabetic by ``flag_subtype`` for
    deterministic hashing.
    """
    active = entity_flags.loc[entity_flags["active"].astype(bool)]
    if active.empty:
        return pd.Series([() for _ in range(len(out))], index=out.index, dtype="object")

    # Direct: interval-level flags keyed by trial_id.
    iv = active.loc[active["entity_kind"] == "interval",
                    ["entity_id", "flag_subtype"]]
    iv_map: dict[str, set[str]] = {}
    for tid, sub in zip(iv["entity_id"].to_numpy(), iv["flag_subtype"].to_numpy()):
        iv_map.setdefault(str(tid), set()).add(str(sub))

    # Transitive: session-level flags fan out to every trial of that session.
    sess = active.loc[active["entity_kind"] == "session",
                      ["entity_id", "flag_subtype"]]
    sess_map: dict[str, set[str]] = {}
    for sid, sub in zip(sess["entity_id"].to_numpy(), sess["flag_subtype"].to_numpy()):
        sess_map.setdefault(str(sid), set()).add(str(sub))

    def _flags_for(trial_id: str, session_id: str) -> tuple[str, ...]:
        subs = iv_map.get(trial_id, set()) | sess_map.get(session_id, set())
        return tuple(sorted(subs))

    return pd.Series(
        [
            _flags_for(t, s)
            for t, s in zip(out["trial_id"].to_numpy(), out["session_id"].to_numpy())
        ],
        index=out.index,
        dtype="object",
    )


def _compute_sampled_both_wells(
    out: pd.DataFrame,
    events: pd.DataFrame,
) -> pd.Series:
    """Per-trial multi-well detection from canonical `well_off` events.

    Mirrors the legacy ``mp_analysis.io._derived._compute_sampled_both_wells``
    (Matlab ``Trial.m::computeWSLS`` lines 965-975) one-for-one. For trial *k*
    (k≥2 within session):

    - Take ``well_off`` events whose ``(session_id, trial_number_in_session) ==
      (s, k)`` with ``time_s < nose_poke_time_s[k]``.
    - Union with ``well_off`` events whose ``(session_id,
      trial_number_in_session) == (s, k-1)`` with ``time_s >
      nose_poke_time_s[k-1]``.
    - If that union contains ≥1 ``label=='L'`` AND ≥1 ``label=='R'`` → 1.0;
      else 0.0.
    - First trial of each session → NaN (no prior context).

    Sessions whose task schema does not declare ``well_off`` (no rows in the
    events filter) emit all-NaN for that session's trials — same pattern as
    ``iti_s`` under Pass 4's deferral.

    Reference: [src/mp_analysis/io/_derived.py:77-150](../../mp_analysis/io/_derived.py).
    """
    # Pre-filter events to well_off only; bail early if none ingested
    # (e.g. catalogs whose task doesn't emit well_off).
    well_off = events.loc[events["event_type"] == "well_off",
                          ["session_id", "trial_number_in_session", "time_s", "label"]]
    if well_off.empty:
        return pd.Series(np.nan, index=out.index, dtype="float64")

    # Group well_off events by (session_id, trial_number_in_session) → list of
    # (time_s, label) tuples for O(n_trials) lookup below.
    grouped: dict[tuple[str, int], list[tuple[float, str]]] = {}
    for sid, tnum, t, lab in zip(
        well_off["session_id"].to_numpy(),
        well_off["trial_number_in_session"].to_numpy(),
        well_off["time_s"].to_numpy(),
        well_off["label"].to_numpy(),
    ):
        grouped.setdefault((sid, int(tnum)), []).append((float(t), lab))

    result = pd.Series(np.nan, index=out.index, dtype="float64")

    # Process per session in trial order; out rows are not guaranteed sorted
    # by trial_number_in_session so we sort within each session.
    for sid, sgrp in out.groupby("session_id", sort=False):
        order = sgrp["trial_number_in_session"].to_numpy()
        idx = sgrp.index.to_numpy()
        np_times = sgrp["nose_poke_time_s"].to_numpy()
        # Reorder so the loop below sees trials in ascending order; record the
        # mapping back to out's index.
        perm = np.argsort(order, kind="stable")
        order = order[perm]
        idx = idx[perm]
        np_times = np_times[perm]

        for i in range(1, len(order)):
            row_idx = idx[i]
            k = int(order[i])
            k_prev = int(order[i - 1])
            np_k = np_times[i]
            np_prev = np_times[i - 1]
            if pd.isna(np_k) or pd.isna(np_prev):
                continue  # leave as NaN — matches legacy behavior

            pre_k = grouped.get((sid, k), ())
            post_prev = grouped.get((sid, k_prev), ())

            has_l = any(t < np_k and lab == "L" for t, lab in pre_k) or \
                    any(t > np_prev and lab == "L" for t, lab in post_prev)
            has_r = any(t < np_k and lab == "R" for t, lab in pre_k) or \
                    any(t > np_prev and lab == "R" for t, lab in post_prev)

            result.loc[row_idx] = 1.0 if (has_l and has_r) else 0.0

    return result


def _finalize_column_order_and_types(out: pd.DataFrame) -> pd.DataFrame:
    """Coerce dtypes to match TrialsViewSchema and order columns canonically."""
    # Nullable Int64 counters (schema declares Series[int], nullable=True).
    int_cols = [
        "trial_number_in_session",
        "trial_number_in_animal",
        "session_number_in_animal",
        "block_number_in_session",
        "trial_number_in_block",
        "trials_since_block_start",
    ]
    for c in int_cols:
        out[c] = out[c].astype("Int64")

    # Bool: schema declares Series[bool]. reward_delivered is derived from
    # reward_time_s.notna() so it's always True/False, never NA.
    out["reward_delivered"] = out["reward_delivered"].astype(bool)

    # Order columns: schema-required first, then any extras (e.g. event
    # anchor columns like nose_poke_time_s, cue_time_s, reward_time_s,
    # first_lick_time_s — kept for downstream use, strict=False allows them).
    extras = [c for c in out.columns if c not in _OUTPUT_COLUMNS]
    out = out[_OUTPUT_COLUMNS + extras].reset_index(drop=True)
    return out
