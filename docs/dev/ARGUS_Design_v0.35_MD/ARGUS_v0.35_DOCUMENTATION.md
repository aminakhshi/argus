# ARGUS v0.35 Combined Documentation


---

<!-- README_v0.35.md -->

# ARGUS Design v0.35 — Python Reference Documentation

**ARGUS** = **Gruber Lab Analysis Machine**.

This folder contains the Python-oriented ARGUS v0.35 design set. It updates the v0.2 design with explicit raw-file provenance, stream alignment, analysis grids, projection specs, and projection-cache rules. The goal remains boring and non-negotiable: prevent plausible wrong answers before making the API pleasant. Humanity may survive another day.

## Files

- `DATA_ARCHITECTURE_v0.35.md` — canonical tables, raw-file provenance, session store, stream alignment, grids, projections, caches, and safety rules
- `ANALYSIS_OPERATIONS_v0.35.md` — Python analysis API, selections, loaders, grids, projection specs, provenance, and shape rules
- `FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md` — Python classes, dataclasses, specs, and required public functions
- `CODE_EXAMPLES_v0.35.md` — worked Python examples for behavior, photometry, file provenance, alignment, grids, video, spikes, and LFP
- `MIGRATION_PLAN_v0.35.md` — implementation order: behavior, photometry, video, ensemble spikes, local fields
- `IMPLEMENTATION_CONTRACT_v0.35.md` — required invariants, test gates, schemas, and acceptance criteria
- `AI_DESIGN_CONTEXT_v0.35.md` — AI-facing safety model and guidance
- `CONVERSATION_DESIGN_CONTEXT_v0.35.md` — compact rationale and user requirements
- `TODO_v0.35.md` — remaining work
- `CHANGELOG_v0.35.md` — summary of changes from v0.2
- `FILE_MANIFEST_v0.35.md` — file list and checksums

## Primary decisions in v0.35

1. Do not link modalities by folder co-location. Use `raw_files`, `ingest_runs`, `session_source_files`, and `source_record_map`.
2. Do not force all modalities into universal bins at ingest. Store native or near-native streams and project them onto named analysis grids.
3. Do not let analysis code resample ad hoc on every run. Use named `analysis_grids`, `projection_specs`, and cache manifests.
4. Do not return unlabeled arrays. Every loaded object carries entity IDs, stream IDs, time axes, masks, grid/projection identifiers, and provenance.
5. Do not trust materialized views as ontology. They are convenience outputs with `view_manifest` records.

## Recommended Python stack

- Tables: Parquet + DuckDB + PyArrow, with Polars or pandas at the API edge
- Session store: HDF5 first, Zarr later if chunked/cloud access matters
- Validation: dataclasses/Pydantic-style specs, Pandera or custom schema checks, pytest/hypothesis
- Numeric work: NumPy/SciPy/statsmodels/scikit-learn; optional Numba/JAX/PyTorch only behind ARGUS-approved artifact interfaces

## Implementation order

1. Behavior-only core
2. Photometry streams and reward/cue/trial snippets
3. Video position and pose streams
4. Ensemble spike support and binned-rate artifacts
5. Local field potentials, spectral features, coherence, and spike-field locking

The data architecture is deliberately language-neutral so Python, Julia, R, and MATLAB users can consume approved views and artifacts. Canonical writes must go through ARGUS APIs. Yes, this is strict. The alternative is a museum of untraceable CSVs.

## v0.35 operational hardening update

ARGUS v0.35 is a targeted Python-side update that mirrors the operational fixes added to ARGUSj v0.41. It does not change the core ARGUS ontology. The system remains session-centered, event/interval-driven, trial-friendly, and provenance-first.

The v0.35 update adds four implementation rules:

1. Low-level projection calls should use named policy bundles, not long argument lists of individual policies.
2. Exploratory draft runs must be ephemeral and cleanable.
3. Promotion from draft to durable `AnalysisRun` must be bound to a callable or registered analysis script, not arbitrary notebook state.
4. Canonical writes must be append-only and partitioned by `run_id`, `ingest_run_id`, or `build_id`, rather than concurrent writes into one master Parquet file.

These are operational fixes, not philosophical upgrades. The philosophy remains: make the wrong thing hard, and the common thing tolerable.


## v0.35 additions

This release adds registry-ready function hooks and a formal derived-data/artifact dependency model. Registered functions remain optional for quick exploration but are required by policy for publication-grade and future AI-executed analyses.

## v0.35 focus

This version removes decorator-style provenance as an authoritative mechanism, adds promotion-time source/environment capture, adds contract generation from successful promoted runs, and formalizes partition compaction for append-only tables.

## v0.35 documentation structure note

This version restores and preserves the prior full document structure, including architecture and implementation-plan files. It also adds `INTENT_SCOPE_OVERVIEW_v0.35.md`, a concise verbal overview of intent, scope, modalities, risks, and the overall design scheme.

The type/API specification has been expanded with a comprehensive object, type, and function inventory. Individual table fields remain documented in the architecture and implementation contract rather than repeated in the inventory.


---

<!-- INTENT_SCOPE_OVERVIEW_v0.35.md -->

# ARGUS v0.35 — Intent, Scope, Risks, and Overall Scheme

## Intent

ARGUS is the Python-oriented implementation of the Gruber Lab Analysis Machine: a safe, trial-friendly, session-centered analysis framework for multimodal neuroscience. The goal is to make common behavioral and neural analyses easy while preventing silent errors from misaligned clocks, wrong joins, stale derived data, undocumented exclusions, and untraceable intermediate results.

ARGUS is not intended to be a loose notebook helper. It is a structured analysis layer that lets humans explore quickly, then promote useful analyses into durable, reproducible artifacts. Quick exploration remains allowed through `DraftRun`; durable and publication-grade outputs require stronger provenance.

## Scope and signaling modalities

The core scope is rodent neuroscience experiments that combine behavioral tasks and neural recordings across many animals, sessions, blocks, trials, and treatment conditions. The first implementation focuses on behavior, then adds photometry, video, ensemble spikes, and local fields.

Supported or planned modalities include:

- behavioral events from custom rigs: cues, responses, rewards, licks, trial starts, trial ends, block transitions;
- trial and block intervals for operant tasks;
- photometry streams from multiple colors, channels, and brain regions;
- video-derived position, speed, orientation, zone occupancy, and later pose features;
- single-unit spike timestamps and binned firing-rate representations;
- ensemble features such as population matrices, functional connectivity, and latent trajectories;
- local field potentials, spectral power, coherence, and spike-field measures;
- treatments, interventions, drugs, optogenetic stimulation, and task epochs;
- post-hoc derived scalar features and multivariate artifacts used in longitudinal and cross-experiment analyses.

The system remains neuroscience-specific in its first product form. It does not try to become a general-purpose analytics platform in this document set.

## Primary problems the design prevents

The main threat is not code crashing. The main threat is code producing plausible but wrong results. The design specifically guards against:

- row-position alignment between behavior and photometry;
- off-by-one trial indexing;
- linking raw files merely because they are in the same folder;
- misaligned clocks from different acquisition systems;
- drift, offset, and sync errors between behavioral, photometry, video, spike, and LFP equipment;
- inconsistent vector lengths from streams sampled at different rates;
- silent resampling differences across runs;
- unapproved alignment being used for inferential loading;
- event-grain data being joined directly to trial-grain or animal-grain data;
- stale materialized views;
- stale feature versions;
- hidden data exclusion or deletion;
- exploratory intermediate files becoming permanent without provenance;
- durable artifacts with no traceable code, parameters, environment, inputs, or parent artifacts;
- append-only partitions accumulating until read performance decays.

## High-level scheme

ARGUS uses session time as the shared coordinate system. Behavioral events, trial intervals, photometry traces, video streams, spikes, and LFP are all mapped into validated session time through explicit alignment records. Trials are represented canonically as interval entities, while a human-friendly `trials` view is generated for ordinary trial analysis.

Raw files are registered first. File identity is based on stable IDs and content hashes, not folder location. Ingestion creates canonical metadata tables, events, intervals, stream records, source-record maps, and alignment records. Heavy streams live in a session store and are accessed only through loaders.

Different sampling rates are handled by separating clock alignment from analysis grids. Native or near-native streams are stored once. Analyses request named `TimeGrid`, `BinGrid`, or `NormalizedGrid` objects plus named projection specifications. Common projections may be cached, but caches are rebuildable artifacts rather than truth.

Selections and groupings carry typed entity IDs. A `Grouping{Trial}` can represent wins versus losses, win-stay versus lose-shift, block bins, or custom trial groups, and the same object is interpreted by loaders, plotting, aggregation, and statistics functions. This avoids parallel arrays and manually synchronized labels.

Derived outputs are separated by kind. Scalar values attached to entities are written as `EntityFeature` partitions. Matrices, snippets, latent scores, models, trajectories, figures, and cross-experiment datasets are written as `AnalysisArtifact` records and artifact files. Draft outputs remain in scratch space until explicitly promoted. Durable outputs record run provenance, function/source information when available, input hashes, parameter hashes, environment hashes, parent artifacts, and table partition lineage.

The design favors low-friction exploration, but durable science must be auditable. Computers are already fast at being wrong; ARGUS exists to make being wrong less convenient.


---

<!-- DATA_ARCHITECTURE_v0.35.md -->

# ARGUS v0.35 - Data Architecture

This document defines the canonical data architecture for **ARGUS** (**Gruber Lab Analysis Machine**) v0.35, a multimodal neuroscience analysis framework intended for human analysts and future AI-assisted analysis.

The dominant workload is still trial-based behavior with many sessions, blocks, cues, responses, rewards, interventions, photometry, and electrophysiology. The architecture must also support continuous and non-trial workflows such as open field, fear/cue, social interaction, sleep, replay/reactivation, video tracking, force/EMG, LFP, imaging, and post-mortem assays.

The v0.35 design keeps the v0.35 center of gravity: **session time is canonical; events and intervals are canonical annotations; trials are interval subtypes surfaced through a convenient view**. It adds stricter contracts so the implementation is less likely to produce plausible but incorrect analyses.

---

## Executive summary

ARGUS v0.35 is organized around these principles:

1. **Session time is the canonical coordinate.** All aligned streams, events, intervals, and snippets refer to a validated session clock.
2. **Events and intervals are canonical annotations.** Trials, blocks, sleep epochs, cue epochs, stimulation epochs, zone visits, and candidate replay windows are intervals. Cues, responses, rewards, licks, ripple peaks, and stimulation onsets are events.
3. **Trials are important but not universal.** A trial is an interval where `interval_type == 'trial'`. Public APIs may expose `trial` as a friendly alias, but the canonical grain remains `interval`.
4. **Relations are explicit.** Cross-grain operations use `entity_relations`, not row order or implicit joins.
5. **Task schemas define pivots and anchors.** Trial views and named anchors are generated from schemas with cardinality and missing-data rules.
6. **Heavy streams live in one session store.** Photometry, LFP, video-derived position, pose, dense firing rates, and sparse timestamps are loaded only through public loaders.
7. **Scalar features and high-dimensional artifacts are separate.** `EntityFeature` handles scalar values. Matrices, embeddings, spectrograms, connectivity matrices, manifolds, and omics matrices are artifacts.
8. **Flags are reversible and policy-resolved.** Canonical rows are not deleted to exclude data. Analyses use named flag policies.
9. **Views are disposable and manifest-tracked.** Materialized views are ergonomic caches built from canonical tables and feature/artifact records.
10. **Provenance is mandatory.** Derived features, modeled outputs, figures, tables, and artifacts reference an `AnalysisRun`.

---

## Design goals and priority order

1. **Prevent errant results.** The system must prevent or loudly expose silent misalignment, illegal joins, stale features, stale exclusions, ambiguous anchors, and wrong aggregation grain.
2. **Maintain high usability.** Trial-based workflows should still feel like working with a familiar trial table and simple helper methods.
3. **Keep the public interface simple.** Complexity should live in ingestion, validation, and view building, not in every notebook.
4. **Generalize to continuous workflows.** Open field, fear/cue, sleep, social interaction, video, and LFP should fit without fake trials.
5. **Support future modalities.** New data types should attach as streams, annotations, scalar features, artifacts, assay matrices, or interventions.
6. **Prepare for AI-assisted analysis.** The API must encode safety boundaries that a future AI assistant can follow and audit.

---

## Logical layers

| Layer | Purpose | Typical storage |
|---|---|---|
| Raw | Immutable acquisition output | Vendor/task/video files |
| Session store | Aligned dense, sparse, and ragged streams | HDF5 initially, backend-neutral API |
| Canonical tables | Metadata, clocks, annotations, relations, features, flags, provenance | Parquet + DuckDB |
| Artifacts | Matrices, embeddings, models, spectrograms, connectivity, reports | Parquet, HDF5/Zarr, model files |
| Materialized views | Human-friendly wide tables | Parquet |
| Outputs | Figures, summaries, exported reports | Results directories linked to `run_id` |

Recommended pipeline:

```text
raw files
  -> ingestion and canonical IDs
  -> clock solving and alignment validation
  -> session store + stream registry
  -> event/interval extraction
  -> relation construction
  -> feature and artifact computation
  -> manifest-tracked materialized views
  -> analysis runs and outputs
```

---

## Canonical identity rules

### Required entity kinds

| Kind | Meaning |
|---|---|
| `group` | Experimental group |
| `animal` | Biological subject |
| `session` | Recorded or behavior-only session |
| `subject_session` | Animal participating in a session, for multi-animal work |
| `stream` | Dense, sparse, or ragged data stream |
| `unit` | Recorded unit or ROI-like neural source |
| `interval` | Bounded span of session time |
| `event` | Point-like timestamp |
| `feature_matrix` | Matrix-like derived or observed data artifact |
| `artifact` | Generic non-scalar output |
| `run` | Analysis/provenance record |

### Trial identity

A trial is **not** a second canonical grain. It is an interval subtype:

```text
entity_kind = 'interval'
interval_type = 'trial'
```

The public API may allow:

```python
ds.select('trial', ...)
```

but internally this resolves to:

```python
ds.select('interval', "interval_type == 'trial' and ...")
```

A `trial_id` alias may be exposed in `trials.parquet`, but it must equal the canonical `interval_id` for that row.

### ID examples

| Entity | Example |
|---|---|
| `animal_id` | `P1234` |
| `session_id` | `P1234_S014` |
| `stream_id` | `P1234_S014__DA_L` |
| `interval_id` | `P1234_S014__I000238` |
| `trial_id` alias | `P1234_S014__T0342`, stored as interval ID or stable alias mapped to interval ID |
| `event_id` | `P1234_S014__E001942` |
| `unit_id` | `P1234_S014__probe0_u042` |
| `artifact_id` | `ART_2026_04_24_0007` |
| `run_id` | `RUN_2026_04_24_0017` |

Rules:

1. IDs are stable once assigned.
2. IDs are never inferred from row position.
3. Every table declares entity kind for ID columns.
4. Ordered analyses use explicit order columns or ordered selections.
5. Cross-grain operations require `entity_relations` or a documented relation builder.

---

## Time model

### Canonical time

Each session has a canonical session clock. User-facing times may be expressed in seconds, but exact comparisons and indexing should use integer time.

Required convention:

```text
Intervals use [start_time, end_time)
```

That means the start is inclusive and the end is exclusive. An event exactly at `end_time` is not inside the interval. This prevents double-assignment for adjacent intervals, which is tedious but less tedious than discovering boundary bugs after publication.

### Recommended fields

For events:

| Field | Notes |
|---|---|
| `time_s` | Human-readable session time |
| `time_us` or `time_ns` | Integer canonical time for exact operations |

For intervals:

| Field | Notes |
|---|---|
| `start_time_s` | Human-readable start |
| `end_time_s` | Human-readable end |
| `start_time_us` or `start_time_ns` | Integer start |
| `end_time_us` or `end_time_ns` | Integer end |

For dense uniform streams:

| Field | Notes |
|---|---|
| `t0_session_time_s` | Session time of sample index origin |
| `t0_session_time_us` or `time_ns` | Exact origin |
| `sample_rate_hz` | Nominal rate |
| `n_samples` | Number of samples |
| `sample_index_origin` | Usually 0 |
| `valid_start_time_s` | First valid aligned sample |
| `valid_end_time_s` | End-exclusive valid range |

For dense irregular streams, store timestamps explicitly.

---

## Canonical tables

This section defines the minimum v0.35 tables. Implementations may add columns, but may not remove required fields without a schema migration.

### `groups.parquet`

| Field | Notes |
|---|---|
| `group_id` | Primary key |
| `group_name` | Human-readable label |
| `treatment_description` | Full description |
| `treatment_route` | Nullable |
| `notes` | Optional |

### `animals.parquet`

| Field | Notes |
|---|---|
| `animal_id` | Primary key |
| `group_id` | Foreign key -> Group |
| `species` | Usually rat |
| `sex` | Controlled vocabulary |
| `date_of_birth` | Nullable |
| `age_at_start_days` | Nullable |
| `weight_at_start_g` | Nullable |
| `genotype` | Nullable |
| `surgery_date` | Nullable |
| `notes` | Optional |

### `session_subjects.parquet`

Required for social interaction, paired recordings, stimulus animals, and future multi-animal video.

| Field | Notes |
|---|---|
| `session_id` | Foreign key -> Session |
| `animal_id` | Foreign key -> Animal |
| `subject_role` | `primary`, `partner`, `stimulus`, `cagemate`, etc. |
| `tracking_label` | Video identity label, nullable |
| `notes` | Optional |

For ordinary single-animal sessions, this table still contains one row with `subject_role = 'primary'`.

### `implants.parquet`

| Field | Notes |
|---|---|
| `implant_id` | Primary key |
| `animal_id` | Foreign key -> Animal |
| `implant_label` | Stable label, e.g. `DA_L` |
| `structure` | Target structure |
| `hemisphere` | `L`, `R`, `B` |
| `implant_type` | `fiber`, `probe`, `cannula`, `roi`, etc. |
| `coordinates_json` | AP/ML/DV or equivalent |
| `vector` | Nullable |
| `cell_type_target` | Nullable |
| `active` | Boolean |
| `notes` | Optional |

### `tasks.parquet`

| Field | Notes |
|---|---|
| `task_id` | Primary key |
| `task_name` | `choice_task`, `open_field`, `fear_cue`, `sleep`, etc. |
| `task_family` | `operant`, `free_behavior`, `sleep`, `social`, `pavlovian` |
| `description` | Optional |

### `sessions.parquet`

| Field | Notes |
|---|---|
| `session_id` | Primary key |
| `primary_animal_id` | Convenience link for single-subject sessions |
| `primary_task_id` | Main task/mode, nullable for mixed sessions |
| `date` | Calendar date |
| `session_number_in_animal` | Within primary animal |
| `phase` | `acquisition`, `recording`, `post_drug`, `sleep`, etc. |
| `experimenter` | Nullable |
| `arena_id` | Nullable |
| `notes` | Optional |

Mixed sessions should use `interval_type = 'task_epoch'` to identify open field, fear/cue, sleep, baseline, treatment, or stimulation phases within the session.

### `interventions.parquet`

Use this for drugs, lesions, optogenetics, stimulation, shock, surgery, cue exposure, and other manipulations.

| Field | Notes |
|---|---|
| `intervention_id` | Primary key |
| `animal_id` | Nullable if session-only |
| `session_id` | Nullable if pre/post-session |
| `intervention_type` | `drug`, `lesion`, `opto`, `shock`, `surgery`, etc. |
| `agent` | Drug, virus, light, etc. |
| `dose` | Nullable |
| `dose_units` | Nullable |
| `route` | Nullable |
| `target_structure` | Nullable |
| `start_time_s` | Nullable session time |
| `end_time_s` | Nullable session time |
| `source_run_id` | Nullable |
| `notes` | Optional |

Temporally precise interventions should also be represented as events or intervals:

```text
interval_type = 'intervention_epoch'
event_type = 'intervention_onset' / 'intervention_offset'
```

### `clock_sources.parquet`

| Field | Notes |
|---|---|
| `clock_id` | Primary key |
| `session_id` | Foreign key -> Session |
| `clock_name` | Hardware/task/video/ephys clock name |
| `clock_type` | `task`, `photometry`, `video`, `ephys`, etc. |
| `native_units` | e.g. samples, seconds, ticks |
| `notes` | Optional |

### `session_alignment.parquet`

| Field | Notes |
|---|---|
| `alignment_id` | Primary key |
| `session_id` | Foreign key -> Session |
| `reference_clock_id` | Canonical clock source |
| `method` | TTL solve, pulse matching, drift fit, manual, etc. |
| `transform_model` | Constant offset, affine drift, piecewise fit, etc. |
| `offset_s` | Constant offset component |
| `max_residual_error_ms` | Alignment quality |
| `rms_residual_error_ms` | Alignment quality |
| `valid_start_time_s` | Inclusive valid start |
| `valid_end_time_s` | Exclusive valid end |
| `status` | `approved`, `provisional`, `failed` |
| `computed_by` | Human or pipeline step |
| `approved_by` | Nullable |
| `software_version` | Package/git version |
| `created_at` | Timestamp |

Loaders may refuse inferential loading when alignment is not approved.

### `streams.parquet`

| Field | Notes |
|---|---|
| `stream_id` | Primary key |
| `session_id` | Foreign key -> Session |
| `stream_name` | e.g. `DA_L`, `position_xy`, `CA1_LFP` |
| `modality` | `photometry`, `lfp`, `video_pose`, `speed`, `ephys_rate`, `spike_times`, etc. |
| `sampling_kind` | `dense_uniform`, `dense_irregular`, `sparse_timestamps`, `ragged` |
| `n_channels` | Nullable |
| `sample_rate_hz` | Nullable |
| `units` | Signal units |
| `alignment_id` | Foreign key -> SessionAlignment |
| `backend_path` | Path inside session store, not public notebook path |
| `quality_status` | `ok`, `warning`, `failed` |
| `notes` | Optional |

Avoid canonical `included` booleans. Use flags and flag policies. A view may expose `included_default` as a derived convenience.

### `units.parquet`

| Field | Notes |
|---|---|
| `unit_id` | Primary key |
| `session_id` | Foreign key -> Session |
| `source_stream_id` | Foreign key -> Stream |
| `probe_or_roi_label` | Hardware label or ROI label |
| `channel_idx` | Nullable |
| `brain_region` | Estimated anatomical location |
| `hemisphere` | `L`, `R`, `B` |
| `depth_um` | Nullable |
| `waveform_class` | Nullable |
| `snr` | Nullable |
| `isi_violation_rate` | Nullable |
| `quality_status` | `ok`, `warning`, `failed` |
| `notes` | Optional |

For longitudinal imaging, add a future persistent `cell_id` / `roi_id` layer that maps session-local ROIs to persistent entities.

### `intervals.parquet`

The canonical table for bounded spans of session time.

Examples: trial, block, cue epoch, fixed open-field window, zone visit, sleep state, stimulation epoch, intervention epoch, artifact segment, candidate replay window.

| Field | Notes |
|---|---|
| `interval_id` | Primary key |
| `session_id` | Foreign key -> Session |
| `interval_type` | Controlled vocabulary |
| `label` | Human-readable subtype label |
| `start_time_s` | Canonical session clock |
| `end_time_s` | Canonical session clock |
| `start_time_us` or `start_time_ns` | Recommended exact start |
| `end_time_us` or `end_time_ns` | Recommended exact end |
| `source` | `manual`, `extracted`, `model-derived` |
| `source_ref` | Raw annotation pointer or `run_id` |
| `annotation_status` | `approved`, `provisional`, `deprecated`, `failed` |
| `notes` | Optional |

`parent_interval_id` may be retained as a convenience column, but canonical relationship logic should use `entity_relations`.

### `events.parquet`

The canonical table for point-like timestamps.

Examples: cue onset, response, reward, lick, zone entry, social contact, ripple peak, spindle peak, stimulation onset, shock onset.

| Field | Notes |
|---|---|
| `event_id` | Primary key |
| `session_id` | Foreign key -> Session |
| `event_type` | Controlled vocabulary |
| `label` | Human-readable subtype label |
| `time_s` | Canonical session clock |
| `time_us` or `time_ns` | Recommended exact timestamp |
| `source` | `manual`, `extracted`, `model-derived` |
| `source_ref` | Raw annotation pointer or `run_id` |
| `annotation_status` | `approved`, `provisional`, `deprecated`, `failed` |
| `notes` | Optional |

Do not use `status = excluded` to mean analytical exclusion. Use `EntityFlag`. Annotation status describes validity of the annotation itself.

### `entity_relations.parquet`

Required for explicit cross-grain and cross-entity links.

| Field | Notes |
|---|---|
| `source_kind` | `event`, `interval`, `unit`, `stream`, `animal`, etc. |
| `source_id` | Source entity ID |
| `target_kind` | Target entity kind |
| `target_id` | Target entity ID |
| `relation_type` | `within`, `contains`, `child_of`, `overlaps`, `nearest_preceding`, `nearest_following`, `paired_with`, etc. |
| `source_run_id` | Required for algorithmic/model-derived relations |
| `confidence` | Nullable |
| `created_at` | Timestamp |
| `notes` | Optional |

This table supports many-to-many relationships. It prevents forced single-parent hierarchies from pretending overlapping biological time does not exist.

### `task_schemas.parquet` or `task_schemas/*.yaml`

Defines the expected annotation roles for a task and how views/anchors are built.

Minimum schema concepts:

| Field/concept | Notes |
|---|---|
| `task_id` | Task governed by schema |
| `trial_interval_type` | Usually `trial`, nullable for non-trial tasks |
| `event_role` | Named role such as `cue`, `response`, `reward`, `first_lick` |
| `event_type` | Canonical event type backing the role |
| `cardinality_per_interval` | `exactly_one`, `zero_or_one`, `many` |
| `missing_policy` | `error`, `null`, `warn`, `drop` |
| `reduction` | For many-event roles: `first`, `last`, `count`, `first_after_anchor`, etc. |
| `anchor_name` | Named anchor exposed to loaders |

Example:

```yaml
task_id: choice_task
trial_interval_type: trial

events:
  cue:
    event_type: cue_onset
    cardinality_per_trial: exactly_one
    missing_policy: error
  response:
    event_type: response
    cardinality_per_trial: zero_or_one
    missing_policy: null
  reward:
    event_type: reward_delivery
    cardinality_per_trial: zero_or_one
    missing_policy: null
  first_lick:
    event_type: lick
    cardinality_per_trial: many
    reduction: first_after_reward
```

For fear/cue:

```yaml
task_id: fear_cue
interval_roles:
  cue_epoch:
    interval_type: cue_epoch
    required_events: [cue_onset, cue_offset]
features:
  freeze_fraction:
    entity_kind: interval
    interval_type: cue_epoch
```

### `feature_registry.parquet`

Defines allowed scalar features and their semantics.

| Field | Notes |
|---|---|
| `feature_name` | Primary key |
| `entity_kind` | Canonical grain: `animal`, `session`, `interval`, `event`, `unit`, etc. |
| `public_alias_kind` | Optional, e.g. `trial` for trial intervals |
| `feature_class` | `observed`, `derived`, `model` |
| `dtype` | `float`, `int`, `bool`, `text` |
| `units` | Nullable |
| `description` | Human-readable |
| `default_view` | View that may expose it |
| `requires_run_record` | Boolean |
| `active` | Boolean |

### `entity_features.parquet`

Stores scalar values for canonical entities.

| Field | Notes |
|---|---|
| `entity_kind` | Part of composite key |
| `entity_id` | Part of composite key |
| `feature_name` | Foreign key -> FeatureRegistry |
| `feature_version` | Version string/tag |
| `value_num` | Nullable |
| `value_text` | Nullable |
| `value_bool` | Nullable |
| `units` | Usually inherited |
| `source_run_id` | Required for model features |
| `quality_status` | `ok`, `warning`, `failed` |
| `created_at` | Timestamp |

Exactly one value column should be populated per row.

### `analysis_artifacts.parquet`

Stores non-scalar outputs or references to them.

| Field | Notes |
|---|---|
| `artifact_id` | Primary key |
| `artifact_type` | `feature_matrix`, `embedding`, `trajectory`, `connectivity_matrix`, `spectrogram`, `model`, `report`, etc. |
| `entity_kind` | Main entity grain represented |
| `entity_ids_hash` | Hash of ordered entity IDs |
| `backend_path` | Internal path to artifact |
| `dims_json` | Dimension names and sizes |
| `coordinates_ref` | Optional coordinate table/artifact |
| `source_run_id` | Required |
| `created_at` | Timestamp |
| `notes` | Optional |

### `feature_matrices.parquet`

Optional index table for high-dimensional matrices.

| Field | Notes |
|---|---|
| `matrix_id` | Primary key, may equal `artifact_id` |
| `artifact_id` | Foreign key -> AnalysisArtifact |
| `row_entity_kind` | e.g. `animal`, `session`, `trial`, `unit` |
| `row_entity_ids_hash` | Hash of ordered rows |
| `column_axis_kind` | `feature`, `gene`, `time`, `unit`, etc. |
| `column_axis_ref` | Pointer to column metadata |
| `matrix_role` | `design_matrix`, `assay_matrix`, `embedding_input`, etc. |

Use this for gene-expression matrices, proteomics, PCA inputs, manifold trajectories, connectivity matrices, and ROI-by-time matrices. Do not store these as scalar `EntityFeature` rows unless the matrix is genuinely small and explicitly justified.

### `assay_samples.parquet`

For post-mortem physiology, gene expression, proteomics, spine density, and similar assays.

| Field | Notes |
|---|---|
| `assay_sample_id` | Primary key |
| `animal_id` | Foreign key -> Animal |
| `region` | Brain region/tissue source |
| `assay_type` | `gene_expression`, `proteomics`, `spine_density`, etc. |
| `collection_date` | Nullable |
| `processing_batch` | Nullable |
| `artifact_id` | Matrix/artifact reference when high-dimensional |
| `notes` | Optional |

Scalar assay summaries may also be written as `EntityFeature` rows attached to `animal` or `assay_sample` if `assay_sample` is added as an entity kind.

### `entity_flags.parquet`

Stores exclusions, QC decisions, and safety-relevant annotations.

| Field | Notes |
|---|---|
| `entity_kind` | What is flagged |
| `entity_id` | Which entity is flagged |
| `flag_type` | `exclude`, `artifact`, `low_quality`, `manual_review_required`, `provisional_annotation`, etc. |
| `severity` | `info`, `warning`, `error` |
| `active` | Boolean |
| `reason` | Human-readable explanation |
| `flagged_by` | Human or pipeline step |
| `source_run_id` | Nullable |
| `created_at` | Timestamp |
| `resolved_at` | Nullable |

### `flag_policies.parquet`

Named, versioned rules for resolving flags during selection, loading, aggregation, and modeling.

| Field | Notes |
|---|---|
| `policy_id` | Primary key, e.g. `default_view_v1` |
| `description` | Human-readable |
| `rules_json` | Mapping from flag types to actions |
| `created_at` | Timestamp |
| `active` | Boolean |

Example actions:

| Flag type | Default action |
|---|---|
| `exclude` | drop |
| `artifact` | drop for signal loading, retain for metadata |
| `low_quality` | warn or drop depending policy |
| `manual_review_required` | warn |
| `provisional_annotation` | drop for inferential workflows |

### `analysis_runs.parquet`

Mandatory provenance record for derived outputs.

| Field | Notes |
|---|---|
| `run_id` | Primary key |
| `run_name` | Optional human label |
| `code_version` | Git commit/package version |
| `created_at` | Timestamp |
| `created_by` | Human or automation |
| `parent_run_id` | Nullable |
| `parameters_json` | Exact parameters |
| `input_hash` | Hash of source IDs + feature versions + flag policy + schema versions |
| `flag_policy_id` | Policy used |
| `output_kind` | `feature`, `figure`, `table`, `model`, `artifact`, etc. |
| `notes` | Optional |

### `view_manifest.parquet`

One record per materialized view build.

| Field | Notes |
|---|---|
| `view_name` | `trials`, `sessions`, `events`, etc. |
| `view_build_id` | Primary key |
| `schema_version` | View schema version |
| `source_table_hashes_json` | Hashes of canonical source tables |
| `feature_versions_json` | Features included |
| `flag_policy_id` | Policy used for default exposure |
| `built_at` | Timestamp |
| `built_by` | Pipeline step/version |
| `notes` | Optional |

Analysis code should be able to call:

```python
ds.assert_fresh('trials')
```

and fail when the view is stale relative to canonical sources.

### `dataset_manifest.json`

Dataset-level manifest recording:

| Field | Notes |
|---|---|
| `dataset_id` | Stable dataset ID |
| `schema_version` | ARGUS schema version |
| `created_at` | Timestamp |
| `last_built_at` | Timestamp |
| `table_hashes` | Canonical table hashes |
| `view_build_ids` | Current view builds |
| `session_store_manifest_hash` | Hash of session store manifest |
| `software_version` | Build tool version |

---

## Session store

Each session has one logical session store containing all aligned analysis-ready dense, sparse, and ragged streams.

### Supported stream kinds

1. **Dense uniform** - fixed sample rate, e.g. photometry, LFP, speed.
2. **Dense irregular** - timestamped values on nonuniform grid.
3. **Sparse timestamps** - spike times, licks, detected events.
4. **Ragged segments** - variable-length trajectories or analysis objects.

### Suggested physical layout

```text
session_store/
  {animal_id}/
    {session_id}.h5
```

Suggested HDF5 layout:

```text
/session
  metadata
  alignment
/streams/{stream_id}
  data
  timestamps              # dense irregular only
  sample_rate_hz          # dense uniform
  t0_session_time_s
  channel_labels
  attributes
/units/{unit_id}
  spike_times
  binned/{bin_spec}/data
  attributes
/artifacts/{artifact_id}
  data
  axes
  attributes
```

Analysis notebooks and scripts must never open these files directly. Public loaders hide backend details.

---

## Materialized views

Required views:

- `animals.parquet`
- `sessions.parquet`
- `intervals.parquet`
- `events.parquet`
- `trials.parquet`
- `units.parquet`

Views are disposable. Canonical tables plus session store plus artifacts are the source of truth.

### `trials.parquet`

Generated by:

1. selecting intervals where `interval_type == 'trial'`;
2. applying the task schema;
3. pivoting standard event roles such as cue, response, reward;
4. joining scalar trial features;
5. exposing common order fields;
6. recording a `view_build_id`.

Required order fields:

| Field | Meaning |
|---|---|
| `trial_number_in_session` | Trial ordinal within session |
| `trial_number_in_animal` | Longitudinal trial ordinal across sessions |
| `block_id` | Parent block interval, if any |
| `block_number_in_session` | Block ordinal |
| `trial_number_in_block` | Trial ordinal within block |
| `trials_since_block_start` | Convenience field |

Recommended delay fields:

| Field | Meaning |
|---|---|
| `np_delay_time_s` | Nose-poke or initiation delay, if applicable |
| `reward_delay_time_s` | Delay from response/reward cue to reward delivery |
| `iti_s` | Inter-trial interval |
| `session_elapsed_time_s` | Time since session start |

### `intervals.parquet` and `events.parquet`

Expose common feature columns for non-trial workflows, such as:

- zone visit durations;
- sleep state labels;
- ripple amplitudes;
- freezing fractions;
- social contact durations;
- replay scores.

---

## Standard annotation conventions

### Open field

Recommended annotations:

| Kind | Type/label |
|---|---|
| Stream | `position_xy`, `speed`, `head_direction`, pose streams |
| Interval | `fixed_time_window` |
| Interval | `zone_visit`, labels `center`, `corner`, `wall` |
| Event | `center_entry`, `center_exit`, `corner_entry` |

Common interval features:

- `distance_traveled_cm`
- `mean_speed_cm_s`
- `center_dwell_fraction`
- `time_in_center_s`
- `immobility_fraction`

### Fear/cue

Recommended annotations:

| Kind | Type/label |
|---|---|
| Event | `cue_onset`, `cue_offset`, `shock_onset` |
| Interval | `cue_epoch`, `baseline_epoch`, `post_cue_epoch` |
| Feature | `freeze_fraction`, `latency_to_freeze_s`, `photometry_auc_cue` |

### Sleep/reactivation

Recommended annotations:

| Kind | Type/label |
|---|---|
| Interval | `sleep_state`, labels `NREM`, `REM`, `wake` |
| Event | `ripple_peak`, `spindle_peak` |
| Interval | `candidate_replay_window` |
| Feature/artifact | `reactivation_score`, replay model artifacts |

---

## Dynamic anchors

Dynamic anchors, such as a dopamine bump that emerges during feeder approach, should be represented as derived events, not arbitrary notebook functions.

Bad pattern:

```python
anchor=lambda trial: find_peak_somehow(trial)
```

Good pattern:

```text
event_type = 'da_approach_bump_peak'
source = 'model-derived'
source_ref = run_id
```

Then snippets align to the derived event using the normal loader path.

---

## File layout

```text
project_root/
  data/
    raw/
      {experiment_id}/...
    session_store/
      {animal_id}/{session_id}.h5
    tables/
      groups.parquet
      animals.parquet
      session_subjects.parquet
      implants.parquet
      tasks.parquet
      sessions.parquet
      interventions.parquet
      clock_sources.parquet
      session_alignment.parquet
      streams.parquet
      units.parquet
      intervals.parquet
      events.parquet
      entity_relations.parquet
      feature_registry.parquet
      entity_features.parquet
      analysis_artifacts.parquet
      feature_matrices.parquet
      assay_samples.parquet
      entity_flags.parquet
      flag_policies.parquet
      analysis_runs.parquet
      view_manifest.parquet
    views/
      animals.parquet
      sessions.parquet
      intervals.parquet
      events.parquet
      trials.parquet
      units.parquet
    artifacts/
      {artifact_id}/...
    results/
      {run_id}/...
    dataset_manifest.json
  catalogs/
    {experiment_id}.yaml
    task_schemas/
      {task_id}.yaml
```

---

## Failure-mode prevention rules

These are mandatory.

1. No positional alignment across tables or arrays.
2. No direct opening of session store files from analysis notebooks or scripts.
3. No deletion of canonical rows for exclusions; use flags.
4. No implicit grain changes; use `entity_relations` and explicit aggregation.
5. No modeled feature, artifact, or derived dynamic anchor without `AnalysisRun` provenance.
6. No inferential loading from sessions with failed or unapproved alignment.
7. No event pivoting without task schema cardinality and missing-data rules.
8. No stale materialized views; require view manifests and freshness checks.
9. No unversioned flag policy in inferential outputs.
10. No long matrix-like data stuffed into scalar features.
11. No hidden order dependence; ordered operations require ordered selections or explicit sort fields.
12. No fake trials for continuous workflows.

---

## Initial implementation scope

### Must exist in the first implementation

- canonical IDs and dataset manifest;
- session clock and alignment records;
- session store with behavior + photometry support;
- stream registry;
- canonical `intervals`, `events`, and `entity_relations`;
- task schema for the current choice task;
- `trials` materialized view with view manifest;
- feature registry and scalar entity features;
- flags, flag policies, and analysis runs;
- public loading and aggregation API.

### May be deferred

- optimized cloud-native storage;
- full two-photon backend;
- autonomous AI guardrail enforcement;
- complete ontology of every possible event type;
- large-scale distributed compute.

### Must be reserved now

- high-dimensional artifact layer;
- unit and LFP loader interfaces;
- assay matrix support;
- longitudinal ROI/cell identity;
- model registry for residualization and dimensionality reduction.



---

# v0.35 additions: raw-file provenance and stream alignment

## Raw files are first-class records

Folder co-location is never sufficient evidence that behavior, photometry, video, spike, or LFP files belong together. Folder layout may help discovery, but the canonical link must be recorded in tables.

Add the following required tables.

### `raw_files.parquet`

One row per immutable raw acquisition file.

| Field | Notes |
|---|---|
| `raw_file_id` | Stable primary key, generated from claimed identity plus hash |
| `animal_id_claimed` | Parsed from filename or embedded metadata; a claim, not proof |
| `session_date_claimed` | Parsed date |
| `recording_start_time_claimed` | Parsed time |
| `modality` | `behavior`, `photometry`, `video`, `spikes`, `lfp`, `sync`, `metadata`, etc. |
| `source_system` | Rig/software/vendor system |
| `original_filename` | Filename at registration |
| `original_path` | Original path; not a canonical join key |
| `file_size_bytes` | Size at registration |
| `content_hash_sha256` | Required content hash |
| `metadata_hash_sha256` | Optional metadata hash |
| `discovered_at` | Timestamp |
| `registered_by` | User or pipeline |
| `status` | `registered`, `ingested`, `quarantined`, `deprecated` |
| `notes` | Optional |

### `ingest_runs.parquet`

One row per import/build action.

| Field | Notes |
|---|---|
| `ingest_run_id` | Primary key |
| `started_at`, `finished_at` | Timestamps |
| `argus_version` | Package version |
| `code_commit` | Git commit or equivalent |
| `ingest_function` | Parser/importer function |
| `parameters_json` | Exact parser settings |
| `operator` | Human or automation |
| `status` | `success`, `failed`, `partial` |
| `notes` | Optional |

### `session_source_files.parquet`

Many-to-many link between sessions and raw files.

| Field | Notes |
|---|---|
| `session_id` | Canonical session |
| `raw_file_id` | Raw file |
| `role` | `primary_behavior`, `photometry`, `video`, `spikes`, `lfp`, `sync`, `metadata` |
| `ingest_run_id` | Import action that created/confirmed the link |
| `time_offset_to_session_s` | Nullable initial offset estimate |
| `confidence` | `exact`, `manual_confirmed`, `ttl_confirmed`, `inferred`, `conflict` |
| `link_method` | `embedded_metadata`, `filename_match`, `ttl_sync`, `manual`, `manifest` |
| `created_at` | Timestamp |

### `source_record_map.parquet`

Maps canonical entities back to source records, rows, channels, or file sections.

| Field | Notes |
|---|---|
| `canonical_kind` | `event`, `interval`, `stream`, `unit`, `feature`, etc. |
| `canonical_id` | Entity ID |
| `raw_file_id` | Source file |
| `source_record_id` | Row number, channel label, frame range, packet ID, or equivalent |
| `ingest_run_id` | Import action |
| `source_role` | `created_from`, `aligned_by`, `qc_reference`, etc. |

Canonical tables such as `events`, `intervals`, `streams`, and `units` may also carry `source_file_id` and `ingest_run_id` directly for common cases, but `source_record_map` is the general lineage table.

## Association rule

The valid chain is:

```text
raw file hash + raw_file_id
  -> ingest_run_id
  -> session_source_files
  -> session_id
  -> streams/events/intervals/units
  -> alignment_id
  -> loaded data object provenance
```

The invalid chain is:

```text
same folder -> probably same session
```

This is not a scientific provenance model. It is a wish wearing a directory path.

---

# v0.35 additions: stream clocks, grids, projections, and caches

## Alignment is not universal binning

Different modalities keep native or near-native sampling in the session store. Alignment means that every stream knows how native sample indices or timestamps map onto canonical `session_time_s`.

Examples:

| Modality | Native representation | Session-time mapping |
|---|---|---|
| Behavior events | Point timestamps | Converted to `time_s` |
| Photometry | Dense uniform, e.g. 50 Hz | `first_sample_time_s + i / sample_rate_hz` plus alignment transform |
| Video pose | Dense uniform/irregular, e.g. 30 or 60 Hz | Frame timestamps mapped to session time |
| Spikes | Sparse timestamps | Spike times mapped to session time |
| LFP | Dense uniform, e.g. 1000 Hz | Native samples mapped to session time |

## Required clock tables

### `clock_sources.parquet`

| Field | Notes |
|---|---|
| `clock_id` | Primary key |
| `session_id` | Session |
| `source_file_id` | Raw source file |
| `clock_type` | `behavior_rig`, `photometry_acq`, `video_frame`, `ephys_acq`, etc. |
| `native_units` | samples, seconds, ticks, frames |
| `nominal_rate_hz` | Nullable |
| `notes` | Optional |

### `clock_transforms.parquet`

| Field | Notes |
|---|---|
| `clock_transform_id` | Primary key |
| `session_id` | Session |
| `source_clock_id` | Native clock |
| `target_clock_id` | Usually canonical session clock |
| `method` | offset, TTL fit, pulse matching, drift model, piecewise affine |
| `parameters_json` | Transform parameters |
| `residual_error_ms` | Quality metric |
| `status` | `approved`, `provisional`, `failed` |
| `source_run_id` | Run that computed transform |

`SessionAlignment` may remain as a session-level summary, but `clock_transforms` is the detailed clock contract.

## Named analysis grids

Do not force all streams into one universal bin scheme. Use named, versioned analysis grids.

### `analysis_grids.parquet`

| Field | Notes |
|---|---|
| `grid_id` | Primary key, e.g. `reward_photometry_50hz_v1` |
| `grid_type` | `sampled_time_axis`, `bin_edges`, `normalized_interval` |
| `anchor_role` | `reward`, `cue`, `trial_start`, `self`, etc. |
| `window_start_s` | Relative start |
| `window_end_s` | Relative end |
| `sample_rate_hz` | Nullable for sampled grids |
| `bin_width_s` | Nullable for binned grids |
| `n_samples` | Fixed length for sampled grids |
| `time_axis_hash` | Hash of target axis/edges |
| `approved` | Boolean |

Examples:

- `reward_photometry_50hz_v1`
- `cue_photometry_50hz_v1`
- `trial_video_pose_30hz_v1`
- `reward_spike_rate_50ms_v1`
- `reward_lfp_spectrogram_20ms_v1`
- `openfield_speed_10hz_v1`

## Projection specs

A grid defines target times or bins. A projection spec defines how a modality is converted onto that grid.

### `projection_specs.parquet`

| Field | Notes |
|---|---|
| `projection_id` | Primary key |
| `grid_id` | Target grid |
| `modality` | `photometry`, `video_pose`, `spikes`, `lfp`, etc. |
| `method` | `linear_interpolation`, `nearest`, `bin_counts`, `bin_and_smooth`, `bandpower`, `spectrogram` |
| `filter_policy` | Required for downsampling; nullable otherwise |
| `missing_policy` | `nan_with_mask`, `drop_entity`, `error` |
| `edge_policy` | `nan_pad`, `trim`, `error` |
| `version` | Version string |
| `parameters_json` | Method parameters |

Downsampling must declare filtering or anti-aliasing policy. Quietly downsampling LFP to a photometry grid is not preprocessing; it is statistical vandalism with a progress bar.

## Projection cache

Common projections should be cached because resampling on every run is wasteful.

### `projection_cache.parquet`

| Field | Notes |
|---|---|
| `cache_id` | Primary key |
| `artifact_id` | Link to artifact/backend path |
| `selection_hash` | Hash of ordered entity IDs |
| `stream_ids_hash` | Hash of stream IDs |
| `grid_id` | Analysis grid |
| `projection_id` | Projection method |
| `source_stream_hashes` | Native stream content hashes |
| `alignment_ids` | Alignment transforms used |
| `created_by_run_id` | Run that built cache |
| `created_at` | Timestamp |
| `status` | `valid`, `stale`, `failed` |

The cache is never the source of truth. It is rebuildable from native stream data, alignment transforms, selection IDs, grid spec, and projection spec.

## Loader shape rules

For `snippets()` with a named fixed grid, output shape is always:

```text
n_entities × n_streams × n_samples
```

Rows with missing samples must use `valid_mask` and declared missing policy. They must not silently return shorter vectors.

For `segments()`:

- `mode='native'` may return ragged interval data.
- `grid=NormalizedGrid(...)` or a named fixed grid must return fixed shape.

Every loaded object must carry:

- entity IDs
- stream IDs
- session IDs
- absolute anchor times
- anchor event IDs where applicable
- time axis or bin edges
- valid mask
- grid ID
- projection ID
- source file IDs or source map reference
- alignment IDs
- provenance record

# v0.35 additions: policy bundles, draft cleanup, promotion provenance, and partitioned writes

## Policy bundles

Low-level projection and loading should not require users to pass many individual policy objects. Define named policy bundles and store the chosen bundle in provenance.

Recommended bundles:

| Policy bundle | Intended use |
|---|---|
| `DefaultStrictPolicy` | ordinary inferential analysis; approved alignment required; cache allowed; missing samples masked |
| `DefaultExploratoryPolicy` | EDA; warnings instead of hard failure for some non-publication states; draft-only outputs |
| `PublicationPolicy` | strictest mode; approved alignment, clean worktree, durable code hash, no provisional links |
| `NoCachePolicy` | force recomputation and bypass projection cache |

A policy bundle resolves to component policies for missingness, edge handling, alignment status, cache use, flag policy, and write permission. The bundle itself is what should be recorded in `AnalysisRun.parameters_json` and projection/cache manifests.

## Draft runs and ephemeral scratch storage

Add a draft-run layer for exploratory work:

```text
DraftRun
  draft_id
  created_at
  created_by
  scratch_dir
  status = active | promoted | abandoned | cleaned
  expires_at
  policy_bundle
```

Draft outputs may live in memory or temporary scratch storage. They must not write canonical Parquet partitions, canonical session stores, approved feature tables, or official view manifests.

By default, Python should place draft scratch data under `tempfile.TemporaryDirectory()` or a configured ARGUS scratch root with a draft manifest. If a configured scratch root is used, ARGUS must provide:

```python
cleanup_drafts(ds, older_than_days=7, dry_run=True)
cleanup_drafts(ds, older_than_days=7, dry_run=False)
```

The cleanup function must never delete promoted artifacts. It only removes draft scratch directories whose status is `abandoned`, `active` but expired, or whose owning process/session is known to have ended.

## Function-bound promotion

Promotion from a `DraftRun` to an official `AnalysisRun` must not promote arbitrary notebook variables without code provenance.

Require promotion through a callable or registered analysis script:

```python
promote_run(
    ds,
    draft,
    analysis_function=fit_lose_shift_model,
    parameters=params,
    outputs=outputs,
)
```

The promoted `AnalysisRun` must record:

| Field | Requirement |
|---|---|
| `analysis_function_name` | Function or registered script name |
| `analysis_function_hash` | Hash of source code or registered script file |
| `analysis_source_path` | Path if available |
| `git_commit` | Git commit for package and project repo when available |
| `worktree_status` | clean, dirty, unavailable |
| `environment_hash` | Hash of Python environment / lockfile / package versions |
| `input_hash` | Hash of source IDs, feature versions, flag policy, grid/projection specs |
| `parameter_hash` | Hash of parameters used |
| `promotion_policy` | strict, exploratory, publication |

Notebook-defined functions may be promoted only as exploratory/provisional unless exported to a tracked `.py` module or registered analysis script. Publication-grade promotion requires durable source capture.

## Append-only partitioned writes

Canonical tables that receive outputs from analysis or ingest must be partitioned. Multiple workers must not concurrently append to a single shared Parquet file.

Use partitioned layout:

```text
data/tables/entity_features/run_id=RUN_2026_001/part-000.parquet
data/tables/analysis_artifacts/run_id=RUN_2026_001/part-000.parquet
data/tables/entity_flags/run_id=RUN_2026_001/part-000.parquet
data/tables/analysis_runs/run_id=RUN_2026_001/part-000.parquet
data/tables/events/ingest_run_id=INGEST_2026_001/part-000.parquet
data/tables/intervals/ingest_run_id=INGEST_2026_001/part-000.parquet
data/tables/view_manifest/build_id=VIEW_2026_001/part-000.parquet
```

Maintain a table partition manifest:

```text
table_partitions.parquet
```

Recommended fields:

| Field | Purpose |
|---|---|
| `logical_table` | e.g. `entity_features`, `analysis_runs`, `events` |
| `partition_id` | Stable partition ID |
| `partition_path` | Relative path to partition |
| `partition_kind` | `run_id`, `ingest_run_id`, `build_id`, `manual_import` |
| `owner_id` | Run/build/ingest ID |
| `schema_version` | Schema version |
| `content_hash_sha256` | Hash of partition content |
| `created_at` | Timestamp |
| `status` | active, superseded, quarantined |

Logical reads should union active partitions through DuckDB, PyArrow Dataset, Polars scan, or an equivalent manifest-aware table reader.

The master canonical table is a logical view, not a mutable physical file. Tiny sentence, large reduction in future screaming.


---

# v0.42 update: Registered function roadmap and derived-data dependency model

ARGUS v0.42 adds registry-ready architecture without making registered functions mandatory for quick exploration. This resolves two competing needs: low-friction exploratory analysis and strict provenance for durable, publication-grade, or future AI-executed analysis. The system must be built with registry hooks from the first implementation phases, but ordinary `DraftRun` exploration may remain unregistered.

## Registered functions are a roadmap feature, not an EDA gate

A registered function is a known analysis function with a stable identity, version, source hash, input contract, output contract, and allowed run contexts. Registered functions are required later for publication-grade outputs and autonomous AI execution, but they are not required for quick exploratory work.

The architecture therefore uses this rule:

```text
DraftRun: may use arbitrary unregistered code; cannot write canonical durable outputs.
PromotedRun: should include function/source metadata; registration recommended but policy-dependent.
PublicationRun: must use registered function with matching hash and approved contracts.
AIRun: must use registered function and input/output contracts.
```

## New canonical table: function_registry

`function_registry` is optional-empty in early phases but must be defined now so schema and provenance do not have to be torn apart later.

Recommended partitioned layout:

```text
data/tables/function_registry/registry_version=REG_YYYYMMDD_001/part-000.parquet
```

Required fields:

| Field | Meaning |
|---|---|
| `function_id` | Stable ID, e.g. `fit_lose_shift_residual_v1` |
| `function_name` | Human-readable name |
| `language` | `python`, `python`, `r`, etc. |
| `module_path` | Python module path, e.g. `ARGUS.Models.Behavior` |
| `qualified_name` | Fully qualified function name |
| `function_version` | Semantic or registry version |
| `function_hash` | Hash of the method/source used for execution |
| `source_file` | Source file path when available |
| `git_commit` | Commit at registration time |
| `input_contract_json` | Required entity kind, streams, features, grids, and policies |
| `output_contract_json` | Allowed features/artifacts/tables |
| `allowed_contexts` | `draft`, `promoted`, `publication`, `ai` |
| `requires_approved_alignment` | Boolean |
| `requires_flag_policy` | Boolean |
| `status` | `active`, `deprecated`, `blocked`, `experimental` |
| `registered_at` | Timestamp |
| `registered_by` | Human or pipeline |

## Registry-ready AnalysisRun fields

`analysis_runs` should include nullable registry fields from the beginning:

```text
function_id
function_name
function_version
function_hash
function_registry_status    # unregistered | registered | hash_mismatch | deprecated | blocked
source_code_hash
source_file
git_commit
dirty_worktree_status
environment_hash
parameter_hash
input_hash
output_manifest_id
run_context                 # draft | promoted | publication | ai
```

For an exploratory promotion, `function_registry_status = unregistered` is acceptable if policy allows. For publication-grade outputs, it is not.

## Derived-data storage model

ARGUS v0.42 formalizes where intermediate and derived data live.

```text
Exploratory disposable results -> DraftRun scratch space
Scalar entity-level derived values -> EntityFeature partitions
Matrices, tensors, models, embeddings, trajectories -> AnalysisArtifact records + artifact files
Durable intermediate dependencies -> promoted AnalysisRun artifacts
Publication-grade results -> PublicationPolicy + registered function
```

This prevents notebook variables and stray CSVs from becoming invisible dependencies. Humanity has tried that method. It was bad.

## EntityFeature partitions for scalar derived data

Use entity features for scalar values attached to a known entity grain:

```text
animal-level lose_shift_residual
session-level acquisition_slope
trial-level da_peak_reward
interval-level center_dwell_fraction
unit-level reward_modulation_index
```

Partitioned layout:

```text
data/tables/entity_features/run_id=RUN_2026_001/part-000.parquet
```

Required lineage fields:

```text
entity_kind
entity_id
feature_name
feature_version
value
source_run_id
source_function_id nullable
quality_status
created_at
```

## AnalysisArtifact for non-scalar derived data

Use `analysis_artifacts` for objects such as:

```text
feature_matrix
model
embedding
latent_scores
trajectory
trajectory_summary
cluster_assignment
prediction
connectivity_matrix
spectrogram
binned_rate_matrix
snippet_tensor
analysis_dataset
harmonized_dataset
figure
table
```

Partitioned index:

```text
data/tables/analysis_artifacts/run_id=RUN_2026_003/part-000.parquet
```

Physical files:

```text
data/artifacts/RUN_2026_003/
  ART_feature_matrix.arrow
  ART_manifest.json
```

Required artifact fields:

| Field | Meaning |
|---|---|
| `artifact_id` | Stable artifact ID |
| `artifact_type` | e.g. `feature_matrix`, `pca_model`, `trajectory` |
| `run_id` | Run that created it |
| `parent_artifact_ids` | Direct artifact dependencies |
| `source_run_ids` | Source runs used |
| `source_feature_versions` | Feature versions used |
| `entity_kind` | Row/entity grain where applicable |
| `entity_ids_hash` | Hash of ordered entity IDs |
| `dimensions_json` | Axes, row IDs, columns, units, time axes |
| `backend_format` | Arrow, Parquet, joblib/skops, HDF5, Zarr, image, etc. |
| `backend_path` | Artifact file path |
| `input_hash` | Hash of inputs and policies |
| `parameter_hash` | Hash of parameters |
| `function_id` | Nullable early, required for publication/AI |
| `function_hash` | Nullable early, required for publication/AI |
| `status` | `draft`, `promoted`, `publication`, `deprecated` |

## Analysis datasets for meta-analysis

Cross-experiment meta-analysis should create a durable `analysis_dataset` or `harmonized_dataset` artifact before fitting models. This artifact records:

```text
included_experiment_ids
included_animals
included_sessions
included_feature_versions
harmonization_rules
exclusion_policy
created_by_run_id
input_hash
status
```

Downstream PCA, latent-space trajectories, clustering, or group statistics should depend on this artifact rather than silently recomputing cross-experiment inclusion logic.

## Dependency graph

Every durable intermediate result should know its parents:

```text
raw_files
  -> canonical tables/session streams
    -> scalar features
      -> feature matrix artifact
        -> latent model artifact
          -> trajectory artifact
            -> scalar trajectory summaries / stats / figures
```

The system must be able to answer:

```text
Which raw files contributed to this trajectory?
Which feature versions entered this PCA?
Which exclusion policy and grid/projection specs were used?
Which function, source hash, parameters, and environment produced this artifact?
```

---

# v0.35 update: promotion provenance, contract generation, and partition compaction

ARGUS v0.35 mirrors the Julia v0.43 operational fixes in Python form. The goals are the same: avoid fragile code capture, reduce the friction of moving from exploratory analysis to registered publication functions, and prevent append-only Parquet partitions from becoming a small-file swamp.

## 1. No decorator or macro magic for authoritative code capture

Python may provide a convenience decorator later, but provenance truth must be captured at `promote_run()` time, not at function definition time. Decorators can run too early and can miss notebook edits, monkey patches, dirty git state, or environment changes. Humanity truly looked at mutable notebooks and said, yes, science shall happen here.

Required promotion-time capture:

- callable passed to `promote_run()`;
- source text using `inspect.getsource()` where available;
- source file using `inspect.getsourcefile()`;
- source hash at promotion time;
- git commit and dirty-worktree status;
- environment hash from lockfile or installed package state;
- input hash, parameter hash, output manifest hash, and policy set.

Notebook-defined callables may be promoted only as exploratory or provisional unless exported to a tracked `.py` module and re-promoted.

## 2. Contract auto-generation

Python ARGUS defines:

```python
generate_contract(ds, promoted_run_id)
```

The helper inspects a successful promoted exploratory run and emits a reviewable Python code block for `register_analysis_function(...)`. It is not automatic registration. It is a contract draft.

The generated contract should infer:

- entity kinds read;
- selections used;
- required features and feature versions;
- streams, grids, projection specs, and flag policies used;
- artifact parents;
- output entity kinds;
- output feature names;
- output artifact types;
- permitted run contexts;
- whether approved alignment is required.

## 3. Append-only partitions plus controlled compaction

Python ARGUS keeps append-only partitioned writes for concurrency safety. Ordinary writes must not rewrite master Parquet files.

Examples:

```text
data/tables/entity_features/run_id=RUN_2026_001/part-000.parquet
data/tables/analysis_artifacts/run_id=RUN_2026_001/part-000.parquet
data/tables/analysis_runs/run_id=RUN_2026_001/part-000.parquet
```

To avoid degrading read performance as tiny partitions accumulate, v0.35 defines:

```python
compact_partitions(ds, table: str, policy=DefaultCompactionPolicy(), dry_run=False)
```

Compaction reads active approved partitions, writes larger optimized partitions, validates hashes and row counts, and updates `table_partitions.parquet`. Source partitions are marked `superseded`, not silently deleted. Logical readers must consult the manifest and read active partitions only.

Recommended triggers:

- active partition count exceeds a threshold, e.g. 200;
- weekly scheduled maintenance;
- before publication freeze;
- before long-running meta-analysis jobs.


---

<!-- ANALYSIS_OPERATIONS_v0.35.md -->

# ARGUS v0.35 - Analysis Operations

This document defines how analyses are performed in **ARGUS** v0.35. The API is designed to be small enough for humans to use comfortably, strict enough to prevent common indexing failures, and explicit enough for future AI-assisted analysis.

The public API should feel trial-friendly, but internally it must remain session-time, event, interval, relation, feature, and provenance based.

---

## Mental model

Analysts should need only a few concepts:

1. **Select typed entities.** Trials, intervals, events, sessions, animals, units.
2. **Inspect safe tables and scalar features.** Views are ergonomic, not canonical.
3. **Relate entity kinds explicitly.** Cross-grain logic goes through relations.
4. **Load signals through public loaders.** Never open backend files directly.
5. **Aggregate or model with declared intent.** State the hierarchy or model scope.
6. **Audit counts and provenance.** Every serious output should explain what it used and what it dropped.

The implementation may be sophisticated. The notebook should remain clear and reviewable.

---

## Core objects

### `Dataset`

The entry point to the framework.

Responsibilities:

- locate canonical tables, views, manifests, artifacts, and session stores;
- validate schema versions and view freshness;
- resolve public aliases such as `trial`;
- apply named flag policies;
- enforce grain-safe operations;
- load snippets and segments through the session store;
- create provenance records;
- write scalar features and artifacts through controlled paths.

Illustrative interface:

```python
class Dataset:
    def view(self, name: str, *, assert_fresh: bool = True) -> pd.DataFrame: ...
    def assert_fresh(self, view_name: str) -> None: ...
    def table(self, selection_or_kind, ids=None, columns=None) -> pd.DataFrame: ...

    def select(self, kind: str, where=None, *, view=None, subset=None,
               order_by=None, label=None, flag_policy='default_view_v1') -> Selection: ...

    def trials(self, *, task=None, where=None, order_by=None,
               flag_policy='default_view_v1') -> Selection: ...
    def intervals(self, *, task=None, interval_type=None, label=None,
                  where=None, order_by=None, flag_policy='default_view_v1') -> Selection: ...
    def events(self, *, event_type=None, label=None, where=None,
               order_by=None, flag_policy='default_view_v1') -> Selection: ...

    def relate(self, source: 'Selection', target_kind: str, relation: str,
               *, where=None, target_selection=None, cardinality='many',
               label=None) -> Selection: ...

    def features(self, selection: 'Selection', names, *, version='approved') -> pd.DataFrame: ...

    def snippets(self, selection: 'Selection', streams, *, anchor='self',
                 window=(-1, 1), sample_rate_hz=None,
                 alignment_policy='approved_only') -> SnippetBatch: ...

    def segments(self, selection: 'Selection', streams, *, resample_to=None,
                 alignment_policy='approved_only') -> SegmentBatch: ...

    def aggregate(self, selection: 'Selection', metric, *, by='animal',
                  hierarchy=None, missing='drop',
                  flag_policy='default_view_v1') -> AggregatedMeasure: ...

    def fit_model(self, spec: 'ModelSpec') -> 'ModelResult': ...
    def fit_residual_model(self, spec: 'ResidualModelSpec') -> 'ModelResult': ...
    def build_feature_matrix(self, spec: 'FeatureMatrixSpec') -> 'FeatureMatrix': ...
    def begin_run(self, name: str, parameters: dict,
                  flag_policy='default_view_v1') -> AnalysisRunHandle: ...
```

### `Selection`

A typed, immutable, ordered subset of entity IDs.

```python
@dataclass(frozen=True)
class Selection:
    kind: str
    ids: np.ndarray
    label: str
    order_by: tuple[str, ...] | None
    is_ordered: bool
    flag_policy: str
    provenance: dict
```

Rules:

1. A selection stores IDs only, not copied rows.
2. IDs are unique unless the object is explicitly an `ObservationSet`.
3. Order-sensitive operations require `is_ordered == True`.
4. Loader output must preserve selection order exactly.
5. Set operations are allowed only when `kind` matches.
6. Cross-kind operations go through `Dataset.relate()`.

Recommended methods:

```python
sel.table(columns=None)
sel.features(names, version='approved')
sel.audit()
sel.where(**simple_equalities)
sel.filter(where, label=None)
sel.order(order_by)
sel.rank_within(parent, by, where=None)
sel.nth_within(parent, n, order_by=None, where=None)
sel.bucket_consecutive(size, within, order_by=None)
sel.within(target_selection)
```

### `Grouping`

An ordered collection of selections of the same kind.

```python
@dataclass(frozen=True)
class Grouping:
    kind: str
    name: str
    selections: tuple[Selection, ...]
    labels: tuple[str, ...]
    description: str = ''
    provenance: dict = field(default_factory=dict)
```

All plotting and statistics helpers should accept `Grouping` rather than parallel arrays. Parallel arrays should be avoided because they separate data from labels, ordering, and provenance.

### `SnippetBatch`

Output of `Dataset.snippets()`.

```python
@dataclass
class SnippetBatch:
    data: np.ndarray                 # (n_entities, n_streams, n_timepoints)
    valid_mask: np.ndarray           # same shape as data, or broadcast-compatible
    entity_ids: np.ndarray
    stream_ids: list[str]
    session_ids: np.ndarray
    time_axis_s: np.ndarray
    anchor_times_s: np.ndarray
    anchor_event_ids: np.ndarray | None
    grid_id: str
    projection_id: str | None
    source_map: pd.DataFrame
    provenance: dict
```

The source map must be able to answer: which raw behavior file, which raw signal file, which ingest run, and which alignment transform produced each row/stream combination.

### `SegmentBatch`

Output of `Dataset.segments()`.

```python
@dataclass(frozen=True)
class SegmentBatch:
    data: list[np.ndarray]        # one array per selected interval unless resampled
    entity_ids: np.ndarray
    stream_ids: tuple[str, ...]
    time_axes_s: list[np.ndarray] | np.ndarray
    dropped: pd.DataFrame
    provenance: dict
```

### `AggregatedMeasure`

Scalar summary produced by hierarchical aggregation.

```python
@dataclass(frozen=True)
class AggregatedMeasure:
    entity_kind: str
    data: pd.DataFrame
    metric_names: tuple[str, ...]
    counts: pd.DataFrame
    dropped: pd.DataFrame
    provenance: dict
```

### `AnalysisRunHandle`

Context object for provenance-controlled writes.

```python
class AnalysisRunHandle:
    run_id: str
    def write_features(self, selection, feature_name, values,
                       feature_class='derived', version=None): ...
    def write_events(self, events_df, event_type): ...
    def write_intervals(self, intervals_df, interval_type): ...
    def write_artifact(self, artifact_type, path, metadata): ...
    def save_table(self, path, df): ...
    def save_figure(self, path, fig): ...
    def finish(self, notes=''): ...
```

---

## Query style

### String queries are allowed but should not be the only path

Expert users may write:

```python
wins = ds.select('trial', "task_id == 'choice_task' and win_stay == True")
```

But recommended human-facing code should prefer safer helpers where possible:

```python
wins = ds.trials(task='choice_task').where(win_stay=True)
```

The helper path is easier to validate and less likely to turn into a 180-character query string held together by optimism.

---

## Common trial helpers

### Third win-stay trial in each block

The user should not need "select on a select" for this common pattern.

```python
third_ws = (
    ds.trials(task='choice_task')
      .where(win_stay=True)
      .nth_within(parent='block', n=3, order_by='trial_number_in_block')
)
```

This should return the third matching win-stay trial per block, not the third trial of each block after a global filter ambiguity.

### Groups of consecutive trials

```python
bins = (
    ds.trials(task='choice_task')
      .bucket_consecutive(size=20, within='session', order_by='trial_number_in_session')
)
```

The returned grouping should carry:

- `bucket_id`
- `bucket_number_in_session`
- `start_trial_number`
- `end_trial_number`
- `n_trials`

### Rank within parent

```python
ranked = ds.trials(task='choice_task').rank_within(
    parent='session',
    by='response_time_s'
)
```

---

## Audit behavior

Every selection, grouping, loader, aggregation, and model should expose audit information.

Example:

```python
third_ws.audit()
```

Recommended output:

```text
Selection: third_win_stay_per_block
kind: trial
n_entities: 184
n_animals: 31
n_sessions: 96
n_blocks: 184
flag_policy: default_view_v1
dropped_by_flags: 7
missing_required_anchor: 2
view_build_id: VIEW_trials_2026_04_24_0003
```

For AI-generated analyses, audit output is mandatory before inference or saved results.

---

## Relation operations

Cross-kind operations must be explicit.

Supported relation types:

- `child_of`
- `parent_of`
- `within`
- `contains`
- `overlaps`
- `nearest_preceding`
- `nearest_following`
- `paired_with`

Examples:

```python
reward_events = ds.relate(
    wins,
    target_kind='event',
    relation='child_of',
    where="event_type == 'reward_delivery'",
    cardinality='zero_or_one',
    label='reward_events_of_wins'
)
```

```python
nrem = ds.intervals(interval_type='sleep_state', label='NREM')
ripples = ds.events(event_type='ripple_peak')

nrem_ripples = ds.relate(
    ripples,
    target_kind='interval',
    relation='within',
    target_selection=nrem,
    label='ripples_in_nrem'
)
```

The implementation may use indexes or SQL internally. Analysis code must express the relation.

---

## Loading signals

There are two main loading modes.

### Snippets

Use when entities align to an anchor.

```python
da = ds.snippets(
    wins,
    streams=['DA_L'],
    anchor='reward',
    window=(-2.0, 4.0)
)
```

Anchor rules:

- event selections default to `anchor='self'`;
- interval selections support `start`, `end`, `center`;
- trial selections resolve named anchors through task schemas;
- dynamic anchors must be stored as derived events before loading.

### Segments

Use when intervals define full variable-length windows.

```python
pos = ds.segments(
    center_visits,
    streams=['position_xy'],
    resample_to=50
)
```

Without resampling, output is ragged.

### Loader safety rules

1. Output includes entity IDs.
2. Output includes stream IDs.
3. Output includes time axes.
4. Output preserves input selection order exactly.
5. Output records dropped entities and reasons.
6. Loaders refuse unapproved alignment under inferential policies.
7. Loaders do not silently pad, crop, or resample unless requested.
8. Analysis code never bypasses loaders.

---

## Dynamic anchors and derived events

Dynamic phenomena should be detected in a provenance-tracked step and written as events.

```python
run = ds.begin_run(
    name='detect_da_approach_bump',
    parameters={
        'stream': 'DA_L',
        'search_window': ['feeder_approach_start', 'reward'],
        'method': 'local_peak_v1'
    }
)

bump_events = ds.detect_events(
    selection=trials,
    stream='DA_L',
    event_type='da_approach_bump_peak',
    search_window=('feeder_approach_start', 'reward'),
    method='local_peak_v1',
    run=run
)

da_at_bump = ds.snippets(
    bump_events,
    streams=['DA_L'],
    anchor='self',
    window=(-0.5, 0.5)
)
```

This keeps the anchor auditable and reusable.

---

## Features

Scalar features are accessed through the registry.

```python
feat = ds.features(
    wins,
    ['response_time_s', 'da_peak_reward', 'win_stay'],
    version='approved'
)
```

Recommended behavior:

- latest approved version is resolved deterministically;
- modeled features require an `AnalysisRun`;
- returned tables include `entity_id` and feature-version metadata;
- missing feature values are reported.

---

## Aggregation

### Default hierarchy

| Source kind | Default hierarchy |
|---|---|
| trial | trial -> session -> animal |
| event | event -> session -> animal |
| interval | interval -> session -> animal |
| unit_event | event -> unit -> session |

Default hierarchical aggregation prevents animals or sessions with more observations from dominating inferential summaries.

### Example

```python
rt = ds.aggregate(
    ds.trials(task='choice_task'),
    metric='response_time_s',
    by='animal',
    hierarchy=['trial', 'session', 'animal']
)
```

### Intentional concatenation

Some analyses intentionally concatenate trial-level data before fitting, such as slope of `p(shift|loss)` versus ITI. These require explicit model specs.

```python
spec = ModelSpec(
    selection=loss_trials,
    outcome='shift',
    predictors=['log_iti_s'],
    model='logistic',
    fit_scope='animal',
    observation_grain='trial',
    aggregation_before_fit=None
)

slope_by_animal = ds.fit_model(spec)
```

The key point: concatenation should be deliberate, not an accidental side effect of skipping aggregation.

---

## Modeling and residualization

Use explicit model specs for nuisance regression, residual scores, prediction, PCA, clustering, and manifold analyses.

```python
spec = ResidualModelSpec(
    selection=loss_trials,
    outcome='shift',
    predictors=['log_iti_s', 'session_elapsed_time_s'],
    family='binomial',
    fit_scope='global',
    score_scope='animal',
    observation_grain='trial',
    output_feature='lose_shift_residual_iti_corrected'
)

model = ds.fit_residual_model(spec)
model.write_feature()
```

Recommended model spec fields:

| Field | Meaning |
|---|---|
| `selection` | Input entities |
| `outcome` | Dependent variable |
| `predictors` | Feature names |
| `family/model` | Linear, logistic, mixed model, etc. |
| `fit_scope` | `global`, `group`, `animal`, `session` |
| `score_scope` | Entity grain for residual/score output |
| `observation_grain` | Grain of rows used to fit |
| `aggregation_before_fit` | Explicit, nullable |
| `flag_policy` | Named policy |
| `output_feature` | Feature name to write, if any |

---

## Feature matrices and artifacts

High-dimensional data should use artifact/matrix interfaces.

```python
matrix = ds.build_feature_matrix(
    selection=animals,
    features=['p_win_stay', 'p_lose_shift', 'mean_response_time_s', 'da_peak_reward'],
    row_kind='animal'
)

pca = ds.fit_dimensionality_reduction(
    matrix,
    method='pca',
    n_components=3
)
```

Assay/gene data should enter as assay samples and matrices, then be joined to animal/session summaries through explicit entity IDs.

---

## Flag policies

Every loader, aggregation, and model applies a named flag policy.

Recommended default:

```text
default_view_v1
```

Default actions:

- drop active `exclude` flags;
- drop signal samples/intervals marked `artifact` for signal loading;
- warn on `manual_review_required`;
- drop provisional annotations for inferential analyses;
- report all dropped and warned entities.

Provenance must record the policy ID.

---

## View freshness

Materialized views must be checked against `view_manifest`.

```python
ds.assert_fresh('trials')
trials = ds.view('trials')
```

If canonical tables or feature versions changed since the view build, the system should raise an error rather than return stale results.

---

## Rules for AI-generated analysis code

These are mandatory.

1. Use public `Dataset` APIs only.
2. Never align data by row position.
3. Never use `trial_number` as a universal key.
4. Never open session-store files directly.
5. Always use typed `Selection` or `Grouping` before loading data.
6. Use `Dataset.relate()` for cross-grain operations.
7. Prefer scalar features before loading heavy streams.
8. Respect alignment status and flag policy.
9. Treat `trials` as a view, not canonical truth.
10. Do not drop rows to perform exclusions; use flags or explicit filtered selections.
11. Report entity counts at each filtering, loading, aggregation, and modeling stage.
12. Record modeled outputs through `AnalysisRun`.
13. Use task schemas for anchors and trial-view pivots.
14. Use explicit aggregation/model specs for inferential outputs.
15. Refuse or escalate when required anchors, feature versions, or manifests are ambiguous.

---

## First implementation scope

Implement first:

- ordered `Selection`;
- `Grouping`;
- `Dataset.select`, `.trials`, `.intervals`, `.events`;
- `Dataset.relate` using `entity_relations`;
- `Dataset.snippets` and `Dataset.segments`;
- `Dataset.aggregate` with count reporting;
- `Dataset.begin_run` and feature writing;
- view freshness checks;
- named flag policies;
- helpers: `where`, `nth_within`, `rank_within`, `bucket_consecutive`, `audit`.

Reserve but do not fully implement immediately:

- population manifolds;
- functional connectivity;
- spike-field locking;
- high-throughput assay modeling;
- autonomous AI exploration.



---

# v0.35 operations: provenance-aware loading and reusable grids

## New analysis objects

### `RawFileRecord`

Python-facing representation of one row in `raw_files.parquet`.

```python
@dataclass(frozen=True)
class RawFileRecord:
    raw_file_id: str
    modality: str
    original_filename: str
    content_hash_sha256: str
    status: str
```

### `GridSpec`

Reusable target time or bin grid.

```python
@dataclass(frozen=True)
class GridSpec:
    grid_id: str
    grid_type: str              # sampled_time_axis, bin_edges, normalized_interval
    anchor_role: str | None
    window: tuple[float, float] | None
    sample_rate_hz: float | None
    bin_width_s: float | None
    n_samples: int | None
    time_axis_s: np.ndarray | None = None
    edges_s: np.ndarray | None = None
```

### `ProjectionSpec`

How a stream is projected onto a grid.

```python
@dataclass(frozen=True)
class ProjectionSpec:
    projection_id: str
    grid_id: str
    modality: str
    method: str
    filter_policy: str | None
    missing_policy: str
    edge_policy: str
    parameters: dict
```

## Required loader signatures

```python
ds.snippets(
    selection,
    streams,
    *,
    anchor='self',
    window=None,
    grid: str | GridSpec | None = None,
    projection: str | ProjectionSpec | None = None,
    cache='use_if_valid',
    missing='nan_with_mask'
)
```

```python
ds.segments(
    selection,
    streams,
    *,
    mode='native',
    grid: str | GridSpec | None = None,
    projection: str | ProjectionSpec | None = None,
    resample_to=None,
    cache='use_if_valid',
    missing='nan_with_mask'
)
```

## Datapoint traceability

A loaded photometry value should trace as:

```text
batch row + stream + time index
  -> entity_id, stream_id, anchor_time_s, relative_time_s
  -> absolute session_time_s
  -> session_id
  -> containing trial/block interval if requested
  -> source photometry raw_file_id
  -> source behavior raw_file_id
  -> alignment_id / clock_transform_id
  -> animal_id / group_id
```

Convenience helpers:

```python
ds.trace_sample(batch, entity_index=10, stream='DA_L', time_index=150)
ds.interval_at(session_id, time_s, interval_type='trial')
ds.source_files(session_id, role=None)
ds.source_map(selection, streams=None)
```

## Shape consistency

- `snippets(..., grid='reward_photometry_50hz_v1')` must return fixed length for every entity.
- Missing data are represented with `valid_mask`, not by shortening vectors.
- `segments(..., mode='native')` may return ragged arrays.
- `segments(..., grid='normalized_trial_101_v1')` must return fixed length.

## Cache behavior

Loader cache modes:

| Mode | Behavior |
|---|---|
| `use_if_valid` | Use projection cache if hashes, alignment IDs, grid, and projection match |
| `rebuild` | Ignore cache and rebuild projection |
| `require` | Fail if valid cache does not exist |
| `off` | Do not use or write cache |

Every cache hit must record the `cache_id` in loader provenance. Every cache miss must say why: no cache, stale source stream, stale alignment, stale grid, stale projection, or selection mismatch.

## Human-facing rule

Most analysts should not think about resampling. They should select entities and name a grid:

```python
rewarded = ds.trials(task='choice_task').where(reward_delivered=True)
da = ds.snippets(rewarded, streams=['DA_L'], anchor='reward', grid='reward_photometry_50hz_v1')
```

The grid and projection records carry the nasty details. Nasty details belong in manifests, not in every notebook cell like little reproducibility landmines.

# v0.35 operations: safer ergonomics and durable promotion

## Policy bundles for low-level projection

Low-level projection may still support individual policies, but ordinary users should pass a bundle:

```python
project(
    ds,
    stream,
    anchors,
    grid,
    projection,
    policy=DefaultStrictPolicy(),
)
```

Equivalent verbose form, mostly for internals and tests:

```python
project(
    ds,
    stream,
    anchors,
    grid,
    projection,
    missing_policy=MissingNaNMask(),
    edge_policy=EdgePadNaN(),
    alignment_policy=RequireApprovedAlignment(),
    cache_policy=CacheIfMissing(),
    flag_policy=DefaultFlagPolicy(),
)
```

Wrappers such as `snippets()` should default to `DefaultStrictPolicy()` for inferential work and may use `DefaultExploratoryPolicy()` inside a `DraftRun`.

## DraftRun workflow

Exploration should be easy but contained:

```python
draft = ds.begin_draft(
    name="try_reward_pca_thresholds",
    policy=DefaultExploratoryPolicy(),
)

snips = ds.snippets(
    rewarded,
    streams=["DA_L"],
    anchor="reward",
    grid="reward_photometry_50hz_v1",
    run=draft,
)

model = fit_quick_pca(snips)
```

Draft outputs are not official. They may be stored in memory or scratch storage, but they cannot create approved feature rows or canonical artifacts.

Clean them:

```python
cleanup_drafts(ds, older_than_days=7, dry_run=True)
cleanup_drafts(ds, older_than_days=7, dry_run=False)
```

## Function-bound promotion

Promotion requires an analysis callable:

```python
def reward_pca_analysis(ds, selection, params):
    snips = ds.snippets(
        selection,
        streams=params["streams"],
        anchor="reward",
        grid=params["grid"],
        policy=PublicationPolicy(),
    )
    return fit_pca_artifact(snips, n_components=params["n_components"])

outputs = reward_pca_analysis(ds, rewarded, params)

run = promote_run(
    ds,
    draft,
    analysis_function=reward_pca_analysis,
    parameters=params,
    outputs=outputs,
    policy=PublicationPolicy(),
)
```

`promote_run()` must hash the callable source using `inspect.getsource()` when possible. Publication-grade promotion should require the callable to live in a tracked `.py` module or registered analysis script. Notebook-only source capture is acceptable for exploratory/provisional records, not final publication records.

## Partitioned canonical writes

Feature and artifact writers must write to run-owned partitions:

```python
write_features(
    ds,
    selection=animals,
    feature_name="lose_shift_residual_iti_corrected",
    values=residuals,
    run=run,
)
```

The writer creates something like:

```text
data/tables/entity_features/run_id=RUN_2026_001/part-000.parquet
```

It must then update `table_partitions.parquet` or an equivalent manifest atomically. Reads use logical union, not a physically appended master file.

## User-facing rule

Exploration may be loose, but only inside a draft. Promotion must be callable-bound and partition-written. This keeps notebooks fast without turning final provenance into theater.


---

# v0.35 update: Registry-ready API and derived-data objects

## Function registration API, optional in early phases

Registered functions are supported from the start but not required for quick `DraftRun` exploration.

```python
from argus import register_analysis_function

@register_analysis_function(
    function_id="fit_lose_shift_residual_v1",
    inputs={
        "entity_kind": "trial",
        "required_features": ["lose_shift", "log_iti_s"],
    },
    outputs={
        "entity_kind": "animal",
        "features": ["lose_shift_residual_iti_corrected"],
    },
    allowed_contexts=["draft", "promoted", "publication"],
)
def fit_lose_shift_residual(ds, selection, params, *, run=None):
    ...
    return result
```

Promotion behavior:

```python
promote_run(
    ds,
    draft,
    analysis_function=quick_pca_preview,
    outputs=result,
    policy=DefaultExploratoryPolicy(),
)
```

Rules:

```text
DefaultExploratoryPolicy: permits unregistered functions but records source hash/status.
PublicationPolicy: requires registered active function and hash match.
AIRunPolicy: requires registered active function and contract match.
```

Python source capture should use `inspect.getsource()` and hashing when possible. Publication-grade promotion should prefer functions defined in tracked `.py` modules rather than transient notebook cells.

## Derived artifact API

```python
artifact = run.write_artifact(
    artifact_type="feature_matrix",
    data=matrix,
    row_entity_kind="animal_session_epoch",
    row_entity_ids=ids,
    dimensions=dims,
    backend_format="arrow",
)
```

```python
scores = run.write_artifact(
    artifact_type="latent_scores",
    data=scores_df,
    parent_artifact_ids=[feature_matrix_artifact.artifact_id, pca_model_artifact.artifact_id],
    backend_format="parquet",
)
```

Scalar summaries extracted from artifacts may be written to entity features:

```python
run.write_features(
    entity_kind="animal",
    entity_ids=animal_ids,
    feature_name="trajectory_length",
    values=values,
    parent_artifact_ids=[trajectory_artifact.artifact_id],
)
```

## Querying dependencies

Add dependency helpers:

```python
ds.parents(artifact_id)
ds.children(artifact_id)
ds.lineage(artifact_id)
ds.artifacts(artifact_type="feature_matrix", status="promoted")
ds.features(selection, names, version="approved")
```

Draft outputs must not be dependencies of durable runs unless promoted.


---

<!-- FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md -->

# ARGUS v0.35 - Functions and Objects Specification

This document defines the minimum objects and functions the **ARGUS v0.35** analysis package should expose. It is deliberately stricter than the architecture prose because implementation drift is a major source of inconsistent behavior.

---

## 1. Required package shape

Recommended minimal module tree:

```text
argus/
  __init__.py
  dataset.py
  selection.py
  grouping.py
  relations.py
  loaders.py
  aggregation.py
  features.py
  runs.py
  models.py
  artifacts.py
  validation.py
  views.py
  schemas.py
  errors.py
```

The package may add modules, but public imports should remain stable:

```python
from argus import Dataset, Selection, Grouping
from argus.specs import ModelSpec, ResidualModelSpec, FeatureMatrixSpec
```

---

## 2. Core objects

### `Selection`

Typed immutable subset of entity IDs.

Required fields:

```python
@dataclass(frozen=True)
class Selection:
    kind: str
    ids: np.ndarray
    label: str = ''
    order_by: tuple[str, ...] | None = None
    is_ordered: bool = False
    flag_policy: str = 'default_view_v1'
    provenance: dict = field(default_factory=dict)
```

Required methods:

```python
__len__()
__iter__()
table(columns=None) -> pd.DataFrame
features(names, version='approved') -> pd.DataFrame
audit() -> AuditReport
where(**equalities) -> Selection
filter(where, label=None) -> Selection
order(order_by) -> Selection
rank_within(parent, by, where=None) -> Selection
nth_within(parent, n, order_by=None, where=None) -> Selection
bucket_consecutive(size, within, order_by=None) -> Grouping
signals(streams, anchor=None, window=None, mode='snippet')
```

Set operations:

```python
selection_a & selection_b
selection_a | selection_b
selection_a - selection_b
```

Allowed only when `kind` matches.

### `Grouping`

Ordered collection of selections of the same kind.

```python
@dataclass(frozen=True)
class Grouping:
    kind: str
    name: str
    selections: tuple[Selection, ...]
    labels: tuple[str, ...]
    description: str = ''
    provenance: dict = field(default_factory=dict)
```

Required methods:

```python
__len__()
__iter__()
load_all_table(columns=None) -> dict[str, pd.DataFrame]
load_all_signals(streams, anchor=None, window=None, mode='snippet') -> dict[str, SnippetBatch | SegmentBatch]
audit() -> AuditReport
```

### `Dataset`

Required methods:

```python
view(name, *, assert_fresh=True) -> pd.DataFrame
assert_fresh(view_name) -> None
table(selection_or_kind, ids=None, columns=None) -> pd.DataFrame
select(kind, where=None, *, view=None, subset=None, order_by=None, label=None,
       flag_policy='default_view_v1') -> Selection
selection_from_ids(kind, ids, *, label=None, order_by=None,
                   flag_policy='default_view_v1') -> Selection
trials(task=None, where=None, order_by=None,
       flag_policy='default_view_v1') -> Selection
intervals(task=None, interval_type=None, label=None, where=None, order_by=None,
          flag_policy='default_view_v1') -> Selection
events(event_type=None, label=None, where=None, order_by=None,
       flag_policy='default_view_v1') -> Selection
relate(source, target_kind, relation, *, where=None, target_selection=None,
       cardinality='many', label=None) -> Selection
features(selection, names, *, version='approved') -> pd.DataFrame
snippets(selection, streams, *, anchor='self', window=(-1, 1),
         sample_rate_hz=None, alignment_policy='approved_only') -> SnippetBatch
segments(selection, streams, *, resample_to=None,
         alignment_policy='approved_only') -> SegmentBatch
aggregate(selection_or_grouping, metric, *, by='animal', hierarchy=None,
          missing='drop', flag_policy='default_view_v1') -> AggregatedMeasure
begin_run(name, parameters, flag_policy='default_view_v1') -> AnalysisRunHandle
build_feature_matrix(spec) -> FeatureMatrix
fit_model(spec) -> ModelResult
fit_residual_model(spec) -> ModelResult
```

### `SnippetBatch`

```python
@dataclass
class SnippetBatch:
    data: np.ndarray
    valid_mask: np.ndarray
    entity_ids: np.ndarray
    stream_ids: list[str]
    session_ids: np.ndarray
    time_axis_s: np.ndarray
    anchor_times_s: np.ndarray
    anchor_event_ids: np.ndarray | None
    grid_id: str
    projection_id: str | None
    source_map: pd.DataFrame
    provenance: dict
```

Shape contract:

```text
data.shape == (len(entity_ids), len(stream_ids), len(time_axis_s))
```

### `SegmentBatch`

```python
@dataclass(frozen=True)
class SegmentBatch:
    data: list[np.ndarray] | np.ndarray
    entity_ids: np.ndarray
    stream_ids: tuple[str, ...]
    time_axes_s: list[np.ndarray] | np.ndarray
    dropped: pd.DataFrame
    provenance: dict
```

If `resample_to is None`, `data` is ragged. If resampled, it may be dense.

### `AggregatedMeasure`

```python
@dataclass(frozen=True)
class AggregatedMeasure:
    entity_kind: str
    data: pd.DataFrame
    metric_names: tuple[str, ...]
    counts: pd.DataFrame
    dropped: pd.DataFrame
    provenance: dict
```

Required methods:

```python
merge(other) -> AggregatedMeasure
join_metadata(columns=None) -> pd.DataFrame
to_dataframe(include_counts=True) -> pd.DataFrame
```

### `FeatureMatrix`

```python
@dataclass(frozen=True)
class FeatureMatrix:
    matrix: np.ndarray
    row_entity_kind: str
    row_entity_ids: np.ndarray
    column_names: tuple[str, ...]
    artifact_id: str | None
    provenance: dict
```

### `AnalysisRunHandle`

Required methods:

```python
write_features(selection, feature_name, values, *, feature_class='derived', version=None)
write_events(events_df, *, event_type, source='model-derived')
write_intervals(intervals_df, *, interval_type, source='model-derived')
write_artifact(artifact_type, path, metadata)
save_table(path, df)
save_figure(path, fig)
finish(notes='')
```

---

## 3. Spec objects

### `AggregationSpec`

```python
@dataclass(frozen=True)
class AggregationSpec:
    metric: str | dict
    by: str | list[str]
    hierarchy: list[str] | None
    missing: str = 'drop'
    flag_policy: str = 'default_view_v1'
```

### `ModelSpec`

```python
@dataclass(frozen=True)
class ModelSpec:
    selection: Selection | None = None
    data: pd.DataFrame | FeatureMatrix | None = None
    outcome: str = ''
    predictors: list[str] | str = field(default_factory=list)
    model: str = 'linear'
    family: str | None = None
    fit_scope: str = 'global'
    score_scope: str | None = None
    observation_grain: str | None = None
    aggregation_before_fit: list[str] | None = None
    flag_policy: str = 'default_view_v1'
    output_name: str | None = None
```

### `ResidualModelSpec`

```python
@dataclass(frozen=True)
class ResidualModelSpec(ModelSpec):
    output_feature: str | None = None
```

### `FeatureMatrixSpec`

```python
@dataclass(frozen=True)
class FeatureMatrixSpec:
    selection: Selection
    features: list[str]
    row_kind: str
    version: str = 'approved'
    missing: str = 'drop_with_report'
    standardize: bool = False
    flag_policy: str = 'default_view_v1'
```

---

## 4. Required helper functions

### Selection and grouping

```python
select(kind, where=None, within=None, order_by=None)
group_by(kind, conditions, name='custom')
subset_from_mask(selection, mask, label)
rank_within(selection, parent, by, where=None)
nth_within(selection, parent, n, order_by=None, where=None)
bucket_consecutive(selection, size, within, order_by=None)
```

### Trial-friendly wrappers

Required because trial tasks are the dominant use case:

```python
TrialSelection
TrialGrouping
group_by_outcome()
group_by_condition()
group_by_session_quartile()
group_by_block_position()
group_by_switch_window(n_trials, include_switch=True)
bucket_trials(size, within='session'|'block'|'animal')
nth_trial_matching(condition, parent, n)
```

The wrappers may be thin aliases around `Selection` and `Grouping`; they should not create a second canonical trial data model.

### Table/view access

```python
table(selection, columns=None)
materialize_trials_view(task_schema, flag_policy='default_view_v1')
assert_fresh(view_name)
```

### Signal access

```python
signal(selection, streams, anchor=None, window=None, mode='snippet')
load_snippets(selection, streams, anchor, window)
load_segments(selection, streams, resample_to=None)
load_sparse(selection, units, anchor, window)
```

### Aggregation

```python
aggregate(selection, metric, by='animal', hierarchy=None)
aggregate_signal(selection, streams, anchor, window, reducer, by='animal', hierarchy=None)
```

### Modeling

```python
fit_model(spec: ModelSpec)
fit_residual_model(spec: ResidualModelSpec)
apply_residual_model(model, selection_or_matrix)
build_feature_matrix(spec: FeatureMatrixSpec)
fit_dimensionality_reduction(matrix, method='pca', n_components=3)
cluster_trajectories(matrix_or_embedding, method='kmeans')
```

### Population analyses

Reserved interfaces:

```python
compute_pairwise_measure(...)
compute_functional_connectivity(...)
compute_manifold(...)
compare_manifolds(...)
```

### Time-frequency and spike-field

Reserved interfaces:

```python
extract_spectral_features(...)
compute_coherence(...)
compute_spike_field_locking(...)
```

---

## 5. Required materialized views

Required:

- `trials.parquet`
- `sessions.parquet`
- `animals.parquet`
- `intervals.parquet`
- `events.parquet`
- `units.parquet`

The `trials` view must include:

- `trial_id` alias;
- `interval_id` canonical ID;
- `animal_id`;
- `session_id`;
- `task_id`;
- `trial_number_in_session`;
- `trial_number_in_animal`;
- `block_id`;
- `block_number_in_session`;
- `trial_number_in_block`;
- `trials_since_block_start`;
- `np_delay_time_s`;
- `reward_delay_time_s`;
- `iti_s`;
- `session_elapsed_time_s`;
- common behavior and photometry scalar features;
- `view_build_id` metadata.

---

## 6. Required validation checks

Every public function that merges, relates, loads, aggregates, models, or writes must validate:

1. entity grain compatibility;
2. ID uniqueness before merge;
3. relation cardinality when requested;
4. explicit sort order before order-sensitive operations;
5. view freshness for view-backed selections;
6. alignment approval for inferential signal loading;
7. flag-policy application;
8. feature-version resolution;
9. no modeled feature writes without valid `AnalysisRun`;
10. artifact matrix dimensions match entity IDs and axis metadata;
11. no direct backend paths exposed to notebooks;
12. required anchors exist according to task schema.

---

## 7. Required error classes

```python
class ArgusError(Exception): ...
class SchemaValidationError(ArgusError): ...
class GrainMismatchError(ArgusError): ...
class RelationCardinalityError(ArgusError): ...
class MissingAnchorError(ArgusError): ...
class DuplicateAnchorError(ArgusError): ...
class AlignmentNotApprovedError(ArgusError): ...
class StaleViewError(ArgusError): ...
class FeatureVersionError(ArgusError): ...
class FlagPolicyError(ArgusError): ...
class ProvenanceError(ArgusError): ...
class OrderedSelectionRequiredError(ArgusError): ...
class BackendAccessError(ArgusError): ...
```

Use typed errors, not vague `ValueError` confetti.

---

## 8. Acceptance criteria for early implementation

The early implementation is sufficient when it can:

1. build canonical tables from a small current dataset;
2. build a session store for behavior + photometry;
3. populate intervals, events, and relations;
4. materialize a fresh `trials` view;
5. select the third win-stay trial in each block using one helper chain;
6. bucket 20 consecutive trials within session;
7. load dopamine snippets aligned to reward;
8. reject loading from unapproved alignment;
9. report dropped entities from flags/missing anchors;
10. aggregate response time trial -> session -> animal;
11. intentionally fit trial-level lose-shift vs ITI without pre-averaging;
12. write a residualized animal-level feature with `AnalysisRun` provenance;
13. express one open-field fixed-window analysis without fake trials;
14. express one sleep ripple-in-NREM event analysis;
15. store one feature matrix artifact.

---

## 9. Sufficient now vs reserved soon

### Sufficient now

- behavior;
- photometry;
- trial/block/session/animal grouping;
- snippets and segments;
- flags, policies, and run provenance;
- residualization;
- feature matrices;
- basic dimensionality reduction;
- cross-task merges.

### Reserved soon

- single-unit support;
- ensemble connectivity/manifold support;
- LFP and spike-field support;
- rich pose and force integration;
- ROI/imaging longitudinal tracking;
- assay/gene/proteomics matrix models.

The architecture must reserve these now so later work does not fork the system. Forked analysis frameworks are how technical debt learns to reproduce.



---

# v0.35 Python functions and object additions

## New required objects

- `RawFileRecord`
- `IngestRunRecord`
- `SessionSourceFileLink`
- `SourceRecordMap`
- `ClockSource`
- `ClockTransform`
- `GridSpec`
- `TimeGrid`
- `BinGrid`
- `NormalizedGrid`
- `ProjectionSpec`
- `ProjectionCacheRecord`
- `SourceMap`

## Required public methods on `Dataset`

```python
class Dataset:
    def raw_files(self, *, session_id=None, animal_id=None, modality=None) -> pd.DataFrame: ...
    def source_files(self, session_id: str, *, role=None) -> pd.DataFrame: ...
    def source_map(self, selection: Selection, streams=None) -> pd.DataFrame: ...
    def trace_entity(self, entity_id: str) -> dict: ...
    def trace_sample(self, batch, *, entity_index: int, stream, time_index: int) -> dict: ...
    def interval_at(self, session_id: str, time_s: float, *, interval_type: str) -> Selection: ...

    def grid(self, grid_id: str) -> GridSpec: ...
    def projection(self, projection_id: str) -> ProjectionSpec: ...
    def register_grid(self, spec: GridSpec, *, run_id: str) -> str: ...
    def register_projection(self, spec: ProjectionSpec, *, run_id: str) -> str: ...
    def projection_cache_status(self, *, selection, streams, grid, projection) -> pd.DataFrame: ...
```

## Stream-specific projection functions

The Python implementation may use registries rather than Julia dispatch, but every method must be explicit.

```python
PROJECTORS[("photometry", "dense_uniform", "sampled_time_axis")] = project_photometry_dense
PROJECTORS[("video_pose", "dense_uniform", "sampled_time_axis")] = project_video_pose_dense
PROJECTORS[("spikes", "sparse_timestamps", "bin_edges")] = project_spike_counts
PROJECTORS[("lfp", "dense_uniform", "sampled_time_axis")] = project_lfp_resampled
PROJECTORS[("lfp", "dense_uniform", "spectrogram")] = project_lfp_spectrogram
```

Each projector must return:

```python
data, valid_mask, time_axis_or_edges, projection_metadata
```

and must record filtering, interpolation, binning, and missing-data policy.

## Required failure checks

1. Raw files without hashes cannot be ingested.
2. Session-source links with `confidence='inferred'` require explicit approval before inferential loading.
3. Streams with unapproved alignment cannot be loaded for inferential analysis.
4. Downsampling without an explicit filter policy must fail.
5. Snippet loaders with named fixed grids must return fixed vector lengths.
6. Cache use must validate source stream hashes, selection hash, grid hash, projection version, and alignment IDs.
7. A loaded batch must never lose entity IDs, stream IDs, time axes, or source map references.
8. Native ragged segments must advertise raggedness explicitly.
9. Fixed-grid segments must return fixed shape plus mask.
10. No public loader may rely on row position as identity.

# v0.35 Python functions and object additions

## PolicySet

```python
@dataclass(frozen=True)
class PolicySet:
    name: str
    missing_policy: MissingPolicy
    edge_policy: EdgePolicy
    alignment_policy: AlignmentPolicy
    cache_policy: CachePolicy
    flag_policy: FlagPolicy
    write_policy: WritePolicy
```

Required constructors:

```python
DefaultStrictPolicy()
DefaultExploratoryPolicy()
PublicationPolicy()
NoCachePolicy()
```

Required behavior:

- `Dataset.snippets`, `Dataset.segments`, and low-level `project` accept `policy: PolicySet`.
- Individual policies may be overridden only with explicit keyword arguments.
- The resolved policy bundle must be recorded in provenance.

## DraftRun

```python
@dataclass
class DraftRun:
    draft_id: str
    name: str
    created_at: datetime
    created_by: str | None
    scratch_dir: Path
    policy: PolicySet
    status: Literal["active", "promoted", "abandoned", "cleaned"]
    expires_at: datetime | None
    outputs: dict
```

Required methods/functions:

```python
Dataset.begin_draft(name: str, *, policy=DefaultExploratoryPolicy(), scratch_dir=None) -> DraftRun
cleanup_drafts(ds, *, older_than_days=7, dry_run=True) -> CleanupReport
promote_run(ds, draft, *, analysis_function, parameters, outputs, policy=PublicationPolicy()) -> AnalysisRunHandle
```

`DraftRun` may write scratch artifacts, but not canonical table partitions.

## Function-bound promotion

`promote_run` must require `analysis_function` unless the run is explicitly marked provisional and non-publication.

Required captured fields:

```python
analysis_function_name
analysis_function_hash
analysis_source_path
git_commit
worktree_status
environment_hash
input_hash
parameter_hash
promotion_policy
```

Recommended implementation helpers:

```python
hash_callable(function) -> str
capture_environment_hash() -> str
capture_git_state(path) -> GitState
validate_promotable_source(function, policy) -> None
```

## Append-only partition writers

Required writer functions:

```python
write_partitioned_table(ds, logical_table, rows, *, owner_id, partition_kind, schema_version)
register_table_partition(ds, partition_record)
scan_logical_table(ds, logical_table, *, filters=None)
```

Required partitioned tables:

```text
entity_features
analysis_artifacts
analysis_runs
entity_flags
events
intervals
view_manifest
```

Writers must not concurrently modify a shared master Parquet file. Readers may expose a master-like logical table by scanning active partitions.

## CleanupReport

```python
@dataclass
class CleanupReport:
    scanned: int
    eligible: int
    deleted: int
    skipped_promoted: int
    errors: list[str]
    dry_run: bool
```

## New required tests

- policy bundle resolves to expected component policies;
- explicit override changes only the requested component;
- draft outputs cannot write canonical partitions;
- abandoned drafts are cleaned, promoted drafts are preserved;
- promotion without callable fails for publication policy;
- callable hash changes when source changes;
- dirty worktree is recorded or rejected according to policy;
- concurrent feature writes create separate partitions;
- logical table scan unions active partitions only.


---

# v0.35 update: Registry-ready API and derived-data objects

## Function registration API, optional in early phases

Registered functions are supported from the start but not required for quick `DraftRun` exploration.

```python
from argus import register_analysis_function

@register_analysis_function(
    function_id="fit_lose_shift_residual_v1",
    inputs={
        "entity_kind": "trial",
        "required_features": ["lose_shift", "log_iti_s"],
    },
    outputs={
        "entity_kind": "animal",
        "features": ["lose_shift_residual_iti_corrected"],
    },
    allowed_contexts=["draft", "promoted", "publication"],
)
def fit_lose_shift_residual(ds, selection, params, *, run=None):
    ...
    return result
```

Promotion behavior:

```python
promote_run(
    ds,
    draft,
    analysis_function=quick_pca_preview,
    outputs=result,
    policy=DefaultExploratoryPolicy(),
)
```

Rules:

```text
DefaultExploratoryPolicy: permits unregistered functions but records source hash/status.
PublicationPolicy: requires registered active function and hash match.
AIRunPolicy: requires registered active function and contract match.
```

Python source capture should use `inspect.getsource()` and hashing when possible. Publication-grade promotion should prefer functions defined in tracked `.py` modules rather than transient notebook cells.

## Derived artifact API

```python
artifact = run.write_artifact(
    artifact_type="feature_matrix",
    data=matrix,
    row_entity_kind="animal_session_epoch",
    row_entity_ids=ids,
    dimensions=dims,
    backend_format="arrow",
)
```

```python
scores = run.write_artifact(
    artifact_type="latent_scores",
    data=scores_df,
    parent_artifact_ids=[feature_matrix_artifact.artifact_id, pca_model_artifact.artifact_id],
    backend_format="parquet",
)
```

Scalar summaries extracted from artifacts may be written to entity features:

```python
run.write_features(
    entity_kind="animal",
    entity_ids=animal_ids,
    feature_name="trajectory_length",
    values=values,
    parent_artifact_ids=[trajectory_artifact.artifact_id],
)
```

## Querying dependencies

Add dependency helpers:

```python
ds.parents(artifact_id)
ds.children(artifact_id)
ds.lineage(artifact_id)
ds.artifacts(artifact_type="feature_matrix", status="promoted")
ds.features(selection, names, version="approved")
```

Draft outputs must not be dependencies of durable runs unless promoted.

---

# v0.35 API additions

Required new functions:

```python
promote_run(ds, draft, analysis_function, *, outputs, policy=DefaultExploratoryPolicy())
generate_contract(ds, promoted_run_id)
compact_partitions(ds, table: str, policy=DefaultCompactionPolicy(), dry_run=False)
```

`promote_run()` captures callable source and environment state at promotion time. Decorators are optional convenience only, not provenance truth. `generate_contract()` emits a reviewable registration block from a successful promoted run. `compact_partitions()` creates optimized active table snapshots from many small append-only partitions and records compaction lineage.


---

# v0.35 Comprehensive object, type, and function inventory

This inventory is intended to replace vague placeholder examples. It lists the expected public and near-public ARGUS objects, types, and functions. Individual table columns and internal class fields are not exhaustively listed here; those remain in the architecture and implementation contract documents.

## Entity kinds and identity objects

- `EntityKind`
- `Animal`, `Group`, `Cohort`
- `Session`, `SessionEpoch`
- `Interval`, `Trial`, `Block`, `TaskEpoch`, `TreatmentEpoch`, `SleepState`, `ZoneVisit`, `ArtifactInterval`
- `Event`, `CueEvent`, `ResponseEvent`, `RewardEvent`, `OmissionEvent`, `LickEvent`, `ZoneEntryEvent`, `RippleEvent`, `SpindleEvent`, `StimEvent`
- `Stream`, `PhotometryStream`, `VideoStream`, `PoseStream`, `SpeedStream`, `SpikeStream`, `RateStream`, `LFPStream`, `ForceStream`, `EMGStream`
- `Unit`, `ProbeUnit`, `ROIUnit`
- `RawFile`, `IngestRun`, `Alignment`, `ClockTransform`, `AnalysisGrid`, `Projection`, `AnalysisRun`, `DraftRun`, `AnalysisArtifact`, `EntityFeature`, `EntityFlag`
- ID aliases or wrappers: `AnimalID`, `GroupID`, `SessionID`, `IntervalID`, `TrialID`, `EventID`, `StreamID`, `UnitID`, `RawFileID`, `IngestRunID`, `AlignmentID`, `ClockTransformID`, `GridID`, `ProjectionID`, `RunID`, `DraftID`, `ArtifactID`, `FunctionID`, `PartitionID`

## Core dataset and table objects

- `Dataset`
- `TableStore`
- `TablePartitionManifest`
- `SessionStore`
- `RawFileRegistry`
- `IngestRegistry`
- `FeatureRegistry`
- `FunctionRegistry`
- `ViewManifest`
- `ArtifactManifest`
- `EntityIndex`
- `SourceRecordMap`

## Selection and grouping objects

- `Selection`
- `OrderedSelection`
- `ObservationSet`
- `Grouping`
- `TrialGrouping`
- `IntervalGrouping`
- `EventGrouping`
- `UnitGrouping`
- `GroupedSelection`
- `ContrastSpec`
- `GroupDisplaySpec`
- `AuditReport`

## Relation and schema objects

- `RelationSpec`
- `Within`, `Contains`, `Overlaps`, `ChildrenOf`, `ParentOf`, `NearestPreceding`, `NearestFollowing`, `PairedWith`, `DerivedFrom`
- `RelationCardinality`
- `TaskSchema`
- `AnchorSchema`
- `EventRole`
- `IntervalRole`
- `CardinalityRule`
- `DomainVocabulary`

## Stream, clock, grid, and projection objects

- Sampling kinds: `DenseUniform`, `DenseIrregular`, `SparseTimestamps`, `Ragged`
- Modalities: `Behavior`, `Photometry`, `Video`, `Pose`, `Speed`, `SpikeTimes`, `BinnedRates`, `LFP`, `SpectralPower`, `Force`, `EMG`
- `ClockSource`
- `ClockTransform`
- `AlignmentSolution`
- `StreamSpec`
- `TimeGrid`
- `BinGrid`
- `NormalizedGrid`
- `ProjectionSpec`
- Projection methods: `LinearInterpolation`, `NearestSample`, `BinCounts`, `BinRates`, `GaussianSmoothRates`, `BandPower`, `SpectrogramProjection`, `NoProjection`
- Projection cache objects: `ProjectionCacheKey`, `ProjectionCacheEntry`, `ProjectionCacheManifest`

## Policy objects

- `PolicySet`
- `DefaultStrictPolicy`
- `DefaultExploratoryPolicy`
- `PublicationPolicy`
- `NoCachePolicy`
- Missing policies: `MissingDrop`, `MissingNaNMask`, `MissingError`, `MissingInterpolateAllowed`
- Edge policies: `EdgePadNaN`, `EdgeDropEntity`, `EdgeError`
- Alignment policies: `RequireApprovedAlignment`, `AllowProvisionalAlignment`, `RejectFailedAlignment`
- Cache policies: `CacheIfMissing`, `ForceRecompute`, `UseCacheOnly`, `NoCache`
- Flag policies: `DefaultFlagPolicy`, `StrictFlagPolicy`, `ExploratoryFlagPolicy`, `PublicationFlagPolicy`

## Load and output objects

- `SnippetBatch`
- `GroupedSnippetBatch`
- `SegmentBatch`
- `GroupedSegmentBatch`
- `SparseEventBatch`
- `RateMatrix`
- `FeatureMatrix`
- `AggregatedMeasure`
- `AggregatedTrace`
- `GroupedAggregatedMeasure`
- `GroupedAggregatedTrace`
- `ModelResult`
- `ResidualModelResult`
- `DimensionalityResult`
- `ClusteringResult`
- `ConnectivityResult`
- `SpectralResult`
- `TrajectoryResult`

## Provenance and derived-data objects

- `DraftRun`
- `AnalysisRunHandle`
- `AnalysisRunRecord`
- `RunContext`
- `InputHash`
- `ParameterHash`
- `EnvironmentHash`
- `FunctionHash`
- `AnalysisArtifactRecord`
- `ArtifactLineage`
- `ArtifactDependencyGraph`
- `GeneratedContract`
- `RegisteredFunctionSpec`
- `InputContract`
- `OutputContract`
- `PromotionReport`
- `CompactionReport`

## Core dataset functions and methods

- `Dataset(root)`
- `open_dataset(root)`
- `close_dataset(ds)`
- `table(ds, kind_or_name, ids=None, columns=None, policy=None)`
- `view(ds, name, assert_fresh=True)`
- `assert_fresh(ds, view_name)`
- `audit(selection_or_grouping)`
- `trace_entity(ds, entity_id)`
- `trace_sample(ds, batch, entity_index, stream, time_index)`
- `source_files(ds, session_id, role=None)`
- `raw_files(ds, session_id=None, animal_id=None, modality=None)`
- `source_map(ds, selection, streams=None)`

## Selection and grouping functions

- `select(ds, kind, filters=None, order_by=None, policy=None)`
- `trials(ds, **filters)`
- `intervals(ds, **filters)`
- `events(ds, **filters)`
- `sessions(ds, **filters)`
- `animals(ds, **filters)`
- `units(ds, **filters)`
- `where(ds, selection, **filters)`
- `order_by(selection, columns)`
- `intersect(selection_a, selection_b)`
- `union(selection_a, selection_b)`
- `setdiff(selection_a, selection_b)`
- `selection_from_ids(ds, kind, ids, label=None)`
- `group_by(ds, kind, groups, name=None, order=None)`
- `group_trials(ds, groups, name=None, order=None)`
- `group_by_outcome(ds, task)`
- `group_by_condition(ds, task, condition)`
- `group_by_win_stay_lose_shift(ds, task)`
- `group_by_block_position(ds, task, bins)`
- `group_by_session_quartile(ds, task)`
- `group_by_trial_bucket(ds, task, size, within)`
- `rank_within(selection, parent, by)`
- `nth_within(selection, parent, n, order_by)`
- `bucket_consecutive(selection, size, within, order_by)`

## Relation functions

- `relate(ds, source, target, relation)`
- `within(ds, source, target)`
- `contains(ds, source, target)`
- `overlaps(ds, source, target)`
- `children_of(ds, source, target_kind)`
- `parent_of(ds, source, target_kind)`
- `nearest_preceding(ds, source, target)`
- `nearest_following(ds, source, target)`
- `interval_at(ds, session, time, interval_type)`
- `events_in_intervals(ds, events, intervals)`
- `trials_in_blocks(ds, trials, blocks)`

## Stream loading and projection functions

- `streams(ds, session_id=None, modality=None, name=None)`
- `grid(ds, grid_id)`
- `projection(ds, projection_id)`
- `register_grid(ds, grid, run)`
- `register_projection(ds, projection, run)`
- `project(ds, stream, anchors, grid, projection, policy)`
- `snippets(ds, selection_or_grouping, streams, anchor, grid, projection, policy, run=None)`
- `segments(ds, selection_or_grouping, streams, grid=None, projection=None, policy=None, run=None)`
- `load_continuous(ds, session, stream, t0, t1, policy=None)`
- `load_sparse(ds, selection, units, anchor, grid, policy=None)`
- `projection_cache_status(ds, selection, streams, grid, projection)`
- `materialize_projection(ds, selection, streams, grid, projection, policy, run)`
- `invalidate_projection_cache(ds, reason, selection, streams, grid, projection)`

## Feature, artifact, and run functions

- `features(ds, selection, names, version='approved', policy=None)`
- `write_feature(run, selection, feature_name, values, feature_class, version)`
- `write_artifact(run, artifact_type, data, metadata=None, parent_artifact_ids=None)`
- `artifact(ds, artifact_id)`
- `artifacts(ds, run_id=None, artifact_type=None, status=None)`
- `lineage(ds, artifact_or_run_id)`
- `begin_run(ds, name, parameters, policy=None)`
- `DraftRun(ds, label=None, scratch_dir=None)`
- `save_draft_artifact(draft, obj, name, artifact_type, format)`
- `cleanup_drafts(ds, older_than_days=7, dry_run=True)`
- `promote_run(ds, draft, analysis_function, outputs, policy)`
- `generate_contract(ds, promoted_run_id)`
- `register_analysis_function(ds, function, function_id, input_contract, output_contract, allowed_contexts)`
- `compact_partitions(ds, table, older_than=None, target_size_mb=None, dry_run=True)`

## Aggregation, statistics, and modeling functions

- `aggregate(ds, selection_or_grouping, metric, by, hierarchy, policy=None)`
- `aggregate_trace(ds, batch, by, hierarchy, reducer, policy=None)`
- `compare_groups(result, contrast, test, correction=None)`
- `plot_group_snippets(batch, reducer, title=None, xlabel=None, ylabel=None)`
- `plot_group_features(result, x, y, group=None)`
- `fit_residual_model(ds, selection, outcome, predictors, fit_scope, score_scope, family, run)`
- `apply_residual_model(ds, model, selection, score_scope, run)`
- `build_feature_matrix(ds, rows, features, policy, run)`
- `fit_dimensionality_reduction(ds, matrix, method, parameters, run)`
- `project_latent(ds, model_artifact, matrix, run)`
- `compute_trajectories(ds, latent_scores, order_by, entity, run)`
- `cluster_trajectories(ds, trajectories, method, run)`
- `compute_pairwise_measure(ds, units, selection, metric, grid, run)`
- `compute_functional_connectivity(ds, units, selection, grid, method, run)`
- `compute_manifold(ds, units, selection, grid, method, run)`
- `compare_manifolds(ds, artifact_a, artifact_b, method, run)`
- `extract_spectral_features(ds, selection, streams, bands, grid, run)`
- `compute_coherence(ds, selection, streams, grid, method, run)`
- `compute_spike_field_locking(ds, units, lfp_streams, selection, grid, run)`

## View and ingestion functions

- `register_raw_file(ds, path, modality, claimed_metadata=None)`
- `ingest_behavior(ds, raw_file_id, parser, run)`
- `ingest_photometry(ds, raw_file_id, parser, run)`
- `ingest_video(ds, raw_file_id, parser, run)`
- `ingest_spikes(ds, raw_file_id, parser, run)`
- `ingest_lfp(ds, raw_file_id, parser, run)`
- `link_session_source_file(ds, session_id, raw_file_id, role, evidence, run)`
- `solve_alignment(ds, session_id, sources, method, run)`
- `build_trials_view(ds, task_schema, run)`
- `build_events_view(ds, run)`
- `build_intervals_view(ds, run)`
- `build_units_view(ds, run)`
- `rebuild_view(ds, view_name, run)`


---

<!-- CODE_EXAMPLES_v0.35.md -->

# ARGUS v0.35 - Code Examples

This document illustrates how to use **ARGUS** v0.35. The examples prefer safe helper methods over long query strings, to keep user-facing analysis readable and maintainable.

The examples are intentionally parallel across trial-based, interval-based, event-based, and high-dimensional workflows.

---

## 0. Setup

```python
from argus import Dataset

ds = Dataset(root='data')

# Views are ergonomic caches. Freshness is checked by default.
trials_view = ds.view('trials')
sessions_view = ds.view('sessions')
intervals_view = ds.view('intervals')
events_view = ds.view('events')
```

---

## 1. Trial-based selection still feels natural

Preferred helper style:

```python
wins = ds.trials(task='choice_task').where(win_stay=True)
wins.audit()

rows = wins.table(columns=[
    'animal_id',
    'session_id',
    'session_number_in_animal',
    'trial_number_in_session',
    'trial_number_in_animal',
    'response_time_s',
])

print(rows.head())
```

Expert query-string style remains available:

```python
wins = ds.select(
    'trial',
    "task_id == 'choice_task' and win_stay == True",
    view='trials',
    label='win_stay'
)
```

---

## 2. Third win-stay trial in each block

This is a first-class helper pattern. Do not require nested manual selections for routine block-relative logic.

```python
third_ws = (
    ds.trials(task='choice_task')
      .where(win_stay=True)
      .nth_within(parent='block', n=3, order_by='trial_number_in_block')
)

third_ws.audit()

print(third_ws.table(columns=[
    'animal_id',
    'session_id',
    'block_id',
    'block_number_in_session',
    'trial_number_in_block',
    'win_stay',
    'reward_delivered',
]).head())
```

---

## 3. Groups of 20 consecutive trials within session

```python
trial_bins = (
    ds.trials(task='choice_task')
      .bucket_consecutive(
          size=20,
          within='session',
          order_by='trial_number_in_session'
      )
)

for group in trial_bins:
    print(group.label, len(group))
```

Aggregate response time across bins:

```python
rt_by_bin = ds.aggregate(
    trial_bins,
    metric='response_time_s',
    by=['bucket_number_in_session', 'group_id'],
    hierarchy=['trial', 'session', 'animal', 'group']
)

print(rt_by_bin.data.head())
```

---

## 4. Average reaction time over several sessions for one animal

This is the hierarchical averaging case.

```python
p1 = ds.trials(task='choice_task').where(animal_id='P0001')

rt = ds.aggregate(
    p1,
    metric='response_time_s',
    by='animal',
    hierarchy=['trial', 'session', 'animal']
)

print(rt.data)
print(rt.counts)
```

Interpretation:

- trial values are summarized within each session;
- session summaries are summarized within the animal;
- sessions with more trials do not dominate the animal estimate.

---

## 5. Trial 2 of session 2 across animals

```python
session2_trial2 = (
    ds.trials(task='choice_task')
      .where(session_number_in_animal=2, trial_number_in_session=2)
)

rows = session2_trial2.table(columns=[
    'animal_id',
    'session_id',
    'session_number_in_animal',
    'trial_number_in_session',
    'trial_number_in_animal',
    'session_elapsed_time_s',
])

print(rows)
```

The raw timestamps can differ across animals. What is shared is the ordinal meaning.

Load dopamine aligned to a common event role:

```python
da = ds.snippets(
    session2_trial2,
    streams=['DA_L'],
    anchor='stimulus_onset',
    window=(-2, 4)
)

print(da.data.shape)
print(da.entity_ids[:5])
```

---

## 6. Global trial order across sessions

```python
subset = (
    ds.trials(task='choice_task')
      .where(animal_id='P0001')
      .filter("session_number_in_animal <= 2")
      .order('trial_number_in_animal')
)

print(subset.table(columns=[
    'session_number_in_animal',
    'trial_number_in_session',
    'trial_number_in_animal',
]).head(15))
```

`trial_number_in_animal` is the authoritative longitudinal order field.

---

## 7. Photometry on trial subsets

```python
rewarded = ds.trials(task='choice_task').where(reward_delivered=True)

reward_da = ds.snippets(
    rewarded,
    streams=['DA_L', 'GCaMP_MSN_L'],
    anchor='reward',
    window=(-2, 4)
)

print(reward_da.data.shape)       # (n_trials, n_streams, n_timebins)
print(reward_da.stream_ids)
print(reward_da.time_axis_s[:5])
```

The loader output carries entity IDs, stream IDs, time axes, dropped rows, and provenance.

---

## 8. Signal-first workflow: high dopamine reward trials

```python
rewarded = ds.trials(task='choice_task').where(reward_delivered=True)

da = ds.snippets(
    rewarded,
    streams=['DA_L'],
    anchor='reward',
    window=(0, 3)
)

peak = da.data[:, 0, :].max(axis=-1)
threshold = np.quantile(peak, 0.75)

high_da = ds.selection_from_ids(
    kind='trial',
    ids=rewarded.ids[peak > threshold],
    label='high_DA_reward',
    order_by=rewarded.order_by
)

high_da.audit()
print(high_da.table(columns=['win_stay', 'response_time_s']).head())
```

If the peak should become a reusable feature, write it through an `AnalysisRun`.

---

## 9. Dynamic dopamine bump during feeder approach

A moving, emergent bump should be detected once and stored as derived events.

```python
trials = ds.trials(task='choice_task')

run = ds.begin_run(
    name='detect_da_approach_bump',
    parameters={
        'stream': 'DA_L',
        'search_window': ['feeder_approach_start', 'reward'],
        'method': 'local_peak_v1',
        'min_prominence_z': 1.0,
    }
)

bump_events = ds.detect_events(
    selection=trials,
    stream='DA_L',
    event_type='da_approach_bump_peak',
    search_window=('feeder_approach_start', 'reward'),
    method='local_peak_v1',
    run=run
)

run.finish(notes='Detected DA approach-bump events for aligned trial snippets.')
```

Then load snippets normally:

```python
da_bump = ds.snippets(
    bump_events,
    streams=['DA_L'],
    anchor='self',
    window=(-0.5, 0.5)
)
```

Write bump amplitude as a feature:

```python
bump_peak = da_bump.data[:, 0, :].max(axis=-1)

run = ds.begin_run(
    name='write_da_bump_peak_feature',
    parameters={'source_event_type': 'da_approach_bump_peak'}
)

run.write_features(
    selection=bump_events,
    feature_name='da_approach_bump_peak_value',
    values=bump_peak,
    feature_class='derived'
)

run.finish()
```

---

## 10. Open field: fixed windows and zone visits

```python
of_windows = ds.intervals(
    task='open_field',
    interval_type='fixed_time_window',
    order_by=['session_id', 'ordinal_in_session']
)

of_windows.audit()

features = of_windows.features([
    'distance_traveled_cm',
    'mean_speed_cm_s',
    'center_dwell_fraction',
])

print(features.head())
```

Within-session change:

```python
within = ds.aggregate(
    of_windows,
    metric='distance_traveled_cm',
    by=['ordinal_in_session', 'group_id'],
    hierarchy=['interval', 'session', 'animal', 'group']
)
```

Across-session longitudinal change:

```python
longitudinal = ds.aggregate(
    of_windows,
    metric='distance_traveled_cm',
    by=['ordinal_in_animal', 'group_id'],
    hierarchy=['interval', 'animal', 'group']
)
```

Zone visit segments:

```python
center_visits = ds.intervals(
    task='open_field',
    interval_type='zone_visit',
    label='center'
)

pos = ds.segments(
    center_visits,
    streams=['position_xy'],
    resample_to=50
)
```

---

## 11. Fear/cue: cue epochs and freezing

```python
cue_epochs = ds.intervals(
    task='fear_cue',
    interval_type='cue_epoch',
    order_by=['session_id', 'ordinal_in_session']
)

freezing = cue_epochs.features([
    'freeze_fraction',
    'mean_speed_cm_s',
    'latency_to_freeze_s',
])

print(freezing.head())
```

Photometry around cue onset:

```python
da_cue = ds.snippets(
    cue_epochs,
    streams=['DA_L'],
    anchor='start',
    window=(-10, 30)
)
```

---

## 12. Sleep-state intervals and ripple events

```python
nrem = ds.intervals(interval_type='sleep_state', label='NREM')
ripples = ds.events(event_type='ripple_peak')

nrem_ripples = ds.relate(
    ripples,
    target_kind='interval',
    relation='within',
    target_selection=nrem,
    label='ripples_in_nrem'
)

nrem_ripples.audit()
```

LFP snippets around ripple peaks:

```python
ripple_lfp = ds.snippets(
    nrem_ripples,
    streams=['CA1_LFP'],
    anchor='self',
    window=(-0.2, 0.2)
)
```

Full NREM LFP segments:

```python
nrem_lfp = ds.segments(
    nrem,
    streams=['CA1_LFP'],
    resample_to=1000
)
```

---

## 13. Behavioral model: slope of shift-after-loss versus ITI

This is an intentional trial-concatenation case, not hierarchical pre-averaging.

```python
loss_trials = ds.trials(task='choice_task').where(previous_reward_delivered=False)

spec = ModelSpec(
    selection=loss_trials,
    outcome='shift',
    predictors=['log_iti_s'],
    family='binomial',
    fit_scope='animal',
    observation_grain='trial',
    aggregation_before_fit=None,
    output_name='shift_after_loss_vs_log_iti_slope'
)

slope_result = ds.fit_model(spec)
print(slope_result.summary_table)
```

---

## 14. Residualized lose-shift score correcting for ITI

```python
loss_trials = ds.trials(task='choice_task').where(previous_reward_delivered=False)

spec = ResidualModelSpec(
    selection=loss_trials,
    outcome='shift',
    predictors=['log_iti_s', 'session_elapsed_time_s'],
    family='binomial',
    fit_scope='global',
    score_scope='animal',
    observation_grain='trial',
    output_feature='lose_shift_residual_iti_corrected'
)

model = ds.fit_residual_model(spec)
model.write_feature()

animal_scores = ds.features(
    ds.select('animal'),
    ['lose_shift_residual_iti_corrected']
)
```

---

## 15. PCA trajectory of multivariate behavior features

```python
animals = ds.select('animal')

matrix = ds.build_feature_matrix(
    selection=animals,
    features=[
        'p_win_stay',
        'p_lose_shift',
        'mean_response_time_s',
        'response_entropy',
        'center_dwell_fraction_open_field',
        'da_peak_reward',
    ],
    row_kind='animal',
    missing='drop_with_report'
)

pca = ds.fit_dimensionality_reduction(
    matrix,
    method='pca',
    n_components=3
)

print(pca.embedding.head())
print(pca.provenance)
```

---

## 16. Multi-task feature comparison

Decision-task behavior versus open-field anxiety-like metrics:

```python
animals = ds.select('animal')

features = ds.features(animals, [
    'p_win_stay',
    'p_lose_shift',
    'mean_response_time_s',
    'open_field_center_dwell_fraction',
])

corr = features[['p_win_stay', 'open_field_center_dwell_fraction']].corr()
print(corr)
```

For inferential outputs, record the analysis run and entity counts.

---

## 17. Gene-expression matrix joined to behavior

Assay data should be represented as matrices/artifacts, then joined by animal ID.

```python
gene_matrix = ds.load_feature_matrix(
    artifact_type='assay_matrix',
    assay_type='gene_expression',
    region='NAc'
)

behavior = ds.features(ds.select('animal'), [
    'p_exploration',
    'p_win_stay',
    'mean_da_peak_reward',
])

joined = ds.join_matrix_to_features(
    matrix=gene_matrix,
    features=behavior,
    on='animal_id'
)

model = ds.fit_model(ModelSpec(
    data=joined,
    outcome='p_exploration',
    predictors='gene_matrix',
    model='regularized_regression',
    fit_scope='global'
))
```

---

## 18. Functional connectivity over session quartiles

Reserved but intended shape:

```python
units = ds.select('unit', "brain_region == 'NAc' and quality_status == 'ok'")
quartiles = ds.trials(task='choice_task').bucket_consecutive(
    size='quartile',
    within='session',
    order_by='trial_number_in_session'
)

conn = ds.compute_functional_connectivity(
    units=units,
    windows=quartiles,
    signal='spike_rate_20ms',
    method='noise_correlation'
)

print(conn.artifact_id)
```

This should write a connectivity matrix artifact, not thousands of scalar feature rows unless specific summaries are extracted.

---

## 19. View freshness and provenance checks

```python
ds.assert_fresh('trials')

run = ds.begin_run(
    name='reward_da_win_stay_summary',
    parameters={
        'selection': 'rewarded choice trials',
        'stream': 'DA_L',
        'anchor': 'reward',
        'window': [0.0, 1.0],
        'aggregation': 'trial->session->animal',
    }
)

rewarded = ds.trials(task='choice_task').where(reward_delivered=True)
da_peak = ds.aggregate(
    rewarded,
    metric={
        'type': 'snippet_metric',
        'stream': 'DA_L',
        'anchor': 'reward',
        'window': (0.0, 1.0),
        'func': 'max',
    },
    by='animal'
)

run.save_table('reward_da_peak_by_animal.parquet', da_peak.data)
run.finish(notes='Reward-aligned dopamine peak by animal.')
```

---

## 20. Summary

ARGUS v0.35 supports:

- trial-based choice-task workflows;
- block-relative selection such as third win-stay per block;
- consecutive trial buckets;
- event-aligned photometry;
- dynamic anchors as derived events;
- open field windows and zone visits;
- fear/cue epochs;
- sleep states and ripple events;
- residualized behavioral scores;
- feature matrices, PCA, and future manifold/connectivity analyses;
- gene/proteomic/assay integration by animal and region.

The common pattern is explicit identity, explicit time, explicit relations, explicit feature versions, explicit flags, and explicit provenance.



---

# v0.35 examples: provenance, sampling grids, and cacheable projections

## Registering raw files

```python
from argus import Dataset

ds = Dataset('data')

raw = ds.register_raw_files('/raw/experiment_12')
print(raw[['raw_file_id', 'modality', 'original_filename', 'content_hash_sha256']])
```

The resulting raw-file IDs are used later to prove where behavior events and photometry streams came from. Folder location is only a discovery hint.

## Linking behavior and photometry files to a session

```python
session_id = ds.create_or_match_session(
    animal_id='P001',
    date='2026-04-21',
    start_time='14:30:22'
)

ds.link_source_file(session_id, behavior_file_id,
                    role='primary_behavior',
                    link_method='embedded_metadata',
                    confidence='exact')

ds.link_source_file(session_id, photometry_file_id,
                    role='photometry',
                    link_method='ttl_sync',
                    confidence='ttl_confirmed')
```

## Ingesting behavior events and trial intervals

```python
run = ds.begin_ingest(
    name='ingest_choice_behavior_v1',
    parameters={'parser': 'custom_rig_csv_v1'}
)

ds.ingest_behavior(session_id, behavior_file_id, run_id=run.run_id)
run.finish()
```

After this, `events.parquet`, `intervals.parquet`, and `source_record_map.parquet` can trace each event/trial back to the raw behavior file and source row.

## Ingesting photometry and alignment

```python
run = ds.begin_ingest(
    name='ingest_photometry_v1',
    parameters={'sync': 'ttl_pulse_match_v1'}
)

alignment_id = ds.solve_alignment(
    session_id,
    source_files=[behavior_file_id, photometry_file_id],
    method='ttl_pulse_match_v1',
    run_id=run.run_id
)

ds.ingest_photometry(
    session_id,
    photometry_file_id,
    alignment_id=alignment_id,
    streams=['DA_L', 'GCaMP_NAc'],
    run_id=run.run_id
)
run.finish()
```

## Checking which files produced a session

```python
ds.source_files('P001_S03')
```

Expected output includes behavior, photometry, video, sync, and later ephys files with confidence and link method.

## Loading reward-aligned photometry on a named grid

```python
rewarded = ds.trials(task='choice_task').where(reward_delivered=True)

da = ds.snippets(
    rewarded,
    streams=['DA_L'],
    anchor='reward',
    grid='reward_photometry_50hz_v1',
    projection='photometry_linear_50hz_v1'
)

print(da.data.shape)       # n_trials x n_streams x n_timepoints
print(da.valid_mask.shape) # same shape
print(da.grid_id)
print(da.projection_id)
```

Every row has a trial ID, every stream has a stream ID, and every sample has a relative time axis.

## Tracing one photometry sample back to raw files

```python
trace = ds.trace_sample(da, entity_index=10, stream='DA_L', time_index=150)
print(trace)
```

Expected contents:

```text
entity_id: trial ID
stream_id: photometry stream ID
session_id: session ID
animal_id: animal ID
absolute_session_time_s: exact sample time
anchor_event_id: reward event ID
signal_source_file_id: raw photometry file
behavior_source_file_id: raw behavior file
alignment_id: approved alignment solution
clock_transform_id: stream clock transform
```

## Finding the trial/block for an arbitrary photometry time

```python
trial = ds.interval_at('P001_S03', 123.40, interval_type='trial')
block = ds.interval_at('P001_S03', 123.40, interval_type='block')
```

The interval convention is half-open: `[start_time_s, end_time_s)`. Thus boundary behavior is deterministic, an exotic luxury in scientific computing.

## Video pose on its own grid

```python
approach_trials = ds.trials(task='choice_task').where(reward_delivered=True)

pose = ds.snippets(
    approach_trials,
    streams=['nose_xy', 'body_center_xy'],
    anchor='reward',
    grid='reward_video_pose_30hz_v1',
    projection='video_pose_linear_30hz_v1'
)
```

The vector length differs from 50 Hz photometry, but is fixed within the video grid.

## Spike counts on a bin grid

```python
spk = ds.snippets(
    rewarded,
    streams=['probe0_units'],
    anchor='reward',
    grid='reward_spike_rate_50ms_v1',
    projection='spike_rate_50ms_gaussian_v1'
)
```

Sparse spikes are not interpolated. They are counted or smoothed into bins according to the projection spec.

## LFP band power instead of raw resampling

```python
theta = ds.snippets(
    rewarded,
    streams=['CA1_LFP'],
    anchor='reward',
    grid='reward_lfp_power_100ms_v1',
    projection='lfp_theta_power_100ms_v1'
)
```

For LFP, the projection spec must declare filtering and downsampling. Silent downsampling is banned, as it should be in any society with plumbing and statistics.

## Cache behavior

```python
# Use cache if valid.
da1 = ds.snippets(rewarded, streams=['DA_L'], anchor='reward',
                  grid='reward_photometry_50hz_v1', cache='use_if_valid')

# Force rebuild.
da2 = ds.snippets(rewarded, streams=['DA_L'], anchor='reward',
                  grid='reward_photometry_50hz_v1', cache='rebuild')

# Require existing projection cache.
da3 = ds.snippets(rewarded, streams=['DA_L'], anchor='reward',
                  grid='reward_photometry_50hz_v1', cache='require')
```

The loader provenance must say whether the data came from cache or were freshly projected.

# v0.35 examples: policy bundles, drafts, promotion, and partitioned writes

## Low-level projection with a policy bundle

```python
snips = project(
    ds,
    stream="DA_L",
    anchors=reward_times,
    grid="reward_photometry_50hz_v1",
    projection="photometry_linear_50hz_v1",
    policy=DefaultStrictPolicy(),
)
```

The long-form component policies still exist for internals, but ordinary analysis code should use named bundles. Humans have enough ways to mistype things already.

## Exploratory draft analysis

```python
draft = ds.begin_draft(
    "try_dopamine_peak_thresholds",
    policy=DefaultExploratoryPolicy(),
)

rewarded = ds.trials(task="choice_task", reward_delivered=True)

da = ds.snippets(
    rewarded,
    streams=["DA_L"],
    anchor="reward",
    grid="reward_photometry_50hz_v1",
    run=draft,
)

peaks = da.data.max(axis=-1)
```

The draft can hold scratch outputs. It does not create official feature rows.

## Cleaning abandoned drafts

```python
report = cleanup_drafts(ds, older_than_days=7, dry_run=True)
print(report)

cleanup_drafts(ds, older_than_days=7, dry_run=False)
```

Promoted drafts must be skipped.

## Publication-grade promotion

```python
def dopamine_reward_peak_analysis(ds, selection, params):
    da = ds.snippets(
        selection,
        streams=params["streams"],
        anchor="reward",
        grid=params["grid"],
        policy=PublicationPolicy(),
    )
    return {
        "da_peak_reward": da.data.max(axis=-1),
        "entity_ids": da.entity_ids,
    }

params = {
    "streams": ["DA_L"],
    "grid": "reward_photometry_50hz_v1",
}

outputs = dopamine_reward_peak_analysis(ds, rewarded, params)

run = promote_run(
    ds,
    draft,
    analysis_function=dopamine_reward_peak_analysis,
    parameters=params,
    outputs=outputs,
    policy=PublicationPolicy(),
)

write_features(
    ds,
    selection=rewarded,
    feature_name="da_peak_reward",
    values=outputs["da_peak_reward"],
    run=run,
)
```

`promote_run` records function hash, environment hash, input hash, parameter hash, and git state.

## Partitioned feature writes

The feature write creates a run-owned partition:

```text
data/tables/entity_features/run_id=RUN_2026_001/part-000.parquet
```

and registers it in:

```text
data/tables/table_partitions.parquet
```

Analysts still read normally:

```python
features = ds.features(rewarded, ["da_peak_reward"])
```

Behind the curtain, ARGUS scans the active partitions. The curtain exists because users deserve ergonomics, not a lecture every time they want a column.


---

# v0.35 examples: Registered functions and multi-level derived data

## Quick exploration without registration

```python
draft = DraftRun(ds)

preview = quick_pca_preview(
    ds,
    trials,
    features=["lose_shift_residual", "da_peak_reward"],
    run=draft,
)

promote_run(
    ds,
    draft,
    analysis_function=quick_pca_preview,
    outputs=preview,
    policy=DefaultExploratoryPolicy(),
)
```

## Publication-grade registered function

```python
@register_analysis_function(
    function_id="fit_learning_pca_v1",
    inputs={
        "entity_kind": "animal_session_epoch",
        "required_features": ["lose_shift_residual", "da_peak_reward"],
    },
    outputs={
        "artifacts": ["feature_matrix", "pca_model", "latent_scores"],
    },
    allowed_contexts=["publication"],
)
def fit_learning_pca(ds, analysis_dataset, *, run):
    ...
    return artifacts
```

## Multi-experiment latent trajectory pipeline

```python
run1 = ds.begin_run(name="build_cross_experiment_dataset")
analysis_dataset = build_analysis_dataset(
    ds,
    experiments=["exp_male", "exp_female", "exp_lesion"],
    feature_versions="approved",
    flag_policy=DefaultStrictPolicy(),
    run=run1,
)
run1.finish()

run2 = ds.begin_run(name="learning_feature_matrix")
feature_matrix = build_feature_matrix(
    ds,
    analysis_dataset,
    rows="animal_session_epoch",
    features=["lose_shift_residual", "response_time_residual", "da_peak_reward"],
    run=run2,
)
run2.finish()

run3 = ds.begin_run(name="fit_learning_pca")
pca_artifacts = fit_learning_pca(ds, feature_matrix, n_components=3, run=run3)
run3.finish()

run4 = ds.begin_run(name="compute_learning_trajectories")
traj = compute_latent_trajectories(
    ds,
    pca_artifacts.latent_scores,
    trajectory_entity="animal",
    order_by="session_number_in_animal",
    run=run4,
)
run4.write_features(
    entity_kind="animal",
    entity_ids=traj.animal_ids,
    feature_name="trajectory_length",
    values=traj.lengths,
    parent_artifact_ids=[traj.artifact_id],
)
run4.finish()
```

---

# v0.35 examples

## Promote an exploratory run without decorators

```python
def fit_learning_pca(ds, selection, params, *, run=None):
    matrix = build_feature_matrix(ds, selection, params["features"], run=run)
    model, scores = fit_pca(matrix, n_components=params["n_components"])
    return {"matrix": matrix, "model": model, "scores": scores}

draft = DraftRun(ds)
result = fit_learning_pca(ds, learning_epochs, params, run=draft)

promoted = promote_run(
    ds,
    draft,
    fit_learning_pca,
    outputs=result,
    policy=DefaultExploratoryPolicy(),
)
```

`promote_run()` captures source and environment at promotion time.

## Generate a function registration contract

```python
contract_source = generate_contract(ds, promoted.run_id)
print(contract_source)
```

The user reviews and commits the generated `register_analysis_function(...)` block before publication-grade promotion.

## Compact partitions

```python
compact_partitions(ds, "entity_features", dry_run=True)
compact_partitions(ds, "entity_features")
```

The compacted snapshot is added to `table_partitions.parquet`, and superseded partitions remain available for audit.


---

<!-- MIGRATION_PLAN_v0.35.md -->

# ARGUS v0.35 - Migration Plan

This document maps the existing early behavior + photometry repository into **ARGUS v0.35**. The plan preserves current trial-based workflows while adding the stricter v0.35 contracts needed for continuous data, safer indexing, extensibility, and future AI-assisted analysis.

---

## Migration goals

1. Preserve existing choice-task behavior and photometry outputs.
2. Stop relying on `trial_number` or row order as join mechanisms.
3. Introduce canonical IDs, session time, alignment records, and manifests early.
4. Add canonical `intervals`, `events`, and `entity_relations`.
5. Treat trials as interval subtypes and expose `trials.parquet` as a view.
6. Add task schemas so trial event pivoting and anchors are deterministic.
7. Add flags, flag policies, feature registry, artifacts, and analysis runs before large expansion.
8. Keep the public analysis API small, safe, and pleasant enough that people might actually use it.

---

## Mapping from old concepts to new concepts

| Current concept | ARGUS v0.35 concept |
|---|---|
| Flat behavioral DataFrame | `trials` materialized view with `view_build_id` |
| `trial_number` join key | typed IDs + `entity_relations` |
| Session-local trial row | trial interval: `interval_type == 'trial'` |
| Block columns | block intervals + trial view convenience columns |
| Event timestamps in trial table | canonical `events.parquet` + task schema pivot |
| `PhotometrySession` HDF5 object | stream inside session store |
| `extract_epochs()` | `Dataset.snippets()` |
| ad hoc boolean masks | typed ordered `Selection` and `Grouping` |
| nested select/filter code | helpers: `where`, `nth_within`, `bucket_consecutive` |
| session YAML metadata | normalized canonical tables + dataset manifest |
| temporary exclusion columns | `EntityFlag` + named `FlagPolicy` |
| notebook-local model outputs | `EntityFeature` or `AnalysisArtifact` + `AnalysisRun` |
| high-dimensional matrices in ad hoc files | `analysis_artifacts` and `feature_matrices` |

---

## Recommended stages

### Stage 0 - Freeze current outputs

Before adding abstractions:

- identify 3 to 5 representative behavior and photometry workflows;
- save reference trial tables, summary statistics, snippets, and figures;
- include at least one block-based analysis and one photometry reward-aligned snippet analysis;
- save expected row counts and entity counts.

Purpose: create regression targets so the rewrite cannot silently change established behavior or photometry outputs.

---

### Stage 1 - Canonical IDs and dataset manifest

Deliverables:

- stable `animal_id`, `session_id`, `interval_id`, `event_id`, `stream_id`;
- first `dataset_manifest.json`;
- normalized `groups`, `animals`, `sessions`, `session_subjects`, `implants`, and `tasks` tables;
- ID validation checks for uniqueness and stability.

Notes:

- for single-animal sessions, still write `session_subjects` with one primary subject;
- keep legacy aliases where useful, but do not make them canonical.

---

### Stage 2 - Clock and alignment layer

Deliverables:

- `clock_sources.parquet`;
- `session_alignment.parquet`;
- preliminary alignment validation metrics;
- explicit alignment status: `approved`, `provisional`, or `failed`;
- alignment enforcement in loaders.

Acceptance tests:

- failed alignment sessions cannot be used by inferential loaders;
- every stream has a valid alignment reference;
- valid time range is known for each aligned stream.

---

### Stage 3 - Session store for current modalities

Deliverables:

- HDF5 session store for current behavior + photometry data;
- stream registry in `streams.parquet`;
- dense uniform loader by session time;
- sparse timestamp placeholder for licks/spikes/events;
- no direct backend access from notebooks.

Initial streams:

- photometry traces;
- task-derived event streams if useful;
- optional behavior-derived dense streams such as speed, if available.

---

### Stage 4 - Canonical events, intervals, and relations

Deliverables:

- `intervals.parquet`;
- `events.parquet`;
- `entity_relations.parquet`;
- trial intervals extracted from existing behavior parsing;
- block intervals extracted from task metadata;
- cue, response, reward, lick, and other task events extracted;
- relations between trial intervals and child events;
- relations between block intervals and trial intervals.

Important rule:

```text
trial == interval where interval_type == 'trial'
```

Do not create a second canonical trial table.

---

### Stage 5 - Task schemas and anchor resolution

Deliverables:

- YAML or table-backed `task_schema` for the current choice task;
- event roles for cue, response, reward, first lick, etc.;
- cardinality rules;
- missing-data policies;
- anchor names used by `Dataset.snippets()`.

Acceptance tests:

- duplicate `exactly_one` event roles fail or follow explicit reduction rules;
- missing required anchors fail loudly;
- many-event roles such as licks require reduction or aggregate features.

---

### Stage 6 - Materialized views with manifests

Deliverables:

- `views/trials.parquet`;
- `views/sessions.parquet`, `views/animals.parquet`, `views/events.parquet`, `views/intervals.parquet` as needed;
- `view_manifest.parquet`;
- view freshness checker.

The `trials` view must include:

- `trial_id` alias equal to canonical interval identity;
- `trial_number_in_session`;
- `trial_number_in_animal`;
- `block_id`;
- `block_number_in_session`;
- `trial_number_in_block`;
- `trials_since_block_start`;
- `np_delay_time_s` where applicable;
- `reward_delay_time_s` where applicable;
- common behavior features;
- common photometry summary features when computed.

---

### Stage 7 - Public API core

Deliverables:

- `Dataset`;
- ordered `Selection`;
- `Grouping`;
- `Dataset.select()`;
- `Dataset.trials()`, `.intervals()`, `.events()`;
- `Dataset.relate()`;
- `Dataset.snippets()`;
- `Dataset.segments()`;
- `Dataset.aggregate()`;
- `Selection.audit()`;
- helper methods: `where`, `rank_within`, `nth_within`, `bucket_consecutive`.

Compatibility target:

- current trial-based photometry analyses can be expressed entirely through the new public API.

---

### Stage 8 - Features, flags, flag policies, and run provenance

Deliverables:

- `feature_registry.parquet`;
- `entity_features.parquet`;
- `entity_flags.parquet`;
- `flag_policies.parquet`;
- `analysis_runs.parquet`;
- feature writer requiring run records when appropriate;
- default policy `default_view_v1`.

This stage must happen before expanding to many new analyses. Otherwise derived values multiply in notebooks like rabbits with grant funding.

---

### Stage 9 - Regression parity with existing behavior + photometry

Deliverables:

- port representative notebooks/scripts;
- compare output row counts, trial summaries, photometry snippets, and aggregate values to Stage 0 references;
- document intentional differences, if any;
- block use of old direct loaders in new analysis code.

Acceptance criteria:

- current behavior + photometry workflows match within predefined tolerance;
- current trial table can be replaced by `views/trials.parquet`;
- all photometry snippets are loaded through `Dataset.snippets()`.

---

### Stage 10 - Continuous workflow conventions

Deliverables:

- open field fixed-window intervals;
- open field zone visits and zone events;
- fear/cue cue epochs, baseline epochs, and freezing features;
- sleep-state intervals;
- ripple/spindle events;
- candidate replay windows.

Important:

- do not create separate frameworks for sleep, open field, or social interaction;
- use the same `intervals`, `events`, `entity_relations`, features, artifacts, loaders, and run records.

---

### Stage 11 - Modeling and artifact layer

Deliverables:

- `analysis_artifacts.parquet`;
- `feature_matrices.parquet`;
- `assay_samples.parquet`;
- `ModelSpec` and `ResidualModelSpec`;
- `build_feature_matrix()`;
- `fit_residual_model()`;
- dimensionality reduction interface;
- artifact writing through `AnalysisRun`.

Initial modeling targets:

- lose-shift residualized for ITI;
- response time residualized for within-session time;
- PCA of animal/session-level behavior features;
- correlation of open-field metrics with choice-task summaries;
- assay/gene matrix joined to animal-level behavior or neural features.

---

### Stage 12 - Units, LFP, imaging, and population analyses

Deliverables:

- `units.parquet` populated;
- sparse spike timestamp loader;
- binned firing rate streams;
- LFP stream conventions;
- spectral feature extraction interface;
- pairwise correlation / functional connectivity artifact;
- manifold artifact interface;
- optional persistent cell/ROI identity for longitudinal imaging.

Do not begin this stage until the session store, relations, loaders, and artifact layer are stable.

---

## Early non-negotiables

These cannot be postponed.

1. Canonical IDs.
2. Alignment records.
3. Session store access only through public loaders.
4. Canonical intervals and events.
5. Entity relations.
6. Task schemas for trial views and anchors.
7. Flag policies.
8. Analysis runs.
9. View manifests.
10. Ordered selections and loader order preservation.

---

## What should not be built first

To avoid architecture theater, do not build these before the core works:

- a giant ontology of every possible event type;
- full cloud-native storage;
- autonomous AI governance;
- a separate framework for sleep;
- a separate framework for social behavior;
- a separate ephys-only loader bypassing the session store;
- a full GUI;
- every possible plotting wrapper.

---

## Required regression and safety tests

| Test | Failure caught |
|---|---|
| ID uniqueness | Cross-session ID collisions |
| Trial alias test | `trial_id` maps to canonical `interval_id` |
| Interval boundary test | Wrong inclusion at exact start/end boundaries |
| Alignment enforcement | Failed/provisional alignment used silently |
| Stream registry shape test | Backend data shape mismatches registry |
| Loader order test | Snippet rows reordered relative to selection |
| Anchor cardinality test | Missing/duplicate anchors mishandled |
| Relation cardinality test | One-to-many or many-to-many relations hidden |
| Trial view reconstruction | View fails to match known behavior outputs |
| View freshness test | Stale views used silently |
| Feature version test | Mixed/stale feature versions used silently |
| Flag policy test | Exclusions differ without provenance |
| Provenance test | Modeled features written without run record |
| Dynamic-event provenance | Detected events lack source run |
| Aggregation-count test | Entity counts not reported |
| No-direct-backend-access test | Notebooks use HDF5/Zarr paths directly |
| Missing-data policy test | Dropping/padding undocumented |
| Artifact shape test | Matrix dimensions/entity IDs mismatched |
| Assay join test | Gene/protein matrix rows align to animals explicitly |

---

## Exit criteria for v0.35 core migration

The migration is complete for the core when:

- current behavior + photometry workflows run through the v0.35 API;
- `trials.parquet` replaces the old flat trial table in normal use;
- canonical `intervals`, `events`, and `entity_relations` are populated;
- task schemas build the trial view and anchors;
- view freshness checks work;
- flags, flag policies, feature registry, and analysis runs are operational;
- signal loaders preserve entity order and report dropped entities;
- at least one continuous workflow, such as open field or sleep, is expressed without fake trials;
- a residualized model-derived feature can be written with provenance;
- high-dimensional artifacts have a reserved, tested path.



---

# v0.35 implementation sequence

The Python reference implementation should proceed in modality stages while keeping the same canonical data model.

## Stage A — Behavior core

Deliverables:

- `raw_files`, `ingest_runs`, `session_source_files`, and `source_record_map`
- normalized `groups`, `animals`, `sessions`, `tasks`
- behavior event ingestion
- trial and block intervals
- `entity_relations`
- `trials` materialized view
- flag policies and view manifests
- behavior-only `Dataset`, `Selection`, `Grouping`, `aggregate`

Acceptance gates:

- no behavior-derived row lacks raw-file provenance
- trial view rebuilds deterministically from intervals/events/features
- third win-stay trial per block works through `nth_within`, not select-on-select gymnastics
- trial buckets of 15/20 consecutive trials work with explicit ordering

## Stage B — Photometry

Deliverables:

- photometry stream registry rows
- clock sources and clock transforms
- approved alignment records
- HDF5/Zarr native photometry storage
- named photometry grids
- photometry projection specs
- reward/cue/trial snippet loaders
- projection cache records

Acceptance gates:

- every photometry stream links to a raw file, ingest run, alignment ID, and backend path
- reward-aligned snippets return fixed shape and valid mask
- sample tracing returns trial, block, animal, behavior file, photometry file, and alignment record
- cache invalidates when source stream hash, grid, projection, or alignment changes

## Stage C — Video

Deliverables:

- video raw-file registration and frame clock mapping
- pose/position streams in session store
- position/speed/head-direction features
- video pose grids and projection specs
- open-field fixed windows and zone-visit intervals

Acceptance gates:

- frame timestamps map to session time
- pose snippets and open-field segments carry masks for tracking-confidence failures
- behavior + pose cross-modal queries use session time and relations, not row position

## Stage D — Ensemble spikes

Deliverables:

- `units.parquet`
- spike timestamp streams
- binned spike-rate projection specs
- feature matrices and analysis artifacts
- pairwise measures and functional connectivity artifacts
- manifold interface skeletons

Acceptance gates:

- sparse spikes are never interpolated as dense signals
- spike-rate matrices preserve unit IDs, entity IDs, bin IDs, and grid IDs
- manifold/connectivity outputs are artifacts with `AnalysisRun` provenance

## Stage E — Local fields

Deliverables:

- LFP stream registry and native dense storage
- LFP-specific projection specs for resampling, band power, spectrograms, coherence
- spectral feature writers
- spike-field locking interface

Acceptance gates:

- any LFP downsampling declares a filter/anti-alias policy
- spectral outputs carry frequency axes, time axes, stream IDs, and projection IDs
- coherence and spike-field outputs are artifacts, not anonymous matrices from the void

## Stage F — Cross-modality and omics

Deliverables:

- assay sample tables
- high-dimensional feature/artifact support
- animal/session-level cross-task feature matrices
- residual model and dimensionality-reduction pipelines

Acceptance gates:

- post-mortem and omics data link to animal/sample IDs with source provenance
- cross-task joins occur through declared grains and aggregation specs
- model-derived scores require `AnalysisRun`

# v0.35 migration additions

Add these operational hardening steps before broad multi-user deployment.

## Stage 13 - Policy bundles

Deliverables:

- `PolicySet` base class or dataclass;
- `DefaultStrictPolicy`, `DefaultExploratoryPolicy`, `PublicationPolicy`, `NoCachePolicy`;
- loader/projection support for bundles;
- provenance recording of resolved policies.

Exit criteria:

- all low-level projection tests pass using bundles;
- snippets/segments wrappers default to appropriate bundles;
- no public example requires a 9-argument policy call.

## Stage 14 - DraftRun lifecycle

Deliverables:

- `Dataset.begin_draft()`;
- tempdir-backed or configured scratch root;
- `cleanup_drafts()`;
- cleanup report;
- prevention of canonical writes from draft-only outputs.

Exit criteria:

- unpromoted draft scratch folders are removable;
- promoted drafts are preserved;
- draft outputs cannot appear in approved feature tables.

## Stage 15 - Function-bound promotion

Deliverables:

- `promote_run(..., analysis_function=...)`;
- callable source hashing;
- environment hash;
- git state capture;
- publication policy rejects untracked notebook-only code unless explicitly exported/registered.

Exit criteria:

- promotion without callable fails under `PublicationPolicy`;
- function hash is written to `analysis_runs` partition;
- dirty worktree behavior is policy-controlled.

## Stage 16 - Append-only partitioned writes

Deliverables:

- partitioned table writer;
- `table_partitions.parquet` manifest;
- logical table scanner;
- run-owned partitions for features, artifacts, flags, and analysis runs;
- ingest-owned partitions for events/intervals.

Exit criteria:

- concurrent writes do not target the same physical Parquet file;
- logical reads union active partitions;
- superseded/quarantined partitions are excluded by default.


---

# v0.35 implementation additions

## Add in the first behavior/photometry phases

1. Add nullable function metadata to `AnalysisRun`.
2. Add an initially optional `function_registry` partitioned table.
3. Add function/source hashing helpers using `inspect`, `hashlib`, and git metadata where available.
4. Add promotion policy checks:
   - exploratory policy permits unregistered functions;
   - publication policy requires registered active function;
   - AI policy requires registered active function and input/output contract match.
5. Add `analysis_artifacts` table and artifact manifest files.
6. Add artifact dependency fields: `parent_artifact_ids`, `source_run_ids`, `source_feature_versions`.
7. Add helpers for `parents`, `children`, and `lineage`.

## Acceptance tests

- `DraftRun` exploration does not require registration.
- `PublicationPolicy` rejects unregistered functions.
- Registered function hash mismatch prevents publication promotion.
- Durable artifact records contain parent artifact IDs and input hashes.
- Draft artifacts cannot be used as durable parents unless promoted.
- Feature matrices preserve row entity IDs and feature-version metadata.
- Latent trajectory artifacts preserve model artifact ID and ordered point entity IDs.
- Cross-experiment analysis dataset artifact records inclusion and harmonization rules.

---

# v0.35 implementation additions

## Required additions

- Implement promotion-time source and environment capture in `promote_run()`.
- Do not rely on decorators as authoritative provenance mechanisms.
- Implement `generate_contract(ds, promoted_run_id)`.
- Implement `compact_partitions(ds, table, policy=..., dry_run=False)`.
- Extend `table_partitions.parquet` with compaction lineage.

## Acceptance tests

1. `promote_run()` captures source at promotion time.
2. Publication promotion rejects notebook-defined or untracked functions unless explicitly allowed by policy.
3. `generate_contract()` emits a valid registration skeleton from a promoted exploratory run.
4. Logical reads before and after compaction return identical hashes and row counts.
5. Compaction marks old partitions as superseded and preserves audit access.
6. Writers remain append-only under concurrent run simulations.


---

<!-- IMPLEMENTATION_CONTRACT_v0.35.md -->

# ARGUS v0.35 — Implementation Contract

This document defines the strict implementation contract for ARGUS v0.35. It is intended to reduce implementation drift and make the safety-critical behavior testable.

---

## Definition of done for the v0.35 core

The v0.35 core is acceptable only when it can:

1. load and validate canonical metadata tables;
2. validate stable typed IDs;
3. validate session alignment status;
4. build canonical `events`, `intervals`, and `entity_relations`;
5. materialize `trials` from task schemas, event roles, interval roles, features, and flags;
6. detect stale materialized views;
7. apply named flag policies;
8. load snippets and segments without row-position alignment;
9. aggregate hierarchically with count reports;
10. fit at least one residual model with run provenance;
11. write scalar features and high-dimensional artifacts through `AnalysisRun`;
12. express open field, fear/cue, and sleep workflows without fake trials.

---

## Hard invariants

### ID invariants

- Every canonical table has a declared primary key.
- IDs are stable after assignment.
- IDs are never inferred from row position.
- ID columns declare entity kind in schema metadata or validation code.
- Public `trial_id` aliases must resolve to canonical `interval_id` values where `interval_type == 'trial'`.

### Time invariants

- Session time is canonical for aligned data.
- Human-readable seconds are exposed, but integer time is used for implementation-level comparison.
- Intervals use half-open semantics: `[start, end)`.
- Event-in-interval tests use integer time where available.
- Loaders must not silently extrapolate outside valid stream time.

### Relation invariants

- Cross-grain operations require `entity_relations` or a generated relation with provenance.
- `parent_interval_id` may be a convenience column, not the canonical relation model.
- Relation cardinality must be validated when a task or anchor schema declares it.

### View invariants

- Materialized views are disposable caches.
- Every view has a `ViewManifest` record.
- Every view records source table hashes, feature versions, schema version, flag policy, and build ID.
- Inferential analyses reject stale views.

### Feature and artifact invariants

- Scalar features use `EntityFeature`.
- Matrices, embeddings, manifolds, connectivity matrices, spectrograms, and assay matrices use `AnalysisArtifact`.
- Modeled features require `AnalysisRun`.
- Feature version resolution is deterministic.

### Flag invariants

- Canonical rows are not deleted for exclusion.
- Analytical exclusion is implemented through `EntityFlag` and `FlagPolicy`.
- Every analysis output records the flag policy used.

### Loader invariants

- Loader output preserves input selection order.
- Loader output includes entity IDs.
- Loader output includes stream IDs.
- Loader output includes time axes.
- Loader output includes provenance.
- Loaders refuse failed alignment for inferential analysis.
- Loaders report dropped entities.
- Loaders do not expose backend paths as user-facing API.

---

## Required canonical schemas

The first implementation should define these schemas even if some tables are initially sparsely populated:

```text
experiments
cohorts
groups
animals
implants
tasks
sessions
session_subjects
interventions
clock_sources
session_alignment
stream_clock_map
streams
units
intervals
events
entity_relations
task_schemas
event_roles
interval_roles
anchor_specs
feature_registry
entity_features
analysis_artifacts
feature_matrices
entity_flags
flag_policies
analysis_runs
view_manifest
dataset_manifest
```

Required materialized views:

```text
animals
sessions
intervals
events
trials
units
```

---

## Required error behavior

Fail loudly rather than guessing.

| Situation | Required error |
|---|---|
| Failed session alignment used for inferential snippets | `AlignmentError` |
| Cross-grain merge without relation | `GrainMismatchError` |
| Missing required anchor | `AnchorResolutionError` |
| Duplicate anchor where exactly one is required | `CardinalityError` |
| Stale materialized view | `ViewStaleError` |
| Feature version cannot be resolved | `FeatureVersionError` |
| Missing or invalid flag policy | `FlagPolicyError` |
| Modeled output without run | `ProvenanceError` |
| Order-sensitive operation without order | `OrderRequiredError` |
| Public API attempts direct backend access | `BackendAccessError` |

Warnings are acceptable only for explicitly exploratory workflows.

---

## `trials` view generation contract

Inputs:

- `intervals`
- `events`
- `entity_relations`
- `task_schemas`
- `event_roles`
- `interval_roles`
- `anchor_specs`
- `entity_features`
- `feature_registry`
- `entity_flags`
- `flag_policies`

Required steps:

1. Select intervals where `interval_type == 'trial'`.
2. Resolve the relevant task schema for each session or trial.
3. Resolve event roles through relations.
4. Apply cardinality and missing-data policies.
5. Pivot only schema-approved event roles.
6. Join approved scalar trial features.
7. Add order fields.
8. Add compatibility aliases where needed.
9. Compute source hashes and write `ViewManifest`.
10. Fail if required schema rules are violated.

Required order fields:

```text
trial_number_in_session
trial_number_in_animal
block_id
block_number_in_session
trial_number_in_block
trials_since_block_start
```

Required delay fields:

```text
np_delay_time_s
reward_delay_time_s
iti_s
log_iti_s
```

---

## Task schema contract

Each task schema must define:

- parent interval type, when applicable;
- event roles;
- interval roles;
- anchor names;
- event cardinality;
- missing-data policy;
- duplicate policy;
- reductions for many-event roles.

Trial-view event pivoting is illegal without a task schema.

---

## Flag policy contract

At minimum, implement:

```text
default_view_v1
strict_qc_v1
exploratory_include_review_v1
```

Required action vocabulary:

```text
allow
warn
drop
error
drop_for_signal_loading
```

Every audit and count report must show how many entities were affected by each flag type.

---

## Analysis run contract

A run record is required for:

- modeled features;
- derived dynamic events;
- derived dynamic intervals;
- residual scores;
- PCA or dimensionality reduction;
- clustering;
- connectivity matrices;
- manifold outputs;
- spectral artifacts;
- saved figures and tables intended for reports.

Run records must include:

- code version;
- parameters;
- input hashes;
- feature versions;
- flag policy;
- view build IDs;
- created by;
- timestamp.

---

## Acceptance test matrix

| Test | Expected result |
|---|---|
| ID uniqueness | No duplicate primary keys |
| Cross-session uniqueness | No interval/event/trial ID collisions |
| Boundary start | Event at interval start is included |
| Boundary end | Event at interval end is excluded |
| Loader order | Output entity IDs equal input IDs in order |
| Failed alignment | Inferential loader raises `AlignmentError` |
| Missing anchor | Required missing anchor raises `AnchorResolutionError` |
| Duplicate anchor | Duplicate exact-one anchor raises `CardinalityError` |
| View freshness | Modified source table invalidates view |
| Feature version | Mixed versions fail unless explicitly allowed |
| Flag policy | Policy changes alter counts and provenance |
| Modeled feature | Missing run raises `ProvenanceError` |
| Dynamic anchor | Detection writes derived event with run ID |
| Relation validity | Invalid cross-grain operation fails |
| Artifact write | Matrix-like output writes artifact metadata |
| Trial view | Reconstructs known behavior from legacy pipeline |
| Open field | Fixed windows and zone visits run without fake trials |
| Fear/cue | Cue epochs and freezing features run without fake trials |
| Sleep | NREM intervals and ripple events run without fake trials |

---

## User-facing code style contract

Common operations should have simple helper syntax.

Preferred:

```python
third_ws = (
    ds.trials(task='choice_task')
      .where(win_stay=True)
      .nth_within(parent='block', n=3, order_by='trial_number_in_block')
)
```

Acceptable as an expert escape hatch:

```python
ds.select('trial', "task_id == 'choice_task' and win_stay == True", view='trials')
```

String queries should not be the only way to express common analyses.


---

# v0.35 acceptance tests

## Raw provenance tests

1. Every raw file has a non-empty `content_hash_sha256`.
2. Every session has at least one `primary_behavior` source file before trial/event construction.
3. Every stream row has at least one source raw file through direct fields or `source_record_map`.
4. Every event and interval created by ingestion maps to a raw file and source record where available.
5. No inferential loader accepts a session-source link with `confidence='conflict'`.
6. Inferred links require approval before inferential loading.

## Alignment tests

1. Every stream has a valid `alignment_id` or clock transform.
2. Loaders reject unapproved or failed alignment for inferential mode.
3. Known TTL pairs round-trip through native clock to session clock within tolerance.
4. Boundary intervals use `[start, end)` consistently.

## Grid and projection tests

1. Named sampled grids produce deterministic time axes and hashes.
2. Named bin grids produce deterministic bin edges and hashes.
3. Snippets with fixed grids return identical vector length for every entity.
4. Missing samples produce `valid_mask` entries, not shorter vectors.
5. Downsampling LFP without filter policy fails.
6. Spike projections use binning/smoothing, never interpolation.
7. Projection specs are versioned and recorded in loader provenance.

## Cache tests

1. Cache hit requires matching selection hash, stream hash, grid ID, projection ID, and alignment IDs.
2. Cache invalidates when native stream hash changes.
3. Cache invalidates when grid or projection spec changes.
4. Cache invalidates when alignment transform changes.
5. `cache='require'` fails if no valid cache exists.
6. `cache='rebuild'` ignores cache and writes a new cache record.

## Traceability tests

1. `trace_sample()` returns entity ID, stream ID, session ID, animal ID, absolute time, grid ID, projection ID, source signal file, source behavior file, and alignment ID.
2. `interval_at()` returns the correct trial/block for known timestamps.
3. Loaded snippet rows preserve input `Selection` order.
4. A raw photometry sample can be traced to the session and source file without using folder path.

## Cross-modality tests

1. Behavior + photometry snippets align to reward time using event IDs and session time.
2. Behavior + video snippets align to event/session time and preserve pose-confidence masks.
3. Spikes + behavior analyses preserve unit IDs and bin IDs.
4. LFP + behavior analyses preserve frequency/time axes and filter provenance.

# v0.35 implementation contract additions

## Policy bundle contract

Every projection or loader must resolve exactly one `PolicySet`. If individual policies are overridden, the resolved bundle plus overrides must be recorded in provenance.

Acceptance tests:

- `DefaultStrictPolicy` requires approved alignment;
- `DefaultExploratoryPolicy` permits draft-only provisional outputs but marks them non-publication;
- `PublicationPolicy` rejects dirty or untracked source unless explicitly allowed by a documented override;
- `NoCachePolicy` recomputes even when cache exists.

## Draft lifecycle contract

`DraftRun` scratch data are temporary and noncanonical.

Acceptance tests:

- draft run cannot call canonical `write_features` without promotion;
- cleanup deletes eligible abandoned drafts;
- cleanup skips promoted drafts;
- cleanup supports dry-run reporting;
- default scratch location is temporary or explicitly configured.

## Promotion provenance contract

Publication-grade `promote_run` must be bound to code.

Acceptance tests:

- promotion under `PublicationPolicy` fails if `analysis_function` is missing;
- callable source hash is stable across identical source;
- callable source hash changes when source changes;
- notebook-only functions are marked provisional unless exported/registered;
- run record contains function hash, environment hash, input hash, parameter hash, and git state.

## Partitioned write contract

No analysis or ingest writer may mutate a single shared master Parquet file.

Acceptance tests:

- two concurrent feature writes create distinct run partitions;
- `table_partitions.parquet` records both partitions;
- logical scan reads both partitions;
- inactive/superseded partitions are ignored unless explicitly requested;
- failed writes leave no active partition manifest entry.

## Atomicity rule

A partition is visible only after both the physical Parquet file and its manifest record are complete. Prefer write-then-rename semantics for local filesystems. For object storage later, use a manifest commit pattern.


---

# v0.35 implementation additions

## Add in the first behavior/photometry phases

1. Add nullable function metadata to `AnalysisRun`.
2. Add an initially optional `function_registry` partitioned table.
3. Add function/source hashing helpers using `inspect`, `hashlib`, and git metadata where available.
4. Add promotion policy checks:
   - exploratory policy permits unregistered functions;
   - publication policy requires registered active function;
   - AI policy requires registered active function and input/output contract match.
5. Add `analysis_artifacts` table and artifact manifest files.
6. Add artifact dependency fields: `parent_artifact_ids`, `source_run_ids`, `source_feature_versions`.
7. Add helpers for `parents`, `children`, and `lineage`.

## Acceptance tests

- `DraftRun` exploration does not require registration.
- `PublicationPolicy` rejects unregistered functions.
- Registered function hash mismatch prevents publication promotion.
- Durable artifact records contain parent artifact IDs and input hashes.
- Draft artifacts cannot be used as durable parents unless promoted.
- Feature matrices preserve row entity IDs and feature-version metadata.
- Latent trajectory artifacts preserve model artifact ID and ordered point entity IDs.
- Cross-experiment analysis dataset artifact records inclusion and harmonization rules.

---

# v0.35 implementation additions

## Required additions

- Implement promotion-time source and environment capture in `promote_run()`.
- Do not rely on decorators as authoritative provenance mechanisms.
- Implement `generate_contract(ds, promoted_run_id)`.
- Implement `compact_partitions(ds, table, policy=..., dry_run=False)`.
- Extend `table_partitions.parquet` with compaction lineage.

## Acceptance tests

1. `promote_run()` captures source at promotion time.
2. Publication promotion rejects notebook-defined or untracked functions unless explicitly allowed by policy.
3. `generate_contract()` emits a valid registration skeleton from a promoted exploratory run.
4. Logical reads before and after compaction return identical hashes and row counts.
5. Compaction marks old partitions as superseded and preserves audit access.
6. Writers remain append-only under concurrent run simulations.


---

<!-- AI_DESIGN_CONTEXT_v0.35.md -->

# ARGUS v0.35 - AI Design Context

This document explains the reasoning behind the **ARGUS v0.35** architecture and public API for AI assistants, developers, and reviewers.

The point of ARGUS is not to make analysis code look clever. The point is to make wrong analysis harder to write, easier to detect, and less likely to be blessed by a graph with error bars.

---

## Problem the system solves

The lab combines behavior, photometry, lesions, pharmacology, optogenetics, electrophysiology, imaging, video tracking, force/EMG, proteomics, gene expression, and post-mortem physiology. Analyses often require moving among several grains:

- trial;
- event;
- interval;
- session;
- animal;
- group;
- unit;
- stream;
- assay sample;
- matrix/artifact.

The main failure mode is not a crash. The main failure mode is a successful run that incorrectly aligned entities, streams, or features.

Dangerous examples:

- photometry snippets aligned to the wrong trial events;
- row-position joins between behavior and neural arrays;
- event-grain data joined directly to trial-grain data;
- duplicate reward events silently pivoted into one column;
- stale exclusions hidden in an old view;
- modeled features treated as raw observations;
- high-dimensional matrices detached from ordered entity IDs;
- separate task-specific frameworks drifting apart.

ARGUS v0.35 is designed to force explicit identity, explicit time, explicit relation, explicit feature version, explicit flag policy, and explicit provenance.

---

## Core architectural insight

Trials are important, but time and annotation are more fundamental.

Therefore:

- **session time is canonical**;
- **events and intervals are canonical annotations**;
- **trials are interval subtypes**;
- **the `trials` table is an ergonomic view**;
- **signal access goes through loaders**;
- **high-dimensional outputs are artifacts, not scalar feature spam**.

---

## v0.35 hardening changes

### Trial alias, not second ontology

An AI assistant may use public calls like:

```python
ds.trials(task='choice_task')
```

but it must understand that internally this means intervals with `interval_type == 'trial'`.

### Explicit relations

Cross-grain logic must use `Dataset.relate()` or relation-aware helper methods. Do not infer relationships by matching nearby timestamps unless running a validated relation-building step with provenance.

### Task schemas

Named anchors such as `reward`, `cue`, and `response` come from task schemas. An AI assistant must not invent anchor names from column guesses.

### View manifests

Views can be stale. An AI assistant should call or rely on freshness checks before using a view for inferential analysis.

### Flag policies

Exclusions are resolved by named policies. An AI assistant must report the policy used and cannot silently drop data.

### Dynamic anchors

Dynamic anchors, such as an emergent dopamine bump, must be stored as derived events with `AnalysisRun` provenance before being reused.

### Artifacts for high-dimensional data

Matrices, embeddings, models, trajectories, spectrograms, functional connectivity, manifolds, and omics data must be represented as artifacts with ordered entity IDs and axis metadata.

---

## AI assistant operating rules

An AI assistant helping with ARGUS must:

1. Use the public `Dataset` API.
2. Use typed `Selection` and `Grouping` objects.
3. Preserve selection order when loading arrays.
4. Use `Dataset.relate()` for cross-grain operations.
5. Use task schemas for anchors and trial-event pivots.
6. Respect flag policies.
7. Respect alignment status.
8. Prefer scalar features before loading heavy streams.
9. Write modeled outputs only through `AnalysisRun`.
10. Store non-scalar outputs as artifacts.
11. Report entity counts and dropped entities.
12. Record feature versions and view build IDs.
13. Use explicit aggregation/model specs.
14. Refuse to proceed when required identity, anchor, feature version, or relation semantics are ambiguous.

---

## AI assistant must not

1. Open HDF5/Zarr/session-store files directly.
2. Align by row position.
3. Use `trial_number` as a universal key.
4. Delete canonical rows.
5. Apply hidden exclusions.
6. Use stale views without warning or rebuild.
7. Treat modeled features as observed measurements.
8. Pivot events into trials without a schema.
9. Collapse many-to-many relationships into one row without explicit policy.
10. Write ad hoc matrices without ordered entity IDs.
11. Build a separate sleep/social/ephys framework.
12. Invent task semantics from column names.

---

## Required AI audit packet

Any AI-generated inferential analysis should produce an audit packet containing:

```text
analysis objective
selection spec
entity kind and counts
animals/sessions/groups represented
flag policy
alignment policy
view build IDs
feature names and versions
relations used
anchors used
aggregation hierarchy
model spec, if any
missing/dropped entities and reasons
run_id
outputs written
```

This should be easy to export as Markdown/JSON alongside figures and tables.

---

## Why the public API is small

The public verbs remain few:

- select;
- relate;
- inspect table/features;
- load snippets;
- load segments;
- aggregate;
- model;
- write features/artifacts through runs.

Convenience helpers such as `nth_within()` and `bucket_consecutive()` are not extra ontology. They are safe wrappers around common operations that otherwise invite complex query strings and indexing mistakes.

---

## What AI can safely help with in phase 1

- generate selections and groupings;
- produce audit summaries;
- write code using existing scalar features;
- load approved snippets and segments;
- run predefined aggregations;
- compare outputs to regression references;
- suggest missing validation tests;
- draft analysis reports from provenance metadata.

---

## What AI should not autonomously do in phase 1

- define new exclusion policies;
- drop data points;
- tune model choices until significance appears;
- modify canonical tables without a controlled ingestion/build step;
- infer experimental semantics from unvalidated names;
- write canonical annotations without human-reviewed provenance;
- bypass alignment, relation, or flag checks.

---

## Summary

ARGUS v0.35 should feel to users like a convenient trial table plus safe signal loaders. Underneath, it is a strict session-time, event/interval, relation, feature, artifact, flag-policy, and provenance system. That strictness is what makes future AI-assisted analysis plausible rather than just a faster way to automate mistakes.



---

# v0.35 AI guidance additions

AI-generated analysis must not infer file relationships from directory layout. It must use `session_source_files`, `raw_files`, `source_record_map`, and alignment records.

AI-generated analysis must not invent resampling. It must use registered `analysis_grids` and `projection_specs` or create new ones through a run-recorded registration function.

AI-generated analysis must not return unlabeled arrays. Every output must preserve entity IDs, stream IDs, time axes/bin edges, masks, grid/projection IDs, and provenance.

AI-generated analysis should prefer existing cached projections when valid. It may request a rebuild, but the rebuild must create a new cache record and cite the run that generated it.

# v0.35 AI guidance additions

AI assistants may use `DraftRun` for exploratory analysis, but must not treat draft results as official evidence. Draft outputs are provisional until promoted through a callable-bound `promote_run`.

AI-generated publication analyses must be expressed as reusable functions or registered scripts. The assistant should not promote arbitrary notebook variables or in-memory models to durable artifacts.

AI writers must use partitioned writes. They must never append to a shared master Parquet file. The safe write path is:

```text
output rows -> run-owned partition -> partition manifest -> logical table scan
```

AI code should prefer policy bundles:

```python
DefaultStrictPolicy()
DefaultExploratoryPolicy()
PublicationPolicy()
```

rather than manually passing many component policy objects. This reduces tedious syntax and lowers the chance of silent policy drift, which is just p-hacking wearing a cardigan.


---

# v0.42 update: Registered function roadmap and derived-data dependency model

ARGUS v0.42 adds registry-ready architecture without making registered functions mandatory for quick exploration. This resolves two competing needs: low-friction exploratory analysis and strict provenance for durable, publication-grade, or future AI-executed analysis. The system must be built with registry hooks from the first implementation phases, but ordinary `DraftRun` exploration may remain unregistered.

## Registered functions are a roadmap feature, not an EDA gate

A registered function is a known analysis function with a stable identity, version, source hash, input contract, output contract, and allowed run contexts. Registered functions are required later for publication-grade outputs and autonomous AI execution, but they are not required for quick exploratory work.

The architecture therefore uses this rule:

```text
DraftRun: may use arbitrary unregistered code; cannot write canonical durable outputs.
PromotedRun: should include function/source metadata; registration recommended but policy-dependent.
PublicationRun: must use registered function with matching hash and approved contracts.
AIRun: must use registered function and input/output contracts.
```

## New canonical table: function_registry

`function_registry` is optional-empty in early phases but must be defined now so schema and provenance do not have to be torn apart later.

Recommended partitioned layout:

```text
data/tables/function_registry/registry_version=REG_YYYYMMDD_001/part-000.parquet
```

Required fields:

| Field | Meaning |
|---|---|
| `function_id` | Stable ID, e.g. `fit_lose_shift_residual_v1` |
| `function_name` | Human-readable name |
| `language` | `python`, `python`, `r`, etc. |
| `module_path` | Python module path, e.g. `ARGUS.Models.Behavior` |
| `qualified_name` | Fully qualified function name |
| `function_version` | Semantic or registry version |
| `function_hash` | Hash of the method/source used for execution |
| `source_file` | Source file path when available |
| `git_commit` | Commit at registration time |
| `input_contract_json` | Required entity kind, streams, features, grids, and policies |
| `output_contract_json` | Allowed features/artifacts/tables |
| `allowed_contexts` | `draft`, `promoted`, `publication`, `ai` |
| `requires_approved_alignment` | Boolean |
| `requires_flag_policy` | Boolean |
| `status` | `active`, `deprecated`, `blocked`, `experimental` |
| `registered_at` | Timestamp |
| `registered_by` | Human or pipeline |

## Registry-ready AnalysisRun fields

`analysis_runs` should include nullable registry fields from the beginning:

```text
function_id
function_name
function_version
function_hash
function_registry_status    # unregistered | registered | hash_mismatch | deprecated | blocked
source_code_hash
source_file
git_commit
dirty_worktree_status
environment_hash
parameter_hash
input_hash
output_manifest_id
run_context                 # draft | promoted | publication | ai
```

For an exploratory promotion, `function_registry_status = unregistered` is acceptable if policy allows. For publication-grade outputs, it is not.

## Derived-data storage model

ARGUS v0.42 formalizes where intermediate and derived data live.

```text
Exploratory disposable results -> DraftRun scratch space
Scalar entity-level derived values -> EntityFeature partitions
Matrices, tensors, models, embeddings, trajectories -> AnalysisArtifact records + artifact files
Durable intermediate dependencies -> promoted AnalysisRun artifacts
Publication-grade results -> PublicationPolicy + registered function
```

This prevents notebook variables and stray CSVs from becoming invisible dependencies. Humanity has tried that method. It was bad.

## EntityFeature partitions for scalar derived data

Use entity features for scalar values attached to a known entity grain:

```text
animal-level lose_shift_residual
session-level acquisition_slope
trial-level da_peak_reward
interval-level center_dwell_fraction
unit-level reward_modulation_index
```

Partitioned layout:

```text
data/tables/entity_features/run_id=RUN_2026_001/part-000.parquet
```

Required lineage fields:

```text
entity_kind
entity_id
feature_name
feature_version
value
source_run_id
source_function_id nullable
quality_status
created_at
```

## AnalysisArtifact for non-scalar derived data

Use `analysis_artifacts` for objects such as:

```text
feature_matrix
model
embedding
latent_scores
trajectory
trajectory_summary
cluster_assignment
prediction
connectivity_matrix
spectrogram
binned_rate_matrix
snippet_tensor
analysis_dataset
harmonized_dataset
figure
table
```

Partitioned index:

```text
data/tables/analysis_artifacts/run_id=RUN_2026_003/part-000.parquet
```

Physical files:

```text
data/artifacts/RUN_2026_003/
  ART_feature_matrix.arrow
  ART_manifest.json
```

Required artifact fields:

| Field | Meaning |
|---|---|
| `artifact_id` | Stable artifact ID |
| `artifact_type` | e.g. `feature_matrix`, `pca_model`, `trajectory` |
| `run_id` | Run that created it |
| `parent_artifact_ids` | Direct artifact dependencies |
| `source_run_ids` | Source runs used |
| `source_feature_versions` | Feature versions used |
| `entity_kind` | Row/entity grain where applicable |
| `entity_ids_hash` | Hash of ordered entity IDs |
| `dimensions_json` | Axes, row IDs, columns, units, time axes |
| `backend_format` | Arrow, Parquet, joblib/skops, HDF5, Zarr, image, etc. |
| `backend_path` | Artifact file path |
| `input_hash` | Hash of inputs and policies |
| `parameter_hash` | Hash of parameters |
| `function_id` | Nullable early, required for publication/AI |
| `function_hash` | Nullable early, required for publication/AI |
| `status` | `draft`, `promoted`, `publication`, `deprecated` |

## Analysis datasets for meta-analysis

Cross-experiment meta-analysis should create a durable `analysis_dataset` or `harmonized_dataset` artifact before fitting models. This artifact records:

```text
included_experiment_ids
included_animals
included_sessions
included_feature_versions
harmonization_rules
exclusion_policy
created_by_run_id
input_hash
status
```

Downstream PCA, latent-space trajectories, clustering, or group statistics should depend on this artifact rather than silently recomputing cross-experiment inclusion logic.

## Dependency graph

Every durable intermediate result should know its parents:

```text
raw_files
  -> canonical tables/session streams
    -> scalar features
      -> feature matrix artifact
        -> latent model artifact
          -> trajectory artifact
            -> scalar trajectory summaries / stats / figures
```

The system must be able to answer:

```text
Which raw files contributed to this trajectory?
Which feature versions entered this PCA?
Which exclusion policy and grid/projection specs were used?
Which function, source hash, parameters, and environment produced this artifact?
```


---

<!-- CONVERSATION_DESIGN_CONTEXT_v0.35.md -->

# ARGUS v0.35 - Conversation Design Context

This file records the ARGUS v0.35 design constraints and decisions that came from the user conversation and subsequent critical review.

---

## Problem setting

The lab is multimodal and frequently combines several of the following in the same study and sometimes in the same animals:

- operant choice behavior;
- lesions;
- pharmacology;
- optogenetics;
- photometry;
- electrophysiology;
- multi-photon or single-photon imaging;
- proteomics;
- occasional genetics;
- video tracking and pose estimation;
- force/EMG;
- post-mortem physiology and molecular assays.

The dominant workload remains trial-based behavior with many sessions, many trials, blocks, cues, responses, reward outcomes, delays, interventions, and neural recordings.

The framework must also support non-trial and continuous workflows:

- open field;
- social interaction;
- fear/cue;
- sleep;
- replay/reactivation;
- continuous LFP/video/pose/force streams.

---

## Priority order

1. **Avoid failure modes and errant results.** Silent but plausible wrong answers are the primary risk.
2. **Maintain usability.** Trial-based analyses should remain easy and familiar.
3. **Avoid overly complex syntax.** Common operations should not require fragile nested queries.
4. **Keep complexity low.** Use the smallest set of canonical abstractions that safely supports the workload.
5. **Generalize beyond trials.** Non-trial workflows must not require fake trials or parallel systems.
6. **Support future AI analysis.** The data model should support safe API boundaries, provenance, flags, manifests, and audit trails.

---

## Decisions retained from v0.35

### 1. Session-centered architecture

Session time remains the universal coordinate for aligned data.

### 2. Events and intervals are canonical

Trials, blocks, zones, cue epochs, sleep states, and replay windows are intervals. Cues, rewards, responses, licks, ripple peaks, and stimulation onsets are events.

### 3. Trial table remains ergonomic

The system should expose `trials.parquet` because trial-based workflows are dominant. However, this is a materialized view, not the deepest canonical representation.

### 4. One session store for heavy data

Continuous and sparse session-aligned data should live in one logical session store per session and be accessed through one public loader layer.

### 5. Separate annotations, features, flags, and provenance

The architecture must not conflate when something happened, what property it had, whether it should be excluded, and how a derived/model output was produced.

---

## New v0.35 decisions

### 1. Trial is a public alias, not a second canonical grain

A trial is canonically an interval where `interval_type == 'trial'`. Public code can use `trial` for ergonomics, but internal storage and feature attachment should avoid duplicate trial/interval identities.

### 2. Add `entity_relations`

A single `parent_interval_id` is not sufficient for overlapping biological and experimental structure. Relations such as `within`, `contains`, `child_of`, `overlaps`, and `paired_with` must be represented explicitly.

### 3. Add task schemas

The trial view and named anchors must be generated from task schemas defining event roles, cardinality, missing-data policy, and reductions.

### 4. Strengthen time semantics

Intervals use half-open boundaries `[start, end)`. Integer time fields are recommended alongside seconds to prevent floating-point boundary errors.

### 5. Add flag policies

Flags are resolved by named, versioned policies. An analysis must record which policy it used.

### 6. Add view manifests

Materialized views must record source table hashes, feature versions, flag policy, schema version, and build ID. Stale views should fail freshness checks.

### 7. Add artifact/matrix layer

Scalar features remain in `EntityFeature`. High-dimensional results such as gene-expression matrices, PCA inputs, embeddings, connectivity matrices, spectrograms, manifolds, and models use artifacts.

### 8. Add session subjects

Multi-animal sessions, social interaction, and paired recordings require `session_subjects` rather than assuming every session has exactly one animal.

### 9. Add interventions

Drugs, optogenetic stimulation, lesions, surgery, shock, and temporally localized manipulations should be represented as intervention metadata plus events/intervals when time-specific.

### 10. Promote safe selection helpers

Common operations such as "third win-stay trial in each block" and "groups of 20 consecutive trials" should be first-class helper methods.

---

## Specific user concerns addressed

### Trial number in block and across sessions

The `trials` view must include:

- `trial_number_in_session`;
- `trial_number_in_animal`;
- `block_id`;
- `block_number_in_session`;
- `trial_number_in_block`;
- `trials_since_block_start`.

### Delay fields

The `trials` view should include, when applicable:

- `np_delay_time_s`;
- `reward_delay_time_s`;
- `iti_s`;
- `session_elapsed_time_s`.

### Third win-stay trial in each block

This should be expressed directly:

```python
third_ws = (
    ds.trials(task='choice_task')
      .where(win_stay=True)
      .nth_within(parent='block', n=3, order_by='trial_number_in_block')
)
```

### Groups of consecutive trials

This should be expressed directly:

```python
bins = ds.trials(task='choice_task').bucket_consecutive(
    size=20,
    within='session',
    order_by='trial_number_in_session'
)
```

### Dynamic dopamine bump

A shifting dopamine bump should be detected as a derived event with provenance, then used as a normal anchor.

### Residualization

Regressing out ITI or session-time effects requires explicit model specs with `fit_scope`, `score_scope`, `observation_grain`, and output feature provenance.

### Continuous workflows

Open field, fear/cue, and sleep are represented through intervals, events, features, streams, relations, and artifacts, not fake trial rows.

---

## One-sentence design brief

Build a **session-centered, annotation-driven, trial-friendly** analysis framework that prioritizes correctness over unnecessary complexity, keeps common user operations simple, and can extend to continuous, high-dimensional, and multimodal neuroscience data without splitting into separate systems.



---

# v0.35 conversation additions

The user clarified two important requirements after v0.2:

1. Raw files may have unique animal-date-time names, but database exports must preserve explicit links to the proper behavior and signal files. Folder co-location is not acceptable as the association mechanism.
2. Different signal streams have different sampling rates. The system should not rely on resampling ad hoc on every run, nor should it force all data into one universal binning scheme at ingest.

The resulting decisions are:

- add raw-file, ingest-run, session-source, and source-record provenance tables;
- treat filenames and folders as claims or hints, not truth;
- align all streams to canonical session time through clock transforms;
- preserve native or near-native sampling in the session store;
- define named reusable analysis grids and projection specs;
- cache common projections and validate cache freshness by hashes and alignment IDs;
- require fixed shape for snippet outputs only when a fixed grid is declared;
- allow native/ragged segment output for variable-duration intervals.

# v0.35 conversation additions

Recent review identified four operational risks:

1. Low-level projection APIs could become too verbose if users must pass many individual policy objects.
2. Draft exploratory runs could leave abandoned scratch directories and quietly consume storage.
3. Promotion from notebook state could create artifacts without reproducible code provenance.
4. Concurrent workers could corrupt or deadlock canonical Parquet writes if they target shared master files.

v0.35 resolves these by adding policy bundles, draft cleanup, callable-bound promotion, and append-only partitioned writes.


## v0.35 update

Registered functions are now a roadmap feature with schema hooks from the first phases, but they are not required for quick exploratory `DraftRun` work. Durable derived data are now explicitly stored as `EntityFeature` rows or `AnalysisArtifact` records with parent dependencies.


---

<!-- TODO_v0.35.md -->

# ARGUS v0.35 - TODO and Implementation Readiness Checklist

This file records what remains to make the ARGUS v0.35 design fully implementation-ready.

The v0.35 documents are now stronger than v0.35 because they specify the major safety contracts that were previously implicit: canonical trial identity, entity relations, task schemas, time boundary semantics, flag policies, view manifests, artifacts, ordered selections, and modeling specs.

They remain design documents rather than executable software, so implementation tasks are listed explicitly.

---

## Locked design decisions

These should not be reopened without a deliberate schema migration.

1. Session time is canonical.
2. Events and intervals are canonical annotations.
3. Trials are interval subtypes, not a separate canonical table.
4. `trials.parquet` is a manifest-tracked materialized view.
5. Cross-grain operations use explicit relations.
6. Trial pivots and anchors use task schemas.
7. Heavy streams are accessed only through public loaders.
8. Scalar features and high-dimensional artifacts are separate layers.
9. Exclusions use flags and named flag policies.
10. Derived/model outputs require `AnalysisRun` provenance.
11. Ordered operations require ordered selections or explicit sort fields.

---

## Highest-priority implementation tasks

### 1. Create the package skeleton

- [ ] `argus/dataset.py`
- [ ] `argus/selection.py`
- [ ] `argus/grouping.py`
- [ ] `argus/relations.py`
- [ ] `argus/loaders.py`
- [ ] `argus/aggregation.py`
- [ ] `argus/features.py`
- [ ] `argus/runs.py`
- [ ] `argus/models.py`
- [ ] `argus/artifacts.py`
- [ ] `argus/validation.py`
- [ ] `argus/views.py`
- [ ] `argus/schemas.py`
- [ ] `argus/errors.py`

### 2. Implement schema validation

- [ ] required columns per canonical table;
- [ ] ID uniqueness;
- [ ] foreign key checks;
- [ ] canonical trial identity check;
- [ ] interval boundary checks;
- [ ] view manifest checks;
- [ ] stream registry/backend shape checks.

### 3. Build canonical tables from current metadata

- [ ] `groups.parquet`
- [ ] `animals.parquet`
- [ ] `session_subjects.parquet`
- [ ] `implants.parquet`
- [ ] `tasks.parquet`
- [ ] `sessions.parquet`
- [ ] `clock_sources.parquet`
- [ ] `session_alignment.parquet`
- [ ] `streams.parquet`

### 4. Build annotation extraction

- [ ] trial intervals;
- [ ] block intervals;
- [ ] cue events;
- [ ] response events;
- [ ] reward events;
- [ ] lick events if available;
- [ ] trial-event relations;
- [ ] block-trial relations.

### 5. Build task schema support

- [ ] define current choice-task schema;
- [ ] validate event roles;
- [ ] validate cardinality;
- [ ] implement missing-data policy;
- [ ] expose named anchors to loaders.

### 6. Build `trials` view

- [ ] materialize from interval/event/feature layers;
- [ ] include required order fields;
- [ ] include delay fields;
- [ ] include block-relative fields;
- [ ] include feature versions;
- [ ] write `view_manifest`;
- [ ] implement `ds.assert_fresh('trials')`.

### 7. Implement the public API core

- [ ] `Dataset.view`;
- [ ] `Dataset.select`;
- [ ] `Dataset.trials`, `.intervals`, `.events`;
- [ ] `Selection.where`;
- [ ] `Selection.filter`;
- [ ] `Selection.order`;
- [ ] `Selection.audit`;
- [ ] `Dataset.relate`;
- [ ] `Selection.nth_within`;
- [ ] `Selection.rank_within`;
- [ ] `Selection.bucket_consecutive`.

### 8. Implement loaders

- [ ] session store reader;
- [ ] snippet loader;
- [ ] segment loader;
- [ ] alignment enforcement;
- [ ] order preservation;
- [ ] dropped-entity reporting;
- [ ] stream ID and time axis return;
- [ ] no direct backend access in public notebooks.

### 9. Implement feature, flag, and provenance layer

- [ ] feature registry;
- [ ] scalar feature writer;
- [ ] entity flags;
- [ ] flag policies;
- [ ] analysis runs;
- [ ] modeled feature write restrictions;
- [ ] dropped/warned entity accounting.

### 10. Implement basic modeling/artifacts

- [ ] `ModelSpec`;
- [ ] `ResidualModelSpec`;
- [ ] `FeatureMatrixSpec`;
- [ ] `build_feature_matrix`;
- [ ] `fit_residual_model`;
- [ ] `analysis_artifacts` writer;
- [ ] `feature_matrices` writer.

---

## Required tests

| Test | Required before |
|---|---|
| ID uniqueness | Any analysis use |
| Trial alias maps to interval | Trial view release |
| Interval boundary `[start,end)` | Relation operations |
| Alignment enforcement | Signal loaders |
| Loader order preservation | Signal loaders |
| Anchor cardinality | Trial view and snippets |
| Relation cardinality | `Dataset.relate` release |
| View freshness | View use in notebooks |
| Feature version resolution | Feature access |
| Flag policy behavior | Aggregation/modeling |
| Provenance required for model features | Feature writing |
| Dynamic event provenance | Event detection |
| Aggregation count reporting | Inferential analysis |
| Artifact shape/entity ID validation | Matrix/model workflows |
| Assay matrix join validation | Omics workflows |
| No direct backend access | Public notebook release |

---

## Remaining design decisions

These can be decided during implementation, but should be documented once chosen.

### Time precision

Choose either microseconds or nanoseconds for integer time fields.

Recommendation: microseconds are probably enough for behavior, photometry, video, and most LFP; nanoseconds may be safer for ephys-native timestamps. Pick one canonical representation and convert at boundaries.

### Backend format

Initial recommendation: HDF5 for simplicity, with backend-neutral loader API. Reserve Zarr for later.

### Query engine

Options:

- pandas query for early implementation;
- DuckDB for larger datasets and cross-table operations;
- Polars later if useful.

Recommendation: DuckDB + Parquet for canonical tables and views.

### Task schema storage

Options:

- YAML files for authoring;
- normalized Parquet tables for validation/runtime;
- both.

Recommendation: author in YAML, compile into validated schema tables.

### Flag policy format

Recommendation: store rules as JSON in `flag_policies.parquet` initially; promote to normalized table only if needed.

### Modeling backend

Options:

- statsmodels for interpretable GLM/regression;
- scikit-learn for ML/PCA/clustering;
- custom mixed-effects later.

Recommendation: start with explicit wrappers around statsmodels/scikit-learn and write model metadata to artifacts.

---

## Acceptance criteria for v0.35 implementation

The implementation is ready for real use when it can do all of the following on a representative behavior + photometry dataset:

1. build canonical metadata tables;
2. build session store and stream registry;
3. build intervals, events, and relations;
4. build a fresh `trials` view;
5. run `ds.trials(task='choice_task').where(win_stay=True)`;
6. run third win-stay per block with `.nth_within()`;
7. run 20-trial session buckets with `.bucket_consecutive()`;
8. load reward-aligned photometry snippets with preserved order;
9. reject an unapproved alignment session;
10. aggregate response time trial -> session -> animal;
11. intentionally fit shift-after-loss versus ITI without pre-averaging;
12. write a residualized feature with provenance;
13. express open-field fixed windows without fake trials;
14. express ripple events within NREM intervals;
15. write and validate one feature matrix artifact;
16. produce an audit report for every saved inferential output.

---

## Lower-priority backlog

- GUI/table browser;
- cloud-native store;
- complete event ontology;
- autonomous AI policy engine;
- rich plotting library;
- longitudinal cell identity for imaging;
- full spike-field coherence interface;
- manifold comparison statistics;
- large-scale assay model registry.

These are useful later. They are not the core. The core is safe identity, time, relation, loading, aggregation, features, flags, provenance, and manifests.



---

# v0.35 TODO additions

Highest-priority additions before coding:

1. Choose exact Python table backend: DuckDB + PyArrow + Polars/pandas boundary.
2. Define canonical schema files for `raw_files`, `ingest_runs`, `session_source_files`, `source_record_map`, `clock_sources`, `clock_transforms`, `analysis_grids`, `projection_specs`, and `projection_cache`.
3. Define exact HDF5/Zarr session-store layout for native streams and derived grid projections.
4. Implement raw-file hashing and registration before writing modality-specific ingest code.
5. Implement `trace_sample()` early, because if traceability is bolted on later it will be terrible. This is not cynicism; it is pattern recognition.
6. Create example grid/projection records for behavior-only, photometry, video, spikes, and LFP.
7. Write acceptance tests before adding convenience plotting.

# v0.35 TODO additions

High-priority tasks:

- Implement `PolicySet` bundles and update all loader/projection call sites.
- Implement `DraftRun`, scratch manifests, and `cleanup_drafts`.
- Implement function-bound `promote_run` with source hashing, environment hashing, and git-state capture.
- Implement append-only partitioned table writer and `table_partitions.parquet` manifest.
- Update examples so exploratory analyses use drafts and final analyses use callable-bound promotion.
- Add concurrency tests for feature/artifact writes.

Backlog:

- Decide exact behavior for notebook-defined callable promotion under strict and publication policies.
- Decide whether environment hash is based on `requirements.lock`, `pip freeze`, `uv.lock`, or container digest.
- Decide whether table manifests are written as Parquet only or mirrored as JSON for human inspection.


## v0.35 TODO additions

- Implement optional `function_registry` table and nullable AnalysisRun fields.
- Add promotion policies for unregistered versus registered functions.
- Add `analysis_artifacts` and artifact lineage helpers.
- Add tests for DraftRun exploration, publication policy, artifact parents, and feature matrix identity.


---

<!-- CHANGELOG_v0.35.md -->

# ARGUS v0.35 — Changelog

## Changed from v0.2

- Added explicit raw-file provenance tables: `raw_files`, `ingest_runs`, `session_source_files`, and `source_record_map`.
- Added clock-level alignment tables: `clock_sources` and `clock_transforms`.
- Clarified that behavior and signal modalities are linked through source-file records, session IDs, clock transforms, and alignment IDs, not by folder location.
- Added named `analysis_grids` for reusable target time axes/bin edges.
- Added named `projection_specs` for modality-specific interpolation, binning, smoothing, filtering, and missing-data policies.
- Added `projection_cache` records for efficient reuse of common projections.
- Updated loader contracts so fixed-grid snippets always return fixed shape plus `valid_mask`.
- Clarified that native interval segments may remain ragged unless a fixed/normalized grid is requested.
- Added Python examples for tracing a photometry sample to trial, block, animal, behavior file, photometry file, and alignment record.
- Updated implementation order: behavior, photometry, video, ensemble spikes, local fields, then cross-modality/omics.
- Added cache, projection, and provenance acceptance tests.

## Design note

Python remains a viable reference implementation if it enforces strict runtime validation. Julia may simplify internals through multiple dispatch, but the Python version should not become a free-for-all of raw pandas merges and ad hoc resampling. That would be less a framework than a confetti cannon pointed at reproducibility.

## Changed in v0.35

- Added `PolicySet` bundles to simplify low-level projection/loading calls.
- Added `DraftRun` lifecycle, scratch handling, and `cleanup_drafts`.
- Added callable-bound `promote_run` requirements for durable analysis provenance.
- Added source/function hashing, environment hashing, parameter hashing, and git-state capture to promoted runs.
- Added append-only partitioned write contract for canonical tables.
- Added `table_partitions.parquet` manifest and logical union-read contract.
- Added acceptance tests for policy bundles, draft cleanup, function-bound promotion, and concurrent partitioned writes.


---

## v0.35

- Added registry-ready function architecture without requiring registration for quick exploration.
- Added `function_registry` table specification.
- Added nullable function metadata fields to `AnalysisRun`.
- Defined enforcement levels: optional for `DraftRun`, policy-dependent for promoted runs, mandatory for publication and future autonomous AI runs.
- Formalized derived-data storage:
  - scalar derived values in `EntityFeature` partitions;
  - non-scalar derived outputs in `AnalysisArtifact` records and artifact files;
  - exploratory outputs in `DraftRun` scratch space.
- Added analysis dataset and harmonized dataset artifacts for meta-analysis.
- Added artifact dependency graph requirements and lineage helpers.

## v0.35

- Removed decorator/macro-style code capture as an authoritative provenance mechanism.
- Made `promote_run()` responsible for runtime source, environment, git, input, parameter, and output hashing.
- Added `generate_contract(ds, promoted_run_id)` to bridge exploratory runs to registered function contracts.
- Added explicit `compact_partitions()` API and compaction policy for append-only table maintenance.
- Added compaction lineage to partition manifests.
- Added acceptance tests for provenance capture, contract generation, and compaction.

## ARGUS v0.35

- Preserved the full prior document structure, including architecture and implementation-plan files.
- Added a concise intent/scope overview document covering signaling modalities, alignment risks, file-linkage risks, sampling-rate risks, derived-data risks, and the high-level scheme.
- Expanded the types/API document with a comprehensive list of objects, types, and functions rather than relying on placeholder ellipses.
- Kept detailed table properties and field-level schema definitions in the architecture and implementation-contract documents to avoid duplicating schema content.
