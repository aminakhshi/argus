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
