"""Runtime validation for the canonical Parquet table layout.

:func:`validate_canonical_tables` is the practical end-to-end check that
the Phase 1–3 invariants hold on disk. It is meant to be called from a
script, a notebook, or the upcoming Phase 4 trials-view builder — not
just from pytest. The function is read-only.

The checks correspond to ``docs/dev/ARGUS_Design_v0.35_MD/FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md``
§6 (cross-table validation) plus the Phase 3 acceptance-gate items in
``docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md`` §5.

Returns a structured :class:`ValidationReport` dataclass. The report
exposes ``ok`` (bool) and ``errors`` / ``warnings`` (list of dicts) so
callers can branch on the exact failure mode. Pass ``raise_on_error=True``
to convert the first error into the corresponding typed
:class:`~argus.errors.ArgusError`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import pandas as pd
import pandera as pa_top
import pandera.pandas as pa

from .errors import (
    ArgusError,
    RelationCardinalityError,
    SchemaValidationError,
)
from .schemas import SCHEMA_REGISTRY

__all__ = ["ValidationReport", "validate_canonical_tables"]


# Tables checked by this entry point. The set is the union of Phase 1-3
# canonical tables produced by the four ingest functions plus the metadata
# from Phase 2.
_PHASE_1_3_TABLES = (
    "groups",
    "animals",
    "tasks",
    "sessions",
    "interventions",
    "session_subjects",
    "raw_files",
    "ingest_runs",
    "session_source_files",
    "intervals",
    "events",
    "entity_relations",
    "source_record_map",
    "task_schemas",
)

# S13/F7 (DEFERRED #34): the Phase-6 read-side FK checks — entity_features.feature_name
# ⊆ feature_registry.feature_name, and entity_flags.entity_id existence — are NOT
# re-validated here. They are enforced at write (register_feature / flag_entity); a
# read-side _PHASE_6_TABLES pass lands when a consumer needs to validate externally
# edited feature/flag partitions. (Phase-8 table FKs are separately deferred, #28.)


@dataclass
class ValidationReport:
    """Structured result of :func:`validate_canonical_tables`.

    Attributes
    ----------
    ok
        ``True`` iff ``errors`` is empty.
    errors
        Each entry is ``{"check": str, "table": str, "detail": str,
        "error_class": str}``.  ``error_class`` names the typed
        :class:`~argus.errors.ArgusError` subclass that ``raise_on_error=True``
        would raise for this failure.
    warnings
        Same shape, for non-fatal issues (e.g. orphan animals).
    counts
        ``{table_name: row_count}`` for every table actually read.
    """

    ok: bool = True
    errors: list[dict] = field(default_factory=list)
    warnings: list[dict] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)

    def add_error(
        self,
        *,
        check: str,
        table: str,
        detail: str,
        error_class: str = "SchemaValidationError",
    ) -> None:
        self.errors.append(
            {"check": check, "table": table, "detail": detail, "error_class": error_class}
        )
        self.ok = False

    def add_warning(self, *, check: str, table: str, detail: str) -> None:
        self.warnings.append({"check": check, "table": table, "detail": detail})


def validate_canonical_tables(
    root: str | Path,
    *,
    raise_on_error: bool = False,
) -> ValidationReport:
    """Run all Phase 1-3 cross-table invariants against ``<root>/tables/``.

    Parameters
    ----------
    root
        Dataset root directory (the same one passed to ``ingest_catalog``).
    raise_on_error
        If True, raise the first error's typed :class:`~argus.errors.ArgusError`
        subclass instead of returning a report.

    Returns
    -------
    ValidationReport
        Structured report with ``ok``, ``errors``, ``warnings``, ``counts``.

    Checks performed
    ----------------
    1. Every registered schema in :mod:`argus.schemas` validates against the
       on-disk Parquet (``SchemaValidationError`` on failure).
    2. Primary keys are unique per table.
    3. Core foreign keys hold:
       ``animals.group_id``        ⊆ ``groups.group_id``
       ``sessions.primary_animal_id`` ⊆ ``animals.animal_id``
       ``sessions.primary_task_id``   ⊆ ``tasks.task_id``
       ``interventions.session_id``  ⊆ ``sessions.session_id``
       ``session_subjects.session_id`` ⊆ ``sessions.session_id``
       ``session_source_files.{session_id, raw_file_id}`` ⊆ parents
       ``intervals.session_id``     ⊆ ``sessions.session_id``
       ``events.session_id``        ⊆ ``sessions.session_id``
    4. Every event has exactly one ``child_of`` trial relation.
    5. Every trial has exactly one block ``contains`` relation, **when blocks
       exist for that session** (sessions with no blocks are skipped — block
       analysis is opt-in per task).
    6. ``source_record_map`` covers every event and every interval.
    7. ``source_record_map.raw_file_id`` ⊆ ``raw_files.raw_file_id``.
    8. ``source_record_map.ingest_run_id`` (when present) ⊆
       ``ingest_runs.ingest_run_id`` and is populated for every entity whose
       owning ``session_source_files`` row carries one.
    """
    root = Path(root)
    tables_dir = root / "tables"
    report = ValidationReport()

    if not tables_dir.is_dir():
        report.add_error(
            check="layout",
            table="<root>/tables",
            detail=f"Tables directory missing: {tables_dir}",
        )
        if raise_on_error:
            raise SchemaValidationError(report.errors[0]["detail"])
        return report

    loaded: dict[str, pd.DataFrame] = {}
    for name in _PHASE_1_3_TABLES:
        path = tables_dir / f"{name}.parquet"
        if not path.is_file():
            report.add_warning(
                check="presence",
                table=name,
                detail=f"Table {name!r} not found at {path}",
            )
            continue
        try:
            df = pd.read_parquet(path)
        except Exception as exc:  # pragma: no cover - read failures are rare
            report.add_error(
                check="readable",
                table=name,
                detail=f"Could not read {path}: {exc}",
            )
            continue
        loaded[name] = df
        report.counts[name] = len(df)

    # 1. Schema validation
    for name, df in loaded.items():
        schema = SCHEMA_REGISTRY.get(name)
        if schema is None:
            continue
        try:
            schema.validate(df, lazy=True)
        except (pa.errors.SchemaError, pa_top.errors.SchemaErrors) as exc:
            report.add_error(
                check="schema",
                table=name,
                detail=str(exc),
                error_class="SchemaValidationError",
            )

    # 2. Primary-key uniqueness
    pk_map: dict[str, str | tuple[str, ...]] = {
        "groups": "group_id",
        "animals": "animal_id",
        "tasks": "task_id",
        "sessions": "session_id",
        "interventions": "intervention_id",
        "session_subjects": ("session_id", "animal_id"),
        "raw_files": "raw_file_id",
        "ingest_runs": "ingest_run_id",
        "session_source_files": ("session_id", "raw_file_id"),
        "intervals": "interval_id",
        "events": "event_id",
        "entity_relations": "relation_id",
        "source_record_map": "canonical_id",
    }
    for name, pk in pk_map.items():
        df = loaded.get(name)
        if df is None or df.empty:
            continue
        if isinstance(pk, str):
            dup = df[df[pk].duplicated(keep=False)]
            if not dup.empty:
                report.add_error(
                    check="primary_key_unique",
                    table=name,
                    detail=f"Duplicate {pk!r} values: {sorted(set(dup[pk]))[:5]} ...",
                )
        else:
            dup = df[df.duplicated(subset=list(pk), keep=False)]
            if not dup.empty:
                report.add_error(
                    check="primary_key_unique",
                    table=name,
                    detail=f"Duplicate composite key {pk}: {len(dup)} rows",
                )

    # 3. Foreign-key checks
    def _fk(child_table: str, child_col: str, parent_table: str, parent_col: str) -> None:
        c = loaded.get(child_table)
        p = loaded.get(parent_table)
        if c is None or p is None or c.empty:
            return
        valid = set(p[parent_col].dropna())
        bad = set(c[child_col].dropna()) - valid
        if bad:
            sample = sorted(bad)[:5]
            report.add_error(
                check="foreign_key",
                table=child_table,
                detail=(
                    f"{child_table}.{child_col} has {len(bad)} value(s) not in "
                    f"{parent_table}.{parent_col}: {sample}"
                ),
            )

    _fk("animals", "group_id", "groups", "group_id")
    _fk("sessions", "primary_animal_id", "animals", "animal_id")
    _fk("sessions", "primary_task_id", "tasks", "task_id")
    _fk("interventions", "session_id", "sessions", "session_id")
    _fk("interventions", "animal_id", "animals", "animal_id")
    _fk("session_subjects", "session_id", "sessions", "session_id")
    _fk("session_subjects", "animal_id", "animals", "animal_id")
    _fk("session_source_files", "session_id", "sessions", "session_id")
    _fk("session_source_files", "raw_file_id", "raw_files", "raw_file_id")
    _fk("session_source_files", "ingest_run_id", "ingest_runs", "ingest_run_id")
    _fk("intervals", "session_id", "sessions", "session_id")
    _fk("events", "session_id", "sessions", "session_id")

    # 3b. (session_id, trial_number_in_session) is unique within trial intervals.
    # Spec: IMPLEMENTATION_CONTRACT_v0.35.md Acceptance test matrix —
    # "Cross-session uniqueness: No interval/event/trial ID collisions."
    # The interval_id is globally unique by construction; this check guards the
    # business-key ordinal that downstream Phase 4 view code joins on.
    intervals_for_check = loaded.get("intervals")
    if intervals_for_check is not None and not intervals_for_check.empty:
        trial_iv = intervals_for_check[intervals_for_check["interval_type"] == "trial"]
        if not trial_iv.empty:
            dups = trial_iv[
                trial_iv.duplicated(
                    subset=["session_id", "trial_number_in_session"], keep=False
                )
            ]
            if not dups.empty:
                sample = (
                    dups[["session_id", "trial_number_in_session"]]
                    .head(5)
                    .to_dict("records")
                )
                report.add_error(
                    check="trial_number_in_session_unique",
                    table="intervals",
                    detail=(
                        f"{len(dups)} trial intervals share a "
                        f"(session_id, trial_number_in_session) — "
                        f"sample: {sample}"
                    ),
                )

    # 3c. events.trial_number_in_session agrees with entity_relations.child_of.
    # Spec: ADR-019. The column is a derived convenience; canonical trial
    # membership lives in entity_relations.child_of. Disagreement means a
    # downstream user grouping events on the column gets a different trial
    # assignment than the trials view (which joins through relations).
    events_for_check = loaded.get("events")
    relations_for_check = loaded.get("entity_relations")
    intervals_for_consistency = loaded.get("intervals")
    if (
        events_for_check is not None
        and relations_for_check is not None
        and intervals_for_consistency is not None
        and not events_for_check.empty
    ):
        trial_lookup = intervals_for_consistency.loc[
            intervals_for_consistency["interval_type"] == "trial",
            ["interval_id", "trial_number_in_session"],
        ].rename(
            columns={
                "interval_id": "_tid",
                "trial_number_in_session": "_canonical",
            }
        )
        child_rel = relations_for_check.loc[
            (relations_for_check["source_kind"] == "event")
            & (relations_for_check["relation_type"] == "child_of"),
            ["source_id", "target_id"],
        ].rename(columns={"source_id": "event_id", "target_id": "_tid"})
        joined = (
            child_rel.merge(trial_lookup, on="_tid", how="left")
            .merge(
                events_for_check[["event_id", "trial_number_in_session"]],
                on="event_id",
                how="left",
            )
        )
        # Compare while treating NA == NA as equal.
        col = joined["trial_number_in_session"]
        canon = joined["_canonical"]
        both_na = col.isna() & canon.isna()
        disagree = joined[~((col == canon) | both_na)]
        if not disagree.empty:
            sample = disagree[["event_id"]].head(5)["event_id"].tolist()
            report.add_error(
                check="event_trial_number_consistent",
                table="events",
                detail=(
                    f"{len(disagree)} events have trial_number_in_session "
                    f"that disagrees with entity_relations.child_of "
                    f"(per ADR-019). Sample: {sample}. "
                    f"Run argus.ingest.annotations.reconcile_event_trial_numbers(root)."
                ),
            )

    # 4. Every event has exactly one child_of trial relation.
    events = loaded.get("events")
    relations = loaded.get("entity_relations")
    intervals = loaded.get("intervals")
    if events is not None and relations is not None and intervals is not None:
        trial_ids = set(intervals.loc[intervals["interval_type"] == "trial", "interval_id"])
        ev_rel = relations[
            (relations["source_kind"] == "event")
            & (relations["relation_type"] == "child_of")
            & (relations["target_id"].isin(trial_ids))
        ]
        counts_per_event = ev_rel.groupby("source_id").size()
        evs_with_zero = set(events["event_id"]) - set(counts_per_event.index)
        evs_with_many = set(counts_per_event[counts_per_event > 1].index)
        if evs_with_zero:
            report.add_error(
                check="event_child_of_trial_cardinality",
                table="entity_relations",
                detail=(
                    f"{len(evs_with_zero)} events have no child_of trial "
                    f"relation (sample: {sorted(evs_with_zero)[:3]})"
                ),
                error_class="RelationCardinalityError",
            )
        if evs_with_many:
            report.add_error(
                check="event_child_of_trial_cardinality",
                table="entity_relations",
                detail=(
                    f"{len(evs_with_many)} events have >1 child_of trial "
                    f"relations (sample: {sorted(evs_with_many)[:3]})"
                ),
                error_class="RelationCardinalityError",
            )

        # 5. Every trial in a session that has blocks must have exactly one
        # block-contains relation. Sessions with no blocks are skipped.
        block_rel = relations[
            (relations["source_kind"] == "interval")
            & (relations["relation_type"] == "contains")
        ]
        block_ids = set(intervals.loc[intervals["interval_type"] == "block", "interval_id"])
        block_rel = block_rel[block_rel["source_id"].isin(block_ids)]
        # Sessions where blocks exist:
        sess_with_blocks = set(
            intervals.loc[intervals["interval_type"] == "block", "session_id"]
        )
        trials_in_those = intervals[
            (intervals["interval_type"] == "trial")
            & (intervals["session_id"].isin(sess_with_blocks))
        ]
        contains_per_trial = block_rel.groupby("target_id").size()
        trials_zero = set(trials_in_those["interval_id"]) - set(contains_per_trial.index)
        trials_many = set(contains_per_trial[contains_per_trial > 1].index)
        if trials_zero:
            report.add_error(
                check="trial_contained_in_block_cardinality",
                table="entity_relations",
                detail=(
                    f"{len(trials_zero)} trials in block-having sessions have "
                    f"no contains relation (sample: {sorted(trials_zero)[:3]})"
                ),
                error_class="RelationCardinalityError",
            )
        if trials_many:
            report.add_error(
                check="trial_contained_in_block_cardinality",
                table="entity_relations",
                detail=(
                    f"{len(trials_many)} trials have >1 block-contains "
                    f"relations (sample: {sorted(trials_many)[:3]})"
                ),
                error_class="RelationCardinalityError",
            )

    # 6. source_record_map covers every event + interval.
    srm = loaded.get("source_record_map")
    if srm is not None:
        srm_ids = set(srm["canonical_id"])
        if events is not None:
            missing_ev = set(events["event_id"]) - srm_ids
            if missing_ev:
                report.add_error(
                    check="srm_event_coverage",
                    table="source_record_map",
                    detail=(
                        f"{len(missing_ev)} events have no source_record_map "
                        f"row (sample: {sorted(missing_ev)[:3]})"
                    ),
                    error_class="ProvenanceError",
                )
        if intervals is not None:
            missing_iv = set(intervals["interval_id"]) - srm_ids
            if missing_iv:
                report.add_error(
                    check="srm_interval_coverage",
                    table="source_record_map",
                    detail=(
                        f"{len(missing_iv)} intervals have no source_record_map "
                        f"row (sample: {sorted(missing_iv)[:3]})"
                    ),
                    error_class="ProvenanceError",
                )

        # 7. raw_file_id ⊆ raw_files.raw_file_id
        raw_files = loaded.get("raw_files")
        if raw_files is not None:
            registered = set(raw_files["raw_file_id"])
            referenced = set(srm["raw_file_id"].dropna())
            missing_rf = referenced - registered
            if missing_rf:
                report.add_error(
                    check="srm_raw_file_id_registered",
                    table="source_record_map",
                    detail=(
                        f"{len(missing_rf)} raw_file_ids referenced by "
                        f"source_record_map are not registered in raw_files: "
                        f"{sorted(missing_rf)[:3]}"
                    ),
                    error_class="ProvenanceError",
                )

        # 8. ingest_run_id (when present) ⊆ ingest_runs.ingest_run_id, and
        # populated for every entity whose owning session_source_files row
        # carries one.
        ingest_runs = loaded.get("ingest_runs")
        ssf = loaded.get("session_source_files")
        if ingest_runs is not None:
            registered_runs = set(ingest_runs["ingest_run_id"])
            referenced_runs = set(srm["ingest_run_id"].dropna())
            missing_runs = referenced_runs - registered_runs
            if missing_runs:
                report.add_error(
                    check="srm_ingest_run_id_registered",
                    table="source_record_map",
                    detail=(
                        f"{len(missing_runs)} ingest_run_ids in source_record_map "
                        f"are not in ingest_runs: {sorted(missing_runs)[:3]}"
                    ),
                    error_class="ProvenanceError",
                )

        if ssf is not None:
            # For each canonical entity, check that if its raw_file is linked
            # via a session_source_files row with a non-null ingest_run_id,
            # the source_record_map entry carries that run_id.
            ssf_run = (
                ssf.dropna(subset=["raw_file_id", "ingest_run_id"])
                .drop_duplicates(subset=["raw_file_id"])
                .set_index("raw_file_id")["ingest_run_id"]
                .to_dict()
            )
            srm_with_rf = srm.dropna(subset=["raw_file_id"])
            mismatches = 0
            for _, row in srm_with_rf.iterrows():
                expected = ssf_run.get(row["raw_file_id"])
                if expected is None:
                    continue
                if pd.isna(row["ingest_run_id"]) or row["ingest_run_id"] != expected:
                    mismatches += 1
            if mismatches:
                report.add_warning(
                    check="srm_ingest_run_id_propagation",
                    table="source_record_map",
                    detail=(
                        f"{mismatches} source_record_map rows do not carry the "
                        f"ingest_run_id of their owning session_source_files row"
                    ),
                )

    if raise_on_error and not report.ok:
        first = report.errors[0]
        cls_name = first.get("error_class", "SchemaValidationError")
        cls = {
            "SchemaValidationError": SchemaValidationError,
            "RelationCardinalityError": RelationCardinalityError,
        }.get(cls_name, SchemaValidationError)
        # Provenance failures are not ArgusError-mapped above to avoid a circular
        # dependency on the error spec; collapse them under SchemaValidationError
        # for raise-on-error callers — the report still names the precise class.
        raise cls(f"{first['check']} ({first['table']}): {first['detail']}")

    return report
