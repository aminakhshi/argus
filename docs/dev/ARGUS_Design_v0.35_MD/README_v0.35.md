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
