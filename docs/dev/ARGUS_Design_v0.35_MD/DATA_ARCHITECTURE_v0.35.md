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
