"""Pandera schemas for canonical ARGUS tables.

Each schema declares the column dtypes, nullability, and value constraints
that every reader/writer must enforce. The canonical table list is in
``docs/dev/ARGUS_Design_v0.35_MD/DATA_ARCHITECTURE_v0.35.md`` §"Tables".

Phase 1 lands the ``animals`` schema only; later phases add ``sessions``,
``intervals``, ``events``, ``entity_relations``, ``entity_features``, and
the rest. All schemas use ``Config.strict = False`` so future column
additions don't break old fixtures.

Lookup the schema for a table by name with :func:`get_schema`. Returns
``None`` for tables that don't have a registered schema yet — this is a
valid state during the migration; :mod:`argus.tables` treats it as
"validation deferred" rather than an error.
"""

from __future__ import annotations

from typing import Optional

import numpy as np
import pandas as pd
import pandera.pandas as pa
from pandera.pandas import DataFrameModel
from pandera.typing.pandas import Series

__all__ = [
    "AnimalsSchema",
    "GroupsSchema",
    "TasksSchema",
    "SessionsSchema",
    "InterventionsSchema",
    "SessionSubjectsSchema",
    "RawFilesSchema",
    "IngestRunsSchema",
    "SessionSourceFilesSchema",
    "IntervalsSchema",
    "EventsSchema",
    "EntityRelationsSchema",
    "SourceRecordMapSchema",
    "TaskSchemasSchema",
    "EntityFlagsSchema",
    "FeatureRegistrySchema",
    "EntityFeaturesSchema",
    "FlagPoliciesSchema",
    "AnalysisRunsSchema",
    "TrialsViewSchema",
    "ViewManifestSchema",
    "ClockSourcesSchema",
    "SessionAlignmentSchema",
    "ClockTransformsSchema",
    "StreamsSchema",
    "AnalysisGridsSchema",
    "get_schema",
    "SCHEMA_REGISTRY",
    "empty_table",
    "conform_to_schema",
]


# Controlled vocabularies reused across Phase 6 schemas
_ENTITY_KIND_VALUES = [
    "group",
    "animal",
    "session",
    "subject_session",
    "stream",
    "unit",
    "interval",
    "event",
    "feature_matrix",
    "artifact",
    "run",
]
_FEATURE_CLASS_VALUES = ["observed", "derived", "model"]
_FEATURE_DTYPE_VALUES = ["float", "int", "bool", "text"]
_QUALITY_STATUS_VALUES = ["ok", "warning", "failed"]
_OUTPUT_KIND_VALUES = [
    "feature",
    "figure",
    "table",
    "model",
    "artifact",
]


# ---------------------------------------------------------------------------
# animals.parquet
# ---------------------------------------------------------------------------


class AnimalsSchema(DataFrameModel):
    """Validates ``data/tables/animals.parquet``.

    Required columns mirror DATA_ARCHITECTURE §"animals.parquet". Extra
    columns are allowed (``strict=False``) so that lab-specific
    extensions don't fail validation; cross-table foreign-key checks
    (``group_id`` -> ``groups.parquet``) land in :mod:`argus.validation`
    in Phase 2 when the ``groups`` table exists.
    """

    animal_id: Series[str] = pa.Field(
        unique=True,
        nullable=False,
        str_matches=r"^[A-Z][A-Za-z0-9]*\d+$",
        description="Primary key. Pattern: uppercase-letter prefix + digits (e.g. 'P3316').",
    )
    group_id: Series[str] = pa.Field(
        nullable=False,
        str_matches=r"^[^/]+/.+$",
        description="Namespaced FK -> groups.parquet: '{catalog_id}/{group_name}'.",
    )
    species: Series[str] = pa.Field(
        nullable=False,
        description="Species (free text; usually 'rat').",
    )
    sex: Series[str] = pa.Field(
        nullable=True,
        isin=["male", "female", "unknown"],
        description="Controlled vocabulary; nullable for archived records.",
    )
    date_of_birth: Series[str] = pa.Field(
        nullable=True,
        str_matches=r"^\d{4}-\d{2}-\d{2}$",
        description="ISO date YYYY-MM-DD; nullable.",
    )
    age_at_start_days: Series[float] = pa.Field(
        nullable=True,
        ge=0.0,
        description="Age in days at experiment start; nullable.",
    )
    weight_at_start_g: Series[float] = pa.Field(
        nullable=True,
        gt=0.0,
        description="Weight in grams at experiment start; nullable.",
    )
    genotype: Series[str] = pa.Field(
        nullable=True,
        description="Genotype string; nullable.",
    )
    surgery_date: Series[str] = pa.Field(
        nullable=True,
        str_matches=r"^\d{4}-\d{2}-\d{2}$",
        description="ISO date YYYY-MM-DD; nullable.",
    )
    notes: Series[str] = pa.Field(
        nullable=True,
        description="Free-text notes; nullable.",
    )

    class Config:
        strict = False
        coerce = False


# ---------------------------------------------------------------------------
# groups.parquet
# ---------------------------------------------------------------------------


class GroupsSchema(DataFrameModel):
    """Validates ``data/tables/groups.parquet``.

    ``group_id`` is namespaced as ``"{catalog_id}/{group_name}"`` (ADR-008)
    to guarantee global uniqueness across experiments.
    """

    group_id: Series[str] = pa.Field(
        unique=True,
        nullable=False,
        str_matches=r"^[^/]+/.+$",
        description="Namespaced primary key: '{catalog_id}/{group_name}'.",
    )
    group_name: Series[str] = pa.Field(nullable=True)
    treatment_description: Series[str] = pa.Field(nullable=True)
    treatment_route: Series[str] = pa.Field(nullable=True)
    notes: Series[str] = pa.Field(nullable=True)

    class Config:
        strict = False
        coerce = False


# ---------------------------------------------------------------------------
# tasks.parquet
# ---------------------------------------------------------------------------


class TasksSchema(DataFrameModel):
    """Validates ``data/tables/tasks.parquet``."""

    task_id: Series[str] = pa.Field(unique=True, nullable=False)
    task_name: Series[str] = pa.Field(nullable=False)
    task_family: Series[str] = pa.Field(nullable=True)
    description: Series[str] = pa.Field(nullable=True)

    class Config:
        strict = False
        coerce = False


# ---------------------------------------------------------------------------
# sessions.parquet
# ---------------------------------------------------------------------------


class SessionsSchema(DataFrameModel):
    """Validates ``data/tables/sessions.parquet``."""

    session_id: Series[str] = pa.Field(
        unique=True,
        nullable=False,
        str_matches=r"^[A-Z][A-Za-z0-9]*\d+_S\d+[a-z]?$",
    )
    primary_animal_id: Series[str] = pa.Field(nullable=True)
    primary_task_id: Series[str] = pa.Field(nullable=True)
    date: Series[str] = pa.Field(
        nullable=False,
        str_matches=r"^\d{4}-\d{2}-\d{2}$",
    )
    recording_start_time: Series[str] = pa.Field(
        nullable=True,
        str_matches=r"^\d{2}:\d{2}:\d{2}$",
        description="Start-of-acquisition wall-clock time (HH:MM:SS); distinguishes "
                    "same-day double acquisitions when present.",
    )
    # ``session_number_in_animal`` is NOT unique within the animal — same-day
    # double acquisitions kept under ADR-026's `separate` policy share a number
    # (ADR-025), with `session_id` carrying a lowercase letter suffix.
    session_number_in_animal: Series[int] = pa.Field(nullable=False, ge=1)
    phase: Series[str] = pa.Field(nullable=True)
    # Treatment-group label for this session (ADR-028). Matches a key of the
    # catalog's `conditions.values` (e.g. 'none', 'clon'). NULL for sessions
    # whose `date` is not listed under any condition (excluded sessions).
    # Distinct from `phase`, which denotes temporal session phase.
    condition: Series[str] = pa.Field(nullable=True)
    # True when the session corresponds to a real on-disk acquisition; False
    # for a placeholder session — a numbering slot held for an animal that did
    # not record on a catalog active-date, kept so `session_number_in_animal`
    # stays aligned across animals (ADR-025). A placeholder asserts no
    # experimental fact: it generates no `interventions` row and no
    # `session_subjects` row, so counts off those tables are exact (ADR-045).
    # Optional so hand-crafted fixtures that omit it still validate; the real
    # ingest always sets it.
    has_recording: Optional[Series[bool]] = pa.Field(nullable=False)
    experimenter: Series[str] = pa.Field(nullable=True)
    arena_id: Series[str] = pa.Field(nullable=True)
    notes: Series[str] = pa.Field(nullable=True)

    class Config:
        strict = False
        coerce = False


# ---------------------------------------------------------------------------
# interventions.parquet
# ---------------------------------------------------------------------------


class InterventionsSchema(DataFrameModel):
    """Validates ``data/tables/interventions.parquet``."""

    intervention_id: Series[str] = pa.Field(unique=True, nullable=False)
    animal_id: Series[str] = pa.Field(nullable=True)
    session_id: Series[str] = pa.Field(nullable=True)
    intervention_type: Series[str] = pa.Field(nullable=False)
    agent: Series[str] = pa.Field(nullable=True)
    dose: Series[float] = pa.Field(nullable=True)
    dose_units: Series[str] = pa.Field(nullable=True)
    route: Series[str] = pa.Field(nullable=True)
    target_structure: Series[str] = pa.Field(nullable=True)
    start_time_s: Series[float] = pa.Field(nullable=True)
    end_time_s: Series[float] = pa.Field(nullable=True)
    source_run_id: Series[str] = pa.Field(nullable=True)
    notes: Series[str] = pa.Field(nullable=True)

    class Config:
        strict = False
        coerce = False


# ---------------------------------------------------------------------------
# session_subjects.parquet
# ---------------------------------------------------------------------------


class SessionSubjectsSchema(DataFrameModel):
    """Validates ``data/tables/session_subjects.parquet``."""

    session_id: Series[str] = pa.Field(nullable=False)
    animal_id: Series[str] = pa.Field(nullable=False)
    subject_role: Series[str] = pa.Field(
        nullable=False,
        description=(
            "Role of the animal in the session. SPEC examples "
            "(DATA_ARCHITECTURE_v0.35.md line 216): primary, partner, "
            "stimulus, cagemate, etc. Open vocabulary — `isin` constraint "
            "removed per A0b audit so future roles do not require schema "
            "changes."
        ),
    )
    tracking_label: Series[str] = pa.Field(nullable=True)
    notes: Series[str] = pa.Field(nullable=True)

    class Config:
        strict = False
        coerce = False


# ---------------------------------------------------------------------------
# Registry + lookup
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# intervals.parquet  (Phase 3)
# ---------------------------------------------------------------------------


class IntervalsSchema(DataFrameModel):
    """Validates ``data/tables/intervals.parquet``.

    Covers both ``interval_type='trial'`` and ``interval_type='block'`` rows.
    ``trial_number_in_session`` is nullable because block intervals span
    multiple trials and carry ``<NA>`` in that column.
    ``end_time_s`` is nullable because the last interval in each session
    has no known end (open-ended upper bound per half-open ``[start, end)``
    semantics, ADR-013).
    """

    interval_id: Series[str] = pa.Field(unique=True, nullable=False)
    session_id: Series[str] = pa.Field(nullable=False)
    interval_type: Series[str] = pa.Field(
        nullable=False,
        description=(
            "Bounded span subtype. SPEC examples "
            "(DATA_ARCHITECTURE_v0.35.md line 366): trial, block, cue_epoch, "
            "fixed_time_window, zone_visit, sleep_state, stimulation_epoch, "
            "intervention_epoch, artifact_segment, candidate_replay_window, "
            "etc. Open vocabulary — `isin` constraint removed per A0b audit "
            "so additional interval types (Phase 8+ workflows) do not "
            "require schema changes. Phase 3 ingest currently emits only "
            "`trial` and `block`."
        ),
    )
    label: Series[str] = pa.Field(nullable=True)
    start_time_s: Series[float] = pa.Field(nullable=False, ge=0.0)
    end_time_s: Series[float] = pa.Field(nullable=True)
    source: Series[str] = pa.Field(nullable=False)
    source_ref: Series[str] = pa.Field(nullable=True)
    annotation_status: Series[str] = pa.Field(
        nullable=False,
        isin=["approved", "provisional", "deprecated", "failed"],
    )
    notes: Series[str] = pa.Field(nullable=True)

    class Config:
        strict = False
        coerce = False


# ---------------------------------------------------------------------------
# events.parquet  (Phase 3)
# ---------------------------------------------------------------------------


class EventsSchema(DataFrameModel):
    """Validates ``data/tables/events.parquet``."""

    event_id: Series[str] = pa.Field(unique=True, nullable=False)
    session_id: Series[str] = pa.Field(nullable=False)
    event_type: Series[str] = pa.Field(
        nullable=False,
        description=(
            "Point-event subtype. SPEC examples "
            "(DATA_ARCHITECTURE_v0.35.md line 389): cue onset, response, "
            "reward, lick, zone entry, social contact, ripple peak, "
            "spindle peak, stimulation onset, shock onset, etc. Open "
            "vocabulary — `isin` constraint removed per A0b audit so "
            "Phase 8+ event types (zone_entry, ripple_peak, etc.) do not "
            "require schema changes. Phase 3 ingest emits "
            "`nose_poke, cue, response, reward, lick` (lab role names per "
            "ADR-015; the SPEC's example `cue_onset` is the role-mapping "
            "convention, not a different event)."
        ),
    )
    label: Series[str] = pa.Field(nullable=True)
    time_s: Series[float] = pa.Field(nullable=False, ge=0.0)
    source: Series[str] = pa.Field(nullable=False)
    source_ref: Series[str] = pa.Field(nullable=True)
    annotation_status: Series[str] = pa.Field(
        nullable=False,
        isin=["approved", "provisional", "deprecated", "failed"],
    )
    notes: Series[str] = pa.Field(nullable=True)

    class Config:
        strict = False
        coerce = False


# ---------------------------------------------------------------------------
# entity_relations.parquet  (Phase 3)
# ---------------------------------------------------------------------------


class EntityRelationsSchema(DataFrameModel):
    """Validates ``data/tables/entity_relations.parquet``."""

    relation_id: Series[str] = pa.Field(unique=True, nullable=False)
    source_kind: Series[str] = pa.Field(nullable=False)
    source_id: Series[str] = pa.Field(nullable=False)
    target_kind: Series[str] = pa.Field(nullable=False)
    target_id: Series[str] = pa.Field(nullable=False)
    relation_type: Series[str] = pa.Field(
        nullable=False,
        isin=[
            "within",
            "contains",
            "child_of",
            "overlaps",
            "nearest_preceding",
            "nearest_following",
            "paired_with",
        ],
    )
    source_run_id: Series[str] = pa.Field(nullable=True)
    confidence: Series[str] = pa.Field(nullable=True)
    created_at: Series[str] = pa.Field(nullable=False)
    notes: Series[str] = pa.Field(nullable=True)

    class Config:
        strict = False
        coerce = False


# ---------------------------------------------------------------------------
# source_record_map.parquet  (Phase 3)
# ---------------------------------------------------------------------------


class SourceRecordMapSchema(DataFrameModel):
    """Validates ``data/tables/source_record_map.parquet``."""

    canonical_kind: Series[str] = pa.Field(
        nullable=False,
        isin=["event", "interval", "stream", "unit", "feature"],
    )
    canonical_id: Series[str] = pa.Field(unique=True, nullable=False)
    raw_file_id: Series[str] = pa.Field(nullable=True)
    source_record_id: Series[str] = pa.Field(nullable=True)
    ingest_run_id: Series[str] = pa.Field(nullable=True)
    source_role: Series[str] = pa.Field(nullable=False)

    class Config:
        strict = False
        coerce = False


# ---------------------------------------------------------------------------
# raw_files.parquet  (Phase 2)
# ---------------------------------------------------------------------------


class RawFilesSchema(DataFrameModel):
    """Validates ``data/tables/raw_files.parquet`` (one row per immutable raw file).

    Vocabulary fields enforce the spec's controlled lists
    (``DATA_ARCHITECTURE_v0.35.md`` §"raw_files.parquet").  ``modality`` and
    ``status`` follow the spec exactly; ``file_kind`` and ``source_system``
    are free-form for now (the spec does not enumerate them).
    """

    raw_file_id: Series[str] = pa.Field(unique=True, nullable=False)
    animal_id_claimed: Series[str] = pa.Field(nullable=True)
    session_date_claimed: Series[str] = pa.Field(nullable=True)
    recording_start_time_claimed: Series[str] = pa.Field(nullable=True)
    modality: Series[str] = pa.Field(
        nullable=False,
        isin=["behavior", "photometry", "video", "spikes", "lfp", "sync", "metadata"],
    )
    file_kind: Series[str] = pa.Field(nullable=True)
    source_system: Series[str] = pa.Field(nullable=True)
    original_filename: Series[str] = pa.Field(nullable=False)
    original_path: Series[str] = pa.Field(nullable=False)
    file_size_bytes: Series[int] = pa.Field(nullable=False, ge=0)
    file_mtime: Series[str] = pa.Field(nullable=True)
    content_hash_sha256: Series[str] = pa.Field(nullable=False)
    metadata_hash_sha256: Optional[Series[str]] = pa.Field(
        nullable=True,
        description=(
            "Optional metadata hash; per DATA_ARCHITECTURE §raw_files.parquet. "
            "Column absence is tolerated (Optional) — when present, must be a "
            "nullable string."
        ),
    )
    discovered_at: Series[str] = pa.Field(nullable=False)
    registered_by: Series[str] = pa.Field(nullable=False)
    status: Series[str] = pa.Field(
        nullable=False,
        isin=["registered", "ingested", "quarantined", "deprecated"],
    )
    notes: Series[str] = pa.Field(nullable=True)

    class Config:
        strict = False
        coerce = False


# ---------------------------------------------------------------------------
# ingest_runs.parquet  (Phase 2)
# ---------------------------------------------------------------------------


class IngestRunsSchema(DataFrameModel):
    """Validates ``data/tables/ingest_runs.parquet`` (one row per import action).

    Spec: ``DATA_ARCHITECTURE_v0.35.md`` §"ingest_runs.parquet".  Convenience
    counters (``files_registered``, ``sessions_linked``) are not in the spec;
    the strict=False Config allows them.
    """

    ingest_run_id: Series[str] = pa.Field(unique=True, nullable=False)
    started_at: Series[str] = pa.Field(nullable=False)
    finished_at: Series[str] = pa.Field(nullable=True)
    argus_version: Series[str] = pa.Field(nullable=False)
    code_commit: Series[str] = pa.Field(nullable=True)
    ingest_function: Series[str] = pa.Field(nullable=False)
    parameters_json: Series[str] = pa.Field(nullable=True)
    operator: Series[str] = pa.Field(nullable=False)
    status: Series[str] = pa.Field(
        nullable=False,
        isin=["success", "failed", "partial"],
    )
    notes: Series[str] = pa.Field(nullable=True)

    class Config:
        strict = False
        coerce = False


# ---------------------------------------------------------------------------
# session_source_files.parquet  (Phase 2)
# ---------------------------------------------------------------------------


class SessionSourceFilesSchema(DataFrameModel):
    """Validates ``data/tables/session_source_files.parquet``.

    The ``confidence`` and ``link_method`` vocabularies are enumerated in
    ``DATA_ARCHITECTURE_v0.35.md`` §"session_source_files.parquet" — they are
    distinct enums and must not be conflated.
    """

    session_id: Series[str] = pa.Field(nullable=False)
    raw_file_id: Series[str] = pa.Field(nullable=False)
    role: Series[str] = pa.Field(
        nullable=False,
        isin=["primary_behavior", "photometry", "video", "spikes", "lfp", "sync", "metadata"],
    )
    ingest_run_id: Series[str] = pa.Field(nullable=False)
    time_offset_to_session_s: Series[float] = pa.Field(nullable=True)
    confidence: Series[str] = pa.Field(
        nullable=False,
        isin=["exact", "manual_confirmed", "ttl_confirmed", "inferred", "conflict"],
    )
    link_method: Series[str] = pa.Field(
        nullable=False,
        isin=["embedded_metadata", "filename_match", "ttl_sync", "manual", "manifest"],
    )
    created_at: Series[str] = pa.Field(nullable=False)

    class Config:
        strict = False
        coerce = False


# ---------------------------------------------------------------------------
# task_schemas.parquet  (Phase 3)
# ---------------------------------------------------------------------------


class TaskSchemasSchema(DataFrameModel):
    """Validates ``data/tables/task_schemas.parquet``."""

    task_id: Series[str] = pa.Field(nullable=False)
    trial_interval_type: Series[str] = pa.Field(nullable=True)
    event_role: Series[str] = pa.Field(nullable=False)
    event_type: Series[str] = pa.Field(nullable=False)
    cardinality_per_interval: Series[str] = pa.Field(
        nullable=False,
        isin=["exactly_one", "zero_or_one", "many"],
    )
    missing_policy: Series[str] = pa.Field(
        nullable=False,
        isin=["error", "null", "warn", "drop"],
    )
    reduction: Series[str] = pa.Field(nullable=True)
    anchor_name: Series[str] = pa.Field(nullable=True)

    class Config:
        strict = False
        coerce = False


# ---------------------------------------------------------------------------
# entity_flags.parquet  (Phase 4, per ADR-018)
# ---------------------------------------------------------------------------


class EntityFlagsSchema(DataFrameModel):
    """Validates ``data/tables/entity_flags.parquet``.

    Per ADR-018 and ``DATA_ARCHITECTURE_v0.35.md`` §"entity_flags.parquet":
    canonical rows are never deleted to express analytical exclusion. Instead,
    one row per (entity, flag) goes here, and a named ``flag_policy`` resolves
    flags to actions (``allow`` / ``warn`` / ``drop`` / ``error`` /
    ``drop_for_signal_loading``) at query time.

    Spec fields: ``entity_kind``, ``entity_id``, ``flag_type``, ``severity``,
    ``active``, ``reason``, ``flagged_by``, ``source_run_id``, ``created_at``,
    ``resolved_at``.

    Extension beyond spec: ``flag_id`` (primary key) and ``flag_subtype``.
    The spec's ``flag_type`` is a controlled high-level enum; ``flag_subtype``
    distinguishes sub-categories within a flag_type for fine-grained policy
    resolution (e.g. ``flag_type='exclude'`` with subtypes ``warmup_trial``,
    ``no_response_trial``, ``low_trial_count_session``). Nullable when no
    subdivision is needed.
    """

    flag_id: Series[str] = pa.Field(unique=True, nullable=False)
    entity_kind: Series[str] = pa.Field(
        nullable=False,
        isin=[
            "group",
            "animal",
            "session",
            "subject_session",
            "stream",
            "unit",
            "interval",
            "event",
            "feature_matrix",
            "artifact",
            "run",
        ],
    )
    entity_id: Series[str] = pa.Field(nullable=False)
    flag_type: Series[str] = pa.Field(
        nullable=False,
        isin=[
            "exclude",
            "artifact",
            "low_quality",
            "manual_review_required",
            "provisional_annotation",
        ],
    )
    flag_subtype: Series[str] = pa.Field(nullable=True)
    severity: Series[str] = pa.Field(
        nullable=False,
        isin=["info", "warning", "error"],
    )
    active: Series[bool] = pa.Field(nullable=False)
    reason: Series[str] = pa.Field(nullable=True)
    flagged_by: Series[str] = pa.Field(nullable=False)
    source_run_id: Series[str] = pa.Field(nullable=True)
    created_at: Series[str] = pa.Field(nullable=False)
    resolved_at: Series[str] = pa.Field(nullable=True)

    class Config:
        strict = False
        coerce = False


# ---------------------------------------------------------------------------
# trials view (Phase 4) — data/views/trials.parquet
# ---------------------------------------------------------------------------


class TrialsViewSchema(DataFrameModel):
    """Validates ``data/views/trials.parquet`` (Phase 4).

    The trials view is one row per canonical trial. It is *built* from the
    canonical tables and *resolved* against ``entity_flags`` at query time
    through a named ``flag_policy`` — the materialised file emits ALL trials
    and never drops rows.

    **Canonical reference:** ``docs/dev/ARGUS_Design_v0.35_MD/DATA_ARCHITECTURE_v0.35.md``
    §"trials.parquet" (lines 724-754). The spec specifies a *minimum* set of
    fields; this schema augments it with downstream-useful columns:

    - **Required order fields** (from canonical lines 738-744):
      ``trial_number_in_session``, ``trial_number_in_animal``, ``block_id``,
      ``block_number_in_session``, ``trial_number_in_block``,
      ``trials_since_block_start``.
    - **Recommended delay fields** (from canonical lines 750-753):
      ``np_delay_time_s``, ``reward_delay_time_s``, ``iti_s``,
      ``session_elapsed_time_s``.
    - **Augmentations beyond the canonical minimum** (downstream-useful and
      consistent with the spec's view-augmentation pattern, since views are
      "ergonomic caches" per ``DATA_ARCHITECTURE_v0.35.md`` line 23):
      ``trial_id`` (alias of ``interval_id`` per canonical line 105),
      ``animal_id``, ``session_id``, ``group_id``, ``task_id``,
      ``condition``, ``session_number_in_animal``, ``log_iti_s``,
      ``response_time_s``, ``reward_delivered``, ``choice``.

    Unit rule: every ``*_s`` column is in seconds. If a source column is in
    milliseconds the builder divides AND renames — no silent unit punning.
    """

    # Identity
    trial_id: Series[str] = pa.Field(unique=True, nullable=False)
    animal_id: Series[str] = pa.Field(nullable=False)
    session_id: Series[str] = pa.Field(nullable=False)
    group_id: Series[str] = pa.Field(nullable=False)
    task_id: Series[str] = pa.Field(nullable=False)
    condition: Series[str] = pa.Field(nullable=True)

    # Counters
    trial_number_in_session: Series[int] = pa.Field(nullable=False, ge=1)
    trial_number_in_animal: Series[int] = pa.Field(nullable=False, ge=1)
    session_number_in_animal: Series[int] = pa.Field(nullable=False, ge=1)
    block_id: Series[str] = pa.Field(nullable=True)
    block_number_in_session: Series[int] = pa.Field(nullable=True, ge=1)
    trial_number_in_block: Series[int] = pa.Field(nullable=True, ge=1)
    trials_since_block_start: Series[int] = pa.Field(nullable=True, ge=0)

    # Time columns (all in seconds)
    session_elapsed_time_s: Series[float] = pa.Field(nullable=False, ge=0.0)
    # Per-trial reinforcement timestamp: max of this trial's reward and
    # house_light_on signals (the legacy `max(house_light_on, L_reward,
    # R_reward)` term from mp_analysis.io._derived._compute_iti, modulo the
    # canonical L/R reward collapse into a single `reward` event). Used as the
    # previous-trial-end anchor for `iti_s`. NaN on trials with neither
    # signal. Aaron 2026-05-21 ruling on Q-iti-1.
    reinforcement_time_s: Series[float] = pa.Field(nullable=True, ge=0.0)
    iti_s: Series[float] = pa.Field(nullable=True, ge=0.0)
    log_iti_s: Series[float] = pa.Field(nullable=True)
    np_delay_time_s: Series[float] = pa.Field(nullable=True, ge=0.0)
    reward_delay_time_s: Series[float] = pa.Field(nullable=True, ge=0.0)
    response_time_s: Series[float] = pa.Field(nullable=True, ge=0.0)

    # Outcome
    reward_delivered: Series[bool] = pa.Field(nullable=True)
    choice: Series[str] = pa.Field(nullable=True, isin=["L", "R"])

    # Derived per-trial scalar (ADR-029). 1.0 if the animal had at least one
    # L and at least one R well-exit event in the pre-poke window of trial k
    # ∪ post-poke window of trial k-1 (matching Matlab Trial.m::computeWSLS,
    # ported via mp_analysis.io._derived._compute_sampled_both_wells).
    # NaN on the first trial of each session (no prior context).
    sampled_both_wells: Series[float] = pa.Field(nullable=True, isin=[0.0, 1.0])

    # Active ``flag_subtype`` values for this trial (ADR-018(B)). Sourced from
    # ``entity_flags.parquet``: interval-level flags whose ``entity_id`` is
    # this ``trial_id``, plus session-level flags transitively expanded to
    # every trial of that session. Always a tuple (possibly empty); never
    # NaN, so consumers can ``len(x)`` without null handling.
    # ``Dataset.view(name, flag_policy='default_view_v1')`` reads this column
    # to drop rows whose tuple is non-empty.
    trial_flags: Series[object] = pa.Field(nullable=False)

    class Config:
        strict = False
        coerce = False


# ---------------------------------------------------------------------------
# view_manifest.parquet  (Phase 4 Pass 2) — one row per materialized view build
# ---------------------------------------------------------------------------


class ViewManifestSchema(DataFrameModel):
    """Validates ``data/tables/view_manifest.parquet`` (Phase 4 Pass 2).

    Per ``DATA_ARCHITECTURE_v0.35.md`` §"view_manifest.parquet"
    lines 624-638. ``Dataset.assert_fresh(view_name)`` recomputes current
    source-table hashes and compares them to ``source_table_hashes_json``
    on the latest row for *view_name*; mismatch raises
    :class:`argus.errors.StaleViewError`.

    Fields ``feature_versions_json`` and ``notes`` are nullable; the rest
    are required. ``view_build_id`` is the primary key.
    """

    view_name: Series[str] = pa.Field(nullable=False)
    view_build_id: Series[str] = pa.Field(unique=True, nullable=False)
    schema_version: Series[str] = pa.Field(nullable=False)
    source_table_hashes_json: Series[str] = pa.Field(nullable=False)
    feature_versions_json: Series[str] = pa.Field(nullable=True)
    flag_policy_id: Series[str] = pa.Field(nullable=False)
    built_at: Series[str] = pa.Field(nullable=False)
    built_by: Series[str] = pa.Field(nullable=False)
    notes: Series[str] = pa.Field(nullable=True)

    class Config:
        strict = False
        coerce = False


# ---------------------------------------------------------------------------
# feature_registry.parquet (Phase 6)
# ---------------------------------------------------------------------------


class FeatureRegistrySchema(DataFrameModel):
    """Validates ``data/tables/feature_registry.parquet``.

    Per ``DATA_ARCHITECTURE_v0.35.md`` §"feature_registry.parquet"
    lines 480-495. Defines allowed scalar features and their semantics.
    Primary key: ``feature_name``. ``feature_class`` ∈ {observed, derived,
    model}; ``dtype`` ∈ {float, int, bool, text}. ``public_alias_kind`` is
    the optional human-facing alias (e.g. ``trial`` when ``entity_kind`` is
    ``interval`` for trial intervals — DATA_ARCHITECTURE:488).
    """

    feature_name: Series[str] = pa.Field(unique=True, nullable=False)
    entity_kind: Series[str] = pa.Field(
        nullable=False, isin=_ENTITY_KIND_VALUES
    )
    public_alias_kind: Series[str] = pa.Field(nullable=True)
    feature_class: Series[str] = pa.Field(
        nullable=False, isin=_FEATURE_CLASS_VALUES
    )
    dtype: Series[str] = pa.Field(nullable=False, isin=_FEATURE_DTYPE_VALUES)
    units: Series[str] = pa.Field(nullable=True)
    description: Series[str] = pa.Field(nullable=False)
    default_view: Series[str] = pa.Field(nullable=True)
    requires_run_record: Series[bool] = pa.Field(nullable=False)
    active: Series[bool] = pa.Field(nullable=False)

    class Config:
        strict = False
        coerce = False


# ---------------------------------------------------------------------------
# entity_features.parquet (Phase 6, partitioned by run_id)
# ---------------------------------------------------------------------------


class EntityFeaturesSchema(DataFrameModel):
    """Validates ``data/tables/entity_features.parquet`` partitions.

    Per ``DATA_ARCHITECTURE_v0.35.md`` §"entity_features.parquet"
    lines 497-515. Stores scalar values for canonical entities.
    Composite key: (``entity_kind``, ``entity_id``, ``feature_name``,
    ``feature_version``). DATA_ARCHITECTURE:515 declares the invariant
    *"Exactly one value column should be populated per row"* — enforced
    here as the dataframe-level check :meth:`exactly_one_value_column`.

    ``source_run_id`` is column-nullable: the spec requires it only for
    ``feature_class='model'`` rows. That row-level rule is enforced at
    write time by :class:`argus.runs.AnalysisRunHandle` (raising
    :class:`argus.errors.ProvenanceError`), not by this schema.
    """

    entity_kind: Series[str] = pa.Field(
        nullable=False, isin=_ENTITY_KIND_VALUES
    )
    entity_id: Series[str] = pa.Field(nullable=False)
    feature_name: Series[str] = pa.Field(nullable=False)
    feature_version: Series[str] = pa.Field(nullable=False)
    value_num: Series[float] = pa.Field(nullable=True)
    value_text: Series[str] = pa.Field(nullable=True)
    value_bool: Series["boolean"] = pa.Field(nullable=True)  # type: ignore[type-arg]
    units: Series[str] = pa.Field(nullable=True)
    source_run_id: Series[str] = pa.Field(nullable=True)
    quality_status: Series[str] = pa.Field(
        nullable=False, isin=_QUALITY_STATUS_VALUES
    )
    created_at: Series[str] = pa.Field(nullable=False)

    @pa.dataframe_check
    def exactly_one_value_column(cls, df) -> "Series[bool]":  # type: ignore[override]
        """One and only one of value_num / value_text / value_bool per row.

        Per DATA_ARCHITECTURE:515. Returns a per-row boolean Series; pandera
        flags any row that returns False.
        """
        num_present = df["value_num"].notna().astype(int)
        text_present = df["value_text"].notna().astype(int)
        bool_present = df["value_bool"].notna().astype(int)
        return (num_present + text_present + bool_present) == 1

    class Config:
        strict = False
        coerce = False


# ---------------------------------------------------------------------------
# flag_policies.parquet (Phase 6)
# ---------------------------------------------------------------------------


class FlagPoliciesSchema(DataFrameModel):
    """Validates ``data/tables/flag_policies.parquet``.

    Per ``DATA_ARCHITECTURE_v0.35.md`` §"flag_policies.parquet"
    lines 584-604. Named, versioned rules for resolving flags during
    selection, loading, aggregation, and modeling. ``rules_json`` maps
    flag types (``exclude``, ``artifact``, ``low_quality``,
    ``manual_review_required``, ``provisional_annotation``) to actions
    (``drop``, ``warn``, ``retain``, ``drop_for_inferential``).

    ``policy_id`` is the primary key; the seed row is ``default_view_v1``
    (per ROADMAP §5 Phase 6 line 287).
    """

    policy_id: Series[str] = pa.Field(unique=True, nullable=False)
    description: Series[str] = pa.Field(nullable=False)
    rules_json: Series[str] = pa.Field(nullable=False)
    created_at: Series[str] = pa.Field(nullable=False)
    active: Series[bool] = pa.Field(nullable=False)

    class Config:
        strict = False
        coerce = False


# ---------------------------------------------------------------------------
# analysis_runs.parquet (Phase 6)
# ---------------------------------------------------------------------------


class AnalysisRunsSchema(DataFrameModel):
    """Validates ``data/tables/analysis_runs.parquet``.

    Per ``DATA_ARCHITECTURE_v0.35.md`` §"analysis_runs.parquet"
    lines 606-622. Mandatory provenance record for derived outputs.
    Primary key: ``run_id``. ``input_hash`` is the hash of source IDs +
    feature versions + flag policy + schema versions (computed by
    :mod:`argus.provenance`). ``output_kind`` ∈ {feature, figure, table,
    model, artifact} per DATA_ARCHITECTURE:621 (the spec's "etc." is
    reserved for future kinds like ``embedding`` / ``view``; extending
    requires an ADR).

    Phase 6 writes only ``output_kind='feature'`` rows. When
    ``write_events`` / ``write_intervals`` go concrete in Phase 7 they
    log to ``analysis_runs`` with ``output_kind='table'`` (they write to
    canonical ``events.parquet`` / ``intervals.parquet``).
    """

    run_id: Series[str] = pa.Field(unique=True, nullable=False)
    run_name: Series[str] = pa.Field(nullable=True)
    code_version: Series[str] = pa.Field(nullable=False)
    # Phase 6 close-out audit F4: ROADMAP §5 Phase 6 line 303 — "AnalysisRun
    # captures git commit + dirty flag + package versions." git_commit lands
    # in code_version; the remaining three columns persist the rest of
    # capture_environment()'s output so the captured state is recoverable
    # from the parquet row (not only the in-memory handle).
    code_dirty: Series[bool] = pa.Field(nullable=False)
    argus_version: Series[str] = pa.Field(nullable=False)
    python_version: Series[str] = pa.Field(nullable=False)
    created_at: Series[str] = pa.Field(nullable=False)
    created_by: Series[str] = pa.Field(nullable=False)
    parent_run_id: Series[str] = pa.Field(nullable=True)
    parameters_json: Series[str] = pa.Field(nullable=False)
    input_hash: Series[str] = pa.Field(nullable=False)
    flag_policy_id: Series[str] = pa.Field(nullable=False)
    output_kind: Series[str] = pa.Field(
        nullable=False, isin=_OUTPUT_KIND_VALUES
    )
    notes: Series[str] = pa.Field(nullable=True)

    class Config:
        strict = False
        coerce = False


# ---------------------------------------------------------------------------
# clock_sources.parquet  (Phase 8)
# ---------------------------------------------------------------------------


class ClockSourcesSchema(DataFrameModel):
    """Validates ``data/tables/clock_sources.parquet``.

    # SPEC: DATA_ARCHITECTURE_v0.35.md §"clock_sources.parquet" lines 290-299
    # SPEC: DATA_ARCHITECTURE_v0.35.md §"Required clock tables" lines 1059-1069

    Catalogs every hardware/task/video/ephys clock observed in a session.
    Cardinality is unconstrained at the schema level — a behavioral-only
    session typically has a single ``task`` clock row; a photometry session
    adds a ``photometry`` row. Multi-source merging beyond {task, photometry}
    is deferred (DEFERRED #18).

    The canonical spec defines this table **twice** with conflicting columns:
    the early §290-299 carries ``clock_name`` (no ``source_file_id`` /
    ``nominal_rate_hz``); the authoritative "v0.35 additions" §1059-1069 — the
    same section that governs the sibling ``clock_transforms`` — carries
    ``source_file_id`` + ``nominal_rate_hz`` (no ``clock_name``). Per **ADR-037**
    this schema is the **union** of both: every column from both definitions is
    present, so it satisfies either reading. ``source_file_id`` (the raw file
    whose native timestamps define the clock) strengthens lineage and is
    populated at ingest; ``nominal_rate_hz`` carries the photometry sampling
    rate.
    """

    clock_id: Series[str] = pa.Field(unique=True, nullable=False)
    session_id: Series[str] = pa.Field(nullable=False)
    clock_name: Series[str] = pa.Field(nullable=False)
    source_file_id: Optional[Series[str]] = pa.Field(
        nullable=True,
        description=(
            "Raw source file whose native timestamps define this clock "
            "(DATA_ARCHITECTURE_v0.35.md line 1065). FK -> raw_files.raw_file_id. "
            "Photometry clock -> the Doric file; task clock -> the behavioral "
            "CSV. Nullable so a clock with no single source file (or a "
            "behavioral-only legacy row) does not break ingest."
        ),
    )
    clock_type: Series[str] = pa.Field(
        nullable=False,
        description=(
            "Clock subtype. SPEC examples "
            "(DATA_ARCHITECTURE_v0.35.md line 297): task, photometry, video, "
            "ephys, etc. Open vocabulary — no `isin` constraint so Phase 8+/"
            "Horizon 2 workflows (lfp, video_pose, imaging, ...) do not "
            "require schema changes. Same convention as `interval_type` / "
            "`event_type` per A0b audit."
        ),
    )
    native_units: Series[str] = pa.Field(nullable=False)
    nominal_rate_hz: Optional[Series[float]] = pa.Field(
        nullable=True,
        description=(
            "Nominal sampling rate (DATA_ARCHITECTURE_v0.35.md line 1068). "
            "Populated for dense-uniform clocks (photometry); NULL for "
            "event-timestamped clocks (task)."
        ),
    )
    notes: Series[str] = pa.Field(nullable=True)

    class Config:
        strict = False
        coerce = False


# ---------------------------------------------------------------------------
# session_alignment.parquet  (Phase 8)
# ---------------------------------------------------------------------------


class SessionAlignmentSchema(DataFrameModel):
    """Validates ``data/tables/session_alignment.parquet``.

    # SPEC: DATA_ARCHITECTURE_v0.35.md §"session_alignment.parquet" lines 301-321

    Session-level summary of how the canonical session clock relates to a
    reference clock source. The detailed per-source clock contract lives in
    ``clock_transforms``. Loaders may refuse inferential loading when
    ``status != 'approved'`` — see ``RequireApprovedAlignment`` /
    ``AllowProvisionalAlignment`` / ``RejectFailedAlignment`` in
    ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` line 905.

    The ``status`` vocabulary is a closed controlled vocabulary
    (``approved`` | ``provisional`` | ``failed``). The "transform written
    but no human review yet" state is encoded as
    ``status='provisional', approved_by=NULL`` — resolved 2026-05-28
    (PROGRESS.md journal). No 4th ``unverified`` value: it would duplicate
    the ``approved_by IS NULL`` signal and has no slot in the alignment
    policy trio.
    """

    alignment_id: Series[str] = pa.Field(unique=True, nullable=False)
    session_id: Series[str] = pa.Field(nullable=False)
    reference_clock_id: Series[str] = pa.Field(nullable=False)
    method: Series[str] = pa.Field(
        nullable=False,
        description=(
            "Alignment method. SPEC examples "
            "(DATA_ARCHITECTURE_v0.35.md line 308): TTL solve, pulse "
            "matching, drift fit, manual, etc. Open vocabulary."
        ),
    )
    transform_model: Series[str] = pa.Field(
        nullable=False,
        description=(
            "Transform model. SPEC examples "
            "(DATA_ARCHITECTURE_v0.35.md line 309): constant offset, "
            "affine drift, piecewise fit, etc. Open vocabulary."
        ),
    )
    # Optional (not required): a pre-ADR-039 materialized table or a hand-built
    # fixture may omit `scale`; loaders treat its absence as an identity
    # transform (scale=1, offset=0). Real ingest_clock_alignment always writes
    # it. (ADR-039.)
    scale: Optional[Series[float]] = pa.Field(
        nullable=True,
        description=(
            "Affine clock-transform slope (ADR-039): "
            "device_time_s = scale * session_time_s + offset_s. 1.0 for a "
            "pure-offset transform; NaN for status='failed'. `offset_s` is "
            "session-parameterized (folds the events' trial_start_ts origin)."
        ),
    )
    offset_s: Series[float] = pa.Field(nullable=False)
    max_residual_error_ms: Series[float] = pa.Field(nullable=True)
    rms_residual_error_ms: Series[float] = pa.Field(nullable=True)
    valid_start_time_s: Series[float] = pa.Field(nullable=False, ge=0.0)
    valid_end_time_s: Series[float] = pa.Field(nullable=True)
    status: Series[str] = pa.Field(
        nullable=False,
        isin=["approved", "provisional", "failed"],
    )
    computed_by: Series[str] = pa.Field(nullable=False)
    approved_by: Series[str] = pa.Field(nullable=True)
    software_version: Series[str] = pa.Field(nullable=False)
    created_at: Series[str] = pa.Field(nullable=False)

    class Config:
        strict = False
        coerce = False


# ---------------------------------------------------------------------------
# clock_transforms.parquet  (Phase 8)
# ---------------------------------------------------------------------------


class ClockTransformsSchema(DataFrameModel):
    """Validates ``data/tables/clock_transforms.parquet``.

    # SPEC: DATA_ARCHITECTURE_v0.35.md §"clock_transforms.parquet" lines 1071-1085

    Detailed per-source clock contract: how each native clock maps to the
    canonical session clock. ``parameters_json`` carries transform-specific
    fields (offset, drift coefficients, piecewise knots) so the schema does
    not pre-allocate transform-shape columns.

    ``status`` shares the same closed vocabulary as ``session_alignment``.
    """

    clock_transform_id: Series[str] = pa.Field(unique=True, nullable=False)
    session_id: Series[str] = pa.Field(nullable=False)
    source_clock_id: Series[str] = pa.Field(nullable=False)
    target_clock_id: Series[str] = pa.Field(nullable=False)
    method: Series[str] = pa.Field(
        nullable=False,
        description=(
            "Transform method. SPEC examples "
            "(DATA_ARCHITECTURE_v0.35.md line 1079): offset, TTL fit, "
            "pulse matching, drift model, piecewise affine. Open vocabulary."
        ),
    )
    parameters_json: Series[str] = pa.Field(nullable=False)
    residual_error_ms: Series[float] = pa.Field(nullable=True)
    status: Series[str] = pa.Field(
        nullable=False,
        isin=["approved", "provisional", "failed"],
    )
    source_run_id: Series[str] = pa.Field(nullable=True)

    class Config:
        strict = False
        coerce = False


# ---------------------------------------------------------------------------
# streams.parquet  (Phase 8)
# ---------------------------------------------------------------------------


class StreamsSchema(DataFrameModel):
    """Validates ``data/tables/streams.parquet``.

    # SPEC: DATA_ARCHITECTURE_v0.35.md §"streams.parquet" lines 323-340

    Per-stream registry: one row per (session, channel) pair. Carries the
    minimum metadata needed for downstream loaders to materialize aligned
    signal windows: ``alignment_id`` (FK to ``session_alignment``) anchors
    the stream to canonical session time; ``backend_path`` is the
    session-store-internal path. Sample data itself lives in the session
    store (HDF5), not here.

    Phase-8 scope (per 2026-05-28 Block 1 contract): the canonical 12
    columns only. Roadmap-line-333 extras (``t0_session_time_s``,
    ``indicator``, ``region``) deferred — ``t0_session_time_s`` is a
    session-store HDF5 attribute per DATA_ARCHITECTURE line 694;
    indicator+region are conveyed via ``stream_name`` per
    CODE_EXAMPLES_v0.35.md convention (e.g. ``DA_L``, ``GCaMP_NAc``).

    ``sampling_kind`` and ``quality_status`` are closed controlled
    vocabularies enforced by ``isin`` — spec literals from lines 331
    and 337. ``modality`` is open vocabulary (precedent: ``clock_type``)
    so new modalities don't require schema changes.
    """

    stream_id: Series[str] = pa.Field(unique=True, nullable=False)
    session_id: Series[str] = pa.Field(nullable=False)
    stream_name: Series[str] = pa.Field(
        nullable=False,
        description=(
            "Stream name. SPEC examples "
            "(DATA_ARCHITECTURE_v0.35.md line 329): DA_L, position_xy, "
            "CA1_LFP. Open vocabulary; per CODE_EXAMPLES convention, "
            "embeds indicator + region (e.g. GCaMP_NAc)."
        ),
    )
    modality: Series[str] = pa.Field(
        nullable=False,
        description=(
            "Stream modality. SPEC examples "
            "(DATA_ARCHITECTURE_v0.35.md line 330): photometry, lfp, "
            "video_pose, speed, ephys_rate, spike_times, etc. Open "
            "vocabulary."
        ),
    )
    sampling_kind: Series[str] = pa.Field(
        nullable=False,
        isin=["dense_uniform", "dense_irregular", "sparse_timestamps", "ragged"],
    )
    n_channels: Series[int] = pa.Field(nullable=True, ge=1)
    sample_rate_hz: Series[float] = pa.Field(nullable=True)
    units: Series[str] = pa.Field(nullable=False)
    alignment_id: Series[str] = pa.Field(nullable=False)
    backend_path: Series[str] = pa.Field(nullable=False)
    quality_status: Series[str] = pa.Field(
        nullable=False,
        isin=["ok", "warning", "failed"],
    )
    notes: Series[str] = pa.Field(nullable=True)

    class Config:
        strict = False
        coerce = False


# ---------------------------------------------------------------------------
# analysis_grids.parquet  (Phase 8)
# ---------------------------------------------------------------------------


class AnalysisGridsSchema(DataFrameModel):
    """Validates ``data/tables/analysis_grids.parquet``.

    # SPEC: DATA_ARCHITECTURE_v0.35.md §"analysis_grids.parquet" lines 1091-1104

    A named, versioned target time axis (or bin scheme) that snippet/segment
    loaders project streams onto. One row per registered grid. The materialized
    ``time_axis_s`` array is NOT stored here — ``time_axis_hash`` stands in for
    it (the axis is deterministically rebuildable from
    ``window_start_s``/``window_end_s`` + ``sample_rate_hz`` for sampled grids).

    Phase-8 scope (ADR-035): only ``grid_type='sampled_time_axis'`` is
    *constructed* (the lab's photometry need); ``bin_edges`` and
    ``normalized_interval`` are admitted by the ``grid_type`` vocabulary so no
    migration is needed when a spikes/LFP/segments consumer arrives, but their
    axis construction is deferred (DEFERRED.md #23). ``sample_rate_hz`` is
    populated for sampled grids and ``bin_width_s`` for binned grids — both are
    nullable at the schema level because different grid types populate
    different ones (SPEC lines 1100-1101).
    """

    grid_id: Series[str] = pa.Field(unique=True, nullable=False)
    grid_type: Series[str] = pa.Field(
        nullable=False,
        isin=["sampled_time_axis", "bin_edges", "normalized_interval"],
    )
    anchor_role: Series[str] = pa.Field(nullable=True)
    window_start_s: Series[float] = pa.Field(nullable=True)
    window_end_s: Series[float] = pa.Field(nullable=True)
    sample_rate_hz: Series[float] = pa.Field(nullable=True, gt=0)
    bin_width_s: Series[float] = pa.Field(nullable=True, gt=0)
    n_samples: Series[int] = pa.Field(nullable=True, ge=1)
    time_axis_hash: Series[str] = pa.Field(nullable=True)
    approved: Series[bool] = pa.Field(nullable=False)

    class Config:
        strict = False
        coerce = False


SCHEMA_REGISTRY: dict[str, type[DataFrameModel]] = {
    "animals": AnimalsSchema,
    "groups": GroupsSchema,
    "tasks": TasksSchema,
    "sessions": SessionsSchema,
    "interventions": InterventionsSchema,
    "session_subjects": SessionSubjectsSchema,
    "raw_files": RawFilesSchema,
    "ingest_runs": IngestRunsSchema,
    "session_source_files": SessionSourceFilesSchema,
    "intervals": IntervalsSchema,
    "events": EventsSchema,
    "entity_relations": EntityRelationsSchema,
    "source_record_map": SourceRecordMapSchema,
    "task_schemas": TaskSchemasSchema,
    "entity_flags": EntityFlagsSchema,
    "feature_registry": FeatureRegistrySchema,
    "entity_features": EntityFeaturesSchema,
    "flag_policies": FlagPoliciesSchema,
    "analysis_runs": AnalysisRunsSchema,
    "trials": TrialsViewSchema,
    "view_manifest": ViewManifestSchema,
    "clock_sources": ClockSourcesSchema,
    "session_alignment": SessionAlignmentSchema,
    "clock_transforms": ClockTransformsSchema,
    "streams": StreamsSchema,
    "analysis_grids": AnalysisGridsSchema,
}


def get_schema(name: str) -> Optional[type[DataFrameModel]]:
    """Return the registered schema for *name*, or ``None`` if absent.

    Returning ``None`` (rather than raising) lets :mod:`argus.tables`
    read tables whose schemas haven't been written yet during the
    migration, while still validating the ones that have.
    """
    return SCHEMA_REGISTRY.get(name)


# ---------------------------------------------------------------------------
# Schema-driven dtype conformance
# ---------------------------------------------------------------------------
#
# Canonical tables are validated against the pandera schemas above. Empty
# tables — an experiment with no exclusion flags, a session with no blocks,
# a catalog with no interventions — are a normal, recurring state once the
# lab adds many experiments. Constructing an empty table with the wrong
# column dtypes (e.g. ``pd.Series(dtype="object")`` for a ``Series[bool]``
# column) silently violates the schema, and the violation only surfaces
# later when a view or reader validates the table.
#
# These helpers make every canonical write conform to its schema *by
# construction*, driven by the single source of truth (the schemas above),
# so the deterministic-rebuild gate (MIGRATION_PLAN_v0.35.md §Stage A:
# "trial view rebuilds deterministically from intervals/events/features")
# holds for any catalog — not just ones that happen to populate every table.


def _empty_dtype_for(dtype):
    """Exact pandas dtype for an empty column declared as pandera *dtype*.

    String/text columns become ``object`` (pandera's string check validates
    object dtype, and pandas has no fixed-width str). Every other column uses
    the schema's *own* underlying dtype — numpy (``bool``, ``int64``,
    ``float64``, ``datetime64``) or pandas extension (``BooleanDtype``,
    ``Int64Dtype``) — so an empty frame matches the schema exactly. ``bool``
    is the dtype that actually bites: an empty ``object`` column fails
    ``Series[bool]``.
    """
    underlying = getattr(dtype, "type", None)
    if underlying is None:
        return object
    if isinstance(underlying, np.dtype) and underlying.kind in ("U", "S", "O"):
        return object
    return underlying


def _is_strict_numeric(dtype) -> bool:
    """True if *dtype* is bool/int/float — the kinds worth coercing in data."""
    underlying = getattr(dtype, "type", None)
    if underlying is None:
        return False
    try:
        return bool(
            pd.api.types.is_bool_dtype(underlying)
            or pd.api.types.is_integer_dtype(underlying)
            or pd.api.types.is_float_dtype(underlying)
        )
    except (TypeError, ValueError):
        return False


def empty_table(name: str) -> Optional[pd.DataFrame]:
    """Return an empty DataFrame whose columns match table *name*'s schema dtypes.

    Returns ``None`` for tables with no registered schema (validation
    deferred during the migration — mirrors :func:`get_schema`).
    """
    model = get_schema(name)
    if model is None:
        return None
    schema = model.to_schema()
    cols: dict[str, pd.Series] = {}
    for col, dtype in schema.dtypes.items():
        cols[col] = pd.Series([], dtype=_empty_dtype_for(dtype))
    return pd.DataFrame(cols)


def conform_to_schema(df: pd.DataFrame, name: str) -> pd.DataFrame:
    """Return *df* coerced to table *name*'s schema dtypes where safe.

    No-op for tables without a registered schema. For an **empty** frame this
    rebuilds the columns with correct dtypes (the bug this guards against),
    preserving any extra columns ``df`` carries (schemas are ``strict=False``).
    For a **non-empty** frame — which already conforms, since it would
    otherwise fail validation on read — only strict numeric/bool columns are
    coerced, and only when they carry no nulls. Object/string columns are left
    untouched. A fractional float destined for an integer column raises rather
    than silently truncating — a data/ingest bug should surface loudly, not be
    rounded away.
    """
    model = get_schema(name)
    if model is None:
        return df
    schema = model.to_schema()

    if df.empty:
        base = empty_table(name)
        # Preserve column order and any extra (non-schema) columns df carries.
        for col in df.columns:
            if col not in base.columns:
                base[col] = pd.Series([], dtype=df[col].dtype)
        return base[[*df.columns]] if set(df.columns) == set(base.columns) else base

    out = df.copy()
    for col, dtype in schema.dtypes.items():
        if col not in out.columns or not _is_strict_numeric(dtype):
            continue
        if out[col].isna().any():
            # Don't risk corrupting/raising when casting nulls; the column
            # already validates on read, so leave it as-is.
            continue
        target = _empty_dtype_for(dtype)
        # Refuse to *silently* truncate fractional floats into an integer
        # column — that corrupts data invisibly. No live ingest path feeds
        # fractional values to an int column today; this guard turns a latent
        # foot-gun into a loud error if one ever does.
        if pd.api.types.is_integer_dtype(target) and pd.api.types.is_float_dtype(
            out[col]
        ):
            fractional = out[col] % 1 != 0
            if fractional.any():
                bad = out.loc[fractional, col].iloc[0]
                raise ValueError(
                    f"conform_to_schema({name!r}): column {col!r} is declared "
                    f"integer but holds non-integer value {bad!r}; refusing to "
                    f"truncate (this indicates a data/ingest bug)."
                )
        try:
            out[col] = out[col].astype(target)
        except (ValueError, TypeError):
            continue
    return out
