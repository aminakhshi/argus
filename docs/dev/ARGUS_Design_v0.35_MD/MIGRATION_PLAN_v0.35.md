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
