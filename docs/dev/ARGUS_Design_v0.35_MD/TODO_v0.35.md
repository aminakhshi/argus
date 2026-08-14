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
