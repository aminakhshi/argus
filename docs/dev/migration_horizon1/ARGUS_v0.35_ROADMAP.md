> **ARCHIVED — finished v0.35 migration plan, frozen for history.** The migration is complete; for the current system start at [`../../ARGUS_SYSTEM_DESIGN.md`](../../ARGUS_SYSTEM_DESIGN.md). The "single source of truth"/"authoritative" language below describes this file's role *during* the migration, not today; the **Companions** links point at docs that have since moved or been deleted (see this folder's [`README.md`](README.md)).

# ARGUS v0.35 Roadmap — The Authoritative Build Plan

*Single source of truth for the ARGUS v0.35 **migration plan**. If another migration doc disagrees about the plan, this one wins.*

> **Per ADR-020:** Canonical specs (function signatures, table columns, controlled vocabularies, hard invariants) live in [`ARGUS_Design_v0.35_MD/`](../ARGUS_Design_v0.35_MD/). This file is derivative migration scaffolding. **For spec content, the design folder wins** — paraphrases here that disagree with the design folder are bugs in this file. Use citations like `see SPEC §X line Y`, not paraphrases.

**Last revised:** 2026-04-30 (replaces the 12-stage plan from 2026-04-29; rationale in `ARGUS_v0.35_DECISIONS.md` ADR-006).

**Companions:**
- `docs/ARGUS_v0.35_PROGRESS.md` — daily "where am I" tracker. Read first at session start.
- `docs/ARGUS_v0.35_DECISIONS.md` — architectural decisions log (ADRs).
- `docs/ARGUS_v0.35_CLAUDE_RULES.md` — operating rules during the migration.
- `tests/regression_v035/README.md` — Stage 0 regression contract.
- `ARGUS_Design_v0.35_MD/` — Aaron's canonical spec (untouchable; this roadmap is a build plan *for* the spec, not an alternative to it).

---

## 1. Vision in one paragraph

ARGUS v0.35 is the **canonical data layer** that every analysis in the lab — yours, Aaron's, future students', future AI agents' — sits on top of. The point is not prettier code. The point is to make **silently wrong answers structurally impossible**: misaligned clocks, off-by-one trial joins, stale derived features, hidden exclusions, untraceable matrices, and notebook variables that quietly become "the data" all have to fail loudly instead of producing publication-ready figures with the wrong numbers behind them. The architecture achieves this by enforcing a small number of strict invariants — session time is canonical, intervals/events are canonical, trials are just an interval subtype, every cross-grain join is explicit, every derived value has an `AnalysisRun` behind it, every signal load is fixed-shape with a `valid_mask`, every raw file is content-hashed, every projection is a named registered spec, and (eventually) everything writes append-only into run-owned partitions. Your existing math is *behaviourally* correct — it's Matlab-validated. The migration is **not a rewrite of the math**; it's a re-housing of the math inside a stricter, more typed, provenance-bearing skeleton.

---

## 2. The seven mental shifts

These are the conceptual changes you'll feel most while working. If these click, the rest is bookkeeping.

### Shift 1 — Trials are not a thing. Intervals are a thing.
There is one canonical `intervals.parquet` table containing every bounded span: trials, blocks, cue epochs, sleep states, zone visits, NREM intervals, treatment windows. A trial is the row where `interval_type == 'trial'`. The `trials.parquet` you'll still use is a **materialized view** — a convenience cache built on top of intervals, with its own `view_build_id` and freshness check.

### Shift 2 — Stop joining by `trial_number`. Use typed entity IDs and explicit relations.
v0.35 forbids row-position alignment, forbids using `trial_number` as a universal key, and requires that any cross-grain join (event → trial, trial → block, sleep state → ripple) goes through a typed `Selection` and `Dataset.relate(...)` call. The number `trial_number` is preserved as `trial_number_in_session` for ordering purposes; it stops being a join key.

### Shift 3 — Time is canonical, sampling rates are not.
Per-session integer microsecond fields are authoritative. Each native clock is registered in `clock_sources.parquet`. Each mapping to canonical session time is a row in `clock_transforms.parquet`. A session-level `session_alignment.status` (`approved` / `provisional` / `failed`) determines whether inferential loaders will return data — a failed alignment **refuses to load** instead of silently returning misaligned signals.

### Shift 4 — Stop resampling on every run. Use named grids and projection specs.
Window/sample-rate/baseline choices become rows in `analysis_grids.parquet` and `projection_specs.parquet`, each with a content-hashed name (e.g. `reward_photometry_50hz_v1`, `photometry_isosbestic_dff_v1`). Loaders look up cached projections in `projection_cache.parquet` and rebuild only on hash mismatch. Output is always **fixed-shape with a `valid_mask`** — never a shorter vector for short trials.

### Shift 5 — Every derived value lives in one of three places, never floating.
1. **`EntityFeature` rows** — scalar values per entity. Append-only Parquet.
2. **`AnalysisArtifact` records** — non-scalars: feature matrices, models, embeddings, figures.
3. **`DraftRun` scratch space** — anything exploratory. Cleaned up on demand.

There is no fourth option. A model output that doesn't go through `AnalysisRun.write_feature()` or `write_artifact()` does not exist as far as the system is concerned.

### Shift 6 — Provenance is not metadata. It is the run.
Every persisted derived value goes through an `AnalysisRun`. Promotion of a draft to durable status captures, *at promotion time*: function source, function hash, git commit, environment hash, input-IDs hash, parameters hash, flag policy, policy bundle. Not via decorators — decorators can be edited mid-session. Promotion-time capture from the live process is authoritative.

### Shift 7 — Canonical writes are append-only and partitioned.
No writer ever mutates a shared Parquet file. Every write goes to a run-owned partition; a `table_partitions.parquet` manifest tracks which partitions belong to which logical table and their status. Reads union active partitions. (This is **deferred to Horizon 3** — see §5. The minimal Horizon 1 system uses simple Parquet writes with content hashing.)

---

## 3. Mapping current code → v0.35

The rosetta stone. Read column-by-column. Almost every entry on the right side is "your math, hosted differently."

| Current code | v0.35 target | What survives, what changes |
|---|---|---|
| `mp_analysis.io.load_session(path)` | `Dataset.view('trials')` + ingest pipeline | Parsing code becomes `ingest_behavior(...)`; output is a `Selection`. |
| `mp_analysis.io.load_experiment(...)` | `open_dataset(root) → ds.trials(task=...)` | Catalog YAML's "what experiment is this" splits across `tasks.parquet` + `groups.parquet` + `interventions.parquet`. |
| `mp_analysis.catalog.load_catalog(...)` | Normalized tables: `tasks`, `task_schemas`, `groups`, `interventions`, `dataset_manifest.json` | YAML stays as authoring format; compiled to validated Parquet at ingest. |
| `df['trial_number']` as join key | `IntervalID` + `entity_relations` | Number preserved as `trial_number_in_session`; not how cross-table joins happen. |
| `mp_analysis.metrics.add_wsls(df)` | Registered function writing `EntityFeature` rows | Math unchanged. Output partitioned by `run_id`. |
| `mp_analysis.metrics.compute_trial_bin_means(df, ...)` | `selection.bucket_consecutive(size=20, within='session')` + `ds.aggregate(grouping, metric, hierarchy=['trial','session','animal'])` | Hierarchy explicit and selectable. |
| `mp_analysis.iti_analysis.run_iti_analysis(...)` | `ds.fit_residual_model(ResidualModelSpec(...))` | Polynomial/weighting/CI math unchanged; lives inside a registered function. |
| `mp_analysis.iti_analysis.iti_mediated_effect(...)` | `ResidualModelSpec` with `fit_scope='global'`, `score_scope='animal'` | Same. |
| `mp_analysis.modeling.fit_qlearning(...)` | Registered function writing `ModelResult` artifact | Optimization unchanged; declares input/output contract. |
| `mp_analysis.modeling.logistic_choice_regression(...)` | Registered function writing scalar coefficients as `EntityFeature` + table as `AnalysisArtifact` | Same. |
| `mp_analysis.block_analysis.set_block_by_*` | `ingest_behavior(...)` writes block intervals to `intervals.parquet` directly | Block-detection runs at ingest, not at analysis time. |
| `photometry_analysis.io.extract_session(...)` | `register_raw_file(...)` + `ingest_photometry(...)` | `.doric` parser unchanged; output is canonical tables + session-store HDF5. |
| `photometry_analysis.io.preprocess_session(...)` | `register_projection(...)` + `materialize_projection(...)` | Math unchanged; each preprocessing recipe is a named `ProjectionSpec` with hash. |
| `PhotometrySession.signals` / `get_signals(method)` | `ds.snippets(...)` / `ds.segments(...)` returning `SnippetBatch` / `SegmentBatch` | Cache becomes `projection_cache.parquet`, not in-memory. |
| `photometry_analysis.epochs.extract_epochs(session, event=, channel=, window=, baseline=)` | `ds.snippets(selection, streams=, anchor=, grid=, projection=)` | Most direct API mapping. `EpochData` → `SnippetBatch`. |
| `EpochData` dataclass | `SnippetBatch` | See [`ANALYSIS_OPERATIONS_v0.35.md` §"SnippetBatch"](../ARGUS_Design_v0.35_MD/ANALYSIS_OPERATIONS_v0.35.md#snippetbatch) — adds `valid_mask`, `session_ids`, `anchor_times_s`, `anchor_event_ids`, `grid_id`, `projection_id`, `source_map` over `EpochData`'s `epochs`/`time`/`trial_info`. ADR-024 resolved A1-F2 in favour of this shape. |
| `split_epochs(ed, "outcome")` | `selection.group_by('outcome')` returning `Grouping` | Same idea, typed. |
| `filter_epochs(ed, col, val)` | `selection.where(**{col: val})` | Same. |
| `sort_epochs(ed, by=...)` | `selection.order(order_by=...)` | Same. |
| `epoch_summary(ed)` | `ds.aggregate(selection, metric, by='trial')` | Same. |
| `concat_epochs([...])` / `extract_group_epochs([...])` | `Grouping.load_all_signals(...)` | Animal/session IDs are part of data structure, not added later. |
| `group_mean(ed, group_col='animal_id')` | `ds.aggregate(grouping, metric, by='animal', hierarchy=['trial','session','animal'])` | Hierarchy declared, not hard-coded. |
| `photometry_analysis.integration.enrich_events(session, ..., merge_on='trial_number')` | `ds.relate(trials, target_kind='event', relation='child_of', ...)` + `selection.features([...])` | Merge-on-trial-number pattern is gone. |
| `merge_epoch_behavior(...)` | `FeatureMatrix` artifact built from `selection.features([...])` | Same. |
| `photometry_analysis.stats.test_event_vs_baseline(...)` | Registered analysis function, math unchanged, writes scalar `EntityFeature`s or small `AnalysisArtifact` | |
| `photometry_analysis.stats.cluster_permutation_test(...)` | Same. | |
| `photometry_analysis.viz.plot_peth(...)` etc. | Registered function or thin wrapper; figure saved as `AnalysisArtifact` of type `figure` | |
| `photometry_analysis.quality.quality_report(session)` | `selection.audit()` + `EntityFlag` rows resolved by `FlagPolicy` | Diagnostics survive; written as flags. |
| `catalogs/*.yaml` | Mix of `tasks.parquet`, `groups.parquet`, `interventions.parquet`, `task_schemas.parquet` | YAML survives as authoring; runtime reads only Parquet. |
| `notebooks/*.py` (Marimo) | Same notebooks; every load goes through `Dataset` API. | Notebook job: select, load, compute (or call registered function), audit, save findings. |
| `session_viewer/` | Out of scope for v0.35 core. Eventually consumes session store via public loaders. | Not blocking. |

**Summary: almost all math is reusable. What changes is where math lives, what argument types it takes, what its output writes to, and how the system records that the run happened.**

---

## 4. Coexistence rule (non-negotiable)

`mp_analysis/` and `photometry_analysis/` **stay alive throughout the entire migration** as the validated math libraries that `argus/` calls into. They are not removed, refactored, or modified except for bug fixes documented in journal entries. Until a phase explicitly migrates a workflow, the lab continues using the legacy API for that workflow. After photometry parity (Phase 9), the legacy direct loaders in those packages should not be used in *new* `argus/`-aware analysis code, but the math modules underneath (`mp_analysis.metrics`, `mp_analysis.iti_analysis`, `photometry_analysis.preprocessing`, etc.) remain the implementation layer.

This rule exists because the validated math is the project's most valuable asset and the migration's whole point is to *re-house* it, not replace it.

---

## 5. The build plan

> ⚠️ **§5's finish-line framing is stale — do not follow it as the definition of "done."**
> This section still frames Horizon 1 as **Phases 0–10 ending at the first modeling artifact**.
> That predates two later decisions: **ADR-007** deferred Phase 10 (modeling/artifacts) out of
> Horizon 1, and the **2026-06-02 readiness audit** ([`ARGUS_v0.35_AUDIT.md`](ARGUS_v0.35_AUDIT.md) §H)
> redefined the Horizon-1 bar as *"MP + photometry fully analyzable **through** ARGUS,"* tracked as
> **Phase 9.5** ([`ARGUS_v0.35_PHASE_9.5_PLAN.md`](ARGUS_v0.35_PHASE_9.5_PLAN.md), steps S1–S13).
> For "what counts as done," AUDIT §H + the Phase 9.5 plan win. §5's per-phase deliverables (0–9)
> remain a useful reference and are still cited by line number, so this section is **kept in place,
> not cut** — it is archived untrimmed when Phase 9.5 closes.

The migration is split into three horizons. Build them in order. Within Horizon 1, build phases in order and ship each one end-to-end before opening the next.

- **Horizon 1 — Core (Phases 0–10).** Behavior-first canonical layer + photometry through ARGUS + first modeling artifact. ~22–28 weeks focused engineering, ~6–10 months calendar alongside research. **This is the migration.**
- **Horizon 2 — Multimodal expansion.** Open field, video/pose, spikes, LFP, imaging, omics. On-demand, after Horizon 1 is solid and the data exists.
- **Horizon 3 — Operational hardening.** DraftRun lifecycle, function-bound promotion, append-only partitioning, AI guardrails. After Horizon 1 is in everyday use.

### 5.1 Horizon 1 — The ten phases

Each phase has a goal, deliverables, required tests, an acceptance gate, and an honest effort estimate. The acceptance gate is the single sentence that determines whether the phase is "done."

#### Phase 0 — Freeze regression baselines · ~1–2 wk

**Goal:** Pin the current Matlab-validated outputs so every later phase can prove it didn't break them.

**Deliverables:**
- `tests/regression_v035/_baselines/` populated with Parquet + JSON + (optional) PNG snapshots for B1–B5.
- Each baseline records source data, source catalog, key statistics, table SHA-256, package versions, git state, and seed.
- `tests/regression_v035/test_baselines.py` re-runs and asserts equality within declared tolerance.

The five baselines:
| ID | Name | Why it matters |
|---|---|---|
| B1 | Clonidine lose-switch ITI mediation | Most demanding behavioral analysis (WSLS + ITI binning + per-subject regression + mediation t-test) |
| B2 | Clonidine trial-binned WSLS by condition | Basic hierarchical aggregate (trial → session → animal) |
| B3 | Photometry reward-aligned PETH (one rat) | Canonical photometry figure (epochs + isosbestic dF/F + group mean + SEM) |
| B4 | Photometry epoch summary metrics | Per-trial peak amplitude / latency / AUC |
| B5 | Matlab cross-validation reference | Existing Matlab snapshot — Matlab-parity didn't drift |

**Required tests:** All five baselines run, all five test cases assert pass.

**Acceptance gate:** `pytest tests/regression_v035/` is green.

**Do not in this phase:** refactor architecture, create new package, change math, change preprocessing.

#### Phase 1 — `argus/` package skeleton · ~1 wk

**Goal:** Establish the new package boundary. Just open a dataset root and read/write Parquet tables.

**Deliverables:**
- `src/argus/` with `__init__.py`, `dataset.py`, `tables.py`, `ids.py`, `schemas.py`, `validation.py`, `errors.py`, `ingest/__init__.py`, `views/__init__.py`.
- `Dataset(root)` opens a directory; `ds.table(name)` reads Parquet with pandera validation.
- Error class hierarchy: `ArgusError`, `GrainMismatchError`, `RelationCardinalityError`, `MissingAnchorError`, `AlignmentNotApprovedError`, `StaleViewError`, `OrderedSelectionRequiredError`, `BackendAccessError`, `ProvenanceError`.
- `pyproject.toml` adds `duckdb`, `pyarrow` (per ADR-002).

**Required tests:**
- Dataset root resolution.
- Missing-table errors raise.
- Pandera schemas validate toy fixtures.
- ID format helpers round-trip.

**Acceptance gate:** `from argus import Dataset; ds = Dataset("data"); ds.table("animals")` works on a hand-crafted Parquet fixture.

**Do not in this phase:** implement `Selection`, `Grouping`, session store, or runs.

#### Phase 2 — Canonical metadata + raw-file registry · ~2 wk

**Goal:** Compile catalog YAML into canonical metadata tables; content-hash every raw file.

**Deliverables:**
- `src/argus/ingest/metadata.py` — compiles a catalog YAML to:
  - `data/tables/groups.parquet`
  - `data/tables/animals.parquet`
  - `data/tables/session_subjects.parquet`
  - `data/tables/implants.parquet` (if catalog has implant info; optional)
  - `data/tables/tasks.parquet`
  - `data/tables/sessions.parquet`
  - `data/tables/interventions.parquet`
  - `data/tables/dataset_manifest.json`
- `src/argus/ingest/raw_files.py` — register and hash:
  - `data/tables/raw_files.parquet` (path, kind, sha256, size, mtime)
  - `data/tables/ingest_runs.parquet` (an ingest run is itself a typed entity)
  - `data/tables/session_source_files.parquet` (which raw files contribute to which session)

**Required tests:**
- ID uniqueness for `animal_id`, `session_id`.
- Foreign-key checks: every session points to existing animal + task; every intervention points to existing session.
- Excluded animals appear as flags or in catalog metadata, not as silent drops.
- Hash determinism: re-running ingest on the same files produces the same `raw_files` hashes.

**Acceptance gate:** Both production catalogs (`clonidine_pilot.yaml`, `photometry_mp_pilot.yaml`) compile to valid canonical tables; every raw file in `data/raw/clonidine_pilot/` and `data/photometry_sessions/` is registered and content-hashed.

**Do not in this phase:** build events/intervals, build session store, build relate.

#### Phase 3 — Canonical events + intervals + relations + task schema · ~3–4 wk

**Goal:** Unpack the flat behavioral DataFrame into typed entities. This is the conceptual centerpiece of the migration.

**Deliverables:**
- `src/argus/ingest/annotations.py` — emits, per session:
  - **Trial intervals** (one row per trial, `interval_type='trial'`).
  - **Block intervals** (using `mp_analysis.block_analysis` logic, `interval_type='block'`).
  - **Events**: cue, response, reward, lick (one row per event with `event_type`).
  - **Entity relations**: trial → cue (`child_of`), trial → response, trial → reward, block → trial (`contains`), etc.
  - **`source_record_map.parquet`** — every emitted row records which raw-file row it came from.
- `data/tables/intervals.parquet`, `data/tables/events.parquet`, `data/tables/entity_relations.parquet`, `data/tables/source_record_map.parquet`.
- `task_schemas/matching_pennies.yaml` (the spec example uses placeholder name `choice_task`; lab task is `matching_pennies` — see ADR-015) defining event roles, cardinality, missing-data policies, anchor names. Compiled to `data/tables/task_schemas.parquet`.

**Required tests:**
- ID uniqueness (`interval_id`, `event_id`).
- Half-open interval boundaries: trial `[start, end)` correctly classifies events at exact boundaries.
- Anchor cardinality: a trial with two `reward` events fails or follows declared reduction policy.
- Anchor cardinality: a trial with no `cue` event fails (cue is `exactly_one`).
- Relation cardinality: every trial in `intervals.parquet` has child events as declared by the schema.
- Source-record map: every emitted entity points to a registered row in a registered raw file.

**Acceptance gate:** Running ingest on `clonidine_pilot.yaml` produces validated `intervals.parquet`, `events.parquet`, `entity_relations.parquet` with deterministic row counts; task schema rejects malformed sessions with named errors.

**Do not in this phase:** build the trials view yet (Phase 4); build photometry events (Phase 8).

#### Phase 4 — Trials view + view manifest · ~1–2 wk

**Goal:** Materialize the friendly trial table from canonical intervals/events/schema.

**Deliverables:**
- `src/argus/views/trials.py` — implements `build_trials_view` per [`FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`](../ARGUS_Design_v0.35_MD/FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md) line 1066: `build_trials_view(ds, task_schema, run)` → `views/trials.parquet`. Joins:
  - intervals where `interval_type='trial'`,
  - schema-pivoted events (cue time, response time, reward time, etc.),
  - block intervals via `entity_relations`,
  - canonical scalar features (empty for now; Phase 6 fills in).
- Required columns: see [`DATA_ARCHITECTURE_v0.35.md`](../ARGUS_Design_v0.35_MD/DATA_ARCHITECTURE_v0.35.md) §"trials.parquet" lines 738-753 for canonical minimum (`trial_number_in_session`, `trial_number_in_animal`, `block_id`, `block_number_in_session`, `trial_number_in_block`, `trials_since_block_start`, `np_delay_time_s`, `reward_delay_time_s`, `iti_s`, `session_elapsed_time_s`). Migration augments with downstream-useful columns: `trial_id` (alias of `interval_id` per canonical line 105), `animal_id`, `session_id`, `group_id`, `task_id`, `condition`, `session_number_in_animal`, `log_iti_s`, `response_time_s`, `reward_delivered`, `choice` (L/R/NaN). Authoritative list lives in `argus.schemas.TrialsViewSchema`.
- `data/tables/view_manifest.parquet` records `view_build_id` + source-table hashes (see [`DATA_ARCHITECTURE_v0.35.md`](../ARGUS_Design_v0.35_MD/DATA_ARCHITECTURE_v0.35.md) §"view_manifest.parquet").
- `ds.assert_fresh('trials')` raises `StaleViewError` if any source table has changed since the view was built (see SPEC line 117).

**Critical unit rule:** units are explicit. `iti_s`, `response_time_s`, `*_delay_time_s` are all seconds. If a source column is in milliseconds, divide by 1000 *and rename*. Never silently rename without conversion.

**Required tests:**
- `trial_id` uniqueness across the dataset.
- `trial_number_in_session` increments within each session starting at 1.
- `trial_number_in_animal` increments across sessions for an animal.
- Row count matches `mp_analysis.io.load_experiment(...)` row count (Phase 0 baseline).
- `assert_fresh` raises after a source-table mutation.

**Acceptance gate:** **B2 (clonidine trial-binned WSLS) reproduces from `ds.view('trials')` instead of `mp_analysis.io.load_experiment(...)`, within tolerance.** First user-facing payoff.

**Do not in this phase:** build the public API (Phase 5); migrate WSLS to entity_features (Phase 6).

#### Phase 5 — Public API core · ~3–4 wk

**Goal:** The user-facing analysis surface. After this phase, behavior analyses are written through `Dataset` + `Selection` + `Grouping`.

**Deliverables:**
- `src/argus/dataset.py` — `Dataset.select`, `Dataset.trials`, `Dataset.intervals`, `Dataset.events`, `Dataset.relate`, `Dataset.aggregate` per [`FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`](../ARGUS_Design_v0.35_MD/FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md) lines 116-142 (full method list incl. `view`, `assert_fresh`, `table`, `selection_from_ids`, `features`, `snippets`, `segments`, `begin_run`, `build_feature_matrix`, `fit_model`, `fit_residual_model`).
- `src/argus/selection.py` — `Selection` (frozen dataclass: `kind`, `ids`, `order_by`, `flag_policy`, `provenance`); `where`, `filter`, `order`, `audit`, `intersect`, `union`, `setdiff`.
- `src/argus/grouping.py` — `Grouping`, `TrialGrouping`, `IntervalGrouping`, `EventGrouping`.
- `src/argus/relations.py` — `relate(...)` with four relation kinds: `within`, `child_of`, `parent_of`, `nearest_preceding`.
- `src/argus/aggregate.py` — `ds.aggregate(selection_or_grouping, metric, by=, hierarchy=...)`.
- Helpers: `Selection.nth_within(parent, n, order_by)`, `Selection.rank_within(parent, by)`, `Selection.bucket_consecutive(by, size, within)`.

**Behavior rules:**
- `Selection` stores IDs only — never copied DataFrame rows.
- Set operations work only across the same `kind`; cross-kind operations must go through `relate(...)` and raise `GrainMismatchError` otherwise.
- Every operation returns a new `Selection`; no mutation.
- Selection order is preserved through every transformation (loader-order test).

**Required tests:**
- Selections store IDs only (introspection check on dataclass).
- Set operations across kinds raise `GrainMismatchError`.
- `Selection.nth_within(parent='block', n=3, order_by='trial_number_in_block')` returns the third trial of each block.
- `Selection.bucket_consecutive(size=20, within='session')` matches `mp_analysis.metrics.add_trial_bins(df, bin_size=20)`.
- `relate(trials, target_kind='event', relation='child_of')` returns matching event IDs with correct cardinality.
- Aggregation count reporting: `ds.aggregate(...)` result includes `n_trials`, `n_sessions`, `n_animals`.
- Hierarchical aggregation: `hierarchy=['trial','session','animal']` does not let sessions with more trials dominate the animal mean.

**Acceptance gate:** "Third win-stay trial per block" and "20-trial buckets across sessions" — Aaron's flagship test cases — work in three lines or fewer of `argus` code each, and B2 (Phase 4 acceptance gate) re-runs cleanly through `ds.aggregate(...)` instead of `compute_trial_bin_means(...)`.

**Do not in this phase:** wire up flag policies (Phase 6); add modeled features (Phase 6).

#### Phase 6 — Features + flags + AnalysisRun (minimal) · ~3–4 wk

**Goal:** Make exclusions and derived values auditable. Close the "stale CSV" loophole. Minimal — no DraftRun, no function registry, no append-only partitioning yet.

**Deliverables:**
- `src/argus/features.py` — feature registry, `EntityFeature` writer.
- `src/argus/flags.py` — entity flags + flag policies.
- `src/argus/runs.py` — `AnalysisRunHandle` (canonical dataclass shape: see [`FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`](../ARGUS_Design_v0.35_MD/FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md) line 213) with migration-defined methods `write_features`, `write_artifact` (stub for Phase 10), `finish`. Created via `Dataset.begin_run(...)` per SPEC line 138.
- `src/argus/provenance.py` — input-IDs hashing, parameters hashing, environment hash.
- Tables:
  - `data/tables/feature_registry.parquet` (feature_name, version, kind: observed/derived/model, expected_dtype, description).
  - `data/tables/entity_features.parquet` (partitioned by `run_id`).
  - `data/tables/entity_flags.parquet`.
  - `data/tables/flag_policies.parquet` with `default_view_v1`. Default actions per [`DATA_ARCHITECTURE_v0.35.md`](../ARGUS_Design_v0.35_MD/DATA_ARCHITECTURE_v0.35.md) §"flag_policies.parquet" lines 596-604: `exclude → drop`, `artifact → drop for signal loading, retain for metadata`, `low_quality → warn or drop depending on policy`, `manual_review_required → warn`, `provisional_annotation → drop for inferential workflows`. Migration adds dropped-count reporting.
  - `data/tables/analysis_runs.parquet`.
- **At least one registered function** that writes via `AnalysisRunHandle`:
  - `compute_win_stay(ds, selection) → entity_features.parquet rows`.
  - This proves the infrastructure end-to-end. Other metric ports happen during Phase 7.

**Behavior rules:**
- Modeled features (kind=`model`) raise `ProvenanceError` if written without a valid `AnalysisRun`.
- `Selection.aggregate(...)` consults the active `flag_policy` and reports dropped entity counts.
- Feature version resolution: requesting `win_stay` returns the latest version unless a version is pinned.

**Required tests:**
- Modeled feature write without run raises `ProvenanceError`.
- Active `exclude` flag drops entities under `default_view_v1`.
- Flag policy records dropped entity counts.
- Feature version resolution is deterministic.
- AnalysisRun captures git commit + dirty flag + package versions.

**Acceptance gate:** `compute_win_stay` writes `EntityFeature` rows via an `AnalysisRunHandle`; reading them back through the trials view (Phase 4) reproduces the per-trial `win_stay` column from the Phase 0 baseline.

**Do not in this phase:** build DraftRun lifecycle, build function registry, build append-only partitioning. (All deferred to Horizon 3.)

#### Phase 7 — Behavior parity acceptance gate · ~1 wk

**Goal:** Re-prove B1, B2, B5 entirely through `Dataset` + `Selection` + registered functions. The lab can use ARGUS for behavior analysis after this phase.

**Deliverables:**
- Port remaining behavior metrics as registered functions writing `EntityFeature` rows: `lose_switch`, `session_performance`, `session_entropy`, `session_prob_*`, etc.
- Port `compute_trial_bin_means` semantics into `ds.aggregate(grouping, hierarchy=['trial','session','animal'])`.
- Port the ITI-binning machinery (`make_iti_bins`, `iti_binned_summary`, `iti_regression`) — fits become `EntityFeature` rows for per-subject coefficients + an `AnalysisArtifact` placeholder for the binned table (full artifact support comes in Phase 10).
- Port `iti_mediated_effect` as a registered function returning `subject_data` + `observed_ttest` + `direct_effect_ttest`.
- `tests/regression_v035/test_argus_parity.py` — re-runs B1, B2, B5 through the ARGUS stack and asserts equality with frozen baselines.

**Required tests:** B1, B2, B5 reproduce within tolerance.

**Acceptance gate:** `tests/regression_v035/test_baselines.py` *and* `tests/regression_v035/test_argus_parity.py` are both green; Stage 0 baselines are reproduced by both code paths.

**Do not in this phase:** start photometry; full artifact support (Phase 10).

#### Phase 8 — Clock + alignment + session store + photometry loaders · ~4–5 wk

**Goal:** Photometry through ARGUS. Largest single phase. Combines several v0.35 concepts (clocks, alignment, streams, grids, projections, snippets, traceability) because partial subsets give zero new analysis capability.

**Deliverables:**
- Tables:
  - `data/tables/clock_sources.parquet`, `clock_transforms.parquet`, `session_alignment.parquet` (with `status: approved | provisional | failed`).
  - `data/tables/streams.parquet` (per-stream metadata: `sampling_kind`, `sample_rate_hz`, `t0_session_time_s`, indicator, region).
  - `data/tables/analysis_grids.parquet`, `projection_specs.parquet`, `projection_cache.parquet`.
- Session-store layout: `data/session_store/{animal_id}/{session_id}.h5` with internal paths `/streams/{stream_id}/data`, `/streams/{stream_id}/timestamps`, `/streams/{stream_id}/sample_rate_hz`, `/streams/{stream_id}/attributes`.
- `src/argus/store/session_store.py` — `SessionStoreReader`. Notebooks must not open these files directly (`BackendAccessError` on attempted bypass via documented introspection helper).
- `src/argus/ingest/photometry.py` — wraps existing `.doric` parser; writes raw streams + clock transforms + alignment record.
- `src/argus/loaders.py` — `Dataset.snippets(...)` returning `SnippetBatch`; `Dataset.segments(...)` for ragged. Canonical `SnippetBatch` shape: see [`ANALYSIS_OPERATIONS_v0.35.md` §"SnippetBatch"](../ARGUS_Design_v0.35_MD/ANALYSIS_OPERATIONS_v0.35.md#snippetbatch) (12-field "Updated" shape; ADR-024 resolved A1-F2 on 2026-05-08).
- `src/argus/trace.py` — `trace_sample(batch, entity_index, stream, time_index) → record naming raw photometry file, raw behavior file, alignment ID, clock transform ID`.
- Initial registered grids: `reward_photometry_50hz_v1`, `cue_photometry_50hz_v1`, `tone_photometry_50hz_v1`. Initial registered projections: `photometry_isosbestic_dff_v1`, `photometry_zscore_v1` (each calls into existing `photometry_analysis.preprocessing`).

**Behavior rules:**
- A session with `session_alignment.status='failed'` raises `AlignmentNotApprovedError` on any inferential snippet load.
- Snippet output is fixed-shape; trials shorter than the window are padded with `valid_mask=False` (never returned at shorter length).
- Snippet rows are returned in the same order as the input selection IDs (loader-order test).
- Cache invalidates when source stream hash, grid hash, projection hash, or alignment ID changes.

**Required tests:**
- A `status='failed'` session raises `AlignmentNotApprovedError`.
- Snippet rows preserve input selection order under shuffling.
- `valid_mask` correctly marks padded samples for short trials.
- Direct `h5py.File()` access from outside the loader raises `BackendAccessError` (or warns loudly with a documented bypass).
- Cache invalidation on source-stream hash change.
- `trace_sample` returns a record with the raw file paths + alignment ID for any pixel of a real PETH.

**Acceptance gate:** A reward-aligned photometry analysis runs as `ds.snippets(rewarded_trials, streams=['DA_L'], anchor='reward', grid='reward_photometry_50hz_v1', projection='photometry_isosbestic_dff_v1')`; `trace_sample` correctly names every input file; `ds.snippets(...)` on a `failed` alignment session refuses to load.

**Do not in this phase:** modeling pipelines (Phase 10); full DraftRun (Horizon 3).

#### Phase 9 — Photometry parity acceptance gate · ~1 wk

**Goal:** Re-prove B3, B4 through ARGUS. The lab can use ARGUS for photometry analysis after this phase.

**Deliverables:**
- Re-run B3 and B4 through `ds.snippets(...)` + `ds.aggregate(...)`.
- `tests/regression_v035/test_argus_parity.py` extended with B3, B4 cases.

**Required tests:** B3, B4 reproduce within tolerance.

**Acceptance gate:** All five Stage 0 baselines reproduce through both the legacy code path *and* the ARGUS stack.

**Do not in this phase:** modeling artifacts (Phase 10).

#### Phase 10 — Modeling + artifacts · ~2–3 wk

**Goal:** Close the loop. The ITI mediation result has full provenance. Horizon 1 is complete.

**Deliverables:**
- `src/argus/models.py` — `ModelSpec`, `ResidualModelSpec`, `FeatureMatrixSpec` (canonical dataclass shapes: see [`FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`](../ARGUS_Design_v0.35_MD/FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md) §"Spec objects" lines 229-285); `build_feature_matrix(spec) → FeatureMatrix` (SPEC line 139) and `fit_residual_model(spec) → ModelResult` (SPEC line 141).
- `src/argus/artifacts.py` — `AnalysisArtifactRecord`, write/read.
- Tables:
  - `data/tables/analysis_artifacts.parquet` (with `parent_artifact_ids`, `source_run_ids`, `entity_ids_hash`, `dimensions_json`, `backend_path`).
  - `data/tables/feature_matrices.parquet`.
- `iti_mediated_effect` becomes a registered function returning a `ResidualModelResult` and writing:
  - `EntityFeature` rows for per-subject AUC + per-subject percent change,
  - an `AnalysisArtifact` for the full mediation decomposition table,
  - an optional `AnalysisArtifact` for the canonical 4-panel figure.
- `logistic_choice_regression` and `fit_qlearning` follow the same pattern.

**Required tests:**
- Artifact shape: written matrix's row count equals `len(entity_ids_hash)`'s implied count.
- Modeled-feature provenance: artifact `source_run_ids` resolves back to a non-draft `analysis_runs` row.
- Parent-artifact lineage: re-running an analysis produces a new artifact with the original as a parent.
- B1 reproduces with full artifact provenance.

**Acceptance gate:** **B1 (clonidine ITI mediation) reproduces with full provenance: per-subject AUC features carry a `source_run_id`; mediation table is an `AnalysisArtifact` with named parents; figure is an artifact of type `figure`.** Horizon 1 complete.

### 5.2 Horizon 2 — Multimodal expansion (deferred until needed)

Open this horizon only after Horizon 1 is in everyday lab use. Each item below is "another `ingest_*` plus a few projection specs and registered functions." None require new core architecture.

- **Open field / fixed-window intervals + zone visits.** Interval types `fixed_time_window`, `zone_visit`. Position streams as `dense_uniform`. Features: `distance_traveled_cm`, `mean_speed_cm_s`, `center_dwell_fraction`. Build when open-field data arrives.
- **Video / pose.** Frame-clock mapping. Pose streams as `dense_irregular`. Confidence-based `valid_mask`. Build when video data is in pipeline.
- **Ensemble spikes.** `units.parquet`. Spike timestamps as `sparse_timestamps`. Binned rate matrices via `BinGrid`. Build when ephys data is in pipeline.
- **LFP.** Dense streams with mandatory anti-alias filter declaration. Spectrogram artifacts. Build when LFP data is in pipeline.
- **Imaging.** ROI/cell tables. Longitudinal cell identity. Build when imaging is in pipeline.
- **Omics / post-mortem assays.** `assay_samples.parquet`, `assay_features.parquet`. Animal-level joins. Build when assay data exists.

### 5.3 Horizon 3 — Operational hardening (deferred until needed)

Open this horizon only after multiple analyses are routinely producing artifacts, or when concurrent writers / paper publication / AI agents become real concerns.

- **DraftRun lifecycle.** `Dataset.begin_draft()`, `cleanup_drafts(older_than_days=7)`, draft promotion to durable.
- **Function-bound promotion.** `function_registry.parquet`, `register_analysis_function`, source/environment/git capture at `promote_run(...)` time, `generate_contract(...)`.
- **Append-only partitioned writes.** `table_partitions.parquet`, run-owned partition writers, logical-union readers, `compact_partitions(...)`.
- **Policy bundles.** `DefaultStrictPolicy`, `DefaultExploratoryPolicy`, `PublicationPolicy`, `NoCachePolicy`, `AIRunPolicy`.
- **AI guardrails.** Read-only canonical access by default; writes only through draft/run APIs with policy checks; mandatory audit logs; refusal of unsafe operations.

### 5.4 Calendar honesty

Honest estimate, single developer alongside research:

| Horizon | Focused engineering | Calendar |
|---|---|---|
| Horizon 1 (Phases 0–10) | 22–28 weeks | ~6–10 months |
| Horizon 2 (each item) | 2–4 weeks per item | on-demand |
| Horizon 3 (full) | 8–12 weeks | ~3–6 months when started |

The numbers are deliberately not optimistic. Every prior project that estimated "3–4 months" for similar scope took longer. Plan for the upper bound; celebrate if it's faster.

---

## 6. Practical traps and advice

A few notes from reading the spec carefully.

**Build the math layer once, then never touch it.** `mp_analysis.metrics`, `iti_analysis`, `photometry_analysis.preprocessing` are the most valuable pieces of the codebase. Migration leaves them *almost untouched*. The new `argus/` package calls them; they don't know about `argus`. Resist any temptation to rewrite the math.

**Don't design `Dataset` and `Selection` from a blank page.** `ARGUS_Design_v0.35_MD/FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md` is a finished interface specification. Build to that spec. Awkwardness usually means the wrong abstraction, not a bug in the spec.

**The HDF5 session store is the easiest part to over-engineer.** Don't reach for Zarr or remote storage until someone's on a plane with a 200 GB dataset.

**`trace_sample` is a Phase 8 deliverable, not a polish item.** Traceability is the one thing that cannot be added retroactively. Every other shortcut is fixable later. A run with no provenance is dead forever.

**Decorators are not authoritative provenance — promotion-time capture is.** When Horizon 3 lands, source/environment/git capture happens at `promote_run(...)` time using `inspect.getsource()` and live git state. A decorator may register, but it does not lock provenance.

**The catalog YAML is not going away.** Scientists still author one YAML per experiment. The change is that ingest compiles the YAML into canonical Parquet, and Parquet is what the runtime reads.

**The hardest behavioral habit to break:** `df.merge(other, on='trial_number')`. Every time you reach for that, stop and think: which entity kind am I in? what relation am I traversing? Aaron's reason — "row-position joins are the single most common silent-wrong-answer mode" — is real. The good news is once `relate(...)` is built, the new way is one or two lines, not ten.

**Don't accumulate half-done phases.** Ship each phase end-to-end before opening the next. The migration's danger is not lack of effort but accumulated half-done work.

---

## 7. The shortest possible summary

You already wrote the math. Aaron's spec says: now wrap it in a strict skeleton.

The skeleton is built in **ten phases** for Horizon 1: regression baselines, package skeleton, canonical metadata + raw files, intervals/events/relations + task schema, trials view, public API, features+flags+runs, behavior parity gate, photometry through ARGUS, photometry parity gate, modeling+artifacts. Each phase ships end-to-end, leaves the system measurably better, and reproduces the Stage 0 baselines.

**Multimodal expansion (Horizon 2) and operational hardening (Horizon 3) are deferred until needed.** They are not required to make ARGUS v0.35 useful for the lab.

You are not throwing away ~13,000 lines of Matlab-validated code. You are giving it a strict, provenance-bearing house to live in.
