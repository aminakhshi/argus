# ARGUS v0.35 Migration — Architectural Decisions Log

*Why we did things this way. One entry per decision. Append-only.*

> **Per ADR-020:** Canonical specs (function signatures, table columns, controlled vocabularies, hard invariants) live in [`ARGUS_Design_v0.35_MD/`](ARGUS_Design_v0.35_MD/). This file records *migration decisions* — what we did within the spec — not the spec itself. ADRs may cite the spec by file + line; they do not paraphrase or override it.

> **Deleted-doc note (2026-06):** Some ADRs below cite docs removed in the 2026-06-04 cleanup — `ARGUS_v0.35_AUDIT.md`, `ARGUS_v0.35_PHASE_9.5_PLAN.md`, and the `*_CONSOLIDATION_INVENTORY` docs. Those were intentionally deleted and will not be recreated (the same note is in `ARGUS_SYSTEM_DESIGN.md` §8). ADR bodies are append-only, so the inline references are left as-is rather than rewritten.

---

## Decisions in force (read this first)

A topic-organized index of the decisions **currently binding**, each pointing at its ADR below for the full reasoning and history. This is the map; the numbered log is the territory. Superseded and process-only ADRs are intentionally omitted here (see the note at the end). When two views disagree, the spec wins on the data/provenance contract (ADR-020/ADR-044).

**Identity & cross-grain links**
- Every canonical table has a declared primary key; typed entity IDs; IDs are never inferred from row position.
- Cross-grain links go through `entity_relations` (or a provenance-bearing generated relation), never a `trial_number`/row-position join (ADR-019).
- Multi-catalog ingest namespaces `group_id` and appends to shared metadata tables; a loud guard refuses cross-catalog `animal_id` reuse (ADR-008).

**Sessions**
- `session_id` is per-acquisition; `session_number_in_animal` counts distinct dates within the primary task (cross-animal day-N alignment), with a letter suffix only on a same-day collision (ADR-025).
- Same-day double acquisitions: catalog-driven `same_day_overrides:` policy — default `separate`, explicit `merge` for hardware-reset cases (ADR-026).
- Placeholder (no-recording) sessions carry `has_recording=False`: they hold a numbering slot but generate no `interventions` row and no `session_subjects` row (ADR-045).

**Conditions & interventions**
- `condition` is a date-label column on `sessions` (NULL for dates under no condition) (ADR-028).
- One `interventions` row per *real* (animal, drug-condition session) — never for a placeholder (ADR-028 + ADR-045).

**Time**
- Float seconds + half-open `[start, end)` interval semantics (strict `<` at the upper edge); integer `*_us` fields deferred to Phase 8 (ADR-013).

**Raw data & provenance**
- Canonical raw layout `data/raw/{experiment_id}/...` (ADR-009); per-session folder/file naming `{RatID}_{DateTime}_{S##}_{Note}` (ADR-010).
- `raw_files` carries content hashes + the spec columns; forensic `file_kind`/`file_mtime` kept as permitted extensions (ADR-008, ADR-022).
- `dataset_manifest.json` lives at the **data root** (sibling of `tables/`), per the spec File layout (ADR-011).

**Flags & exclusions**
- Canonical rows are never deleted to exclude data; analytical exclusion is reversible `entity_flags` + a named `FlagPolicy` (ADR-018).
- Catalog-excluded animals are `entity_flags` rows, not a boolean column on `animals` (ADR-021).
- The default analysis policy is `default_view_v1` (ADR-023).

**Task schemas & events**
- Task schemas use a collapsed-table shape + lab role names + typed validation errors (ADR-015); a new task needs its own schema before its events can pivot into the trials view.
- `nose_poke` event → `np_delay_time_s` via a schema anchor (ADR-017); `well_off` role → `sampled_both_wells` (ADR-029).

**Trials view & features**
- The trials view is materialized from canonical intervals/events/relations/schemas/features/flags; a stale view raises rather than returning old numbers.
- `reinforcement_time_s` is a named column; `iti_s`/`log_iti_s` derive from it via the Matlab-validated formula (ADR-032).
- Behavior-feature names follow the math layer (`win_stay`, `lose_switch`, …); spec-name aliases are deferred (ADR-031).

**Photometry & clock**
- `SnippetBatch` is the 12-field canonical shape (ADR-024).
- Photometry analysis grids register at native 100 Hz; the time axis is pinned to the `extract_epochs` convention (ADR-035).
- dF/F is provenance-tracked signal *conditioning*, not a resampling projection; the projection layer is deferred (ADR-036).
- `clock_sources` is the union of the spec's two definitions (ADR-037); `session_alignment` persists the affine `scale`, composed into the native→session transform at slice time (ADR-039).

**Visualization**
- `argus.viz` ships exactly the spec's two plot functions (`plot_group_features`, `plot_group_snippets`) — no wrapper proliferation (ADR-034).

**Data root, build & outputs**
- Data location is configurable via `ARGUS_DATA_ROOT` / `.env`; an explicit `Dataset(root)` wins (ADR-042). All data resolves under the data root; `project_root` is recipe + git only (ADR-043).
- `build_dataset` is the reproducible entrypoint, with schema-driven dtype conformance on write (ADR-041). Canonical outputs are reproducible-on-demand, never committed (ADR-038).

**Storage**
- Canonical tables are Parquet via pyarrow + merge-by-PK append. The DuckDB query layer and the spec's *partitioned, append-only write* model are deferred to Horizon 3 (ADR-002, ADR-006) — tracked as `ARGUS_v0.35_DEFERRED.md` item 38.

**Documentation authority**
- The v0.35 spec (`ARGUS_Design_v0.35_MD/`) is the source of truth for the data/provenance contract; `docs/` is derivative (ADR-020). Authority is scoped: the spec owns the *contract*, `ARGUS_SYSTEM_DESIGN.md`/`ARGUS_BOUNDARY.md` own the as-built *architecture* (ADR-044).

> **Not in this index (see the log for why):** *Superseded* — ADR-003 (→013), ADR-012 (→021), ADR-014 (→016→026). *Process / sequencing only* — ADR-001, 005, 006, 007, 027, 030, 033, 040. The full text and reasoning for **every** ADR (including these) follow below; ADR numbers are stable anchors referenced throughout the code and tests, so no entry is ever deleted or renumbered.

---

## How to use this file

Every architectural decision — anything you'd second-guess yourself about three months from now — gets one entry here. Format:

```
## ADR-NNN — One-line title
**Date:** YYYY-MM-DD
**Status:** proposed | accepted | superseded by ADR-XXX
**Context:** the problem that forced the decision
**Decision:** what we picked
**Alternatives considered:** the other options
**Consequences:** what this implies (positive and negative)
```

Keep entries short — 5-10 lines. The point is to capture the *reasoning*, not to write an essay. A future reader needs to understand why this exists and why the alternatives were rejected.

Number entries sequentially. Never edit a closed entry; if you change your mind, write a new entry that says "supersedes ADR-NNN" and update the old entry's status.

---

## ADR-001 — Adopt ARGUS v0.35 as the migration target

**Date:** 2026-04-29
**Status:** accepted
**Context:** Aaron delivered the ARGUS v0.35 design package (`ARGUS_Design_v0.35_MD/`). The current codebase has the right *math* (Matlab-validated) but the wrong *structure* for what Aaron wants — flat trial DataFrame, `trial_number` joins, no provenance, no canonical events/intervals, no AnalysisRun, no flag policies, no append-only writes.
**Decision:** Treat ARGUS v0.35 as the canonical migration target. The 12-stage plan in `docs/ARGUS_v0.35_ROADMAP.md` is the build order.
**Alternatives considered:**
- Refactor current code in-place, gradually adding ARGUS concepts to `mp_analysis` / `photometry_analysis`. Rejected: the structural changes (canonical IDs, intervals/events, AnalysisRun) are pervasive enough that mixing them with the current API would produce something that's neither.
- Wait for Aaron to ship a reference implementation. Rejected: the spec is the implementation contract; waiting buys nothing and loses time.
**Consequences:**
- A new `argus/` package will live alongside `mp_analysis` / `photometry_analysis` for the duration of the migration. The old packages stay alive as the "math library" that `argus` calls into.
- Catalog YAMLs stay as the authoring format; runtime source of truth becomes Parquet tables compiled at ingest.
- Existing notebooks (clonidine, photometry pilot) will be ported one at a time as each stage's machinery comes online.

---

## ADR-002 — DuckDB + Parquet for canonical tables

**Date:** 2026-04-29
**Status:** partially adopted (Phase 1 complete) — Parquet + pandas + PyArrow in active use; DuckDB query layer deferred until scale demands it. Re-status check by 2026-05-07 audit found `duckdb` is not installed and not imported anywhere in `src/argus/`. The "logical-table over partitioned-files" pattern is currently implemented via `pyarrow` + `_append_dedup` in `argus.ingest.metadata` and `argus.ingest.flags`. Adopt DuckDB when partitioned-union queries become a real need (Horizon 3 append-only partitioning, per ADR-006).
**Context:** Stage 1 needs a runtime decision on tables: Parquet only? DuckDB? Polars? pandas?
**Decision (proposed):** Parquet (logical) + DuckDB (queries) + PyArrow (low-level) + pandas at the API edge for now (Polars later if it becomes useful).
**Alternatives considered:**
- SQLite. Rejected: doesn't compose with object stores, no columnar query path, harder to ship.
- Pure Parquet + pandas. Rejected: doesn't scale to logical-union reads across many partitioned files.
- Polars-first. Rejected for now: pandas is what every existing function returns; switching the API edge to Polars adds friction during the migration. Revisit at Stage 7.
**Consequences:**
- `pyproject.toml` gains `duckdb` and `pyarrow` (Stage 1).
- The "logical table" (e.g. `entity_features`) is a DuckDB view over the union of run-owned partitions. Writes append; reads union.
- `partition_kind=run_id` directories are the canonical write target.

---

## ADR-003 — Microseconds as the canonical integer time unit

**Date:** 2026-04-29
**Status:** superseded by ADR-013 (2026-05-05) — integer time fields deferred to Phase 8; Phase 3 uses float seconds with strict-`<` half-open boundary semantics. See ADR-013 for the reasoning.
**Context:** Aaron's spec lists this as a remaining design decision. Behavior + photometry + video + most LFP fit comfortably in microseconds; nanoseconds would only matter for native ephys timestamps, which we don't have yet.
**Decision (proposed):** All canonical integer time fields are `time_us` (int64 microseconds since session zero). Float seconds are kept alongside for human readability (`time_s`, `start_time_s`, `end_time_s`) but the integer field is authoritative for boundary comparisons.
**Alternatives considered:**
- Nanoseconds. Rejected for now; over-engineered for current modalities. If we add native ephys later, convert at the boundary.
- Float seconds only. Rejected: half-open `[start, end)` boundary checks need exact integer comparison to avoid floating-point traps.
**Consequences:**
- Schemas need both `*_s` and `*_us` columns for any timestamp.
- Loaders compare on `*_us`, return `*_s` for users.

---

## ADR-004 — YAML authoring, Parquet runtime for catalog data

**Date:** 2026-04-29
**Status:** accepted (in active use as of Phase 2; `argus.ingest.metadata.ingest_catalog` compiles each YAML into namespaced rows in `groups`, `animals`, `tasks`, `sessions`, `interventions`, `session_subjects`, `entity_flags` parquet tables; see ADR-008 + ADR-021)
**Context:** Scientists author experiments as YAML (current style, low friction). v0.35 wants normalized Parquet tables at runtime.
**Decision (proposed):** Keep YAML as the *authoring* format. `ingest_metadata.py` compiles each catalog YAML into rows in `groups.parquet`, `animals.parquet`, `sessions.parquet`, `tasks.parquet`, `interventions.parquet`. Runtime code reads only Parquet; YAML is never the source of truth at run time.
**Alternatives considered:**
- Replace YAML with TOML or JSON. Rejected: scientists already know the YAML; tool friction is the wrong place to optimize.
- Direct YAML → DataFrame → analysis (no Parquet step). Rejected: defeats the canonical-tables contract and breaks downstream provenance.
**Consequences:**
- `tasks.yaml` files (Stage 5's task schema) live in `task_schemas/` as authored, compiled into `task_schemas.parquet` at ingest.
- A change to a YAML re-runs ingest, which writes a new partition (append-only). Old partitions become `superseded`, never deleted.

---

## ADR-005 — Stage 0 baselines must be runnable code, not prose checkpoints

**Date:** 2026-04-29
**Status:** accepted
**Context:** Without programmatic regression baselines, every later stage runs on visual inspection. Visual inspection misses subtle changes (off-by-one in trial_number_in_block, drift in ITI binning, etc.).
**Decision:** Stage 0 produces a `tests/regression_v035/_baselines/` directory of Parquet + JSON + PNG snapshots, with a corresponding pytest suite that re-runs each analysis and asserts equality within tolerance. `freeze_baseline.py` is the single entry point.
**Alternatives considered:**
- Markdown checklist of expected values. Rejected: humans don't notice 1e-6 drift.
- One giant golden file. Rejected: smaller, named baselines tell you *which* analysis broke.
**Consequences:**
- The migration cannot proceed past Stage 0 without all five baselines passing.
- `tests/regression_v035/` is regenerated only deliberately (a baseline drift requires a journal entry explaining why).

---

## ADR-006 — Revise stage plan: 12 stages → 10 phases, three horizons

**Date:** 2026-04-30
**Status:** accepted
**Supersedes:** the §6 stage list in the original `docs/ARGUS_v0.35_ROADMAP.md` (does not supersede ADR-001's adoption of ARGUS v0.35 itself; only the build sequence).
**Context:** The original 12-stage plan was directionally correct but mixed three different scopes — core migration, multimodal expansion, and AI/publication governance — into one undifferentiated sequence. As a one-developer migration alongside research, this risked accumulating half-done stages and underestimating calendar time. An alternative "behavior-first with explicit acceptance gates" plan was reviewed; its structural ideas (horizon split, value-step framing, deferred operational hardening) were stronger than its specific phase content (which proposed a "trials view as bridge from `mp_analysis` output" pattern that violated the v0.35 contract that the trials view is materialized *from* canonical intervals/events).
**Decision:** Replace the 12-stage plan with a three-horizon plan. **Horizon 1** (the migration proper) is 10 phases:

0. Freeze regression baselines (B1–B5)
1. `argus/` package skeleton
2. Canonical metadata + raw-file registry
3. Canonical events + intervals + relations + task schema
4. Trials view + view manifest *(B2 acceptance gate)*
5. Public API core (Dataset, Selection, Grouping, relate, aggregate)
6. Features + flags + AnalysisRun (minimal)
7. Behavior parity acceptance gate (B1, B2, B5)
8. Clock + alignment + session store + photometry loaders + `trace_sample`
9. Photometry parity acceptance gate (B3, B4)
10. Modeling + artifacts (B1 with full provenance)

**Horizon 2** is multimodal expansion (open field, video, spikes, LFP, imaging, omics) — deferred until needed and the data exists. **Horizon 3** is operational hardening (DraftRun lifecycle, function registry, append-only partitioned writes, PolicySet bundles, AI guardrails) — deferred until everyday lab use creates the demand.

**Key reorderings vs the original 12-stage plan:**
- Old Stage 3 (clock alignment + session store) merged into new Phase 8 alongside photometry loaders. Behavior data has only one clock and IS canonical session time; alignment infrastructure pays off only when photometry is being loaded, so building it earlier in isolation provided no analysis capability.
- Old Stage 5 (task schema) merged into new Phase 3 alongside intervals/events ingest. Task schema and intervals/events ingest are highly coupled (cardinality validation depends on the schema); building them separately invites a partially-validated middle state.
- Two explicit parity acceptance gates added (Phase 7 = behavior, Phase 9 = photometry). These crystallize discrete user-facing milestones — "the lab can now use ARGUS for X" — out of what the old plan treated as continuous progress.
- `raw_files` + `ingest_runs` + `source_record_map` pulled into Phase 2 (was scattered across multiple old stages). Aaron's `TODO_v0.35.md` explicitly required raw-file hashing before any modality ingest.
- Old Stage 11 (DraftRun + promotion + function registry + compaction) moved entirely to Horizon 3. None of these are required to make ARGUS v0.35 useful for the lab today.

**Alternatives considered:**
- Keep the original 12-stage plan and adjust as we go. Rejected: phases were already too granular and too entwined with deferred concerns; no easy way to surface the horizon split mid-stream.
- Adopt the alternative roadmap verbatim (the "behavior-first 3–4 month" plan reviewed externally). Rejected: it dropped raw-file hashing, dropped `trace_sample` early, deferred photometry baselines without justification, and proposed a "trials view as bridge from `mp_analysis`" pattern that creates technical debt the migration is specifically designed to avoid.
- Build a single-phase "MVP ARGUS" then iterate. Rejected: no acceptance gates, no regression contract, no clear stop/go points — the failure mode the Stage 0 baseline contract (ADR-005) was created to prevent.

**Consequences:**
- The roadmap document (`docs/ARGUS_v0.35_ROADMAP.md`) is rewritten as the single source of truth. PROGRESS.md's high-level checklist is updated to match.
- Stage-0 baselines remain unchanged; B3 and B4 (photometry) stay in Phase 0 since the data exists.
- Calendar estimate is honest: ~22–28 weeks of focused engineering, ~6–10 months calendar alongside research. The "3–4 months" optimistic framing is rejected.
- Both legacy packages (`mp_analysis`, `photometry_analysis`) remain alive throughout the migration as the math layer; the coexistence rule is now codified in the roadmap §4.
- This ADR may itself be superseded later if new constraints emerge (e.g. concurrent-writer requirements forcing append-only partitioning earlier than Horizon 3); that would be ADR-007.

---

## ADR-007 — Defer Phase 10 (modeling + artifacts) from initial Horizon 1

**Date:** 2026-05-01
**Status:** accepted
**Context:** During supervisor review of the migration plan on 2026-04-30 / 2026-05-01, Aaron endorsed the build order and priority through behavior and photometry parity (Phases 0–9) but explicitly framed the scope as "the development up to photometry." Phase 10 (modeling + artifacts: `ResidualModelSpec`, `FeatureMatrixSpec`, `AnalysisArtifactRecord` with `parent_artifact_ids` and `source_run_ids`, `iti_mediated_effect` as a registered function writing the 4-panel mediation figure as a typed artifact) provides full provenance for modeled outputs but is not required for the lab to use ARGUS productively. The B1 baseline still reproduces through the ARGUS stack at the end of Phase 7 — what Phase 10 was adding was the artifact-level lineage layer.
**Decision:** Defer Phase 10 from the initial Horizon 1 scope. The new Horizon 1 exit gate is Phase 9: B3 + B4 reproduce through ARGUS, all five Stage 0 baselines reproduce through both legacy and ARGUS stacks, and the lab can run end-to-end behavior and photometry analyses through ARGUS. Revisit Phase 10 when modeled-artifact provenance becomes a concrete need — most likely when the first ITI mediation result is being prepared for publication and the figure needs to carry `parent_artifact_ids` and `source_run_ids`.
**Alternatives considered:**
- Keep Phase 10 in Horizon 1 as planned. Rejected: ~2–3 weeks of focused engineering effort for an artifact-lineage layer that nobody is currently asking for; deferral does not block any current research.
- Drop Phase 10 entirely. Rejected: the work is genuinely useful for publication-grade outputs; deferral preserves the option without committing to it now.
- Compress Phase 10 by writing artifacts as plain HDF5 + a manifest column, skipping `AnalysisArtifactRecord`. Rejected: that creates exactly the half-foundation pattern the canonical-data contract is designed to prevent. If Phase 10 is in scope, do it correctly; otherwise defer.
**Consequences:**
- Calendar shrinks by ~2–3 weeks of focused engineering (~3–6 weeks calendar at 30 hr/week sustained with heavy Claude assistance).
- The Horizon 1 exit gate becomes the Phase 9 acceptance gate, not the Phase 10 acceptance gate. PROGRESS.md's high-level checklist marks Phase 10 as DEFERRED.
- `iti_mediated_effect` remains a registered function written via `AnalysisRunHandle` (Phase 6/7 work) — the per-subject AUC and t-test results still land as `EntityFeature` rows with `run_id` provenance. What Phase 10 would have added is the matrix/figure-level `AnalysisArtifact` wrapper, which can be retrofitted later without changing earlier data.
- Operational hardening (Horizon 3 — DraftRun cleanup, function registry, append-only partitioning, PolicySet, AI guardrails) remains deferred as already documented in ADR-006.
- Calendar pin recorded in PROGRESS.md's RIGHT NOW box: ~4–5 months for Phases 0–9 at 30 hr/week.

---

## ADR-008 — Multi-catalog ingest: namespace group_id, append metadata tables, align raw_files schema to spec

**Date:** 2026-05-04
**Status:** accepted
**Context:** Running `ingest_catalog` for two catalogs (`clonidine_pilot`, `photometry_mp_pilot`) into the same `data/` root exposed three design gaps discovered only by end-to-end execution on real data:

1. `ingest_catalog` overwrote metadata tables on each call instead of appending. The second catalog silently erased the first's groups, animals, sessions, and interventions.
2. Both catalogs define `group_id = "all"`. In a shared `groups.parquet` table, this is a primary-key collision. The `DATA_ARCHITECTURE_v0.35.md` spec lists `group_id` as the primary key with no `experiment_id` scoping column, implying uniqueness is the catalog author's responsibility — but that is fragile. Every lab experiment will tend to call its single group "all" or "control" or "drug."
3. Our `raw_files.parquet` schema used simplified column names (`sha256`, `size_bytes`, `kind`, `path`) that diverge from the spec (`content_hash_sha256`, `file_size_bytes`, `modality`, `original_path`). `session_source_files.parquet` was missing `ingest_run_id`, `confidence`, and `link_method`, breaking the provenance chain the spec explicitly requires.

**Decision:**

**(A) Namespace group_id during ingest.** `ingest_catalog` writes `group_id = "{catalog_id}/{group_name}"` (e.g., `"clonidine_pilot/all"`). The catalog YAML author writes `"all"`; the ingest function prefixes the catalog id. Animals carry the namespaced `group_id`. This guarantees global uniqueness without requiring catalog discipline and without adding an `experiment_id` column to the spec's table layout.

**(B) `ingest_catalog` appends with deduplication, not overwrites.** Primary keys used for deduplication:

- `groups`: `group_id` (namespaced, guaranteed unique)
- `animals`: `animal_id` (lab animal IDs are globally unique)
- `tasks`: `task_id` (shared tasks like `matching_pennies` appear once)
- `sessions`: `session_id` (globally unique; includes animal_id)
- `interventions`: deterministic ID `INTV_{session_id}_{agent}` (replaces sequential counter, stable across re-runs)
- `session_subjects`: composite `(session_id, animal_id)`

**(C) Align `raw_files.parquet` schema to the spec.** Column renames and additions:

- `sha256` → `content_hash_sha256`; `size_bytes` → `file_size_bytes`; `path` → `original_path`; `kind` → `file_kind` (kept as a lab-specific refinement); add `modality` (spec coarse vocabulary); add `animal_id_claimed`, `session_date_claimed` (from filename parsing, marked as claims not proof); add `original_filename`, `status = "registered"`, `discovered_at`.
- `session_source_files`: add `ingest_run_id` (FK → `ingest_runs.ingest_run_id`), `confidence = "filename_match"`, `link_method = "filename_match"`, `created_at`.
- `ingest_runs`: rename primary key `run_id` → `ingest_run_id` to match spec.

**Alternatives considered:**

- Add an `experiment_id` column to `groups`, `animals`, `sessions`. Rejected: the spec does not include this column; adding it would diverge from the canonical schema and complicate all downstream joins. Namespacing the primary key is less invasive.
- Keep `group_id = "all"` and require catalog authors to use unique names. Rejected: fragile by design; every future experiment will collide.
- Per-experiment subdirectories (`data/tables/clonidine_pilot/`). Rejected: contradicts the spec's single unified `data/tables/` and the `analysis_datasets` cross-experiment design.
- Simplified raw_files schema as permanent. Rejected: the spec column names are the provenance contract; deviating now means renaming during Phase 3 when everything depends on these columns.

**Consequences:**

- `group_id` values throughout the system carry the catalog prefix. Any code reading `group_id == "all"` must use the namespaced form. Phase 2 is the right time to fix this — no downstream consumers yet.
- `ingest_catalog` is now idempotent: running it twice on the same catalog produces identical tables.
- `raw_files` schema is a superset of the spec (adds `file_kind` as a lab refinement; keeps all spec columns).
- `intervention_id` changes from sequential to content-derived. Existing `data/tables/` must be wiped and re-run after this ADR lands.
- Tests must be updated to use namespaced group_ids and new column names.

---

## ADR-009 — Adopt canonical raw-data layout: `data/raw/{experiment_id}/`

**Date:** 2026-05-04
**Status:** accepted
**Context:** The DATA_ARCHITECTURE_v0.35.md spec defines a single canonical layout for the whole project:

```text
data/
  raw/{experiment_id}/...          ← raw acquisition files
  session_store/{animal_id}/{session_id}.h5   ← analysis-ready aligned data
  tables/                          ← shared canonical tables
```

We discovered (by running both catalogs into `data/`) that the existing layout deviates from the spec in three ways:

1. Behavioral raw files are at `data/clonidine_pilot/` (should be `data/raw/clonidine_pilot/`).
2. Photometry source files are at `data/Photometry/` (should be `data/raw/photometry_mp_pilot/`).
3. Extracted photometry session files are at `data/photometry_sessions/P7763_20260320.h5` — should eventually be `data/session_store/P7763/P7763_S001.h5`, but renaming from date-convention to session_id-convention requires Phase 8's session store infrastructure.

Using non-canonical paths is a scaling problem: every new experiment adds another ad-hoc root-level directory, code paths multiply, and there is no self-evident place for a new dataset to land.

**Decision:**

**(A) Move raw acquisition files to canonical paths now (Phase 2).**

- `data/clonidine_pilot/` → `data/raw/clonidine_pilot/`
- `data/Photometry/` → `data/raw/photometry_mp_pilot/`

This is the right moment: no downstream consumers of the v0.35 pipeline exist yet, Phase 3 has not started, and the spec is unambiguous.

**(B) Defer session-store reorganization to Phase 8.**

`data/photometry_sessions/` stays in place. Moving and renaming to `data/session_store/{animal_id}/{session_id}.h5` requires building the session store infrastructure first. Doing it now would create an orphaned intermediate state.

**(C) Convention going forward:** all raw acquisition files for a new experiment land at `data/raw/{experiment_id}/`. No exceptions.

**Alternatives considered:**

- Keep ad-hoc paths permanently. Rejected: does not scale; contradicts the spec.
- Move session store now too. Rejected: requires Phase 8 infrastructure; file renaming cannot happen until sessions are registered with stable session_ids, which Phase 2 just completed.

**Consequences:**

- `catalogs/clonidine_pilot.yaml` `data.path` updated to `data/raw/clonidine_pilot`.
- `catalogs/photometry_mp_pilot.yaml` `data.source_path` updated to `data/raw/photometry_mp_pilot`.
- `tests/regression_v035/freeze_baseline.py` updated (5 hardcoded path references).
- Baseline `meta.json` provenance fields updated (B1, B2, B5).
- `tests/argus/test_ingest_raw_files.py` integration fixture path updated.
- `data/photometry_sessions/` and `src/photometry_analysis/catalog.py` default unchanged — Phase 8 will supersede these.

---

## ADR-010 — Canonical per-session folder naming convention

**Date:** 2026-05-04
**Status:** accepted
**Context:** Raw data directories held files in ad-hoc condition subfolders (e.g. `MP_clonidine_baseline/`) with no machine-readable session identity in the folder name. Aaron defined the lab's canonical naming convention for all new data.
**Decision:** One folder per experimental session named `{RatID}_{DateTime}_{S##}_{Note}/` (e.g. `P3316_2024_05_13_13_55_04_S01_Baseline/`). Files inside: `{RatID}_{DateTime}_{S##}_{Modality}.ext`. The `S##` counter distinguishes multiple sessions on the same calendar day. If an acquisition was restarted mid-session, all resulting files are concatenated into one file before ingestion — ARGUS warns when multiple files map to the same (animal, date, modality) without disambiguation.
**Alternatives considered:** Date-indexed subdirectories (`YYYY-MM-DD/`), flat files with no subfolders.
**Consequences:** (positive) `parse_session_stem` can extract `(animal_id, date)` from folder or file name, enabling `ingest_raw_files` to link every file to its session. (negative) Existing clonidine data was reorganized retroactively; photometry files were renamed. Regression tests for `mp_analysis` required path updates.

---

## ADR-011 — dataset_manifest.json lives at the data root, per the spec File layout

**Date:** 2026-05-04 · **decision reversed 2026-06-11** (see Correction)
**Status:** accepted (corrected)
**Context:** The Phase-2 ROADMAP wrote `data/tables/dataset_manifest.json`. The authoritative spec File layout (`DATA_ARCHITECTURE_v0.35.md` §"File layout", the layout diagram) places `dataset_manifest.json` at `data/dataset_manifest.json` — a sibling of `tables/`, `views/`, and `raw/`, one level *above* `tables/`.
**Decision:** Write `dataset_manifest.json` to `<data_root>/dataset_manifest.json` (the spec location). `_update_manifest` (`metadata.py`), `_update_provenance_hashes` (`raw_files.py`), `update_manifest_table_hash` (`annotations.py`), and `_update_dataset_manifest_view_build_id` (`views/trials.py`) all reference `root / "dataset_manifest.json"`.
**Correction (2026-06-11):** The original decision put the manifest *inside* `tables/`, citing the ROADMAP and calling the root-level location "breaking the spec." That was inverted — the ROADMAP is a derivative doc, while the authoritative spec layout diagram shows the manifest at the data root. Per ADR-020/ADR-044 (the spec wins on the data/provenance contract, of which the File layout is part), the manifest belongs at the root. The 2026-06-11 ADR audit caught it; the file was moved and the four code sites + four test sites updated.
**Consequences:** Manifest location now matches the spec. It is gitignored, derived state with no join-key role, so the move is behaviorally inert beyond its path. Tests assert `<root>/dataset_manifest.json`.

---

## ADR-012 — Excluded animals tracked as boolean flag in animals.parquet

**Date:** 2026-05-04
**Status:** superseded by ADR-021 (2026-05-07) — excluded animals became `entity_flags` rows; the `is_excluded`/`exclusion_reason` columns were removed from `animals.parquet`. (Status corrected 2026-06-11: the supersession was realized in code but never marked here.)
**Context:** The Phase 2 roadmap required tests states: "Excluded animals appear as flags or in catalog metadata, not as silent drops." The initial implementation put exclusion reason in a free-text `notes` field, which is not queryable.
**Decision:** Add `is_excluded` (bool, non-nullable) and `exclusion_reason` (str, nullable) columns to `animals.parquet`. Any animal in a catalog group that is also in `exclusions.animals` gets `is_excluded=True` and its reason populated. Animals not mentioned in any group (e.g. orphan-file animals like P1111) are not in the animals table at all — this is documented behaviour for Phase 2. Full orphan-file detection is deferred to Phase 3 when `source_record_map` is built.
**Alternatives considered:** Separate `exclusions.parquet` table (adds a table for a narrow use case). Soft-delete flag on a separate `animal_status` table (overkill for Phase 2).
**Consequences:** Schema updated; exclusion is now a first-class runtime-visible property. Queries like `animals[animals.is_excluded == False]` give the active cohort cleanly.

---

<!-- New ADRs below this line. Keep numbering sequential. -->

## ADR-013 — Defer integer time fields (`*_us`) to Phase 8; use float seconds for Phase 3 boundary classification

**Date:** 2026-05-05
**Status:** accepted
**Supersedes:** ADR-003 (which was "proposed, lock at start of Stage 3/Phase 3")
**Context:** ADR-003 required `start_time_us`/`end_time_us` for intervals and `time_us` for events (int64 microseconds) alongside the float `*_s` fields, locked at Phase 3. The audit found that Phase 3 was completed without these fields. Two competing concerns: (a) ADR-003 was explicit that integer times are needed for exact half-open `[start, end)` comparisons; (b) behavioral timestamps from the Matlab CSV come in milliseconds (integer), and at behavioral timescales (sessions < 4000 s, timestamps spaced >100 ms apart), float64 seconds can represent these exactly — there are no floating-point rounding traps at this precision.
**Decision:** Defer integer time fields to Phase 8 (clock + alignment + session store). Phase 8 is when photometry alignment introduces sub-millisecond precision requirements where float rounding genuinely matters. For Phase 3 behavioral data, implement half-open `[start, end)` boundary semantics using float64 seconds with strict-less-than comparison (`event.time_s < trial.end_time_s`). The float representation is exact for all behavioral timestamps encountered in the clonidine pilot (CSV timestamps are integer ms; dividing by 1000 produces values that are exactly representable in float64 at this scale).
**Alternatives considered:**
- Accept ADR-003 now and add `*_us` fields. Rejected: requires regenerating all Phase 3 tables, updating all schemas, and all test fixtures, for a precision guarantee that is provably unnecessary for ms-precision behavioral data.
- Keep ADR-003 "proposed" status. Rejected: the audit found this creates an ambiguous state. A decision must be recorded.
**Consequences:**
- Phase 8 adds `start_time_us`/`end_time_us` to `intervals.parquet` and `time_us` to `events.parquet` when the photometry session store requires exact clock alignment.
- Phase 3 `ingest_entity_relations` uses float `time_s` for event-to-trial classification with strict `<` comparison at the upper boundary.
- Any code comparing interval boundaries must use `>=` for start and strict `<` for end (not `<=`).

---

## ADR-014 — P3319 same-day double acquisition: pick earliest CSV; document 118-trial discrepancy

**Date:** 2026-05-05
**Status:** superseded by ADR-016
**Context:** P3319 ran two behavioral acquisition sessions on 2024-05-16: S01 at 15:40:14 (118 trials) and S02 at 15:53:56 (145 trials). Both are registered in `raw_files.parquet` as `primary_behavior` for `P3319_S003`. Phase 2's ingest mapped both to a single `session_id` because session identity is `(animal_id, date)`. The audit found that `ingest_annotations` was silently picking S02 (145 trials) by `raw_file_id` sort order, discarding 118 trials. The legacy `mp_analysis.load_experiment` merges both acquisitions, producing 263 trials for this day. The B2 baseline (frozen using `mp_analysis`) uses 263 trials; Phase 4's acceptance gate requires B2 to reproduce through ARGUS.
**Decision:** Change the CSV pick logic for same-day double acquisitions to select the **earliest** CSV (by `recording_start_time_claimed`, then by `raw_file_id` as tiebreaker). The earliest acquisition is the canonical primary session; the later one was likely a repeat after equipment issues or a deliberate continuation session. Document the known 118-trial discrepancy: ARGUS will use 145 trials; `mp_analysis` uses 263. Resolving this fully (merging both acquisitions into one canonical session or splitting them into distinct ARGUS sessions) is deferred to Phase 4 investigation, where the B2 parity test will surface the exact magnitude of the discrepancy.
**Alternatives considered:**
- Merge both CSVs. Rejected for Phase 3: requires a new ingest step (`merge_sessions`), a new `ingest_run_id`, and a policy for handling overlapping trial numbers. Phase 3 scope is canonical extraction from single CSVs.
- Represent S01 and S02 as distinct ARGUS sessions. Rejected for Phase 3: requires re-running `ingest_catalog` to add a new session row with a disambiguated `session_id`, and updating downstream tables. This is Phase 4 remediation work once the B2 gate surfaces the actual impact.
- Keep silent S02 pick. Rejected: the discrepancy is now documented (this ADR) so it is no longer silent.
**Consequences:**
- `ingest_annotations` and related functions will pick the earlier CSV (S01, 118 trials) for P3319_S003.
- ARGUS `P3319_S003` = 118 trials; `mp_analysis` P3319 on 2024-05-16 = 263 trials (merged). This discrepancy will appear when Phase 4 runs the B2 parity test.
- Phase 4 must resolve whether to merge, split, or exclude P3319_S003 to achieve B2 parity.

---

## ADR-015 — Task schemas: collapsed-table shape, lab role names, typed validation errors

**Date:** 2026-05-06
**Status:** accepted
**Context:** A Phase 3 audit raised three small alignment questions that, left unresolved, would create avoidable noise at the Phase 4 acceptance gate and again at Phase 7 parity:

1. The `IMPLEMENTATION_CONTRACT_v0.35.md` "Required canonical tables" list mentions `task_schemas`, `event_roles`, `interval_roles`, and `anchor_specs` as separate tables. Our Phase 3 implementation collapses all four concepts into one row-per-event-role `task_schemas.parquet`. The DATA_ARCHITECTURE example, by contrast, shows a single combined YAML schema file (consistent with the collapsed shape).
2. The DATA_ARCHITECTURE example task is named `choice_task` with an event role `first_lick` and reduction `first_after_reward`. Our actual lab task is `matching_pennies` (this is what `clonidine_pilot.yaml` and `photometry_mp_pilot.yaml` set under `task:`), and `task_schemas/matching_pennies.yaml` uses role name `lick` with reduction `first_after_anchor`. The roadmap §5 Phase 3 deliverable was named `task_schemas/choice_task.yaml`, which is a placeholder name from the spec example.
3. `validate_session_events` raised generic `SchemaValidationError` for both missing-anchor and cardinality violations. The IMPLEMENTATION_CONTRACT acceptance-test matrix demands distinguishable "Missing anchor" and "Duplicate anchor" / "Relation cardinality" errors — the whole point of typed errors is that the recovery path can branch on what failed.

**Decision:**

**(A) Keep the collapsed `task_schemas.parquet` shape.** Each event role is one row carrying `(task_id, trial_interval_type, event_role, event_type, cardinality_per_interval, missing_policy, reduction, anchor_name)`. Interval roles and anchor specs are sub-fields of the same row when they appear (interval roles are not present in matching_pennies; they will be added as additional rows for fear/cue and sleep tasks in Horizon 2). Two arguments support this:
- The YAML authoring shape (one file per task with embedded events/interval roles) is what scientists already understand.
- The IMPLEMENTATION_CONTRACT's separate-tables list is a logical decomposition; physically splitting it produces three tables that always join on `task_id`. The collapsed shape is the materialized join.

**(B) Keep the lab task name `matching_pennies` and the existing role/reduction names.** The catalog YAMLs already declare `task: matching_pennies`, so the task_id IS `matching_pennies` — `choice_task.yaml` was a placeholder name carried into the roadmap from the spec example. The role name `lick` and reduction `first_after_anchor` semantically equal the spec example's `first_lick` / `first_after_reward`: the "anchor" inside the reduction is the anchor declared by the matching task schema row (which for the choice task is the reward event), so `first_after_anchor` is the more general phrasing of `first_after_reward`. Phase 4's `build_trials_view` will pivot `lick` into the column `first_lick_time_s` (its `anchor_name`).

**(C) Switch `validate_session_events` to raise three typed errors:**
- Missing required `exactly_one` anchor (policy=`error`) → `MissingAnchorError`
- Duplicate event for an `exactly_one` role → `DuplicateAnchorError`
- More-than-one event for a `zero_or_one` role → `RelationCardinalityError`

All three already exist in the canonical `argus.errors` hierarchy and inherit from `ArgusError`. Callers wanting to catch any task-schema violation can still `except ArgusError`. The acceptance-test matrix's "Missing anchor → AnchorResolutionError" and "Duplicate anchor → CardinalityError" are honored by the FUNCTIONS_AND_OBJECTS_SPEC §7 names (`MissingAnchorError`, `DuplicateAnchorError`, `RelationCardinalityError`); the IMPLEMENTATION_CONTRACT's older names (`AnchorResolutionError`, `CardinalityError`) are documented in the Phase 1 journal as superseded by the §7 names.

**Alternatives considered:**

- **Split `task_schemas` into `event_roles` / `interval_roles` / `anchor_specs`.** Rejected: three tables that always join on `task_id` create churn for zero ergonomic benefit; the YAML stays the authoring source either way.
- **Rename `task_schemas/matching_pennies.yaml` → `choice_task.yaml`.** Rejected: would force a `task: choice_task` change in every catalog YAML, breaking the lab's natural task-naming convention. The roadmap's `choice_task.yaml` reference will be corrected next time PROGRESS.md or the roadmap is updated.
- **Aggregate all task-schema violations under `SchemaValidationError`.** Rejected: defeats the purpose of typed errors; downstream code (Phase 7 parity, future Phase-4 trials view) wants to distinguish "this trial is malformed" (drop) from "this anchor is duplicated" (review/policy).

**Consequences:**

- `task_schemas.parquet` schema in `argus.schemas.TaskSchemasSchema` already matches the collapsed shape — no change needed.
- `task_schemas/matching_pennies.yaml` keeps its current name and content. A short docstring note in `compile_task_schemas` references this ADR.
- `validate_session_events` raises one of three typed errors; tests in `tests/argus/test_task_schema.py` updated.
- A future task with interval roles (e.g. fear/cue's `cue_epoch`) will simply add rows with `trial_interval_type` of a different type or with `event_role` referring to interval-bounded events. No schema change required.
- The roadmap's `choice_task.yaml` placeholder will be corrected to `matching_pennies.yaml` the next time the roadmap is touched (low-priority docs cleanup, not a blocker).

---

## ADR-016 — P3319 same-day double acquisition: split into distinct sessions; supersedes ADR-014

**Date:** 2026-05-06
**Status:** superseded by ADR-026 (2026-05-11) — Aaron's chat ruling on 2026-05-07 overruled the always-split policy, and ADR-026 replaced it with a catalog-driven per-pair `same_day_overrides:` policy (default `separate`, with explicit `merge` overrides for hardware-reset cases such as P3319 / 2024-05-16).
**Supersedes:** ADR-014

**Context:** ADR-014 chose the *earliest* CSV when a single canonical session_id had multiple primary-behavior CSVs (P3319 / 2024-05-16: 15:40:14 + 15:53:56). This silently dropped the second acquisition's 145 trials and created two related bugs:

1. The collapse left `session_source_files` mapping both CSVs to one `session_id`, so `ingest_source_record_map`'s independent raw-file picker (sort by `raw_file_id`) selected the *other* CSV than `_find_beh_csvs` did. Entities extracted from `RF_fd39c2d3` (15:40) had `source_record_map.raw_file_id = RF_67169e4e` (15:53). Provenance pointed to the wrong file.
2. The Phase 4 B2 acceptance gate could not pass — `mp_analysis.load_experiment` treats the two acquisitions as distinct `session_id`s totalling 263 trials post-warmup-drop, while ARGUS had 120. The discrepancy had no clean resolution short of a schema change.

A Phase 3 audit (Codex external review) re-opened the question and recommended split-before-closeout. The ADR-010 lab folder convention already encodes "S01" / "S02" suffixes precisely to mark same-day re-runs as separate acquisitions; the v0.35 spec's `session_id` is per-acquisition, not per-day. The collapse was a Phase 2 implementation shortcut that diverged from both the lab's own naming convention and the spec.

**Decision:**

**(A) `session_id` becomes per-acquisition, not per-(animal, date).** `ingest_catalog` now scans the catalog's `data.path` directory at session-build time and discovers one acquisition per unique `(animal_id, date, HH:MM:SS)` triple. Each acquisition is emitted as a distinct session row with cascading `session_number_in_animal`. Single-acquisition days are unchanged. P3319 / 2024-05-16 emits two sessions (`P3319_S003` for 15:40:14, `P3319_S004` for 15:53:56), and P3319's later sessions cascade-renumber (S004→S005, …, S006→S007).

**(B) `sessions.parquet` gains a nullable `recording_start_time` column** (`HH:MM:SS`, validated by `SessionsSchema`). It is populated when on-disk acquisitions carry a recording-time component (clonidine convention) and is `None` for date-only stems (photometry convention). It serves as the disambiguator both for human readers and for `ingest_raw_files`'s session-binding logic, which now resolves files by `(animal_id, date, recording_start_time)` instead of `(animal_id, date)`.

**(C) The CSV-selection logic is unified.** `ingest_annotations`, `ingest_block_intervals`, `ingest_events`, and `ingest_source_record_map` all call a single `_resolve_beh_sources(...)` helper that returns `{session_id: {csv_path, raw_file_id, ingest_run_id}}`. Because each session has at most one primary-behavior CSV after the split, the "earliest tiebreaker" path is exercised only for legacy inputs and emits a warning. The `ingest_run_id` from the linking `session_source_files` row now propagates into `source_record_map.ingest_run_id`.

**(D) Documented trial counts:** `P3319_S003` = 121 trials, `P3319_S004` = 146 trials (267 total before any analysis filters). `mp_analysis.load_experiment` filters this further to 263 (drops the warmup `rewarded_well='E'` rows). The previous +118-trial discrepancy is gone.

**Alternatives considered:**

- **Merge both CSVs into one session via a `merge_sessions` ingest step.** Rejected: requires inventing trial-number renumbering policy, conflicts with the lab convention of S01/S02 as distinct acquisitions, and contradicts the v0.35 spec's per-acquisition `session_id`.
- **Keep the ADR-014 "earliest" pick and document the dropped trials forever.** Rejected: silently throws away 49% of P3319's clonidine-day data and leaves the source_record_map mismatch unfixed.
- **Add an `acquisition_id` column to events/intervals instead of splitting the session.** Rejected: every join in the system would need to widen by one column; downstream analysis code assumes the trial / event grain is keyed by `session_id`. Splitting at the session level is more conservative.

**Consequences:**

- `sessions.parquet` row count rises by one for every same-day double on disk. Today only `P3319 / 2024-05-16` qualifies; the clonidine pilot grows from 30 → 31 sessions and the multi-catalog total from 34 → 35.
- `interventions.parquet` similarly grows by one (the clonidine intervention is now declared on both `P3319_S003` and `P3319_S004`).
- `source_record_map.raw_file_id` now consistently agrees with `intervals.source_ref` and `events.source_ref` for every entity. The `_resolve_beh_sources` helper is the single source of truth; future ingest functions must use it rather than re-deriving the binding.
- `source_record_map.ingest_run_id` is populated for every entity from the owning `session_source_files` row, providing forward FK provenance into `ingest_runs.parquet`. This is *ingest* provenance and does not duplicate the *AnalysisRun* concept (Phase 6).
- `ADR-014` is marked superseded; ADR-013 (float-second time semantics) remains in force.
- The Phase 4 trials view will pivot per-session schema-anchored event times onto `trial_id` keys — no further P3319-specific code is needed.

---

## ADR-017 — Phase 3.5 patch: ingest `nose_poke` event + task-schema anchor

**Date:** 2026-05-06
**Status:** accepted

**Context:** Phase 4's trials-view contract in Aaron's spec requires the column `np_delay_time_s` (nose-poke / initiation delay). The spec's wording is mildly inconsistent across documents — `IMPLEMENTATION_CONTRACT_v0.35.md` and `FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md` list it as required; `MIGRATION_PLAN_v0.35.md` qualifies it "where applicable"; `DATA_ARCHITECTURE_v0.35.md` lists it under "Recommended delay fields". Crucially, `IMPLEMENTATION_CONTRACT_v0.35.md` also imposes a hard rule: "Trial-view event pivoting is illegal without a task schema." For matching pennies, the nose-poke is part of the task (the rat enters the odor port before the cue), the source data exists in every behavioral CSV (`odor_port_on_ts`, dtype int64, non-null on every trial of the clonidine pilot), and `np_delay_time_s` is a derived quantity that requires a schema-anchored event. The Phase 3 ingest emitted `cue` / `response` / `reward` / `lick` events but no `nose_poke`. Closing this gap before opening Phase 4 is cheaper than building Phase 4 around a NaN column we know we will have to backfill.

**Decision:**

**(A)** Add a fifth event role `nose_poke` to `task_schemas/matching_pennies.yaml`:
- `event_type: nose_poke`
- `cardinality_per_trial: exactly_one`
- `missing_policy: error`
- `anchor_name: nose_poke_time_s`

The `exactly_one + error` combination matches the data: every trial in the clonidine pilot CSVs has a non-null `odor_port_on_ts`. If a future task has trials without nose-pokes, that task gets its own schema row; the matching-pennies schema does not need to soften.

**(B)** Extend `argus.ingest.annotations.ingest_events` to emit one `nose_poke` event per trial, sourced from `odor_port_on_ts`. Inserted alongside the existing `cue` / `response` / `reward` / `lick` extraction; no other ingestion code changes.

**(C)** `np_delay_time_s` in the Phase 4 trials view is computed as `nose_poke_time_s − interval.start_time_s` (the latency from trial start to nose-poke). Source: schema-anchored event time, consistent with `IMPLEMENTATION_CONTRACT_v0.35.md:217`.

**(D)** This is labelled "Phase 3.5" in the journal, not Phase 4. Conceptually it is a retroactive Phase 3 deliverable — the ingest layer's event-type coverage was incomplete relative to Phase 4's downstream contract — and treating it as a discrete patch keeps Phase 4's scope clean.

**Alternatives considered:**

- **Emit `np_delay_time_s = NaN` everywhere in Phase 4; ingest the event later.** Rejected: violates `IMPLEMENTATION_CONTRACT_v0.35.md:217` (no schema-anchored pivot, no column), and means the Phase 4 trials view ships with a known-incomplete column that downstream Phase 6 features (e.g. flag policies depending on initiation delay) cannot rely on.
- **Source `np_delay_time_s` from the legacy `init_time` column directly, bypassing the events table.** Rejected: the spec is unambiguous that trial-view pivots must go through `events` + `task_schemas`. Bypassing breaks the architectural invariant for short-term convenience.
- **Treat `np_delay_time_s` as "where applicable" and omit it for matching pennies.** Rejected: matching pennies has a nose-poke; "applicable" applies. Omitting the column would leave the trials view non-compliant with the stricter spec documents and force a rewrite when a downstream analysis needs the field.

**Consequences:**

- `events.parquet` row count grows by one row per trial (~6 882 additional rows in the current dataset).
- `task_schemas.parquet` grows from 4 → 5 rows.
- The `validate_session_events` cardinality check now enforces `exactly_one(nose_poke)`. Any future session with a missing `odor_port_on_ts` will be rejected by the ingest layer (a feature, not a bug — that data should not pass silently).
- `dataset_manifest.json` is bumped via the existing `update_manifest_table_hash` calls; no new code path needed.
- `validate_canonical_tables(root)` still passes 0 errors / 0 warnings (the new event type satisfies all existing FK and cardinality checks; one new "every trial has a nose_poke" invariant is added to the validator).
- Phase 4's trials view can implement `np_delay_time_s` from the schema-anchored event with no further ingestion-layer work.

---

## ADR-018 — Phase 4 exclusions go through `entity_flags`, not row drops; supersedes ROADMAP §5 Phase 4 shortcut

**Date:** 2026-05-06
**Status:** accepted
**Supersedes:** the ROADMAP §5 Phase 4 wording "apply the three `load_experiment` filters as view-level constraints. The Phase 6 flag-policy version supersedes them later."

**Context:** Aaron's spec is unambiguous and consistent across four independent statements that canonical rows must not be deleted to express analytical exclusion:

- `DATA_ARCHITECTURE_v0.35.md:22` — "Canonical rows are not deleted to exclude data. Analyses use named flag policies."
- `DATA_ARCHITECTURE_v0.35.md:893` — "No deletion of canonical rows for exclusions; use flags."
- `DATA_ARCHITECTURE_v0.35.md:569–602` — `entity_flags.parquet` is fully specified, with `flag_type='exclude'` resolving to a `'drop'` policy under `flag_policy='default_view_v1'`.
- `FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md:55,118–138` — every `Selection`, `select`, `trials`, `intervals`, `events`, `aggregate`, and `begin_run` carries `flag_policy='default_view_v1'` as a first-class parameter.

The ROADMAP §5 Phase 4 wording ("apply the three `load_experiment` filters as view-level constraints, the Phase 6 flag-policy version supersedes them later") was an internal migration shortcut written before Phase 3 closed. It contradicts the spec without an ADR justifying the deviation. The three filters in question — drop empty `well_id`, drop `rewarded_well='E'` warmup, drop sessions below `min_trials_per_session` — are exactly the kind of analytical exclusion the spec wants represented as policy-resolved flags.

The total work to do flags-properly in Phase 4 is roughly the same as ROADMAP-shortcut-now-plus-rewrite-in-Phase-6, with two advantages: (1) the trials view ships with the architecturally correct shape on day one, so downstream code does not depend on a transitional API; (2) Phase 6's feature work inherits the flag plumbing rather than building it.

**Decision:**

**(A) Phase 4 includes a new ingest pass that writes `data/tables/entity_flags.parquet`.** Three flag types are emitted, one row per affected canonical entity:

- `flag_type='exclude'`, `flag_subtype='warmup_trial'` — one row per trial interval whose source CSV row has `rewarded_well='E'`.
- `flag_type='exclude'`, `flag_subtype='no_response_trial'` — one row per trial interval that has no `event_type='response'` child event.
- `flag_type='exclude'`, `flag_subtype='low_trial_count_session'` — one row per session whose post-construction trial count falls below the catalog's `analysis.min_trials_per_session` threshold.

The `entity_kind` column distinguishes interval-level (first two) from session-level (third) flags; flags resolve transitively (a flagged session implies its trials are dropped).

**(B) `build_trials_view(ds)` emits all 6 882 canonical trials, no row drops.** The view materialises a `trial_flags` column listing the active flag subtypes for each trial (joined transitively from session-level flags). The B2 acceptance gate calls `ds.view('trials', flag_policy='default_view_v1')`, which applies the policy: `flag_type='exclude'` → `'drop'`. Row count post-policy then matches the legacy `load_experiment(...)` row count (within tolerance defined by ADR-016's recovered P3319 trials).

**(C) The `flag_policy` parameter threads through the view loader** as a first-class argument; the underlying view file is policy-agnostic. This matches `FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md` exactly — the `Selection`/view boundary is where flag policies resolve, not the view-build step.

**(D) ROADMAP §5 Phase 4 deliverable list is amended in PROGRESS.md** to drop the words "as view-level constraints" and add `entity_flags.parquet` ingest as a deliverable. The deferred-to-Phase-6 wording is removed; Phase 6 inherits the existing flags plumbing rather than rebuilding it.

**Alternatives considered:**

- **Take the ROADMAP shortcut: drop rows in `build_trials_view`, rewrite in Phase 6.** Rejected: violates the spec's "no deletion for exclusion" invariant for an entire migration phase; downstream Phase 5 (Selection / Grouping / aggregate) and Phase 6 (features + flags + AnalysisRun) would be built on a transitional view shape that disagrees with the spec, and would have to be re-grounded once Phase 6 lands.
- **Encode the three exclusions as boolean columns on `intervals.parquet` (e.g. `is_warmup`, `is_no_response`).** Rejected: collapses the flag-policy abstraction; loses provenance (`source_run_id`, `created_at`, `notes` per flag); cannot represent overlapping exclusions cleanly; conflicts with the canonical-rows-immutable invariant once Phase 6 starts adding analysis-time flags.
- **Defer the `low_trial_count_session` flag to Phase 6 (still drop the other two via flags now).** Rejected: half a flag policy is more confusing than either no flag policy or a complete one. The session-level flag is no harder to write than the interval-level ones.

**Consequences:**

- New canonical table `data/tables/entity_flags.parquet`. Schema in `argus.schemas.EntityFlagsSchema`. Updated by the manifest hash machinery just like other canonical tables.
- A new `flag_policy` resolver lives in `argus/views/trials.py` (or a small `argus/flags.py` if reused). Phase 4 ships only `default_view_v1` — additional policies arrive when needed.
- Phase 4 acceptance gate (B2) tests two paths: (i) the raw view emits all 6 882 trials; (ii) under `flag_policy='default_view_v1'`, the trial count and the per-condition WSLS hierarchical means match the frozen B2 baseline within tolerance.
- ROADMAP §5 Phase 4 wording is amended in PROGRESS.md to reflect this ADR. The "Phase 6 flag-policy version supersedes them later" sentence is struck.
- Phase 6 still adds *new* flag subtypes (e.g. analysis-time exclusions, QC flags) but inherits the table, schema, and resolver from Phase 4. No throwaway code.

---

## ADR-019 — `events.trial_number_in_session` is derived from `entity_relations.child_of`, not from CSV row attribution

**Date:** 2026-05-06
**Status:** accepted

**Context:** A pre-Phase-4 audit found that 24,686 of 105,897 events (23%) had a `trial_number_in_session` column value that disagreed with the trial assignment encoded by `entity_relations.child_of`. The mismatches were all `lick` events. The cause: `ingest_events` set the column from the source CSV row's `trial_number`, but `ingest_entity_relations` classified events to trials by *time* using `merge_asof` over half-open `[start_time_s, end_time_s)` intervals. The matching-pennies CSVs attribute consummatory / anticipatory licks to the *upcoming* trial's row, even when those licks happen during the *previous* trial's window. CSV-row attribution and time-based classification therefore disagree for licks that fall before the next trial's `trial_start_ts`. For cue / response / reward / nose-poke events the two methods agree by construction (those events define the trial boundaries).

`DATA_ARCHITECTURE_v0.35.md:383` is unambiguous: *"`parent_interval_id` may be retained as a convenience column, but canonical relationship logic should use `entity_relations`."* The pre-Phase-4 state had two sources of truth disagreeing 23% of the time. The Phase 4 trials view will join events through `entity_relations.child_of`; a downstream user grouping events on the column directly would get a different trial assignment than the trials view uses, with no warning. This is exactly the silent-misalignment failure mode the v0.35 architecture exists to prevent.

**Decision:**

**(A)** `events.trial_number_in_session` becomes a *derived* column whose value is canonically determined by `entity_relations.child_of`. After `ingest_entity_relations` runs, a new function `reconcile_event_trial_numbers(root)` rewrites the column for every event whose `child_of` trial implies a different value than the CSV-row attribution. The `child_of` relation is the single source of truth; the column is a denormalized convenience that must agree with it.

**(B)** A new validation check `event_trial_number_consistent` is added to `validate_canonical_tables`: for every event with a `child_of` trial relation, `events.trial_number_in_session` must equal `intervals[interval_id].trial_number_in_session`. Any disagreement is a typed `RelationCardinalityError` (or new `DenormalizationError`, TBD) reported with sample IDs.

**(C)** `reconcile_event_trial_numbers` is called automatically at the end of every `ingest_entity_relations` run, so the invariant holds end-to-end whenever Phase 3 is rebuilt. It is also a standalone function so users can repair an existing table without re-ingesting.

**(D)** The semantic interpretation of the column is documented in the module docstring of `argus.ingest.annotations` and in `EventsSchema`'s docstring: *"`trial_number_in_session` reports the trial whose half-open `[start_time_s, end_time_s)` window contains this event, derived from `entity_relations.child_of`. Events whose `time_s` falls outside any trial window have `<NA>`. CSV-row attribution is not authoritative."*

**Alternatives considered:**

- **Drop `events.trial_number_in_session` entirely.** Rejected: `validate_session_events` (the task-schema cardinality validator) groups events by `trial_number_in_session` to check `exactly_one(cue)` / `zero_or_one(reward)` etc. Removing the column requires every consumer to join through `entity_relations` first. Strictest spec alignment but high refactor cost, and the column is genuinely useful as a convenience.
- **Rename the column to `source_csv_row_trial` and keep its CSV-row-attributed value.** Rejected: documents the discrepancy but leaves the canonical-vs-denormalized split unresolved. A downstream user who sees `trial_number_in_session` in the events table will reasonably assume it agrees with the trial intervals; the rename does not eliminate the trap, only relabels it.
- **Make the time-classification match CSV-row attribution by widening the trial window past the next trial's `trial_start_ts`.** Rejected: violates the half-open invariant from ADR-013, breaks "no overlapping trials," and changes the meaning of "this event happened during this trial" from the physically true one to a CSV-formatting artifact.

**Consequences:**

- `events.trial_number_in_session` becomes consistent with `entity_relations.child_of` end-to-end. The 24,686 mismatches resolve to the time-based assignment.
- A new typed cross-table check is enforced by `validate_canonical_tables`. Any future ingest bug that desyncs the two surfaces immediately.
- `validate_session_events` (the per-task cardinality validator called inside `ingest_events`) is unaffected: cue / response / reward / nose-poke trial-attribution is unchanged because those events are themselves the trial-boundary anchors. Lick is `many` cardinality, so reassignment between trials does not change cardinality validation.
- A scientist who groups events on `trial_number_in_session` and a scientist who joins through `entity_relations.child_of` now get the same answer for every event.
- Pre-existing tests that assert specific event → trial counts on the clonidine pilot may shift on lick counts per trial. Test counts are updated to reflect the post-reconcile ground truth, with comments referencing this ADR.

---

## ADR-022 — Keep `file_kind` and `file_mtime` on `RawFilesSchema` as ingest-debugging extensions

**Date:** 2026-05-07
**Status:** accepted

**Context:** The 2026-05-07 A0 audit (audit of `src/argus/` against `ARGUS_Design_v0.35_MD/`) flagged that `RawFilesSchema` declares two columns not enumerated in `DATA_ARCHITECTURE_v0.35.md §raw_files.parquet` (lines 949-969): `file_kind` (free-form string, e.g. `"behavioral_csv"`) and `file_mtime` (string timestamp, captured at registration). Both columns are populated for every existing row in `data/tables/raw_files.parquet`. The audit raised the question: drop both to match SPEC verbatim, or keep both with explicit justification.

**Decision:** Keep both columns. They are ingest-forensic conveniences. `file_kind` lets us grep files by sub-format (e.g. all `behavioral_csv` files vs all `.doric` files) without recomputing modality + format mapping. `file_mtime` (captured at registration) is the authoritative "as-of-import" mtime; it is distinct from the live filesystem mtime that may change later, and serves as a quarantine signal when registration-time and current mtime differ. Neither column is referenced by analysis code; both are invisible to SPEC-strict consumers because `RawFilesSchema` runs with `Config.strict = False` (extra columns are tolerated).

**Alternatives considered:**

- **Drop both.** Rejected: cheap to keep, useful for ingest forensics, and `strict=False` means no SPEC-faithful consumer sees them as required.
- **Re-derive on demand.** Rejected for `file_mtime`: the registration-time mtime is *not* the same as the current filesystem mtime; the registration value is what we want to retain.

**Consequences:**

- `RawFilesSchema` retains two extensions over the SPEC's enumerated fields.
- A `strict=True` reader would reject these columns; we deliberately use `strict=False`. This is consistent with the policy declared in the schema's class docstring: lab-specific extensions are tolerated.
- If a future SPEC revision narrows the `raw_files.parquet` shape, this ADR is a candidate for revisitation.

---

## ADR-020 — `ARGUS_Design_v0.35_MD/` is the single source of truth; `docs/` is derivative

**Date:** 2026-05-07
**Status:** accepted

**Context:** A 2026-05-07 audit found that an implementation drift (`build_trials_view(root)` instead of the spec-required `build_trials_view(ds, task_schema, run)`) had two enabling conditions: (1) Claude paraphrased function signatures from memory rather than from a canonical source, and (2) `docs/ARGUS_v0.35_ROADMAP.md` itself paraphrased the spec (line 219: `build_trials_view(ds)`) instead of citing it (`FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md` line 1066: `build_trials_view(ds, task_schema, run)`). When two sources of truth disagree, drift becomes structurally available — pick the convenient one and rationalise it.

A subsequent audit of the design folder (`ARGUS_Design_v0.35_MD/`) for internal consistency spot-checked ~40 symbols (function signatures, table column lists, controlled vocabularies, hard invariants, error class hierarchy) across 14 files (~16k lines). All were internally consistent except two contradictions, which were raised to Aaron as supervisor questions (audit findings A1-F1 and A1-F2; queued in chat). The design folder is therefore certified-canonical for the symbols audited, modulo the two outstanding supervisor questions.

**Decision:**

**(A) `ARGUS_Design_v0.35_MD/` is the single source of truth** for function signatures, canonical table column lists, controlled vocabularies, hard invariants, and architectural decisions that originate with Aaron.

**(B) `docs/` (the migration scaffolding written by Navid+Claude — `ARGUS_v0.35_ROADMAP.md`, `ARGUS_v0.35_PROGRESS.md`, `ARGUS_v0.35_DECISIONS.md`, `ARGUS_v0.35_OPEN_QUESTIONS.md`, etc.) is derivative.** Its job is navigation, scheduling, and decision-recording, not restatement.

**(C) Paraphrases in `docs/` that disagree with the design folder are bugs in `docs/`,** not forks to choose between. They are fixed by replacing the paraphrase with a `see {design-folder file} §X line Y` citation, or by making the paraphrase explicit and accurate.

**(D) Implementation work — code, schemas, tests — quotes the design folder by file + line in its planning step**, not from `docs/` and not from memory. This rule is operationalised by the per-step protocol installed in `.claude/rules/argus-migration.md` (separate document; see "step protocol" addition).

**(E) Internal contradictions inside `ARGUS_Design_v0.35_MD/` are upstream questions for Aaron**, not forks to choose between. They are recorded with file + line and queued for the next supervisor meeting. Two such questions were raised on 2026-05-07 (A1-F1: `default_view_v1` flag policy referenced but not defined; A1-F2: `SnippetBatch` defined twice with different shapes).

**Alternatives considered:**

- **Treat all docs as equally canonical and resolve disagreements case-by-case.** Rejected: this is what we had before; it produced the `build_trials_view(root)` drift. There is no audit cost saving — every disagreement still has to be resolved — and there is no architectural cost saving because Aaron's design folder is the only source whose authority is independent of Navid+Claude's interpretation.
- **Make the migration `docs/` self-sufficient by inlining all canonical content.** Rejected: doubles the maintenance surface. When Aaron revises the spec, `docs/` would need to be re-synced manually; missing a sync introduces drift again.
- **Treat `ARGUS_v0.35_DOCUMENTATION.md` (the 7,084-line consolidated doc) as canonical instead of the smaller per-domain docs.** Rejected: DOCUMENTATION.md is itself a re-statement of the smaller docs (verified by line-by-line diff for several tables). Choosing it as canonical adds one more re-statement layer to maintain.

**Consequences:**

- Per-step protocol (separate doc) requires Claude to quote canonical source by file + line in every contract block. Memory and `docs/` paraphrases are not authoritative.
- A one-time cleanup pass on `docs/` (planned as task A2) replaces paraphrased signatures, column lists, and invariants with citations. After that pass, `docs/` files carry a header reaffirming this ADR.
- Internal contradictions in the design folder go to Aaron via `OPEN_QUESTIONS.md` or direct chat, never resolved unilaterally by Navid+Claude.
- Future spec revisions by Aaron land in the design folder; `docs/` does not need to be edited unless its derivative content (RIGHT NOW box, ADRs, journal) is affected.

---

## ADR-021 — Excluded animals are expressed as `entity_flags` rows, not as boolean columns on `animals.parquet`; supersedes ADR-012

**Date:** 2026-05-07
**Status:** accepted
**Supersedes:** ADR-012 ("Excluded animals tracked as boolean flag in animals.parquet")

**Context:** ADR-012 (2026-05-04) added `is_excluded` (bool) and `exclusion_reason` (str) columns to `animals.parquet` so excluded animals could be queried directly. ADR-018 (2026-05-06) later established a general principle for the migration, citing Aaron's spec at `DATA_ARCHITECTURE_v0.35.md:22` ("Canonical rows are not deleted to exclude data; analyses use named flag policies") and `:893`: **canonical rows are never deleted or boolean-flagged for analytical exclusion; one row per (entity, flag) goes into `entity_flags.parquet`, and a named `flag_policy` resolves flags at query time.** ADR-018 implemented this for interval and session exclusions in Phase 4.

The 2026-05-07 A0 audit (audit of `src/argus/` against `ARGUS_Design_v0.35_MD/`) flagged that ADR-012's `is_excluded` boolean column on `animals.parquet` is the same anti-pattern ADR-018 explicitly forbids for intervals/sessions, transplanted to animals. The two ADRs are mutually inconsistent: animals use a boolean column, intervals/sessions use flag rows, for the same conceptual operation. The relevant SPEC line (`DATA_ARCHITECTURE_v0.35.md:340`) — "Avoid canonical `included` booleans. Use flags and flag policies." — is general; it does not enumerate animals as an exception.

**Decision:**

**(A) Drop `is_excluded` and `exclusion_reason` from `AnimalsSchema`.** The animals table's columns now match the SPEC's enumerated 10-field shape exactly (`DATA_ARCHITECTURE_v0.35.md:193–206`).

**(B) `ingest_catalog` emits `entity_flags` rows for catalog-excluded animals** that are *also* enrolled in a group. Each row carries: `entity_kind='animal'`, `entity_id=<animal_id>`, `flag_type='exclude'`, `flag_subtype='catalog_exclusion'`, `severity='info'`, `active=True`, `reason=<from catalog>`, `flagged_by='argus.ingest.metadata'`. The `flag_id` is derived as in ADR-018's flags writer (sha1 of `entity_id__flag_subtype`), so re-running ingest is idempotent.

**(C) Animals listed only in `exclusions.animals` and *not* in any group continue to be filtered out** before reaching `animals.parquet` (e.g. `P1111` in clonidine_pilot — labelled "test/dummy animal in baseline folder; not a real subject"). These represent *"never enrolled"*, not *"enrolled but analytically excluded"*. Strict spec compliance would put them in `animals.parquet` with an exclusion flag too. Deferred for now: the existing test asserts the filtered-out behaviour; the catalog comment expresses the operational intent; widening this to flag-row coverage is a small follow-up step that does not block Phase 4 work and does not require Aaron's input.

**(D) The `flag_policy='default_view_v1'` resolver continues to expand to drop `flag_type='exclude'`** as already specified in `DATA_ARCHITECTURE_v0.35.md:600`. No policy change is needed; the new animal-exclusion flags resolve via the same rule as interval/session-exclusion flags.

**Alternatives considered:**

- **Keep ADR-012 as a deliberate exception.** Justification would be "animal exclusion is catalog-level static metadata, not analytical exclusion of trials." Rejected: the SPEC's general principle does not enumerate animals as an exception; the conceptual asymmetry ("interval exclusions = flags, animal exclusions = column") forces every consumer to branch by entity-kind for the same operation.
- **Migrate, but also retroactively flag `P1111`-style "never enrolled" animals.** Rejected as out of scope here: the existing `test_excluded_dummy_animal_absent` asserts the current filtered-out behaviour, and the catalog YAML comment treats P1111 as a non-subject. Reclassifying that boundary needs Aaron's input or a separate ADR — not bundled into a mechanical column-to-flag migration.

**Consequences:**

- `data/tables/animals.parquet` drops two columns (`is_excluded`, `exclusion_reason`) and matches the SPEC field list. Existing on-disk file is regenerated by re-running `ingest_catalog` on the two production catalogs.
- `data/tables/entity_flags.parquet` may now contain `entity_kind='animal'` rows. None are present after the 2026-05-07 retrofit because no real catalog enrolls + excludes the same animal — the only excluded animal (`P1111`) is the "never enrolled" case (C).
- Test `test_animals_have_is_excluded_column` is removed; `test_active_animals_not_excluded` is removed; `test_exclusion_flag_set_for_catalog_exclusions` is rewritten to assert the new entity_flags shape under the name `test_exclusion_emits_entity_flag_for_enrolled_excluded_animal`. New test `test_active_animals_have_no_exclusion_flag` confirms the absence of animal-exclusion rows for the clonidine pilot.
- Any future "I have data for this animal but I'm excluding it from analyses" case flows through the new path: animal in a group, animal also in `exclusions.animals`, fresh `entity_flag` row with `flag_subtype='catalog_exclusion'`. Aaron's open question Q4 (informal exclusions not encoded in catalogs) — once answered — flows directly through this path.

---

## ADR-023 — Rename flag policy `default_inferential_v1` → `default_view_v1`; resolves audit finding A1-F1

**Date:** 2026-05-08
**Status:** accepted

**Context:** The 2026-05-07 A1 audit (`ARGUS_Design_v0.35_MD/` internal-consistency spot-check) surfaced two contradictions inside the canonical design folder. **A1-F1:** `FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md:321` invokes `materialize_trials_view(task_schema, flag_policy='default_view_v1')`, but the policy registry in `DATA_ARCHITECTURE_v0.35.md:590` only defines `default_inferential_v1`; every other call site across the design folder also uses `default_inferential_v1`. Two names, one policy. Per ADR-020, internal contradictions inside the design folder are upstream questions for Aaron, not forks to resolve unilaterally; the question was raised in chat on 2026-05-07.

**Decision:** Rename uniformly. Aaron's chat answer (2026-05-07): the canonical name is `default_view_v1`; the `default_inferential_v1` spelling was an error introduced when the spec was drafted. The proposed policy *rules* (the action mapping in `DATA_ARCHITECTURE_v0.35.md §"flag_policies.parquet"` lines 596–604: `exclude → drop`, `artifact → drop for signals / retain for metadata`, `low_quality → warn|drop`, `manual_review_required → warn`, `provisional_annotation → drop for inferential workflows`) are unchanged. A literal text rename was applied on 2026-05-08 across:

- 5 canonical spec files (`IMPLEMENTATION_CONTRACT`, `ANALYSIS_OPERATIONS`, `MIGRATION_PLAN`, `DATA_ARCHITECTURE`, `FUNCTIONS_AND_OBJECTS_SPEC`) and the bundled `ARGUS_v0.35_DOCUMENTATION.md` mirror;
- 2 derivative docs (`ARGUS_v0.35_ROADMAP.md`, `ARGUS_v0.35_DECISIONS.md` — including the prescriptive references inside ADR-018 and ADR-021 that describe how the system currently resolves flags);
- 1 source-code docstring (`src/argus/errors.py`, `FlagPolicyMissingError` description).

`docs/ARGUS_v0.35_PROGRESS.md` historical journal entries (lines 514, 550, 620, 621, 655, 676, 685, 695) are append-only and were preserved verbatim, including their references to `default_inferential_v1` — they describe the system's state as it was on those dates, not as it is now.

**Alternatives considered:**

- **Add `default_view_v1` as a second, distinct policy alongside `default_inferential_v1`.** Rejected by Aaron in chat: the two names referenced one intended policy; the duplicate was a drafting error, not two separate workflows.
- **Leave the contradiction unresolved and pick one name silently in code.** Rejected by ADR-020: internal canonical contradictions are upstream questions for Aaron, not implementation choices.
- **Defer the rename until Phase 4(b) needs to write `flag_policies.parquet`.** Rejected: cheap to fix now (string substitution; no on-disk parquet exists yet), and Phase 4(b)'s `build_trials_view` resolver code will reference the canonical name — getting the name right first removes a follow-up rename pass.

**Consequences:**

- A1-F1 closes. The single canonical name is `default_view_v1`.
- No data migration: `data/tables/flag_policies.parquet` does not exist on disk yet (Phase 4(b) hasn't ingested it). When Phase 4(b) writes the table, `policy_id='default_view_v1'`.
- ADR-018 ("Phase 4 exclusions go through `entity_flags`") and ADR-021 ("animals→entity_flags") had prescriptive references to the old name; these were textually updated in place. Neither ADR is superseded — the *decision* in each is unchanged; only the symbol name is corrected.
- Phase 4(b)'s `build_trials_view(ds, task_schema, run)` and the B2 acceptance gate will call `ds.view('trials', flag_policy='default_view_v1')`.
- The 7 `default_inferential_v1` references that remain in `docs/ARGUS_v0.35_PROGRESS.md` are historical journal artefacts and are retained as-is. Future readers of those entries should read them as "this is what the policy was called at the time of writing."

---

## ADR-024 — `SnippetBatch` canonical shape: the 12-field "Updated" form (Shape B); resolves audit finding A1-F2

**Date:** 2026-05-08
**Status:** accepted

**Context:** The 2026-05-07 A1 audit found that `SnippetBatch` was defined three times in the canonical design folder, with two distinct shapes:

- **Shape A (7 fields, `@dataclass(frozen=True)`):** `data, entity_ids, stream_ids, time_axis_s, anchor_info, dropped, provenance`. Defined at `ARGUS_Design_v0.35_MD/ANALYSIS_OPERATIONS_v0.35.md:140` and `ARGUS_Design_v0.35_MD/FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md:144` (and mirrored twice in the bundled `ARGUS_v0.35_DOCUMENTATION.md`).
- **Shape B (12 fields, mutable `@dataclass`):** `data, valid_mask, entity_ids, stream_ids, session_ids, time_axis_s, anchor_times_s, anchor_event_ids, grid_id, projection_id, source_map, provenance`. Defined under the header "Updated `SnippetBatch`" at `ARGUS_Design_v0.35_MD/ANALYSIS_OPERATIONS_v0.35.md:692` (and mirrored once in `ARGUS_v0.35_DOCUMENTATION.md`).

The "Updated" header at line 692 implied — but did not state — that Shape B replaces Shape A. Per ADR-020, internal contradictions inside the canonical design folder are upstream questions for Aaron, not forks to resolve unilaterally; the question was raised in chat on 2026-05-07.

**Decision:** Shape B is canonical. Aaron's chat answer (2026-05-07): *"A1-F2 use the 11-field 'Updated' `SnippetBatch` (anchor stuff is important)."* (Note: Aaron called it "11-field" in chat; the actual count in the canonical text is 12. The substance — Shape B over Shape A — is unambiguous.) Aaron's "anchor stuff is important" rationale: Shape B exposes `anchor_times_s` and `anchor_event_ids` as first-class arrays alongside the data, instead of hiding them inside Shape A's opaque `anchor_info` DataFrame; it also adds `valid_mask` (per-cell validity), `session_ids` (so a row knows its session of origin without a join), `grid_id` + `projection_id` (so the snippet self-describes its sampling grid and any registered projection it was loaded under), and `source_map` (per-row+stream traceability to raw files and alignment transforms). Shape A's `dropped` DataFrame is gone in Shape B; drop reporting flows through `valid_mask` and the `provenance` dict instead.

**Canonical text reconciliation (applied 2026-05-08):**

- `ANALYSIS_OPERATIONS_v0.35.md:140` (top section, "### `SnippetBatch`"): replaced Shape A dataclass with Shape B; appended the source-map prose ("The source map must be able to answer: which raw behavior file…") to that section.
- `ANALYSIS_OPERATIONS_v0.35.md:692` (formerly "### Updated `SnippetBatch`"): the entire duplicate header + dataclass + source-map paragraph was deleted. The file now has one `SnippetBatch` definition.
- `FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md:144`: replaced Shape A dataclass with Shape B (no source-map prose added; that file is a quick-reference). The "Shape contract" block at line 158 still holds (`data.shape == (len(entity_ids), len(stream_ids), len(time_axis_s))` — true for both shapes).
- `ARGUS_v0.35_DOCUMENTATION.md` (bundled mirror): same three edits applied to lines 1888 / 2440 / 2915.
- `docs/ARGUS_v0.35_ROADMAP.md` line 76 (the `EpochData → SnippetBatch` row in the API mapping table): paraphrase replaced with a citation to `ANALYSIS_OPERATIONS_v0.35.md §"SnippetBatch"`. Drop the misleading `(frozen)` annotation (Shape B is mutable).
- `docs/ARGUS_v0.35_ROADMAP.md` line 338 (Phase 8 deliverable): "pending Aaron's resolution of A1-F2" caveat dropped; replaced with a citation to ADR-024 + the canonical section.

**Alternatives considered:**

- **Keep Shape A; treat Shape B as a forward-looking sketch.** Rejected by Aaron in chat: Shape A's `anchor_info` was deliberately replaced because anchor data needs to be addressable as arrays, not buried in an opaque DataFrame.
- **Keep both; pick at construction time per call site.** Rejected: two shapes for one type defeats the whole point of having a typed `SnippetBatch` — every consumer would need to branch on which version it received.
- **ADR-only; don't touch the canonical text.** Rejected on Navid's call (2026-05-08): the canonical contradiction would persist into Phase 8, and a Phase-8 implementer might re-discover the inconsistency at the worst time. Cleanup now costs ~6 edits; cleanup later is gated on remembering the issue exists.

**Consequences:**

- A1-F2 closes. `SnippetBatch` has one canonical shape: 12 fields, mutable, with `valid_mask` + `session_ids` + `anchor_times_s` + `anchor_event_ids` + `grid_id` + `projection_id` + `source_map`.
- Phase 8 (`Dataset.snippets`, `argus.loaders`) implements against Shape B; no further pause on A1-F2.
- No code changes today: `argus/loaders.py` and `argus/trace.py` are not yet implemented (Phase 8 deliverables). The migration `EpochData → SnippetBatch` per ROADMAP §5 line 76 will write directly to Shape B when implemented.
- The mutable `@dataclass` (vs Shape A's `frozen=True`) is intentional — `valid_mask` and `provenance` may be mutated by post-load steps such as projection materialization or alignment-quality flagging. Phase 8 implementations should rely on construction-time validation rather than dataclass freezing.
- Shape contract `data.shape == (len(entity_ids), len(stream_ids), len(time_axis_s))` from `FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md:158` continues to hold under Shape B; `valid_mask.shape` should equal `data.shape` (or be broadcast-compatible per the field comment).
- `dropped: pd.DataFrame` from Shape A has no Shape B equivalent. Dropped-row accounting in Phase 8 flows through `valid_mask` (per-cell) and `provenance['dropped']` (a record kept by the loader); a future ADR may formalize that contract.

---

## ADR-025 — `session_number_in_animal` counts distinct session dates within `primary_task_id`, not acquisition files

**Date:** 2026-05-11
**Status:** accepted

**Context:** `ARGUS_Design_v0.35_MD/DATA_ARCHITECTURE_v0.35.md:255` defines `sessions.session_number_in_animal` with the note "Within primary animal." The canonical text is silent on the counting rule when an animal has multiple acquisitions on the same calendar date. The current implementation at `src/argus/ingest/metadata.py:331` enumerates a flat list of `(date, recording_start_time)` acquisitions and assigns `session_number = enumerate(per_animal, start=1)`, so same-day doubles inflate the counter by one per extra file. This breaks the cross-animal day-N alignment property: if animal A has a hardware reset on its day-3 session and animal B does not, then on the same calendar day animal A is at `session_number_in_animal=4` while animal B is at `=3`. Aaron flagged this in chat on 2026-05-11: *"I am not a fan of incrementing the session number when there are multiple sessions in a day … there will be a mismatch that will be difficult for humans to keep track of."*

**Decision:** `session_number_in_animal` counts distinct `(primary_animal_id, date)` values for the animal's `primary_task_id`, ordered by date. Same-day acquisitions — whether merged into a single `sessions.parquet` row under ADR-026's catalog policy or kept as separate rows — share the same `session_number_in_animal`. Counting is scoped within `primary_task_id`: if an animal has matching-pennies sessions on days 1, 2, 3 and an open-field session on day 2, the MP session_numbers are 1, 2, 3 and the open-field row is numbered within its own task. This preserves the cross-animal alignment property and gives "what session is this animal on for task X" a stable, human-trackable answer.

**`session_id` collision policy.** Today `session_id = f"{animal}_S{n:03d}"` makes `session_id` and `session_number_in_animal` isomorphic. Under ADR-026's "keep separate" override, two rows can legitimately share a `session_number_in_animal` but `session_id` must stay unique (it is the primary key of `sessions.parquet`). Resolution: append a lower-case letter suffix **only on collision**. Single-acquisition days keep the clean form (`P3319_S003`); collision days get `P3319_S003a`, `P3319_S003b`, … ordered by `recording_start_time`. Alternatives — always-suffix (`P3319_S003a` even for single days) and time-keyed IDs (`P3319_2024_05_16_15_40_14`) — were rejected for churning every existing ID without a current call site that needs the uniformity.

**Alternatives considered:**

- **Count acquisition files (the current behaviour).** Rejected per Aaron's 2026-05-11 chat: cross-animal day-N alignment is the load-bearing property; counting files breaks it whenever any animal has a same-day double.
- **Count rows in `sessions.parquet` (post-merge).** Rejected because it leaks the merge/separate policy decision (ADR-026) into the numbering rule. Under this alternative, the same physical pair of acquisitions would get `session_number=3` if merged and `session_number=3, 4` if kept separate — the very inflation Aaron objected to.
- **Count globally across all tasks for the animal.** Rejected per Q-024-c: a matching-pennies analysis asking "what session is rat X on?" should see MP sessions counted, not MP+open-field+sleep. Counting within `primary_task_id` is what `mp_analysis` already implicitly assumes.
- **Defer the rule until ADR-026 lands.** Rejected: the numbering rule is logically independent of the merge/separate policy (it applies in both cases identically) and ADR-026 is blocked on Aaron's Q3 reply, while ADR-025 is fully unblocked.

**Consequences:**

- The implementation pass (separate per-step protocol block) rewrites `_assign_session_numbers` in `src/argus/ingest/metadata.py:331` to enumerate distinct `(animal_id, date)` values within `primary_task_id`, then expand to per-acquisition rows with a shared number and `session_id` suffix on collision.
- `_discover_sessions_from_files` (`src/argus/ingest/metadata.py:432`) has the same bug structurally — it counts via `animal_counter` over the sorted `(animal_id, date)` pairs but does not handle same-day doubles because its source (photometry-pattern catalogs) sets `recording_start_time=None`. The fix should land in the same pass.
- All existing `sessions.parquet` rows for animals with same-day doubles need re-ingestion. In the current corpus, P3319's `S003`/`S004` rows for 2024-05-16 will collapse: under ADR-026 = merge they become a single `P3319_S003`; under "keep separate" they become `P3319_S003a` and `P3319_S003b`. Either way, P3319's later sessions shift down by one (`S005→S004`, etc.). Other animals on the same catalog re-number too if they previously had inflated numbers — the audit happens as part of the implementation pass.
- The clonidine **argus-canonical session count** drops 31→30 when P3319's same-day double is merged; that is a baseline change requiring a journal entry per `.claude/rules/argus-migration.md`. **Correction (2026-06-11):** the original wording also said "B2's expected trial count … update[s] in lockstep" — that was wrong and was already corrected in ADR-026: B2 (and B1/B5) go through `mp_analysis.io.load_experiment`, which reads raw CSVs and is unaffected by argus's merge policy, so its `session_id.nunique()` stays 31. Only argus's `sessions.parquet` drops to 30.
- No supersession — `DATA_ARCHITECTURE_v0.35.md:255` is silent, not in conflict. ADR-025 fills the gap. A future canonical-spec revision could absorb the rule into the field-note column ("Within primary animal, counting distinct dates within `primary_task_id`"); until then, ADR-025 is the source of truth for the counting rule.
- The cross-animal day-N alignment property is now a testable invariant. The implementation pass adds a regression test: given two animals with the same active-date list and at least one having a same-day double, both animals' day-N sessions carry the same `session_number_in_animal`.

---

## ADR-026 — Catalog-driven `same_day_overrides:` policy for merge-vs-separate of same-day acquisitions; supersedes ADR-016

**Date:** 2026-05-11
**Status:** accepted

**Context:** Same-day double acquisitions have cycled through three policies during the migration: ADR-014 ("pick the earliest CSV"; superseded), ADR-016 ("split into distinct sessions"; superseded), and Aaron's 2026-05-07 chat answer to Q2 ("merge", which overruled ADR-016). On 2026-05-11 Aaron refined the chat answer: not all same-day doubles should merge. Two cases coexist in the data:

- **Hardware reset.** Equipment fails mid-session; the second CSV is the same matching-pennies session resumed. **Merge** is correct — the two files are one logical session in the experimental design.
- **Intentional multi-task on one day.** Matching pennies followed by open field, sleep recording, or another task. **Separate** is correct — these are distinct logical sessions that happen to share a calendar date.

Aaron's verbatim ask: *"I think the best is to have a user-selected binary policy: merge them, or keep them separate files."* No global rule can distinguish the two cases from filenames or timestamps alone (the time gap between a hardware reset and a deliberate cross-task transition is not reliably different), so the policy must be declared in the catalog at the per-pair grain.

**Decision:**

1. **Catalog schema extension** — behavioral catalog YAML gains two fields under a new `sessions:` block (or top-level, per the catalog convention chosen at implementation):

   ```yaml
   same_day_default: merge | separate     # catalog-wide default
   same_day_overrides:                     # explicit per-pair exceptions
     - animal_id: P3319
       date: 2024-05-16
       policy: merge
       reason: "hardware reset between trials 121 and 122"
   ```

   Catalogs that don't declare either field fall back to `same_day_default: separate` (Aaron, 2026-05-11: *"default is no merge"*). Both fields are optional; absence is not an error. The "no silent merge" default makes the safe behaviour automatic: a catalog that has same-day doubles but no override entry produces two `sessions.parquet` rows per pair (per the separate semantics in item 4) rather than collapsing them. Catalogs with known hardware-reset cases (e.g. clonidine / P3319 / 2024-05-16) carry an explicit `policy: merge` override.

2. **Resolution rule.** For each `(animal_id, date)` with multiple acquisitions: an override row in `same_day_overrides` wins; otherwise `same_day_default` applies; otherwise the project-wide fallback applies.

3. **Merge semantics (when policy resolves to `merge`).** Concatenate the two CSVs into a single `sessions.parquet` row. Trial renumbering is continuous: CSV A keeps `trial_number_in_session = 1..N`; CSV B becomes `N+1..N+M`. Time offset for CSV B's events is **wall-clock gap** (Aaron, 2026-05-11: *"Use (a) wall-clock gap"*): CSV B's `t=0` in session time equals `(CSV B's recording_start_time − CSV A's recording_start_time)` in seconds, derived from the file-stem timestamps per ADR-010. For P3319 / 2024-05-16 specifically, CSV B's `t=0` = `15:53:56 − 15:40:14` = 822 s. CSV B's per-event timestamps are then `t_offset + (event_time_in_csv_b)`. The merged row carries `recording_start_time = CSV A's start time`. `session_number_in_animal` is the date-counted value per ADR-025. Both CSV files appear in `session_source_files.parquet`; `source_record_map.parquet` carries one row per original CSV trial; `entity_relations.parquet` and `events.parquet` are derived from the merged trial list and the time-shifted CSV-B event stream. The 822-s gap in the session timeseries is intentional — downstream analyses can distinguish "next trial 13 min later" from "next trial 2 s later", and the gap is recoverable from `recording_start_time` + per-event timestamps.

4. **Separate semantics (when policy resolves to `separate`).** Emit two `sessions.parquet` rows. Both rows carry the same `session_number_in_animal` per ADR-025. `session_id` carries the alphabetic collision suffix per ADR-025 (`P3319_S003a`, `P3319_S003b`, ordered by `recording_start_time`). Each row has its own `session_source_files` entry and its own `source_record_map` partition. No trial renumbering; each CSV's `trial_number_in_session` remains `1..N` within its row.

5. **Supersession.** ADR-016 ("split into distinct sessions") is fully superseded. ADR-014 ("pick the earliest CSV") remained superseded by ADR-016 and stays superseded transitively. ADR-019 (`trial_number_in_session` derived from `child_of`, not CSV row attribution) is *consistent* with both branches of ADR-026 — under merge, the relation is over the merged trial list; under separate, over each session's own trial list.

**Alternatives considered:**

- **Always merge (Aaron's 2026-05-07 chat answer, taken literally).** Rejected by Aaron's 2026-05-11 refinement: would force the MP + open-field case to merge incorrectly.
- **Always keep separate (state of the codebase pre-ADR-026).** Rejected by Aaron's 2026-05-07 chat answer.
- **Auto-merge with a time-gap heuristic** (merge if `gap < 30 min`, else separate). Rejected: the gap distribution is not bimodal in the corpus; intentional task transitions can also be < 30 min apart. Heuristic merging is exactly the "silent merge" failure mode that motivated the user-declared policy.
- **Filename-pattern dispatch** (e.g. require `_session-2` in the filename to opt into separate). Rejected: it pushes the policy into the filesystem, which is harder to audit than a catalog YAML and forces lab data-collection conventions to change to match ARGUS's data layer.
- **Per-acquisition `policy:` column inside `same_day_overrides`** (allowed in (1) above): kept because some catalogs may have a mix of cases. Default-only with no per-pair override would force every catalog to pick one global behaviour.

**Aaron's chat answers (2026-05-11):**

- **Q1 — CSV B time offset under merge:** *"Use (a) wall-clock gap."* Encoded in Decision item (3).
- **Q3 — default direction:** *"default is no merge."* Encoded in Decision item (1). Catalogs default to `separate`; hardware-reset cases require an explicit `policy: merge` override.

Both placeholders that held ADR-026 in `proposed` status are now resolved. ADR-026 is `accepted` and unblocks the implementation pass.

**Consequences:**

- Catalog schema gains two optional fields; behavioural catalog loader and pandera schemas extend correspondingly. No on-disk migration is needed for catalogs that don't use the fields.
- The behavioural catalogs in the local sample need a same-day-doubles audit at ingest time; the audit produces the candidate override list. With only a sample of the corpus locally, this audit can only confirm overrides for known cases (P3319 / 2024-05-16); additional same-day-double cases get added as overrides when full data becomes available, with no retro-decision needed for already-ingested catalogs (re-running ingest under the new override is idempotent per ADR-019's reconciler).
- ADR-016 moves to `superseded` status with a back-reference to ADR-026.
- Implementation pass (separate per-step protocol block) lands the schema extension, the resolver, the merge logic (wall-clock-gap time offset), and the separate logic together. With Q1 and Q3 both answered, no part of the implementation is blocked.
- The **argus-canonical `sessions.parquet`** for the clonidine catalog drops from 31 rows to 30 when P3319's same-day double is merged. The Stage 0 regression baselines **B1 (ITI mediation)** and **B2 (trial-binned WSLS)** are *unaffected* because both go through `mp_analysis.io.load_experiment`, which reads raw CSVs directly without consulting argus's merge policy — `df["session_id"].nunique()` is computed from CSV filenames and remains 31 in mp_analysis-land. The mp_analysis ↔ argus session-count divergence is intentional and a structural property of the migration: argus's `sessions.parquet` is the canonical session model; mp_analysis's per-CSV session_id is a legacy artifact used only by the validated math layer. (Original ADR-026 text claimed B2 would update; that was incorrect and corrected on 2026-05-11 during Pass F execution.)
- A regression test asserts that a catalog declaring `policy: separate` for a same-day double produces two `sessions.parquet` rows sharing `session_number_in_animal` and with correctly-suffixed `session_id` values, validating the ADR-025/ADR-026 boundary.

---

## ADR-027 — Live `data/tables/` refresh under policy or schema flips: manual `rm` before re-ingest

**Date:** 2026-05-11
**Status:** accepted (interim; supersedable by a future `argus.ingest.refresh_canonical_tables(...)` helper)

**Context:** During Pass F of the ARGUS v0.35 migration we discovered that the current ingest model — append-with-dedup, keyed on the primary key of each canonical table (ADR-008) — does not gracefully handle changes that *rename or remove* canonical entities. Applying ADR-026's `policy: merge` to the clonidine catalog renames P3319's `S003a`/`S003b` rows to a single `S003`. Re-running `ingest_catalog` against the existing `data/tables/sessions.parquet` would *add* the new `S003` row alongside the still-present `S003a`/`S003b` rows (no PK collision; the old entries are stale-but-not-detected). The same applies to downstream tables (`intervals`, `events`, `entity_relations`, `source_record_map`).

**Decision:** Until a dedicated refresh function exists, **manual deletion of `data/tables/*.parquet` + `data/tables/dataset_manifest.json` is the documented procedure before re-ingesting under any policy change or schema-renaming change.** The deletion is safe because:

1. `data/tables/` is gitignored (these are generated artifacts; no work is lost).
2. The full ingest pipeline is deterministic and reproducible from the catalog YAML + raw data; rebuilding from scratch is the canonical operation.
3. The dedup-based append model (ADR-008) was designed for *additive* ingest (new catalogs, new sessions), not for *retroactive renames*.

**Alternatives considered:**

- **Auto-detect stale rows during ingest** and remove them. Rejected for now: the heuristic ("any row not produced by the current ingest run is stale") is fragile when multiple catalogs share `data/tables/` (a row produced by another catalog's prior run should not be treated as stale by this catalog's run).
- **Add a `--clean` flag to a future top-level ingest CLI.** Reasonable; deferred until the CLI exists.
- **Implement `argus.ingest.refresh_canonical_tables(root)` as a one-liner that re-runs all known catalogs after deleting the tables dir.** Reasonable; deferred until there's more than one user.

**Consequences:**

- The `argus-stop` workflow does not need to handle this — policy flips are a once-per-decision operation, not per-session.
- Documented in this ADR and in the Pass F journal entry (2026-05-11 in `docs/ARGUS_v0.35_PROGRESS.md`).
- If/when `argus.ingest.refresh_canonical_tables(...)` is implemented, this ADR is superseded by the ADR introducing it.

---

## ADR-028 — `condition` is a column on `sessions.parquet`

**Date:** 2026-05-13
**Status:** accepted

**Context:** The canonical spec ([`DATA_ARCHITECTURE_v0.35.md:247-260`](ARGUS_Design_v0.35_MD/DATA_ARCHITECTURE_v0.35.md#L247-L260)) lists `sessions.parquet`'s columns as `session_id`, `primary_animal_id`, `primary_task_id`, `date`, `session_number_in_animal`, `phase`, `experimenter`, `arena_id`, `notes`. The spec is silent on where each session's experimental-condition label (the catalog's `conditions.values` key — e.g. `none` vs `clon` for `clonidine_pilot`) lives on disk. But [`FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md:983`](ARGUS_Design_v0.35_MD/FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md#L983) lists `group_by_condition(ds, task, condition)` as a public function, presupposing the label exists at session granularity.

Until today the trials view derived `condition` from `interventions.parquet` ([`src/argus/views/trials.py:399-407`](../../src/argus/views/trials.py#L399-L407)) by taking each session's `agent` from a `groupby("session_id").first()`. This works for drug-day sessions but fails for sessions in a non-drug condition (e.g. `none` / `baseline` / `washout`), which correctly have **no** intervention row — interventions are positive facts, and "no drug" is the absence of one. Those sessions got `condition=NaN`, indistinguishable from sessions excluded from the catalog entirely.

The Phase 4 acceptance gate (B2 dry run, 2026-05-13) surfaced this: with 6018/7356 trial rows carrying `condition=NaN`, B2's `df["condition"].notna()` filter dropped 73% of the dataset — including every baseline trial.

**Decision:** Add a nullable `condition: str` column to `SessionsSchema`. Populated by `_build_sessions` during ingest from `catalog["conditions"]["values"][<cond>]["dates"]`, matching by `session.date`. `NULL` for sessions whose date is not listed under any condition (i.e., excluded). The trials view reads `condition` via the existing m:1 join on `session_id` and drops its interventions-based derivation.

This is a **spec-gap fill**, not a spec overrule: the canonical spec is silent on where condition lives, and the lab vocabulary that the catalog and `group_by_condition()` both speak makes condition a session-level property.

**Alternatives considered:**

- **Synthesize "none" interventions during ingest.** Rejected: an "intervention with no intervention" is a contradiction. It would pollute any genuine intervention query (e.g. "show me all drug-day sessions") with phantom non-drug rows whose `agent` value is by convention rather than by fact.
- **Have the trials view read the catalog YAML at view-build time as a fallback.** Rejected: violates hard rule #8 in `.claude/rules/argus-migration.md` ("YAML is for authoring, Parquet is for runtime"). After ingest, the catalog file is not re-consulted.
- **Use the existing `phase` column** (`acquisition`, `recording`, `post_drug`, `sleep`, etc.). Rejected: `phase` denotes temporal session phase, not treatment group. Overloading would collide with future per-session phase tagging and conflate two orthogonal axes.
- **Add a separate `session_conditions.parquet` lookup table** (one row per `(session_id, condition)`). Rejected: more invasive — a new canonical table for a one-to-one relationship belongs as a column on the existing table.
- **Defer to a Phase 5/6 cleanup pass** (the current state, documented in the in-code comment at `views/trials.py:399`). Rejected: Phase 4's gate cannot close without distinguishing baseline from excluded sessions, and the fix is a single nullable column.

**Consequences:**

- `SessionsSchema` ([`src/argus/schemas.py:174-200`](../../src/argus/schemas.py#L174-L200)) gains one field: `condition: Series[str] = pa.Field(nullable=True)`.
- `_build_sessions` ([`src/argus/ingest/metadata.py:287`](../../src/argus/ingest/metadata.py#L287)) and `_discover_sessions_from_files` ([`src/argus/ingest/metadata.py:469`](../../src/argus/ingest/metadata.py#L469)) both populate the column from the catalog's `conditions.values[*].dates` mapping.
- `_join_identity` in the trials view drops the `iv_per_session` derivation and reads `condition` directly from the `sessions` join. The `interventions.parquet` join in `_join_identity` is removed; downstream consumers that need intervention-level detail still read `interventions.parquet` directly.
- **Re-ingest required.** Per ADR-027, `data/tables/*.parquet` and `dataset_manifest.json` are deleted before re-running `ingest_catalog` against both catalogs (`clonidine_pilot`, `photometry_mp_pilot`). The trials view is re-materialized after.
- Tests in `tests/argus/test_ingest_metadata.py` and `tests/argus/views/test_trials_view.py` assert the new column round-trips and that `condition="none"` flows to baseline trials while excluded dates carry `NaN`. Cite this ADR and the spec lines per ADR-020's "tests must cite spec, not just implementation".
- Stage 0 regression baselines (B1-B5) are unaffected because they go through `mp_analysis.io.load_experiment`, which reads catalog conditions directly and never consulted `sessions.parquet`.
- This unblocks Phase 4 Pass 3 (closing B2 dry-run gaps A+B); the remaining B2-gate work is Pass 5 (`sampled_both_wells`, gap C) and Pass 6 (gap D triage / re-freeze decision).
- For experiments whose `condition` axis is not drug-vs-no-drug (lesion vs sham, opto vs sham, hallway A vs hallway B), the same column carries the same semantics: whatever label the catalog assigns under `conditions.values`. No special-casing in the ingest.
- Future canonical-spec revision could absorb the column into `DATA_ARCHITECTURE_v0.35.md:247-260`'s table; until that revision, ADR-028 is the source of truth.
- Multi-condition sessions (e.g. a session that's `interval_type='task_epoch'` partitioned into baseline + drug halves) are **out of scope** for this ADR; that case is handled at the trial / interval grain, not the session grain. Defer until concretely needed.

---

## ADR-029 — `well_off` event role in matching-pennies task schema; `sampled_both_wells` derives from it at view-build time

**Date:** 2026-05-13
**Status:** accepted

**Context:** The matching-pennies task schema ([`task_schemas/matching_pennies.yaml`](../../task_schemas/matching_pennies.yaml)) currently declares 5 canonical event roles: `nose_poke`, `cue`, `response`, `reward`, `lick`. The legacy `mp_analysis._compute_sampled_both_wells` ([`src/mp_analysis/io/_derived.py:77-150`](../../src/mp_analysis/io/_derived.py#L77-L150)) implements the Matlab `Trial.m::computeWSLS` multi-well detection logic by reading per-trial L/R well-exit timestamps from the raw CSV's `L_well_all_off_ts` / `R_well_all_off_ts` columns (multi-value, space-separated). For trial *k*: if any L well exit appeared in the pre-poke window (in trial *k*) OR the post-poke window (in trial *k−1*), AND any R well exit did the same, then `sampled_both_wells = 1`.

This scalar is required by the `NoMultWellResp` WSLS variant (Aaron's frozen default; see [`catalogs/clonidine_pilot.yaml`](../../catalogs/clonidine_pilot.yaml) `wsls_variant: NoMultWellResp`). Without it, `mp_analysis.metrics.win_stay` ([`src/mp_analysis/metrics.py:76-77`](../../src/mp_analysis/metrics.py#L76-L77)) silently degrades to the `all` variant: `if variant == "NoMultWellResp" and "sampled_both_wells" in df.columns:`. The B2 dry run on 2026-05-13 surfaced this as Gap C — the trials view emitted the wrong WSLS values without warning because the column wasn't present.

The legacy event types we already emit don't cover this case. `lick` events fire during reward consumption (after the well is entered and licked), which is physically distinct from a `well_off` event (the moment the rat's nose leaves the well housing photobeam). Repurposing licks as a multi-well proxy would be wrong.

**Decision:** Extend the matching-pennies task schema to declare a sixth canonical event role:

```yaml
well_off:
  event_type: well_off
  cardinality_per_trial: many
  reduction: count          # not used by view, but declared for completeness
  missing_policy: "null"
  anchor_name: null         # not surfaced as a column on trials view
```

`ingest_events` ([`src/argus/ingest/annotations.py:760-825`](../../src/argus/ingest/annotations.py#L760-L825)) parses raw CSV `L_well_all_off_ts` / `R_well_all_off_ts` (same multi-value space-separated format as `*_lick_ts`) and emits one `well_off` event per timestamp with `label="L"` or `label="R"`. Pre-session timestamps (negative `time_s` after the `trial_start_ts` zero-offset) are filtered, matching lick handling.

`build_trials_view` ([`src/argus/views/trials.py`](../../src/argus/views/trials.py)) gains a new `_compute_sampled_both_wells(out, events)` helper. For each session, walking trials in order (k=2..N within the session), it counts L and R `well_off` events in the union of (a) `time_s < nose_poke_time_s[k]` for events whose `child_of` trial is *k*, and (b) `time_s > nose_poke_time_s[k−1]` for events whose `child_of` trial is *k−1*. Sets `1.0` iff both an L and an R fall into that union; `0.0` otherwise; `NaN` for the first trial of each session. This mirrors the legacy logic row-for-row to preserve Matlab-validated math (hard rule #1).

`TrialsViewSchema` ([`src/argus/schemas.py`](../../src/argus/schemas.py)) gains a nullable `sampled_both_wells: Series[float]` with `isin=[0.0, 1.0]` (with NaN tolerated via `nullable=True`).

**Alternatives considered:**

- **Emit `well_on` instead of (or in addition to) `well_off`.** Rejected: the legacy formula uses `well_all_off_ts` exclusively, and the controlled-vocabulary principle says we add what we need, not what we might need. `well_on` can be added later if a downstream analysis requires it.
- **Compute `sampled_both_wells` from the raw CSV at view-build time.** Rejected: violates hard rule #4 in [`.claude/rules/argus-migration.md`](../../.claude/rules/argus-migration.md) — the trials view is downstream of canonical tables; CSV reads belong in ingest, not in the view builder. Architectural smell that would propagate.
- **Store `sampled_both_wells` as a per-trial column on `intervals.parquet`.** Rejected: `intervals` is for time spans (`[start_time_s, end_time_s)` rows with `interval_type`), not scalar features. Scalar per-entity features belong on `entity_features.parquet` (Phase 6). Putting them on intervals would conflate two concepts; we'd just have to migrate them out later.
- **Defer `sampled_both_wells` until Phase 6 (`entity_features` + `AnalysisRun`).** Rejected: B2's gate uses `NoMultWellResp` *now*, and silently emitting the wrong WSLS values from the trials view is exactly the failure mode the migration is meant to prevent. Deferring would mean Phase 4 closes with a known-wrong B2 reproduction.
- **Repurpose `lick` events as a multi-well proxy.** Rejected: licks fire during reward consumption, after the well is entered and the response committed. They are physically and temporally distinct from well exits and would not match Matlab numbers.

**Consequences:**

- `task_schemas/matching_pennies.yaml` gains one event-role block. Both production catalogs use `task: matching_pennies` so one schema update covers both.
- `ingest_events` gains a well_off emission block parallel to the existing lick block.
- `TrialsViewSchema` gains one nullable float column.
- `build_trials_view` gains one new helper (`_compute_sampled_both_wells`) plus a call site in the main pipeline.
- **Re-ingest required** per ADR-027 — `data/tables/*.parquet` and `data/views/*.parquet` deleted; full pipeline re-run. Backups at `data/tables_backup_2026-05-13_post-pass3/` and `data/views_backup_2026-05-13_post-pass3/`.
- New event_id rows in `events.parquet` (one per well exit per trial, expected ~5–10 per trial across both production catalogs, total order ≈70k new event rows).
- Tests added in `tests/argus/test_ingest_events.py` (well_off ingest correctness) and `tests/argus/views/test_trials_view.py` (sampled_both_wells column shape + parity smoke vs legacy `_compute_sampled_both_wells` on one shared session). SPEC citations point to this ADR and to `_derived.py:77-150` (the math being reproduced).
- Stage 0 regression baselines (B1-B5) unaffected — they go through `mp_analysis.io.load_experiment`, which reads CSVs directly and computes `sampled_both_wells` via the same legacy `_compute_sampled_both_wells`.
- Phase 4's B2 gate dry run is expected to close Gap C; Gap D (numeric drift from ADR-026 merge + corner-case counts) remains for Pass 6's triage. Gap A and Gap B closed by ADR-028.
- For other task families (open field, sleep, etc.), `well_off` is not declared in their task schemas and the trials-view code emits `sampled_both_wells = NaN` for trials whose task doesn't carry the role — same pattern as `iti_s` / `log_iti_s` under Pass 4's deferral.
- `last_well_checked` (the other derived column in `_derived.py` that depends on the same raw timestamps) is **not** ported in this ADR; it serves the `BasedOnOutOfTrialResp` WSLS variant which no current catalog declares. If a future catalog declares it, port `last_well_checked` then under a separate journal entry or ADR (whichever the cutoff rule allows at that point).

## ADR-030 — Phase 5 closes with a scoped partial-gate deferral; case 1 carried forward to Phase 6

**Date:** 2026-05-15
**Status:** accepted

**Honest framing up front (added 2026-05-15 after audit pushback):** Phase 5's acceptance gate as written in ROADMAP §5 Phase 5 line 270 names *two* flagship cases plus B2 parity. Of those, case 2 + B2 are met; case 1 is **not met** at Phase 5 close — it is a scoped deferral to Phase 6. "Phase 5 complete" in `PROGRESS.md` therefore means *"every Phase 5 deliverable shipped and the gate is one-of-two flagship cases met, with the unmet case explicitly carried forward by this ADR"*, **not** *"the gate as written is satisfied"*. The strict reading — that Phase 5 has not satisfied its original acceptance gate — is correct. This ADR documents the scoped deferral; it does not pretend the deferral is satisfaction.

**Context:** ROADMAP §5 Phase 5 line 270 names two flagship acceptance-gate cases that must work in "three lines or fewer of `argus` code":

1. *Third win-stay trial per block* — canonical natural form (`ANALYSIS_OPERATIONS_v0.35.md:238-243`): `ds.trials(task=...).where(win_stay=True).nth_within(parent='block', n=3, order_by='trial_number_in_block')`.
2. *20-trial buckets across sessions* — canonical natural form (`ANALYSIS_OPERATIONS_v0.35.md:251-254`).

Phase 5 ships `Selection.where`, `Selection.nth_within`, `Selection.bucket_consecutive`, `Dataset.trials`, and the trials view itself. Case 2 runs as a one-liner today; B2 reproduces through `ds.aggregate(...)` to 1e-6 tolerance. Case 1 cannot be expressed as a one-liner because `win_stay` is not a column on the materialised trials view — `Selection.where(win_stay=True)` raises `KeyError: column 'win_stay' not on 'trial' source table` at the source resolution. This was verified directly at Phase 5 close-out.

The missing piece is exactly Phase 6's named deliverable. ROADMAP §5 Phase 6 line 290: *"`compute_win_stay(ds, selection) → entity_features.parquet rows`. This proves the infrastructure end-to-end."* Once `entity_features.parquet` exists and `Selection.features("win_stay")` resolves (and `Selection.where` either consults the feature registry as fallback, or the feature is materialised onto the trials view at view-build time — that mechanism choice is a Phase 6 sub-decision), the canonical three-liner runs without any other Phase 5 surface change.

**Decision:** Accept Phase 5 acceptance-gate case 1 as a **scoped Phase-5→Phase-6 carry-forward**. Phase 5 closes with one of two flagship cases met. Case 1 lands on the natural API in Phase 6 alongside the first registered analysis function, and Phase 6's acceptance gate includes case-1 verification (the three-liner runs as written and returns the same trial set as the legacy `add_wsls + filter + groupby(block).nth(3)` path on `clonidine_pilot` data).

The structure of the deferral matches the Phase 4 → Pass 4 ITI carry-forward (a gate component whose resolution cleanly depends on the *next* phase's named deliverable). The pattern is legitimate project management; it does not erase the fact that the gate-as-written was not met at Phase 5 close.

**Alternatives considered:**

- **Jump-start Phase 6 inside Phase 5's close-out** to fully meet the gate — add `src/argus/features.py` + `entity_features.parquet` partition skeleton + `compute_win_stay` + a `Selection.where` feature-registry fallback (or a view-build-time `win_stay` derived column). Rejected (after a deliberate 2026-05-15 re-decision): opens Phase 6 work inside a Phase 5 close-out, accumulates half-done phases (`CLAUDE_RULES.md` "Don't accumulate half-done phases"), and the gate prose explicitly anticipates this carry-forward by naming `compute_win_stay` as the Phase 6 mechanism. The cost of the partial-gate honesty (this ADR + the journal framing) is preferred to the cost of cross-phase scope bleed.
- **Hold Phase 5 open until Phase 6 begins** — keep the phase checkbox unticked indefinitely. Rejected: every other Phase 5 deliverable is complete, tested, and frozen. The phase-boundary ritual (`PROGRESS.md` §"Phase boundary ritual") exists precisely so this kind of close-out happens at the natural seam, *provided* the deferral is documented and the unmet gate piece is sequenced.
- **Lower the acceptance-gate bar** — rewrite ROADMAP §5 line 270 to drop case 1. Rejected: the gate exists as written for a reason (it's Aaron's flagship readability test); rewriting it for convenience is the failure mode ADR-020 was opened to prevent.
- **Quietly call the gate "met" because case 2 + B2 are green** — Rejected. This is the framing this ADR exists to refuse. Honest partial-gate close-out > silent gate redefinition.

**Consequences:**

- Phase 5 closes with **case 2 + B2 met** and **case 1 explicitly deferred** to Phase 6's first sub-task.
- `PROGRESS.md`'s "Phase 5 complete" checkbox tick (which `/argus-phase-complete` writes) is understood to mean "Phase 5 deliverables shipped + scoped partial-gate close-out per ADR-030", not "Phase 5 acceptance gate as written is satisfied". The journal entry must use this framing; the RIGHT NOW box must name case-1 verification as the *Phase-6* acceptance check.
- Phase 6's RIGHT NOW box (post-`/argus-phase-complete`) names *all three* of: (a) `compute_win_stay → entity_features.parquet`, (b) the mechanism by which `Selection.where(win_stay=True)` resolves (registry fallback vs. view-build derived column — Phase 6 sub-decision), and (c) the canonical three-liner re-verification as a hard acceptance check.
- Phase 5 close-out code changes (audit-driven, separate from this carry-forward decision): `Dataset.table` SPEC signature, `relations.py` extraction, `aggregate(hierarchy=...)` honesty fix raising on unsupported chains, view-freshness flip at construction boundary, `view_build_id` in `Selection.audit()`, five new `DEFERRED.md` rows for `subset=` and four deferred relation kinds, plus seven typed-`NotImplementedError` stubs for `Dataset.features`/`snippets`/`segments`/`begin_run`/`build_feature_matrix`/`fit_model`/`fit_residual_model` (the Phase-5 full-method-list surface per ROADMAP line 248).
- Phase 6 close-out verification: the three-liner runs as written and returns the same trial set as the legacy `add_wsls + filter + groupby(block).nth(3)` path on `clonidine_pilot` data. If that verification fails, Phase 6 does not close.

---

## ADR-031 — Phase 7 behavior-feature naming policy: math-layer names win; spec rename / alias deferred to Horizon 2

**Date:** 2026-05-21
**Status:** accepted

**Context:** Porting the Phase 7 behavior metrics ([ROADMAP §5 line 314](migration_horizon1/ARGUS_v0.35_ROADMAP.md)) surfaces a systematic naming divergence between the `mp_analysis` math layer and the canonical spec in `ARGUS_Design_v0.35_MD/`. The lose_switch port (2026-05-20) hit the first instance; the session-grain bundle port (this session, 2026-05-21) makes the divergence five-fold. Recording the policy uniformly here, rather than as five repeating journal entries, prevents per-feature re-litigation and signals the future cleanup work as one bounded task instead of five scattered ones.

The divergences in scope:

| Math layer (`mp_analysis`) | Canonical spec (`ARGUS_Design_v0.35_MD/`) | Spec citation |
| --- | --- | --- |
| `lose_switch` | `lose_shift` | FUNCTIONS_AND_OBJECTS_SPEC line 731 (`required_features=["lose_shift", ...]`); 60+ occurrences |
| `session_prob_win_stay` | `p_win_stay` | CODE_EXAMPLES:503, 534, 561; ANALYSIS_OPERATIONS:547 |
| `session_prob_lose_switch` | `p_lose_shift` | ANALYSIS_OPERATIONS:547 |
| `session_entropy` | `response_entropy` | CODE_EXAMPLES:506 |
| `session_performance` | *(not mentioned)* | — (ROADMAP §5 line 314 only) |
| `session_prob_r` | *(not mentioned; `p_exploration` is a different concept)* | — |

The math layer is Matlab-validated and frozen under `argus-migration.md` hard rule #1. The spec names appear in `CODE_EXAMPLES_v0.35.md` and `ANALYSIS_OPERATIONS_v0.35.md` as illustrative feature lists (e.g. `ds.features(animals, ['p_win_stay', 'p_lose_shift', ...])`); no consumer in `src/argus/` or `tests/` references the spec names today. The `feature_registry.parquet` schema ([DATA_ARCHITECTURE:480-495](ARGUS_Design_v0.35_MD/DATA_ARCHITECTURE_v0.35.md)) has no aliasing mechanism — `feature_name` is the primary key and is the only handle for `Selection.features(...)` / `ds.features(...)`.

**Decision:** For the duration of Phase 7, **the `mp_analysis` math-layer name is the canonical `feature_name`** in `feature_registry.parquet` and `entity_features.parquet`. Each `FeatureRecord.description` carries a "Naming note" line that explicitly cites the spec divergence and points to this ADR.

Specifically:

- **(A)** Phase 7 registers six features under math-layer names: `lose_switch` (already registered 2026-05-20), `session_performance`, `session_entropy`, `session_prob_r`, `session_prob_win_stay`, `session_prob_lose_switch`.
- **(B)** Each `description` field on those `FeatureRecord` constants includes `"Canonical spec uses '<spec_name>' for this same quantity (see ADR-031)."` when a spec name exists, or `"No spec name; ROADMAP §5 line 314 names only the math-layer term (see ADR-031)."` when the spec is silent.
- **(C)** No feature-registry aliasing mechanism is introduced in Phase 7. The registry's PK remains `feature_name`; the eventual alias / rename mechanism lands when its first consumer arrives (`fit_lose_shift_residual` at [FUNCTIONS_AND_OBJECTS_SPEC line 731](ARGUS_Design_v0.35_MD/FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md) is the named trigger).
- **(D)** When the alias mechanism is built (Horizon 2 or later), a follow-up ADR will choose between three plausible paths: (i) spec patch to adopt math names uniformly, (ii) registry alias column (`feature_name_aliases: list[str]`) with resolution at lookup time, or (iii) view-build-time renames in `default_view_v1`. The choice is not made here; it requires the first concrete consumer.

**Alternatives considered:**

- **Adopt spec names and rename math.** Rejected: violates hard rule #1 (no math rewrites during migration), touches `metrics.py` / `iti_analysis/` / four test files / `add_session_metrics` callers / Matlab cross-validation reference CSVs. Risk of subtle drift on Matlab-validated math for a naming gain that costs more than it pays today.
- **Adopt spec names at the ARGUS layer (rename only inside `src/argus/features.py`).** Rejected: the `feature_name` is what `mp_analysis.metrics.session_performance` returns as a column; rebinding it at the ARGUS boundary means every test that asserts on `entity_features` rows has to remember the rename direction. Adds a second mental model with no offsetting benefit until a real spec-name consumer exists.
- **Open this as five journal entries.** Rejected: ADR-020's ADR-vs-journal cutoff puts uniform policies that govern future ports squarely in ADR territory. The audit lesson from ADR-020 was the opposite — ~9 of 26 ADRs were operational decisions that *should* have been journal entries; this is the reverse case (five operational decisions that *should* be one ADR). Recording the policy here gives `fit_lose_shift_residual`'s eventual port a single anchor to cite, instead of five scattered journal entries to grep for.
- **Build the alias mechanism now.** Rejected as ADR-020 subtract-pass: no consumer needs both names today. The mechanism design (alias column vs. view-build rename vs. spec patch) deserves its own ADR when a flagship caller exists.

**Consequences:**

- Phase 7's `entity_features.parquet` carries rows under `feature_name` ∈ {`lose_switch`, `session_performance`, `session_entropy`, `session_prob_r`, `session_prob_win_stay`, `session_prob_lose_switch`}.
- Any future spec-quote-grounded code that types `'p_win_stay'`, `'lose_shift'`, `'response_entropy'`, or `'p_lose_shift'` as a literal `feature_name` will fail at write/read time. That failure is wanted: it surfaces the deferred work, and ADR-031 is the anchor that explains the resolution.
- `fit_lose_shift_residual` and any spec-citing CODE_EXAMPLES need an alias or rename when ported. Trigger condition for the Horizon 2 alias ADR: first PR that lists a spec name in a `required_features=` list or `ds.features(...)` call.
- The `lose_switch` registration from 2026-05-20 (with its existing in-line naming note) is retroactively under this ADR's policy. Its description text already cites the divergence; no edit needed.
- This ADR does not override the spec — `ARGUS_Design_v0.35_MD/` still wins on canonical concept definitions per ADR-020. It scopes a deferred reconciliation on a *naming surface* with no consumers today.

---

## ADR-032 — `reinforcement_time_s` as a named column on the trials view; `iti_s` derived from it

**Date:** 2026-05-22
**Status:** accepted; supersedes the 2026-05-11 Q-iti-1 deferral journal entry.

**Context:** Phase 4 Pass 1 left `iti_s` / `log_iti_s` as NaN stubs in [`src/argus/views/trials.py:188-189`](../../src/argus/views/trials.py#L188) because the canonical-events ITI formula was an open question (Q-iti-1) — the legacy `mp_analysis._compute_iti` formula at [`src/mp_analysis/io/_derived.py:15-74`](../../src/mp_analysis/io/_derived.py#L15) references `house_light_on_ts`, a raw-CSV column that had no canonical event role until 2026-05-21's Pass 4 Stage A (which added it via ADR-aligned task-schema extension; see journal `2026-05-21 (round 2)`).

Aaron's 2026-05-21 reply on Q-iti-1 specified: (a) preserve the legacy ITI math bit-for-bit, (b) derive a `reinforcement_ts` column for the `max(house_light_on, L_reward, R_reward)` term that the formula needs as the previous-trial-end anchor. That reply was logged in the journal entry but not promoted to an ADR — Stage B (this commit) is where the durable schema change actually happens, so this is where the ADR belongs.

The canonical spec is silent on both the formula and on whether `reinforcement_time_s` should be a column. `DATA_ARCHITECTURE_v0.35.md:746-753` lists `iti_s` under *"Recommended delay fields"* (not exhaustive), and `IMPLEMENTATION_CONTRACT_v0.35.md:194-201` requires `iti_s` + `log_iti_s` as delay fields but doesn't specify their definition. The `TrialsViewSchema` docstring ([`src/argus/schemas.py:684-686`](../../src/argus/schemas.py#L684)) already documents the convention of augmenting the canonical minimum with downstream-useful columns (citing `log_iti_s`, `choice`, `trial_id` as existing examples).

**Decision:** Add a nullable `reinforcement_time_s: float (≥ 0)` column to `TrialsViewSchema` and compute it inside `build_trials_view`. Define `iti_s` in the trials view as `nose_poke_time_s[k] − reinforcement_time_s[k−1]` within session, with NaN on the first trial of each session and a `> 0` clamp. Define `log_iti_s = log10(iti_s)`.

Specifically:

- **(A)** `reinforcement_time_s[k] = max(safe(house_light_on_time_s[k]), safe(reward_time_s[k]))` per trial, where `safe(x) = x if (x is non-NaN and x != 0) else −∞`, and the output is `NaN` if the max is `−∞` (neither anchor fired on this trial). The legacy formula's `max(house_light_on, L_reward, R_reward)` collapses to `max(house_light_on, reward)` because the canonical events table emits a single `reward` event per trial with `label ∈ {'L', 'R'}` ([`src/argus/ingest/annotations.py:819-825`](../../src/argus/ingest/annotations.py#L819)). The two formulas are mathematically equivalent — exactly one of {L_reward, R_reward, house_light_on} fires per trial under the matching-pennies dichotomy (`reward + house_light_on = nose_poke` count, verified on the clonidine pilot at 3679 + 3677 = 7356 in the 2026-05-21 (round 2) journal).

- **(B)** `iti_s` is computed within `_compute_iti_columns` ([`src/argus/views/trials.py:744-779`](../../src/argus/views/trials.py#L744)) by shifting `reinforcement_time_s` by one trial within session. Mathematically identical to the legacy `mp_analysis._compute_iti` formula on real data; differs only in the edge case "previous trial had no reinforcement signal at all" (legacy: `+inf` survives the `> 0` clamp; this implementation: NaN). That edge case never occurs in real data thanks to the dichotomy in (A).

- **(C)** `log_iti_s = np.log10(iti_s)` elementwise. NaN propagates.

- **(D)** `reinforcement_time_s` is added to `_OUTPUT_COLUMNS` and `TrialsViewSchema` as a first-class canonical column — *not* a Phase 6 feature requiring registry + AnalysisRun overhead. Justification: it is a deterministic geometric derivation from canonical anchor columns with no parameters, no runtime choices, and no model. Modeling it as a Phase 6 feature would force a registry record, an `entity_features.parquet` write, and feature-version propagation through `view_build_id` for a quantity that is more naturally a sibling of `np_delay_time_s` / `reward_delay_time_s` (also derived geometric columns living directly on the trials view).

**Alternatives considered:**

- **Keep `reinforcement_time_s` as a local intermediate, surface only `iti_s` / `log_iti_s`.** Rejected after pushback: Aaron's 2026-05-21 reply explicitly called for a "named `reinforcement_ts` column"; the RIGHT NOW box (which Aaron read) named it as a column; the quantity has standalone scientific meaning ("when did this trial's outcome signal fire?") beyond its role in the ITI computation. The subtract-pass argument that the canonical spec is silent is correct but doesn't forbid the augmentation, and the `TrialsViewSchema` docstring already documents the augmentation pattern.
- **Model as a Phase 6 feature.** Rejected per (D) — too much machinery for a deterministic geometric derivation, and would force `view_build_id` recomputation on every feature-registry change rather than only on source-table changes.
- **Spec name `reinforcement_ts` (matching Aaron's journal wording verbatim) instead of `reinforcement_time_s`.** Rejected to match the `TrialsViewSchema` docstring's unit rule ([`src/argus/schemas.py:692-693`](../../src/argus/schemas.py#L692)): *"every `*_s` column is in seconds. If a source column is in milliseconds the builder divides AND renames."* All other time anchors on the view (`nose_poke_time_s`, `cue_time_s`, `reward_time_s`, `response_time_s`, `house_light_on_time_s`) use the `_time_s` suffix; consistency wins over the journal's `_ts` shorthand.
- **Per-trial bit-for-bit parity test against `mp_analysis._compute_iti` on real data.** Attempted, then dropped. Legacy `load_experiment` renumbers `trial_number` mid-pipeline after dropping `well_id`-empty trials ([`src/mp_analysis/io/_experiment.py:312-332`](../../src/mp_analysis/io/_experiment.py#L312)), so "trial 110" of a session refers to different raw-CSV rows in legacy vs argus. The formula is identical; the trial sets differ by design (argus keeps all canonical trials, filtering deferred to `flag_policy` per ADR-018). The synthetic-fixture test in `tests/argus/views/test_trials_view.py::test_iti_s_formula_synthetic` pins the formula bit-for-bit on hand-computed expected values; the real-data check is per-session median sanity (within 1 s tolerance vs legacy) plus per-row well-formedness (NaN structure, no non-positive values).

**Consequences:**

- `TrialsViewSchema` ([`src/argus/schemas.py:713-721`](../../src/argus/schemas.py#L713)) gains one field: `reinforcement_time_s: Series[float] = Field(nullable=True, ge=0.0)`.
- `_OUTPUT_COLUMNS` in [`src/argus/views/trials.py:88-90`](../../src/argus/views/trials.py#L88) inserts `reinforcement_time_s` between `session_elapsed_time_s` and `iti_s` (grouped with the time-anchor block).
- The Pass 4 NaN stub at [`src/argus/views/trials.py:188-189`](../../src/argus/views/trials.py#L188) is removed; the new helper `_compute_iti_columns` is called from `build_trials_view` immediately after `_compute_animal_counter`.
- The trials view persisted at `data/views/trials.parquet` is regenerated on next build; the schema-version string (`_TRIALS_VIEW_SCHEMA_VERSION = 'trials_view_v1'`) is **not bumped** because the change is additive (a new nullable column) and `pandera` validation with `lazy=True` would not previously have rejected presence of an unknown column — but every consumer reading the view via `Dataset.view('trials')` now expects the column at validation time. Tests that synthesize their own `trials.parquet` fixtures must include the new column (updated in this commit: `tests/argus/test_compute_win_stay.py::_make_synthetic_dataset`, `tests/argus/test_aggregate.py`).
- B1 + B5 regression baselines unchanged (verified 9/9 green) because they go through `mp_analysis.iti_analysis` directly, which uses the legacy `mp_analysis._compute_iti` on raw CSVs — not the trials view's `iti_s` column. The trials-view `iti_s` becomes the canonical source of truth for downstream Phase 7+ analyses; the legacy path stays alive until the B1/B5-through-ARGUS acceptance gate (currently the next Phase 7 step) re-routes them.
- This ADR supersedes the 2026-05-11 Q-iti-1 deferral journal entry. The journal entry is preserved as the record of the deliberation; this ADR is the canonical decision.
- For future tasks where the `nose_poke` / `reward` / `house_light_on` event roles don't all apply (e.g. a task without a house-light analogue), the formula degrades gracefully: missing anchor columns are treated as all-`-inf` via the `_safe_col` helper, so `reinforcement_time_s` falls back to whatever reinforcement anchors *do* exist. No special-casing in the helper.
- The Phase 7 ITI-binning work ([ROADMAP §5 line 316](migration_horizon1/ARGUS_v0.35_ROADMAP.md)) now has a canonical source for `iti_s` / `log_iti_s` and can proceed without ad-hoc per-callsite ITI recomputation.

---

## ADR-033 — Insert Phase 7.5 (mp_analysis surface consolidation + user-facing closeout) between Phase 7 and Phase 8

**Date:** 2026-05-25
**Status:** accepted; partially supersedes ADR-006's strict 10-phase plan (Phase 7's acceptance gate still closed 2026-05-25 on its own terms; 7.5 is an additive consolidation pass, not a rework of Phase 7).

**Context:** Phase 7 closed 2026-05-25 with B1/B2/B5 reproducing entirely through the ARGUS stack — 17/17 regression tests, 1679/1679 full suite, `validate_canonical_tables('data') ok=True`, 6,610 baked feature rows across 12 distinct behavior features. By the literal Phase 7 acceptance gate ([ROADMAP §5 line 322](migration_horizon1/ARGUS_v0.35_ROADMAP.md)), the gate is closed.

A pre-Phase-8 audit (see PROGRESS.md journal entry of the same date) surfaced that while the math layer, canonical tables, and provenance contract are complete, the user-facing surface has lagged. Concretely: no notebook under [`notebooks/`](../../notebooks/) uses `from argus import Dataset` (both clonidine_pilot.py and photometry_mp_pilot.py still import `mp_analysis.io.load_experiment`); [`context/behavioral/ANALYSIS_MENU.md`](../../context/behavioral/ANALYSIS_MENU.md) documents only the legacy `mp_analysis` calls; no user-facing "how to do a behavioral analysis through ARGUS" doc exists outside test files; the photometry-animal behavior features (P7757/P7761/P7763) are not materialized in production; and the duplicate user-facing surface (`mp_analysis.io.load_experiment` vs `Dataset("data").view('trials')`, etc.) has no documented consolidation policy. A scientist reading existing documentation on Monday morning will write `mp_analysis` code, never discover the ARGUS path, and silently bypass the canonical layer that Phase 7 built.

Opening Phase 8 (photometry — clocks, alignment, session store, ~4-5 weeks) on top of an unconsolidated behavior surface compounds the gap: Phase 8 will add a parallel photometry user surface alongside the existing `photometry_analysis` package, repeating the same duplication problem one phase later.

**Decision:** Insert **Phase 7.5 — "mp_analysis surface consolidation + user-facing closeout"** between Phase 7 and Phase 8. Four sub-tracks, each independently shippable, in this order:

- **7.5.A — Manual end-to-end usage (build a ARGUS notebook).** Create `notebooks/clonidine_pilot_argus.py` reproducing B1 (ITI mediation + pct_change + condition_iti_*) and B2 (trial-binned WSLS) entirely through `Dataset` / `Selection` / `Grouping` / registered `compute_*` functions. No `mp_analysis.io` import. Run interactively; eyeball numbers vs the legacy notebook. Acceptance: notebook runs clean from a fresh `Dataset("data")` start with results matching the legacy notebook within eyeball tolerance. Treat any ergonomic sharp edge surfaced here as a Phase-7.5 finding (journal it; may add a DEFERRED.md row with a trigger).

- **7.5.B — User-facing docs catch up.** Rewrite [`context/behavioral/ANALYSIS_MENU.md`](../../context/behavioral/ANALYSIS_MENU.md) so each menu item shows the canonical ARGUS pattern (legacy as fallback only). Write `docs/HOW_TO_ANALYZE_VIA_ARGUS.md` (≤ 1 page) with the 10-line worked B1 example. Update [`context/behavioral/FUNCTION_REGISTRY.md`](../../context/behavioral/FUNCTION_REGISTRY.md) to list the 12 registered `compute_*` functions as first-class. Update the `analyze-experiment` skill template to teach the ARGUS path. Banner-only on the legacy notebooks (per session decision) — do not migrate or delete them.

- **7.5.C — `mp_analysis` surface inventory + warning-only deprecation.** Produce a `docs/MP_ANALYSIS_CONSOLIDATION_INVENTORY.md` table listing every public `mp_analysis` name with tier ∈ {KEEP, DEPRECATE, REMOVE}, the ARGUS replacement if any, and the last known caller. Add `DeprecationWarning` on import of every DEPRECATE-tier name pointing at the ARGUS equivalent. **No actual deletions in 7.5** — deletion of any deprecated name waits until Phase 9 closes and [`tests/regression_v035/freeze_baseline.py`](../../tests/regression_v035/freeze_baseline.py) can be re-rooted onto ARGUS-only paths.

  **Tier definitions (hard rule for this phase):**
  - **KEEP — math leaves.** Modules and functions that registered `compute_*` functions delegate to: `mp_analysis.metrics.add_wsls`, `add_session_metrics`, `compute_trial_bin_means`, `compute_time_bin_means`; `mp_analysis.iti_analysis._binning` / `_regression` / `_comparison` (the whole submodule); `photometry_analysis.preprocessing` (entirely untouched in 7.5 — Phase 8/9 owns that surface). These are the regression contract's ground truth and remain protected by hard rule #1 (no math rewrites during the migration). They may optionally be moved under an `_math/` or `_internal/` namespace to signal "called by ARGUS, not by users" — but renames are deferred to Horizon 3 unless a concrete need surfaces in 7.5.A.
  - **DEPRECATE — user-facing wrappers ARGUS now duplicates.** Currently expected to include `mp_analysis.io.load_experiment`, `mp_analysis.catalog.load_catalog`, `mp_analysis.catalog.get_analysis_defaults`, `mp_analysis.quality.data_quality_report`, and possibly parts of `mp_analysis.viz` (subject to the 7.5.D viz decision). These keep working in 7.5; they emit a `DeprecationWarning` on import that names the ARGUS replacement and links to `HOW_TO_ANALYZE_VIA_ARGUS.md`. Deletion deferred to a post-Phase-9 follow-up (provisional name: Phase 9.5).
  - **REMOVE — truly duplicate, no remaining consumer.** Names that 7.5.C's audit confirms have zero callers outside `mp_analysis/` itself and zero parity-test dependency. May be deleted in 7.5 (the only deletion permitted), one journal entry per removal naming the last-known caller (`grep` evidence required).

  **Constraint:** [`tests/regression_v035/freeze_baseline.py`](../../tests/regression_v035/freeze_baseline.py) currently imports `mp_analysis.io.load_experiment` + `mp_analysis.metrics.add_wsls` directly to produce the Phase 0 baselines. Those imports are the ground truth of the regression contract; `load_experiment` cannot be deleted (or even moved) until B1/B2/B5 are re-frozen from ARGUS-only paths. That re-rooting is explicitly out of scope for 7.5 (deferred to a post-Phase-9 follow-up).

- **7.5.D — Operational cleanup.** (i) Fix [`.claude/hooks/validate-python.sh`](../../.claude/hooks/validate-python.sh) PATH bug (uses bare `python` but only `/opt/anaconda3/envs/argus/bin/python` is on the hook's PATH; every `.py` Edit reports "edit blocked" while the change persists). (ii) Bake behavior features for the 3 photometry animals (P7757/P7761/P7763) by registering one `AnalysisRun` invocation of the 12 Phase-7 functions on their sessions. Closes the 2026-05-25 journal footnote and means Phase 8 won't trip on a missing feature lookup. (iii) Decide viz strategy as a journal entry (~5 min): either keep `mp_analysis.viz.plot_*` as the canonical figure path (with documented `AggregatedMeasure.frame` → `plot_*` bridge), or introduce a thin ARGUS viz wrapper. Either is defensible; the choice locks the user-facing pattern for HOW_TO_ANALYZE_VIA_ARGUS.md.

**Alternatives considered:**

- **Skip 7.5; open Phase 8 directly.** Rejected. Carries the user-facing gap forward indefinitely. The user-facing surface debt compounds when Phase 8 adds a parallel photometry user-surface — same duplication problem, one phase later, harder to unwind.
- **Fold 7.5 into Phase 7 retroactively (re-open Phase 7).** Rejected. Phase 7's acceptance gate ([ROADMAP §5 line 322](migration_horizon1/ARGUS_v0.35_ROADMAP.md)) closed cleanly on its own terms; re-opening it muddies the journal's history of what closed when. ADR-006's phase-as-immutable-event convention is worth preserving.
- **Treat as a journal-only "Phase 7 closeout sprint" without an ADR.** Rejected per ADR-020's ADR-vs-journal cutoff: this is a structural plan change (inserting a phase, defining tier rules that govern future deletions, deferring `freeze_baseline.py` re-rooting to a named future phase). Those are durable concept changes that need a citable anchor.
- **Aggressive deletion in 7.5 (delete REMOVE-tier names; deprecate DEPRECATE-tier).** Rejected per user direction. Audit + warning-only in 7.5; deletions wait until every parity-test path has a ARGUS equivalent and every callsite is migrated.
- **Migrate the legacy notebooks outright (delete `notebooks/clonidine_pilot.py`).** Rejected per user direction. Banner + parallel notebook preserves the legacy reference for eyeball-comparison during 7.5.A's manual usage step and reduces blast radius if a sharp edge in ARGUS blocks reproducibility.

**Consequences:**

- Calendar: +3-4 focused days before Phase 8 begins (revised estimate per session conversation; Phase 8's ~4-5 week estimate is unchanged).
- [`docs/ARGUS_v0.35_PROGRESS.md`](migration_horizon1/ARGUS_v0.35_PROGRESS.md) RIGHT NOW box bumps from "Phase 8 — kickoff" back to "Phase 7.5 — sub-task 7.5.A.1" on this commit; high-level checklist gains a `- [ ] Phase 7.5` row between Phase 7 and Phase 8.
- [`docs/ARGUS_v0.35_ROADMAP.md`](migration_horizon1/ARGUS_v0.35_ROADMAP.md) §5 is NOT amended in this ADR — the ROADMAP is the strategic plan, and inserting a sub-phase mid-stream after ADR-006 was already a one-time deliberate choice. Subsequent phase-numbering questions (e.g. whether what's now "Phase 9" becomes "Phase 9" still, or "Phase 9.5" for the deferred deletion pass) are out of scope here; they get their own decision when the time comes.
- [`docs/dev/ARGUS_v0.35_DEFERRED.md`](ARGUS_v0.35_DEFERRED.md) gains zero rows from this ADR — every 7.5 deliverable is concrete work, not a deferral. Sharp edges surfaced by 7.5.A *may* generate DEFERRED rows if they turn out to be subtract-pass items.
- Phase 8 dependency stack (clocks, alignment, session store, snippets, projections) is unaffected. The photometry-animal behavior bake in 7.5.D pre-emptively closes one cross-phase footnote.
- Hard rule #1 (no math rewrites) remains in force throughout 7.5. The KEEP-tier math leaves are untouched. Anything in `mp_analysis` that 7.5.C tiers as KEEP can be `_math/`-prefixed if it disambiguates user-facing vs internal — but renames inside the math layer are subtract-passed unless 7.5.A surfaces a concrete need.
- The first registered `mp_analysis` deletion ever (whenever it lands, post-Phase-9) will cite this ADR for the tier rule that authorized it.
- This ADR does not override `ARGUS_Design_v0.35_MD/` — the canonical spec remains authoritative on concept definitions and function signatures.

### Addendum (2026-05-26) — Considered re-rooting `freeze_baseline.py` onto `Dataset.view`; reverted; legacy path preserved as legitimate test fixture

Round-3 close-out of this ADR said: *"`tests/regression_v035/freeze_baseline.py` currently imports `mp_analysis.io.load_experiment` + `mp_analysis.metrics.add_wsls` directly to produce the Phase 0 baselines. Those imports are the ground truth of the regression contract; `load_experiment` cannot be deleted until B1/B2/B5 are re-frozen from ARGUS-only paths. That re-rooting is explicitly out of scope for 7.5 (deferred to a post-Phase-9 follow-up)."*

Round-4a (2026-05-26 attempt) tried to **lift the freeze_baseline constraint forward** to 7.5.C-finish, following user direction: *"ARGUS is designed to sit between data and analysis. So analysis is only possible through getting data from ARGUS."* Under that framing, `freeze_baseline.py` looked like a bypass path (it produced the "ground truth" by directly reading raw CSVs).

Round-4b (2026-05-26 user correction) raised a sharper concern: **re-rooting `freeze_baseline.py` onto `ds.view` would weaken the regression-test verification chain.** Pre-revert, parity tests compared ARGUS-via-`ds.view`-plus-`compute_*` against a frozen baseline produced by *legacy-via-`load_experiment`*. Two different code paths cross-validating. Post-revert (had we kept round 4a), both sides would have shared `ds.view` as a common source — a bug in `ds.view` could mask itself by appearing identically in baseline and production, with no test surface able to catch it. The user's question: *"how we can make sure that ARGUS is working as it should and expected?"* — under round 4a, the answer for B1 became "we can't, because the reference itself comes from the code under test."

Round-4c (2026-05-26 revert): `freeze_baseline.py` restored to the legacy `load_experiment` path. The bypass IS preserved, but **only as a legitimate test fixture** — same exception class as the ~10 callers in `tests/mp_analysis/test_crossval_*.py`. The function's purpose is to produce an external reference; that purpose REQUIRES the reference to come from a different code path than what's being verified.

**What this means in plain language:** `freeze_baseline.py` is the ONLY remaining production-ish file that imports `load_experiment` outside the math-layer test suite. That is correct and intentional. It is test infrastructure producing an external anchor; bypassing ARGUS is the function's value, not a violation. The DeprecationWarning still fires when the script runs (uniform with all `load_experiment` callsites); that signal is for human readers, not a behavior change. New analysis code should still redirect to ARGUS; the script is not "new analysis code."

**What changed (kept):**

- Retirement banners on [`notebooks/clonidine_pilot.py`](../../notebooks/clonidine_pilot.py) and [`scripts/clonidine_pilot_analysis.py`](../../scripts/clonidine_pilot_analysis.py) — both still parse/run with DeprecationWarnings, both clearly marked RETIRED. These banners are independently correct because the notebook + script ARE user-facing production-ish artifacts that ARGUS duplicates.

**What changed (reverted):**

- `freeze_baseline.py` B1 + B5 runners back to `load_experiment` (round 4c). B2 stays on `ds.view` because B2 is explicitly testing whether `ds.view`-driven aggregation matches the legacy-path frozen baseline — keeping B2 on `ds.view` is the test design; in B1's case the goal is different (provide an externally-anchored reference).
- B1 + B5 baselines re-regenerated from the legacy path. Scientific values match the pre-round-4 originals (`n_trials: 9826`, `n_sessions: 38`, `auc_mean_pct_change: 22.91…`, mediation t-stats, B5 `max_abs_diff: 6.106e-16` all identical); parquet bytes differ from the pre-round-4 commit due to environment-version changes in pyarrow/numpy/scipy (not data changes). The `test_baselines.py` regression test compares table contents, not parquet bytes, so the test passes against either set.

**What did NOT change:**

- `mp_io.load_experiment` and `mp_io.load_session` are still callable and still exported by `mp_analysis`. The DEPRECATE-tier behavior (warning on call, no deletion) from round 3 stands. The deletion-timing constraint from `freeze_baseline.py` was briefly thought to be liftable (round 4a) but is **not lifted** — `freeze_baseline.py`'s use is preserved as a legitimate test fixture, same exception class as `tests/mp_analysis/test_crossval_*.py`.
- The original ADR-033 KEEP/DEPRECATE/REMOVE tier rule is unchanged. `load_experiment` remains DEPRECATE-tier.

**Refinement to the tier rule (clarification, not change):** The round-3 KEEP/DEPRECATE/REMOVE categories implicitly distinguished functions by *whether a ARGUS duplicate exists*. Round 4 surfaced a sharper distinction useful for future audits: **DEPRECATE-with-legitimate-test-fixture-use**. A function whose production callers should redirect to ARGUS but whose test-infrastructure use is by design (producing an external anchor against which ARGUS is verified, OR testing the legacy math layer against Matlab references). For these names, the DeprecationWarning emits to redirect new production callers while the test fixtures continue to call them. This is honest dual-status, not a contradiction.

**Updated deletion criteria for `load_experiment` / `load_session`:** All of (a) AND (b) AND (c) AND (d):

- (a) Every production user-facing code path reads through ARGUS (notebooks, scripts, analysis-side argus code). **Done** as of 2026-05-26 (round 4c).
- (b) `tests/mp_analysis/test_crossval_*` family is either migrated to use ARGUS (which changes the test's purpose from "legacy vs Matlab" to "ARGUS vs Matlab", a legitimate but different test) OR retired in favor of `tests/regression_v035/test_argus_parity.py`'s implicit Matlab parity. **Not done.** Phase 9 territory.
- (c) Every notebook/script in the repo is migrated or hard-retired. **Soft form done; hard form deferred.**
- (d) `tests/regression_v035/freeze_baseline.py` either (i) drops the ARGUS-vs-legacy anchor entirely (accepting that B5 + math-layer tests are sufficient), or (ii) has the legacy reference replaced by some other independent external anchor (e.g., pickled output from a known-good commit of the math layer). **Not done.** Out of scope for Phase 7.5; revisit when (b) lands.

Until (b), (c), AND (d) are all done, `load_experiment` stays callable with DeprecationWarning. Its persistence is not a Phase 7.5 gap; it's a documented end state of 7.5's bounded scope.

**This addendum does not amend ADR-034** (which scoped the viz layer separately). ADR-006 (the 10-phase plan) and ADR-007 (Phase 10 deferral) are likewise unchanged.

---

## ADR-034 — `argus.viz` ships the spec's two canonical plot functions only; no wrapper proliferation

**Date:** 2026-05-26
**Status:** accepted

**Context:** 7.5.B's HOW_TO + ANALYSIS_MENU and `notebooks/clonidine_pilot_argus.py` cell 5 left `TODO(7.5.D viz decision)` comments on every plot-producing item — the user-facing surface for behavioral figures was undecided. Three options were considered in the 7.5.D.iii decision conversation: (a) thin ARGUS wrapper per existing `mp_viz.plot_*` function, (b) keep `mp_analysis.viz` as canonical, document the bridge, (c) hybrid generic helper.

The first draft of this ADR landed on option (a) — `argus.viz.plot_trial_binned`, `argus.viz.plot_iti_full`, `argus.viz.plot_group_summary`, etc., one wrapper per existing `mp_viz` function. **That draft was wrong.** A pre-implementation read of the canonical `ARGUS_Design_v0.35_MD/` folder surfaced three load-bearing constraints the first draft missed:

1. **The spec already pins the canonical plotting surface to two functions** ([FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md:1044-1045](ARGUS_Design_v0.35_MD/FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md#L1044), in the "Aggregation, statistics, and modeling functions" section alongside `aggregate(...)` and `compare_groups(...)`):

   ```text
   - plot_group_snippets(batch, reducer, title=None, xlabel=None, ylabel=None)
   - plot_group_features(result, x, y, group=None)
   ```

   One per canonical data kind. `plot_group_features` consumes `AggregatedMeasure`-shaped scalar-per-entity output; `plot_group_snippets` consumes `SnippetBatch`-shaped entity×stream×time output. These are intentionally generic — they dispatch internally on shape rather than name.

2. **The spec mandates Grouping-shaped inputs across the surface** ([ANALYSIS_OPERATIONS_v0.35.md:138](ARGUS_Design_v0.35_MD/ANALYSIS_OPERATIONS_v0.35.md#L138)): *"All plotting and statistics helpers should accept `Grouping` rather than parallel arrays. Parallel arrays should be avoided because they separate data from labels, ordering, and provenance."* Reinforced at [INTENT_SCOPE_OVERVIEW_v0.35.md:55](ARGUS_Design_v0.35_MD/INTENT_SCOPE_OVERVIEW_v0.35.md#L55): *"the same object is interpreted by loaders, plotting, aggregation, and statistics functions."*

3. **The spec explicitly forbids wrapper proliferation**, three independent passages:
   - [MIGRATION_PLAN_v0.35.md:314](ARGUS_Design_v0.35_MD/MIGRATION_PLAN_v0.35.md#L314): *"Do not build before core works: ... every possible plotting wrapper."*
   - [TODO_v0.35.md:248](ARGUS_Design_v0.35_MD/TODO_v0.35.md#L248): *"rich plotting library"* sits in the lower-priority backlog.
   - [TODO_v0.35.md:270](ARGUS_Design_v0.35_MD/TODO_v0.35.md#L270): *"Write acceptance tests before adding convenience plotting."*

   The first ADR-034 draft (one ARGUS wrapper per `mp_viz.plot_*`) would have built exactly the forbidden surface.

**Decision:** Ship `argus.viz` per the spec's literal signatures, no expansions. The single 7.5.D.iii deliverable is `argus.viz.plot_group_features(result, x, y, group=None) -> matplotlib.figure.Figure`; `plot_group_snippets(batch, reducer, ...)` is reserved for Phase 8 alongside `SnippetBatch`. Domain-specific multi-panel figures (`plot_iti_full`, `plot_group_summary`, `plot_metric_grid`, `plot_session_overview`, the photometry waterfall) **stay in `mp_analysis.viz` and `photometry_analysis.viz`** — the "rich plotting library" the spec relegates to lower priority. Notebooks call them directly from those namespaces when needed; they are *not* wrapped into `argus`.

**Function-signature contract for `plot_group_features`:**

```python
def plot_group_features(
    result: "AggregatedMeasure | pd.DataFrame",
    x: str,
    y: str,
    group: str | None = None,
    *,
    yerr: str | None = None,
    title: str | None = None,
    xlabel: str | None = None,
    ylabel: str | None = None,
    color_map: dict[str, str] | None = None,
) -> matplotlib.figure.Figure:
    """Single-axes line/errorbar plot of an AggregatedMeasure.

    Per FUNCTIONS_AND_OBJECTS_SPEC §"Aggregation, statistics, and modeling
    functions" line 1045. The spec signature carries `(result, x, y, group)`;
    `yerr`, `title`, `xlabel`, `ylabel`, `color_map` are migration-defined
    keyword-only extensions to make the function self-contained at notebook
    sites (no axis-label boilerplate on the caller). One line per group value;
    Wong palette via `mp_analysis.viz.condition_color` (KEEP-tier delegation).
    """
```

Behavior:

- **Input shapes**: accepts `AggregatedMeasure` (calls `.to_dataframe(include_counts=True)` internally) OR a `pd.DataFrame` directly. Both are valid per the spec's `result` parameter — the spec does not restrict to a single concrete type.
- **`yerr` resolution**: if `yerr=None` and the frame has a `sem` column, use it (the canonical `AggregatedMeasure.to_dataframe` produces `sem`); else plain line. Explicit `yerr='<column>'` overrides.
- **`group=None`**: single line (no grouping); no legend.
- **Returns `matplotlib.figure.Figure`** — never calls `plt.show()`, matches `mp_viz` contract.
- **No SnippetBatch handling** — different data shape; that's `plot_group_snippets`' job (Phase 8).

**Alternatives considered:**

- **(First draft) `argus.viz.plot_trial_binned(measure)` + family of per-`mp_viz`-function wrappers.** Rejected after spec read: violates MIGRATION_PLAN:314 anti-pattern; ignores spec line 1045's canonical signature; creates `O(N)` wrapper surface where N = number of `mp_viz.plot_*` functions, vs the spec's intended `O(1)`.
- **No `argus.viz` namespace at all; keep `mp_viz` as the user-facing entrypoint and bridge with `measure.to_dataframe(...)`.** Rejected: the spec puts `plot_group_features` in the same surface as `aggregate(...)` (FUNCTIONS_AND_OBJECTS_SPEC line 1045), not in `mp_analysis.viz`. Skipping `argus.viz` is a documented spec deviation that needs its own ADR; no reason to incur that cost.
- **Build `plot_group_snippets` together with `plot_group_features` in 7.5.D.iii.** Rejected: `SnippetBatch` doesn't exist until Phase 8; no concrete caller exists; ADR-020 subtract-pass.
- **Wrap `mp_viz.plot_iti_full` and `plot_session_overview` as named ARGUS functions.** Rejected: these are multi-panel domain-specific figures; the spec's MIGRATION_PLAN:314 and TODO:248 explicitly classify them as "rich plotting library" lower-priority backlog, not core surface. They stay in `mp_analysis.viz` and notebooks call them directly. ANALYSIS_MENU items that use them keep "Legacy path: `mp_viz.plot_iti_full`" wording — which is *spec-correct*, not a gap.

**Consequences:**

- New module `src/argus/viz.py` with **one function only**: `plot_group_features`. ~50 lines including docstring.
- Export `plot_group_features` from `src/argus/__init__.py`.
- `notebooks/clonidine_pilot_argus.py` cell 5: inline matplotlib block replaced with `fig = argus.viz.plot_group_features(measure, x='trial_bin', y='mean', group='condition', xlabel=..., ylabel=..., title=...)`. The `TODO(7.5.D viz decision)` comment is removed.
- `docs/HOW_TO_ANALYZE_VIA_ARGUS.md` §2 + §3: bridge boilerplate replaced with the `argus.viz.plot_group_features(...)` one-liner; cite this ADR + FUNCTIONS_AND_OBJECTS_SPEC line 1045 for the canonical signature.
- `context/behavioral/ANALYSIS_MENU.md`: first menu item ("How does [metric] compare between conditions across trials?") updates its "ARGUS path:" to end with `argus.viz.plot_group_features(measure, x='trial_bin', y='mean', group='condition')`; **other items keep "Legacy path: `mp_viz.plot_*`" wording with a brief footnote citing this ADR — they are not wrapped, by design.**
- `mp_analysis.viz` remains KEEP-tier (the math+style leaf). Per-function DEPRECATE-tier judgments (does `mp_viz.plot_trial_binned` become deprecated once `plot_group_features` covers its use cases?) defer to 7.5.C inventory.
- Phase 8 will add `plot_group_snippets(batch, reducer, ...)` to `argus.viz` per the spec's other line (1044). Same KEEP-tier delegation pattern, this time against `photometry_analysis.viz`.
- This ADR **supersedes** the in-chat first draft of ADR-034 (which was never persisted to this file). It does not override the canonical spec — it adopts it verbatim.
- Hard rule #1 holds: no math rewrites. `plot_group_features` either does inline matplotlib with `mp_viz.condition_color` for the palette (the KEEP-tier delegation point), or delegates fully to an `mp_viz` rendering primitive where one fits.

## ADR-035 — Initial photometry analysis grids register at native 100 Hz, not the spec-example 50 Hz; grid time axis pins to the `extract_epochs` convention

**Date:** 2026-05-29
**Status:** accepted

**Context:** Phase 8's named-grid registry needs initial registered grids. ROADMAP §5 Phase 8 line 340 names them `reward_photometry_50hz_v1`, `cue_photometry_50hz_v1`, `tone_photometry_50hz_v1` — copied verbatim from the spec's *example* grid names ([DATA_ARCHITECTURE_v0.35.md:1108](ARGUS_Design_v0.35_MD/DATA_ARCHITECTURE_v0.35.md#L1108), explicitly under an "Examples:" heading). A pre-implementation investigation surfaced that 50 Hz is wrong for this lab's data, on three independent grounds:

1. **The pilot data is natively 100 Hz.** All four `photometry_mp_pilot` `.doric` files report `fs = 100.0` (`doric["metadata"]["fs"]`, read via `photometry_analysis.io.doric.load_doric`).
2. **The validated analysis is 100 Hz.** The B3 baseline froze a PETH of **1500 timepoints** over `peth_window = [-5, 10]` (15 s × 100 Hz). B3/B4 use `isosbestic_dff` preprocessing and **never resample**.
3. **Parity forbids 50 Hz.** The Phase 9 acceptance gate must reproduce B3/B4 through the ARGUS stack (hard rule #2). A 50 Hz grid yields 750 timepoints → a different table SHA256 → a broken frozen baseline. The spec is emphatic that any 100→50 Hz step is *downsampling*, which "must declare filtering or anti-aliasing policy … Quietly downsampling … is statistical vandalism with a progress bar" ([DATA_ARCHITECTURE_v0.35.md:1133](ARGUS_Design_v0.35_MD/DATA_ARCHITECTURE_v0.35.md#L1133)) — i.e. it requires a projection, which is the *next* Phase 8 step, not this one.

**Decision:** Register the three initial photometry grids at the **native 100 Hz** rate — `tone_photometry_100hz_v1`, `reward_photometry_100hz_v1`, `cue_photometry_100hz_v1` — each `grid_type='sampled_time_axis'`, `window=[-5, 10]`, `sample_rate_hz=100.0`, `n_samples=1500`, `approved=True`. At native rate a named grid coincides sample-for-sample with the stored stream, so `snippets(..., grid=...)` produces fixed-shape output by exact slicing with **no resampling** — fully spec-compliant (no invented resampling per [AI_DESIGN_CONTEXT_v0.35.md:212](ARGUS_Design_v0.35_MD/AI_DESIGN_CONTEXT_v0.35.md#L212)). The spec's 50 Hz names were illustrative; the canonical `analysis_grids` schema is rate-agnostic (`sample_rate_hz` is a field), so choosing 100 Hz adopts the spec, it does not override it. This reshapes the ROADMAP-named grid set, hence an ADR rather than a journal entry (per the "controlled vocabulary" trigger in `.claude/rules/argus-migration.md`).

**Sub-decision — the grid time axis pins to the `extract_epochs` convention, not the existing ad-hoc snippets path.** Two axis conventions exist in the codebase for a window `(t0, t1)` at rate `fs`:

- **`photometry_analysis.epochs.extract_epochs`** ([epochs.py:87-92](../../src/photometry_analysis/epochs.py#L87)): `n_pre = round(|t0|·fs)`, `n_post = round(t1·fs)`, `rel_time = arange(-n_pre, n_post)/fs` → **exclusive end**, `n = n_pre + n_post` (1500 for `[-5,10]@100`). This is the Matlab-validated math behind B3.
- **The Phase-8 round-5 ad-hoc `_ad_hoc_window_v1` snippets path** ([loaders.py:298-299](../../src/argus/loaders.py#L298)): `n = round((t1−t0)·fs) + 1`, `time_axis = t0 + arange(n)/fs` → **inclusive end** (1501 for `[-5,10]@100`).

These differ by one sample. The grid axis pins to **`extract_epochs`** because the named grid must be the parity-correct axis the Phase 9 gate reproduces; pinning it to the ad-hoc path would bake a silent off-by-one into every named-grid PETH and surface it only at the parity gate. **Consequence (intentional):** `snippets(grid=<native-rate grid>)` returns `n_pre+n_post` samples (exclusive end), which differs from `snippets(grid=None)` ad-hoc (inclusive end, `+1`). Named grids are now the validated convention; the ad-hoc path is an exploratory rough cut. The ad-hoc off-by-one is **not** silently changed here (out of scope; it is to be carried as a Phase-9 reconciliation item in PROGRESS.md's journal at session close, not fixed mid-step per hard rule #1's spirit).

**Consequences:**
- `snippets(..., grid=g)` raises `ProjectionRequiredError` when `g.sample_rate_hz != native_fs` — the spec-sanctioned refusal to silently resample (generalizes IMPLEMENTATION_CONTRACT_v0.35.md §"Grid and projection tests" test 5). For the lab's own 100 Hz grids on 100 Hz data, it never fires.
- The dF/F transform B3 applies is **not** part of this step. `snippets(grid='tone_photometry_100hz_v1')` returns **raw-signal** snippets at the grid axis; the `isosbestic_dff` projection that reproduces B3 is the immediate next Phase-8 step (projections), sequenced not deferred.
- `bin_edges` / `normalized_interval` grid-type *construction* and the `TimeGrid/BinGrid/NormalizedGrid` convenience subclasses are deferred (DEFERRED.md #23/#24); the schema's `grid_type` vocabulary still admits all three spec literals so no migration is needed when a consumer arrives.

## ADR-036 — Photometry dF/F is signal *conditioning* (a provenance-tracked derived stream), not a projection; the resampling-projection layer is deferred

**Date:** 2026-05-29
**Status:** accepted

**Context:** The Phase 8 projection step must produce dF/F PETHs (B3/B4 use `isosbestic_dff`). A pre-implementation spec-read surfaced a conflict + a gap:

- The canonical spec models **projections as resampling only** — `ProjectionSpec.method` ∈ {`linear_interpolation, nearest, bin_counts, bin_and_smooth, bandpower, spectrogram`} ([DATA_ARCHITECTURE_v0.35.md:1126](ARGUS_Design_v0.35_MD/DATA_ARCHITECTURE_v0.35.md#L1126)); the `PROJECTORS` registry is keyed `(modality, sampling_kind, grid_type)` and each projector "must record filtering, interpolation, binning, and missing-data policy" ([FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md:553-559](ARGUS_Design_v0.35_MD/FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md#L553)). Every worked example is a resampler (`photometry_linear_50hz_v1`, `spike_rate_50ms_gaussian_v1`, `lfp_theta_power_100ms_v1`).
- The canonical spec is **silent on photometry preprocessing** — grepping all of `ARGUS_Design_v0.35_MD/` for `isosbestic`/`dff`/`detrend`/`normalize` returns nothing relevant.
- The **ROADMAP conflicts** (§5 line 340, derivative): it names `photometry_isosbestic_dff_v1` projections that "call into preprocessing."
- `isosbestic_dff` is **session-level and multi-channel**: `photometry_analysis.preprocessing.preprocess(signal, control, time, fs, method='isosbestic_dff')` corrects each signal channel using the 425 nm control channel, then computes dF/F. The validated B3 path applies it via `Session.get_signals('isosbestic_dff')` — one `preprocess(...)` call per non-control channel — and *then* slices with `extract_epochs`, with no resampling.

**Decision:** dF/F is **signal conditioning**, not projection. Resolve the conflict in favor of the spec's separation of concerns:

1. **Conditioning produces a derived stream.** A run-recorded ARGUS step reads the raw signal + isosbestic control streams, calls `photometry_analysis.preprocessing.preprocess(..., method='isosbestic_dff')` (the Matlab-validated math — hard rule #1: called, never reimplemented), and writes each result as a **derived stream** `{channel}_dff` into the session store + a `streams.parquet` row. Provenance (source raw streams, preprocessing params, `run_id`) is recorded because a dF/F signal is a persisted derived value (hard rule #5).
2. **The projection layer stays pure resampling** — `ProjectionSpec.method` keeps the spec's resampling-only vocabulary. dF/F never enters it.
3. **The resampling-projection layer is DEFERRED** (DEFERRED.md #25). The pilot is single-rate native 100 Hz and B3/B4 do no resampling, so a derived dF/F stream at 100 Hz flows through the existing grid + `snippets(grid=)` exact-slice path (ADR-035) to reproduce B3/B4. `ProjectionSpec` / `register_projection` / `projection_cache` earn their keep only when grid rate ≠ stream rate (first cross-rate consumer: video pose @30 Hz, deliberate downsampling, or LFP bandpower).

**Rationale (module boundaries + system purpose):** Conditioning (raw→meaningful, same time base, multi-channel) and projection (resample, change time base, per-stream) are orthogonal operations. The dF/F math belongs to `photometry_analysis` (the validated leaf); ARGUS's role is to orchestrate it, record its provenance, and store the result canonically — i.e. "a derived stream produced by an AnalysisRun." Burying dF/F in a projector (the ROADMAP framing) would (a) push signal-conditioning math across the module boundary into ARGUS's resampling engine, (b) make a per-stream projector secretly consume a second (control) stream, and (c) leave "was it corrected, and how?" implicit per-read — the precise class of silently-wrong answer ARGUS exists to prevent.

**Consequences:**

- The **next step is the conditioning step** (`condition_photometry` / derived dF/F streams), not the projection step.
- **The Phase 8 acceptance gate's API shape changes** from the ROADMAP's `ds.snippets(rewarded, streams=['DA_L'], anchor='reward', grid='reward_photometry_50hz_v1', projection='photometry_isosbestic_dff_v1')` to `ds.snippets(rewarded, streams=['red_VS_dff'], anchor='reward', grid='reward_photometry_100hz_v1')` — same scientific result (reward-aligned dF/F PETH, full provenance), no projection arg at native rate. Refines ADR-035's gate-shape note.
- A **derived-stream concept** enters `streams.parquet` (new rows for `{channel}_dff`, same schema; the source-raw-streams + run linkage lives in the conditioning `AnalysisRun`'s parameters + the row's `notes`). A first-class `derived_from` column is deferred unless a consumer needs to query it.
- `photometry_zscore_v1` (ROADMAP 340's other named "projection") is likewise a conditioning method, same treatment — built only when a consumer needs z-scored streams.

**Relates:** Refines ADR-035 (gate shape). Resolves the spec-vs-ROADMAP conflict at ROADMAP §5 line 340 — the named `*_dff` "projections" are reinterpreted as conditioning-derived streams.

## ADR-037 — `clock_sources.parquet` schema is the **union** of the spec's two conflicting definitions (`source_file_id` + `nominal_rate_hz` added, `clock_name` retained)

**Date:** 2026-05-30
**Status:** accepted

**Context:** A Phase-8 audit found that the canonical spec defines `clock_sources.parquet` **twice, with conflicting columns**:

- Early definition — [DATA_ARCHITECTURE_v0.35.md §"clock_sources.parquet" lines 290-299](ARGUS_Design_v0.35_MD/DATA_ARCHITECTURE_v0.35.md#L290): `clock_id, session_id, clock_name, clock_type, native_units, notes`. Carries `clock_name`; **no** `source_file_id` / `nominal_rate_hz`. `clock_type` vocab: `task, photometry, video, ephys`.
- "v0.35 additions" definition — [DATA_ARCHITECTURE_v0.35.md §"Required clock tables" lines 1059-1069](ARGUS_Design_v0.35_MD/DATA_ARCHITECTURE_v0.35.md#L1059): `clock_id, session_id, source_file_id, clock_type, native_units, nominal_rate_hz, notes`. Carries `source_file_id` + `nominal_rate_hz`; **no** `clock_name`. `clock_type` vocab: `behavior_rig, photometry_acq, video_frame, ephys_acq`.

The originally-shipped `ClockSourcesSchema` followed the **early** shape only (citing lines 290-299), so it lacked `source_file_id` and `nominal_rate_hz`. But the **sibling** clock table `clock_transforms` was shipped from the *additions* section ([lines 1071-1085](ARGUS_Design_v0.35_MD/DATA_ARCHITECTURE_v0.35.md#L1071)). Following two different spec sections for the two halves of the same clock subsystem is internally inconsistent, and dropping `source_file_id` weakens lineage: the additions section deliberately added it as the clock → raw-file link.

**Decision:** Adopt the **union** of both definitions — every column from either section is present (`clock_id, session_id, clock_name, source_file_id, clock_type, native_units, nominal_rate_hz, notes`). This satisfies *both* canonical readings simultaneously (the same resolution ADR used for `trace_sample`'s return dict — union of two non-contradictory canonical lists). `clock_type` stays open-vocabulary, so the early vocab (`task`/`photometry`) the ingest already emits is unaffected.

- `source_file_id` (nullable, FK → `raw_files.raw_file_id`) is populated at ingest: the photometry clock → the Doric `raw_file_id`; the task clock → the behavioral-CSV `raw_file_id`.
- `nominal_rate_hz` (nullable) is the photometry sampling rate; NULL for the event-timestamped task clock.

**Rationale:** (a) Consistency — both clock tables now derive from the authoritative additions section. (b) Lineage — `source_file_id` makes a clock directly traceable to its raw file instead of only indirectly via `session_source_files`; it also gives `trace_sample`'s clock resolution a principled, multi-modal-ready key (resolve a stream's source clock by matching raw file) instead of the current `clock_type=='photometry'` heuristic. (c) Cost is two nullable columns; `strict=False` already tolerated extras, so existing readers are unaffected.

**Consequences:**

- `ClockSourcesSchema` ([src/argus/schemas.py](../../src/argus/schemas.py)) gains `source_file_id: str|null` + `nominal_rate_hz: float|null`; `_CLOCK_SOURCES_COLS` and `_build_clock_sources_rows` ([src/argus/ingest/clock_alignment.py](../../src/argus/ingest/clock_alignment.py)) populate them.
- `trace_sample`'s clock resolution is **not** rewired now (the `clock_type=='photometry'` heuristic still works for the single-photometry-clock pilot); `source_file_id` is now available for a robust resolution when multi-source clock merging lands (DEFERRED #18).
- No data migration needed — the Phase-8 clock tables are ingest-on-demand and not yet materialized on disk.

**Relates:** Same union-resolution principle as `trace_sample` (2026-05-30). Independent of the projection deferrals (ADR-036 / DEFERRED #25).

## ADR-038 — Phase-8 canonical outputs are reproducible-on-demand, not committed artifacts; materializing a working `data/` root is an operational step

**Date:** 2026-05-30
**Status:** accepted

**Context:** The Phase-8 closeout audit found that ROADMAP §5 Phase 8 (lines 331-335) lists `data/tables/clock_sources.parquet`, `clock_transforms.parquet`, `session_alignment.parquet`, `streams.parquet`, `analysis_grids.parquet` and a `data/session_store/{animal_id}/{session_id}.h5` layout among the deliverables — but **none are materialized** in the real `data/` root (`ls data/tables` shows no Phase-8 table; `data/session_store/` does not exist). Every Phase-8 table is generated on-demand in a temp root by the tests and by the acceptance gate (`tests/regression_v035/test_phase8_acceptance_gate.py`), which runs the full chain `ingest_clock_alignment(ds=) → ingest_streams → ingest_photometry → condition_photometry → register_default_grids` against a fresh tmp root. The audit demanded a clear decision: must these outputs live in the committed/real `data/` root for Phase 8 to be "complete"?

**Decision:** The Phase-8 deliverable is the **reproducible ingest + conditioning pipeline** that *produces* those tables and streams — not committed parquet/HDF5 artifacts. **On-demand generation is the canonical model.**

1. `data/` is gitignored (CLAUDE.md: "Data: CSV/HDF5 files in `data/` (gitignored)"), so materialized Phase-8 tables and session-store `.h5` files are never durable committed artifacts regardless.
2. **"YAML is authoring, Parquet is runtime"** (CLAUDE_RULES hard rule #8): the Phase-8 tables are deterministically rebuildable by re-running ingest against the catalog + raw files. A change to the catalog re-runs ingest and writes a fresh partition.
3. The **acceptance gate** is the proof of correctness: it builds clock/stream/grid tables + dF/F derived streams + the session store and exercises `snippets`/`trace_sample` end-to-end on real `photometry_mp_pilot` data. A green gate demonstrates the pipeline materializes correct outputs on demand.

**Consequences:**

- To use ARGUS photometry analysis interactively (`Dataset('data')` in a notebook) or to run **Phase 9's** real-data B3/B4 parity, someone must run the ingest+conditioning chain **once** to populate a working root. That one-time materialization is an **operational step — the first move of Phase 9** — not a Phase-8 code blocker.
- If a persistent materialized `data/` root is adopted: (a) extend `validate_canonical_tables` to cover the Phase-8 tables (**DEFERRED #28**), and (b) add `data/session_store/` to `.gitignore` (currently only `data/tables/` is ignored).
- Phase 8 is declared complete on the strength of the **gate + the reproducible pipeline**, with the Phase-8 tables intentionally **absent from the committed tree**.

**Relates:** Applies hard rule #8 (YAML authoring / Parquet runtime). Triggers DEFERRED #28 (validator coverage). Independent of ADR-035/036/037 (those govern *how* the outputs are computed; this governs *where they live*).

## ADR-039 — `session_alignment` persists the affine `scale`; `Dataset.snippets` composes the full native→session clock transform when slicing (Phase-9 B3 parity fix)

**Date:** 2026-06-01
**Status:** accepted

**Context:** The first Phase-9 photometry-parity case (`test_B3_peth_via_argus_snippets_matches_frozen_baseline`, [tests/regression_v035/test_argus_parity.py](../../tests/regression_v035/test_argus_parity.py)) does **not** reproduce the frozen B3 tone-aligned `green_dff` PETH (max|Δmean| ≈ 0.54 at the 1e-6 target). A diagnostic (2026-06-01 journal) isolated the cause precisely:

- The ARGUS `green_dff` session signal is **bit-for-bit identical** to `photometry_analysis.Session.get_signals('isosbestic_dff')['green']` (`max|Δ| = 0` over 275 320 samples), the 249-trial set matches per session, and the grid axis equals B3's `time_s`. Every layer except the clock is correct.
- The entire divergence is the **event/anchor time base**. For both P7763 sessions the photometry anchor is a *perfect affine* function of the ARGUS `cue` time (residual std **0.0000 s**): `phot_tone_on_s = 1.00061·argus_cue + offset`, with a **shared 0.06 % rate factor** and a **per-session offset** (S001 ≈ 5.116 s, S002 ≈ 3.400 s).
- `ingest_clock_alignment` already computes this affine via `compute_time_mapping` — **the same function `photometry_analysis.io.session.load_session` uses** ([alignment.py:101](../../src/photometry_analysis/io/alignment.py#L101), `phot = scale·beh_s + offset`). So the alignment **math is shared and correct**. The bug is purely ARGUS plumbing:
  1. The persisted `_SESSION_ALIGNMENT_COLS` schema keeps **`offset_s` only — the `scale` is dropped** (even though `transform_model = "affine drift"`).
  2. `Dataset.snippets` ([loaders.py:384](../../src/argus/loaders.py#L384)) composes **neither** term — it slices at `round((anchor_t − t0_stream)·fs)` using the **device-local** `t0_stream` against a session-time `anchor_t`, and reads `session_alignment` only for the `status` policy check ([loaders.py:281](../../src/argus/loaders.py#L281)).

This contradicts the canonical contract: [DATA_ARCHITECTURE_v0.35.md:15](ARGUS_Design_v0.35_MD/DATA_ARCHITECTURE_v0.35.md#L15) ("**all aligned streams, events, intervals, and snippets refer to a validated session clock**"), [:1052](ARGUS_Design_v0.35_MD/DATA_ARCHITECTURE_v0.35.md#L1052) (photometry session-time = device time **plus alignment transform**), [:1079](ARGUS_Design_v0.35_MD/DATA_ARCHITECTURE_v0.35.md#L1079) (transforms may be affine) — and ARGUS's own [photometry.py:31](../../src/argus/ingest/photometry.py#L31), which states the stream `t0` is device-local **by design** and "the clock-transform conversion lands when `Dataset.snippets` … composes the session_alignment offset." That composition was never implemented. The 0.06 % rate over a ~750 s session is ~46 samples of drift, so the `scale` cannot be dropped — offset-only correction would still break parity.

**Decision:** Persist the affine `scale` and have the loader compose the **full** native→session transform when slicing (load-time composition, per ARGUS's device-local-storage design). No math-layer change — `compute_time_mapping` is shared with the validated `load_session` path and stays untouched (hard rule #1).

1. **`session_alignment.parquet` / `SessionAlignmentSchema` gain a `scale` column** (float, nullable; `1.0` denotes a pure-offset transform; `status='failed'` rows carry `scale=NaN` alongside the existing `offset_s=0.0`). The companion `clock_transforms` detailed contract is unaffected for now (its richer model is deferred).
2. **Canonical transform parameterization (session→device):** `device_time_s = scale · session_time_s + offset_s`, and a stream sample index is `i = round((device_time_s − t0_stream) · fs)`, where `session_time_s` is an entity's canonical `time_s` (the events' clock) and `t0_stream` is the stored device-local stream origin. `offset_s` is therefore re-parameterized to **session seconds**: `ingest_clock_alignment` folds the events' `trial_start_ts` origin into the raw `compute_time_mapping` fit — `offset_s := scale·(t0_beh_ms/1000) + offset_raw` — so a downstream consumer needs only `(scale, offset_s)`, never the behavioral `t0`. (Re-parameterizing `offset_s` is safe: no current consumer reads it for slicing — `snippets` ignored it entirely.)
3. **`Dataset.snippets` composes the transform** for both the named-grid and `_ad_hoc_window_v1` slice paths.

**Rationale:** (a) Restores the single-validated-session-clock invariant (DATA_ARCH:15) for the photometry loaders. (b) Keeps the validated alignment math in one place (`compute_time_mapping`), shared with `load_session`, so ARGUS and the frozen baselines cannot drift apart. (c) Load-time composition matches ARGUS's deliberate device-local stream storage (photometry.py:31) and treats the stored transform as the runtime contract, rather than re-baking session time into every stream at ingest. (d) The fix is high-value beyond B3: the same missing composition affects the Phase-8 reward PETH and every real photometry snippet — they passed only because nothing checked them against a validated reference.

**Consequences:**

- Schema change to a canonical table (`session_alignment` + its pandera schema) and a behavior change to a public loader (`Dataset.snippets`). No on-disk migration — the Phase-8 tables are ingest-on-demand (ADR-038), so the new column appears on the next ingest.
- `ingest_clock_alignment` must (a) carry `scale` through `_session_alignment_row` and `_SESSION_ALIGNMENT_COLS`, and (b) compute `offset_s` in the session-second parameterization above.
- `Dataset.snippets` slice math changes; **all** snippet consumers shift, including the Phase-8 acceptance gate (re-run required — it asserts shape + `valid_mask.mean() > 0.5` + `trace_sample`, which remain true, but `valid_mask` coverage may move by a few samples).
- **Verification = the B3 parity test flips from `xfail` to a hard pass at `atol = 1e-6`** (same tolerance the behavioral B1/B2 reproduce at, justified because the `green_dff` signal is bit-identical). If it does not reach 1e-6, the residual is a new, smaller finding to chase — not a reason to loosen the tolerance.

**Relates:** Resolves the load-bearing form of carried open-Q #3 (alignment residual — broader than the single ~170 s session; both P7763 sessions are affinely offset). Extends ADR-035 (grid-axis parity is necessary but not sufficient without anchor-time parity) and builds on the clock subsystem shaped by ADR-037. The `cue = tone_on_ts` anchor mapping it depends on is a code fact ([annotations.py:797](../../src/argus/ingest/annotations.py#L797)), not an ADR.

## ADR-040 — Open **Phase 9.5 (Horizon-1 completion)**: build the missing *through-ARGUS analysis surface* for MP + photometry, and reshape the bypass-surface enforcement

**Date:** 2026-06-02
**Status:** accepted

**Context:** A strict readiness audit (2026-06-02, docs/ARGUS_v0.35_AUDIT.md §H; two adversarially-verified multi-agent passes + a live dogfood + full suite 1,948 green) found that the ARGUS **engine** is Phase-0–9 complete and spec-conformant, but the project's real bar — *"matching pennies + fiber-photometry fully analyzable **through** ARGUS"* (`MIGRATION_PLAN` exit criteria, `TODO` acceptance criteria) — is **not met**. Behavioral scalar analyses round-trip through ARGUS, but: (1) **no public reader exists for non-scalar artifacts** (the ITI condition-grain binned/regression tables go to `data/draft_artifacts/` via `save_table` with no read-back, forcing the ITI 4-panel onto the legacy `mp_iti.run_iti_analysis` path); (2) the **photometry analysis surface is largely unbuilt** — `aggregate_trace` (SPEC:1042) and `plot_group_snippets` (SPEC:1045, **committed to Phase 8 by ADR-034**) and `compare_groups` (SPEC:1043) were never implemented, there is no ARGUS photometry QC accessor, the cross-modal join still uses `merge_on='trial_number'` (forbidden by hard rule #3), and the validated `ds.snippets` path appears only in tests — every photometry skill/notebook bypasses ARGUS. These are in-scope for the two delivered modalities (not Horizon 2/3), and three are committed-but-undelivered, not legitimate deferrals.

**Decision:**
1. **Open Phase 9.5 — Horizon-1 completion**, scoped by docs/ARGUS_v0.35_PHASE_9.5_PLAN.md (steps S1–S13). It delivers: a stop-gap draft-artifact reader (`Dataset.read_draft_artifact`); `aggregate_trace`, `plot_group_snippets`, a photometry QC accessor, and a `relate`/`trial_id`-based cross-modal join (all *wrapping* the frozen `photometry_analysis` math); a scientist ARGUS photometry notebook + skill + HOW_TO; the ITI 4-panel routed from `ds.view`; plus the lab-rollout gates (data-path fix, typed `FlagPolicyError`, CI) and minor spec-alignment fixes.
2. **The "Horizon 1 complete" claim is amended.** Horizon-1 exit is no longer Phase 9 alone; it is **Phases 0–9 + Phase 9.5**. Phase 10 (modeling + artifacts) remains deferred per ADR-007. (This refines, it does not reverse, ADR-006/ADR-007.)
3. **The non-scalar artifact reader (`Dataset.read_draft_artifact`) is an explicit stop-gap**, NOT the Phase-10 `analysis_artifacts.parquet` API (`artifact`/`artifacts`/`lineage`/`write_artifact`), which stays deferred. The stop-gap reads existing `save_table`/`MANIFEST.json` outputs only.
4. **Cleanup = bypass-surface elimination, never deletion.** The legacy I/O functions ARGUS replaces (`mp_analysis.io.load_experiment`, `mp_analysis.quality.data_quality_report`, `photometry_analysis.io.load_experiment`/`load_session`, `PhotometrySession.get_signals`, `extract_epochs`) stay **test-callable** (they are frozen B3/B4/B5 + Matlab-crossval anchors; verified 23 regression tests stay green with deprecations in place). They are neutralized by: deprecation parity (add `photometry_analysis._deprecated`), an extended `argus-forbidden-patterns.sh` (add a `.claude/skills/` branch + block the replaced loaders in `notebooks/`+`skills/`, with a `# argus-bypass-ok:` exemption for the sanctioned eyeball cell `clonidine_pilot_argus.py:548`), and rewritten SKILL templates. `photometry_analysis.quality_report`, `extract_all`, and `mp_analysis.io.load_session` are **kept** (no ARGUS equivalent yet / ARGUS-ingest primitives).

**Rationale:** (a) The promise to the supervisor is the two delivered modalities working *through* ARGUS, not just an engine that *could*; the audit shows the engine is the hard part and is done, and the remaining work *wraps existing validated math* (bounded, no new algorithms, no math-layer changes — hard rule #1 intact). (b) Deletion would destroy the cross-validation that proves ARGUS correct, so quarantine + structural enforcement is the right tool for "stop the system bypassing ARGUS." (c) Implementing `aggregate_trace` resolves PROGRESS open-question #6 (the `aggregate(SnippetBatch)` caveat) and satisfies the literal Phase-9 deliverable ("re-run B3/B4 through `ds.snippets` + `ds.aggregate`").

**Consequences:**

- New public surface: `Dataset.read_draft_artifact`, `aggregate_trace`, `argus.viz.plot_group_snippets`, a photometry QC accessor, a `relate`-based cross-modal path. Each ships with tests citing the SPEC line; none touches the frozen math.
- New docs: `docs/ARGUS_v0.35_PHASE_9.5_PLAN.md` (the step plan), `docs/HOW_TO_ANALYZE_PHOTOMETRY_VIA_ARGUS.md`, `docs/PHOTOMETRY_ANALYSIS_CONSOLIDATION_INVENTORY.md`; a new ARGUS photometry notebook; rewritten analysis skills; a `.github/workflows/test.yml`.
- `session_alignment`/schemas unchanged; no on-disk migration. The cross-modal step (S7) may add `entity_relations` rows linking photometry-event entities to behavioral trials by `trial_id` (ingest-time, additive).
- Acceptance gate in the plan; on pass, tag `phase-9.5-complete` (local) and declare *"Horizon-1 core (Phases 0–9) + Phase 9.5 complete; Phase 10 deferred per ADR-007."*

**Relates:** Refines ADR-006 (phase structure) and ADR-007 (Phase-10 deferral — unchanged). Implements ADR-034's committed-but-undelivered `plot_group_snippets`. Resolves PROGRESS open-question #6. The draft-artifact reader is the in-scope slice of the Phase-10 artifact layer; the full `analysis_artifacts.parquet` API stays deferred.

## ADR-041 — `build_dataset` operational entrypoint + schema-driven dtype conformance: make the canonical dataset reproducible from catalogs + raw inputs

**Date:** 2026-06-02
**Status:** accepted

**Context:** Phase-9.5 step S11 (add CI) surfaced that **the canonical dataset was not reproducible**. `data/tables/` + `data/views/` are gitignored (correctly — they are derived/disposable, `DATA_ARCHITECTURE_v0.35.md` principle #9), but they had been built **once, ad hoc**, and existed only on Navid's machine: there was no single command to rebuild them, and a fresh checkout failed 13/23 regression tests with `FileNotFoundError: data/tables`. The canonical spec defines a per-modality, run-scoped ingest surface (`FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md:1064-1067`) and **reserves** the name `IngestRegistry` (line 846) but defines **no** top-level build orchestrator; it does, however, prescribe the pipeline **order** (`DATA_ARCHITECTURE_v0.35.md:52-62`), model `ingest_runs` as "one row per import/build action" (line 971), and set the Stage-A acceptance gate: *"trial view rebuilds deterministically from intervals/events/features"* (`MIGRATION_PLAN_v0.35.md:383`). Attempting a from-scratch build also exposed a **latent bug**: empty canonical tables were written with `object` dtype where the schema requires e.g. `Series[bool]` (`entity_flags.active`), so `rebuild_view('trials')` failed schema validation — the Stage-A gate was silently unmet. Root cause: each of the ~15 canonical-table writers hand-rolls dtype coercion and **skips it for empty frames** ([flags.py:235](../../src/argus/ingest/flags.py#L235), [metadata.py:263](../../src/argus/ingest/metadata.py#L263) and peers). Empty strict-typed tables (an experiment with no exclusion flags, no blocks, …) are a normal, recurring state as the lab adds experiments.

**Decision:**

1. **Add `build_dataset(root, catalogs=None, *, task_schema_dir, project_root, clean=True, run=None)`** in `src/argus/ingest/pipeline.py` (exported from `argus.ingest`) + a thin `scripts/build_dataset.py` CLI. It **sequences the existing, validated `ingest_*` functions in the spec-prescribed order**, rebuilding `tables/` + `views/` from the authored catalogs + committed raw inputs + session store. It is **operational tooling, not a new canonical concept**: it reimplements no ingest math (hard rule #1), adds no table or schema, and **deliberately does not claim the reserved `IngestRegistry` name**. It records **one `ingest_runs` row per orchestrated step** ("one row per build action"; `ingest_raw_files` self-logs and is not double-recorded), and runs `validate_canonical_tables(raise_on_error=True)` at the end so the build self-certifies.
2. **`clean=True` clears only the derived layer** (`tables/` + `views/`); it never touches `raw/` or the session store. A from-scratch rebuild into a cleared derived layer is the spec's "tables are derived/rebuildable" model and is what the Stage-A gate requires (this is not in tension with the append-only rule, which governs live canonical tables).
3. **Boundary:** session-store *extraction* (`extract_all` from raw `.doric`/video) stays a separate one-time upstream step needing the heavy raw; `build_dataset` *consumes* the session store. The ARGUS photometry ingest reads the raw `.doric`, so sessions whose `.doric` is uncommitted (e.g. the 861 MB P7763 "Medium" session) are simply absent from the build — the regression fixture for B3/B4 now **skips** rather than fails when that session's `green_dff` can't be built.
4. **Fix the dtype bug at the right layer: schema-driven conformance.** Add `empty_table(name)` and `conform_to_schema(df, name)` to `schemas.py`, deriving dtypes from the pandera `DataFrameModel` (single source of truth), and route **all ~15 canonical-table writers** through `conform_to_schema` before `to_parquet`. Empty (and populated) tables now conform **by construction**, for every table, so this class of bug cannot recur. Conformance only coerces dtypes that data already validates against when non-empty → no value changes → all five Stage-0 parity baselines stay green (regression **23/23** with the change in the full working tree).

**Rationale:** (a) Reproducibility is a stated spec property (`ingest_runs` build-actions, deterministic view rebuild, `dataset_manifest` hashes) that was merely never wired into a runnable command; `build_dataset` makes it executable without inventing a concept. (b) Wrapping the existing functions (not rewriting them) keeps hard rule #1 intact and preserves the frozen parity anchors. (c) The schema-driven fix addresses the *class* of bug (empty tables silently violating their schema), not just the one column that bit — which is what "rebuilds deterministically for any catalog" requires. (d) Not claiming `IngestRegistry` keeps the reserved seat open for the spec's future, avoiding a fork.

**Consequences:**

- New public surface: `argus.ingest.build_dataset`, `argus.ingest.discover_catalogs`, `argus.schemas.empty_table`, `argus.schemas.conform_to_schema`; new `scripts/build_dataset.py`. New tests: `tests/argus/test_build_dataset.py` (full build + per-step `ingest_runs` + deterministic-rebuild gate + clean scope) and `tests/argus/test_schema_conformance.py`.
- **End-to-end verified:** a fresh clone (committed inputs only) → `build_dataset` → `pytest tests/regression_v035/` = **20 passed, 3 skipped, 0 failed** (the 3 skips are the photometry-parity tests that need the uncommitted 861 MB Medium `.doric`). Working tree stays **23/23**.
- Schemas/tables unchanged on disk; no migration. The all-writer conformance is dtype-only and value-preserving.
- **Unblocks S11 (CI):** CI can now `build_dataset` from the committed inputs, then run the regression gate meaningfully.
- **Found-bug recorded** (hard rule #1): the `entity_flags.active` empty→`object` dtype bug is journaled in `PROGRESS.md` (2026-06-02); the fix lands here, inside this contracted task, not as a silent mid-step patch.

**Relates:** Serves ADR-040 / Phase-9.5 step S11 (CI). Realizes `MIGRATION_PLAN` Stage-A's deterministic-rebuild gate and `DATA_ARCHITECTURE`'s recommended pipeline order. Does **not** implement the reserved `IngestRegistry` (FUNCTIONS_AND_OBJECTS_SPEC:846) — that stays reserved. Independent of the math layer (no `mp_analysis`/`photometry_analysis` changes).

## ADR-042 — Configurable data root (`ARGUS_DATA_ROOT`): decouple *where data lives* from *where the repo lives*

**Date:** 2026-06-02
**Status:** accepted

**Context:** Planning the lab's permanent data store (and an eventual cloud move) surfaced that the dataset root was **hardcoded to the repo** — `Dataset("data")`, `PROJECT_ROOT / "data"` in notebooks/scripts. That couples data location to the checkout, so pointing the system at a shared store / synced folder / mounted bucket would mean editing code everywhere. The data-management design (`docs/DATA_MANAGEMENT.md`) separates **recipe** (git: code + catalogs), **raw bytes** (store), and **derived** (rebuilt + distributed via the store); for that to work the *root must be configurable*. The spec defines the opener as `Dataset(root)` / `open_dataset(root)` (`FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md:952-953`) with an **explicit** root and is **silent** on environment/config resolution.

**Decision:**

1. **Add `argus.config.resolve_data_root(explicit=None, *, project_root=None)`** (exported from `argus`) with precedence **explicit › `$ARGUS_DATA_ROOT` (shell) › a project `.env` file (`ARGUS_DATA_ROOT=…`, anchored at the nearest `pyproject.toml`) › `<project_root or cwd>/data`** (`~` expanded). Add the controlled env name `ARGUS_DATA_ROOT_ENV = "ARGUS_DATA_ROOT"`. The `.env` is the *fixed, in-project* place to set the root once per machine (gitignored, machine-specific); a committed **`.env.example`** is the template.
2. **Widen the entry points to default via the resolver:** `Dataset(root=None)` and `build_dataset(root=None)` resolve the root when none is given; `scripts/build_dataset.py`'s `--root` default and the canonical `notebooks/clonidine_pilot_argus.py` `DATA_ROOT` go through it. An explicit root still behaves exactly as the spec specifies (it wins outright).
3. **Catalogs stay repo-relative** — they are authored *recipe*, versioned with code, not data bytes; the resolver governs the *data* root only.
4. **`open_dataset`/`close_dataset` (spec'd at lines 953-954, currently unimplemented) are NOT added here** — thin wrappers; deferred to `docs/dev/ARGUS_v0.35_DEFERRED.md` with trigger "a consumer needs the free-function opener / lifecycle hook."

**Rationale:** one environment variable now redirects the entire stack (`Dataset`, `build_dataset`, the script, the canonical notebook) at a synced store or a mounted bucket — making the eventual cloud migration a **config change, not a code change**. Widening `Dataset(root)` to optional is backward-compatible and spec-faithful (explicit root unchanged; env/default is additive, like `build_dataset`/CI). Combined with the canonical **layout** and the **`raw_files` content hashes**, the data root is the only thing that moves when the store moves.

**Consequences:**

- New public surface: `argus.resolve_data_root`, `argus.ARGUS_DATA_ROOT_ENV`; `Dataset.__init__` and `build_dataset` gain an optional/`None` root. New test `tests/argus/test_config.py` (precedence + `Dataset()` via env). `docs/DATA_MANAGEMENT.md` documents the knob.
- **Parity preserved:** every existing call site passes an explicit root (regression suite, tmp-root tests), so behaviour is unchanged — `pytest tests/regression_v035/` stays green.
- No on-disk change; no migration. Setting `ARGUS_DATA_ROOT=/path/to/store` (or a mounted bucket) is the entire "move the data" operation for code purposes.

**Relates:** Foundation for the data-store / cloud migration described in `docs/DATA_MANAGEMENT.md`; pairs with ADR-041 (`build_dataset`). Widens the spec opener `Dataset(root)` (backward-compatible); leaves `open_dataset`/`close_dataset` reserved-and-deferred. Independent of the math layer.

## ADR-043 — Raw (and all data) resolves under the **data root**, not the repo; `project_root` is recipe + git only

**Date:** 2026-06-02
**Status:** accepted

**Context:** ADR-042 made the *derived* layer's location configurable (`ARGUS_DATA_ROOT`), but **raw was still resolved relative to `project_root`** (the repo): the ingest functions joined catalog `source_path`/`sessions_path`/`path` and `raw_files.original_path` onto `project_root`, and stored `original_path` project-root-relative (`data/raw/…`). So a lab data store / cloud bucket could hold the derived tables but **not the raw** — the store couldn't actually be the home for data. The spec File layout (`DATA_ARCHITECTURE_v0.35.md` lines 836-883) puts *all* data under the data root: `raw/{experiment_id}`, `session_store/{animal}/{session}.h5`, `tables/`, `views/`, beside `dataset_manifest.json`; `catalogs/` (with `task_schemas/`) is recipe, separate. The goal is a clean single-root structure to hand the lab.

**Decision:**

1. **Raw resolves under the data root.** Catalog data-paths and `raw_files.original_path` resolve under `root` (= `ARGUS_DATA_ROOT`) via `argus.ingest._paths.{data_subpath, data_relative}` (strip a leading `data/`, join under the data root). `original_path` is stored **data-root-relative** (`raw/{experiment_id}/file`). The catalog-association filters (`original_path.startswith(source_path)`) compare in the data-root-relative form, so they are agnostic to how `original_path` was stored. The ~8 resolution sites (`raw_files`, `metadata`, `annotations`, `clock_alignment`, `streams`, `photometry`, `conditioning`, `flags`) all key off the data root now.
2. **`project_root` is strictly recipe + git** — catalog discovery (`<project_root>/catalogs`), task schemas, and the git SHA. Its former double-duty as the raw base is removed (this was the conflation that blocked store-resident raw).
3. **`task_schemas/` moved to `catalogs/task_schemas/`** (spec File layout). `compile_task_schemas`/`build_dataset` defaults + the `annotations` fallback updated.
4. **Test fixtures that build into tmp roots symlink the repo's `raw/` (and legacy `photometry_sessions/`) under the tmp data root** — honoring the hermetic-tmp pattern for raw too (no copy of the heavy `.doric`).

**Staged to the same spec target** (deferred *only* by the frozen-baseline hard rule — each in `ARGUS_v0.35_DEFERRED.md` with a trigger): `draft_artifacts/` → `artifacts/{artifact_id}/` (with S1, the artifact reader — `artifacts/` is the reserved Phase-10 name); retire the legacy `data/photometry_sessions/` in favor of the spec `session_store/` (when the photometry ARGUS surface S3–S8 replaces the legacy B3/B4 cross-validation); remove the now-redundant catalog `source_path`/`sessions_path` (post-S8, when the legacy `photometry_analysis` consumers retire).

**Rationale:** the spec puts data under the data root; making raw follow it is what lets `ARGUS_DATA_ROOT=<store>/data` actually hold the whole dataset (raw + derived) and build from any machine. Catalog *values* are kept unchanged (ADR-009 intact) and reinterpreted under the data root, so the legacy `photometry_analysis` path (which resolves them project-root-relative) is untouched. `original_path` string form changing is spec-sanctioned (it is explicitly *"not a canonical join key"*; joins use the `raw_file_id` content hash) and parity-safe (behavioral baselines don't read `raw_files`).

**Consequences:**

- New helper `argus.ingest._paths` (`data_subpath`, `data_relative`). `original_path` now data-root-relative. `task_schemas` lives under `catalogs/`. New test `tests/argus/test_raw_root.py` proves raw is read from the data root when `project_root` has no `data/`.
- **Parity preserved:** `pytest tests/regression_v035/` stays **23/23** (the working `data/tables` is rebuilt with the new code; B3/B4 fixtures symlink raw; `original_path` change is parity-safe).
- The store is now a single `ARGUS_DATA_ROOT` holding `raw/`, `session_store/`, `tables/`, `views/`, manifests — the spec File layout. `git clone` + sync the store + `.env` → a working dataset on any machine.

**Relates:** Completes ADR-042 (configurable root) for *raw*. Realizes the `DATA_ARCHITECTURE` File layout. Preserves ADR-009 catalog values. The three staged renames target the same spec layout (`ARGUS_v0.35_DEFERRED.md`).

## ADR-044 — Doc authority is scoped: the v0.35 spec owns the data/provenance *contract*; `ARGUS_SYSTEM_DESIGN.md` owns the as-built *architecture*

**Date:** 2026-06-08
**Status:** accepted

**Context:** A spec-vs-implementation alignment audit — triggered by the question *"is ARGUS ingest `wrapping` the leaf readers (`mp_analysis.io.load_session`, `photometry_analysis.io.load_doric`) what the design intended, or drift?"* — found the implementation faithful (all five architecture axes `ALIGNED_WITH_INTENDED_FLEX`, no material drift), but surfaced a governance ambiguity. CLAUDE.md described `docs/dev/ARGUS_Design_v0.35_MD/` as "the supervisor's canonical spec. **Wins on any conflict.**" Yet the spec is a *clean-room* design: across `DATA_ARCHITECTURE`, `IMPLEMENTATION_CONTRACT`, `FUNCTIONS_AND_OBJECTS_SPEC`, etc. the strings `mp_analysis`, `photometry_analysis`, `leaf`, and `reimplement` appear **zero times**. The spec pins down *what* ingestion must produce and prove (typed IDs, alignment records, content hashes, raw→canonical lineage, append-only writes, a ARGUS-owned canonical store) but is deliberately silent on the *parse-implementation strategy* (wrap vs. reimplement vs. relocate) and on the inter-package dependency rule. The load-bearing architecture rules — the acyclic dependency graph, "ARGUS never reimplements math," wrap-and-keep the validated leaf I/O, leaf math KEEP-tier permanent — live only in CLAUDE.md and `docs/ARGUS_BOUNDARY.md`. So "wins on any conflict" is hollow for architecture questions: the spec does not speak to them, and a reader auditing against the spec alone finds no mandate for the architecture that exists (exactly the confusion that prompted the audit). ADR-020 already scoped the spec to "function signatures, table columns, controlled vocabularies, hard invariants"; this ADR makes the **complement** explicit.

**Decision:**

1. **The v0.35 design folder is authoritative for the data/provenance *contract* it specifies** — signatures, columns, controlled vocabularies, hard invariants (restating ADR-020). It wins on those, and it remains the historical clean-room input.
2. **For the as-built *architecture* the spec leaves open** — the acyclic package-dependency rule (`photometry_analysis`→`mp_analysis`; neither→`argus`; `argus`→both), the "ARGUS never reimplements math" boundary, and the decision that `argus.ingest` *wraps* the validated leaf readers and keeps them (DEPRECATE-tier parity anchors) rather than reimplementing parsing — **`docs/ARGUS_SYSTEM_DESIGN.md` and `docs/ARGUS_BOUNDARY.md` are authoritative.** The spec cannot be "in conflict" on a question it does not address.
3. **CLAUDE.md's "wins on any conflict" line is corrected** to this scoped form, and the `ARGUS_SYSTEM_DESIGN.md` Authority note states the complement.

**Consequences:**

- A future reader (or future Navid) who wonders "why does `argus.ingest` import `photometry_analysis.io`?" is pointed to the doc that actually answers it (`ARGUS_SYSTEM_DESIGN.md` §2 dependency rule; `ARGUS_BOUNDARY.md` hard-rule #1) instead of searching the spec in vain.
- No code or spec change; the spec's authority over its own contract is unchanged (ADR-020 intact). Documentation-governance clarification only.
- Edits: CLAUDE.md "For developers" reference list; `ARGUS_SYSTEM_DESIGN.md` Authority note.

**Relates:** Scopes/extends ADR-020 (`ARGUS_Design_v0.35_MD/` is source of truth; `docs/` derivative) to cover the spec's *silences*. Backed by the spec-vs-impl alignment audit (2026-06-08): all five architecture axes `ALIGNED_WITH_INTENDED_FLEX`, drift-hunter verdict "only-minor-or-no-drift."

---

## ADR-045 — Placeholder (no-recording) sessions assert no experimental fact: a `has_recording` flag gates `interventions` and `session_subjects`

**Date:** 2026-06-10
**Status:** accepted

**Context:** ADR-025 makes *cross-animal day-N alignment* the load-bearing property of `session_number_in_animal` (Aaron, 2026-05-11: "what session is this animal on" must be stable and human-trackable). To keep that alignment when an animal misses a catalog active-date, `_build_sessions` emits a **placeholder** session row for the missing `(animal, date)` cell (`src/argus/ingest/metadata.py`, the `if not times:` branch). In the current corpus there is exactly one: `P3316_S003` — P3316 did not record on the 2024-05-16 clon date, but gets a row dated 2024-05-16 with `recording_start_time = NULL` and `condition = clon` (the ADR-028 date-label).

The placeholder is correctly excluded from `intervals`/`events`/the trials view (it has no trials), but it was leaking into two tables as a **false fact**:

1. `interventions.parquet` — `_build_interventions` walks every session whose `date` maps to a drug condition, so the placeholder produced `INTV_P3316_S003_clon`, asserting P3316 received a clonidine dose in a session that never happened. This is exactly the silently-wrong record the canonical layer exists to prevent.
2. `sessions.parquet` + `session_subjects.parquet` — the placeholder inflates session-level counts: P3316 appears to have 2 clonidine sessions (the table) when only 1 occurred.

The v0.35 spec is silent here — it has no notion of placeholder sessions (a ARGUS as-built device from ADR-025), so ADR-025/026/028 never defined a placeholder's downstream treatment. Nulling the placeholder's `condition` was rejected: ADR-028 deliberately makes `condition` a pure date-label and its tests assert every clon-date row carries `condition='clon'`; nulling would revert ADR-028.

**Decision:** Add a non-null boolean `has_recording` column to `sessions.parquet` (`True` for a real on-disk acquisition; `False` for a placeholder). It is the single carrier of "did a session actually happen," orthogonal to `condition` (which stays a date-label per ADR-028):

- **`interventions`** — `_build_interventions` skips rows with `has_recording = False`. No manipulation is synthesized for a session that did not occur.
- **`session_subjects`** — `_build_session_subjects` emits a row only for `has_recording = True` sessions, so subject/session counts off that table are exact.
- **`sessions`** — the placeholder row is retained (it holds the `session_number_in_animal` slot for ADR-025 alignment) but is now self-describing via `has_recording = False`.
- Both session-construction paths set the flag (`_session_row` defaults `True`; the placeholder branch passes `False`; `_discover_sessions_from_files`, used by photometry, sets `True`).
- `SessionsSchema.has_recording` is `Optional[Series[bool]]` (nullable=False): real ingest always sets it, while hand-crafted test fixtures that omit it still validate.

**Consequences:**

- The false `INTV_P3316_S003_clon` is gone; the clonidine intervention count for the corpus is **9** (was 10). `session_subjects` for the clonidine catalog is **29** (was 30); full-build `session_subjects` is **33** (was 34). The `sessions` row count is unchanged (30 clon / 34 full) — the placeholder stays.
- `condition` semantics and all ADR-028 tests are unchanged (`condition='clon'` count stays 10 — a date-grid count, not a "sessions occurred" count). Consumers that want "real sessions" filter `has_recording` (or count `session_subjects`/`interventions`); `/summarize`'s session count already comes from the flag-filtered trials view, which never included the placeholder.
- The validator is untouched: its FKs are one-directional (`session_subjects.session_id ⊆ sessions.session_id`, `interventions.session_id ⊆ sessions.session_id`), so excluding placeholders preserves every invariant.
- Tests: `tests/argus/test_ingest_metadata.py` updated (intervention count 10→9, session_subjects 30→29) + a new ADR-045 block asserting the placeholder is flagged, absent from `session_subjects`/`interventions`, and retains its `condition` date-label. `tests/argus/test_ingest_flags.py` already expected the placeholder to contribute nothing (29 warmup flags) and is unchanged.

**Relates:** Fills a gap left by ADR-025 (placeholder sessions) and ADR-028 (`condition` date-label); consistent with ADR-026 (merge). No spec supersession — `DATA_ARCHITECTURE_v0.35.md` is silent on placeholders.
