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
