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
