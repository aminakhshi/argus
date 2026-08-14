# ARGUS — Unified System Design & Audit Baseline (Behavior + Photometry)

*Status as of 2026-06-04. Scope: the matching-pennies behavioral and fiber-photometry system. **Excludes** the `session_viewer` desktop app, the unbuilt modalities (video / pose / spikes / LFP), and the deferred non-scalar artifact + general-modeling layer (Phase 10). Those are named only where a current seam stops at their edge.*

> **What this document is.** A single, whole-system view of ARGUS that does two jobs at once:
> 1. **Design reference** — the unified target: what each module is *for*, what it owns, what it must never do, and how data flows end-to-end through the system as one machine.
> 2. **Audit baseline** — a clearly-marked "current state vs target" reconciliation: where the implementation matches the design, where it drifts, what is cruft to remove, what is correctly deferred. This is the rubric to audit against during the cleanup/refactor track.
>
> **Authority.** The canonical specification is [`ARGUS_Design_v0.35_MD/`](dev/ARGUS_Design_v0.35_MD/) (the supervisor's design folder). If this document disagrees with the design folder on a **signature, column, controlled vocabulary, or hard invariant**, **the design folder wins** (ADR-020). But the design folder is a *clean-room* spec: it names no packages and is deliberately silent on as-built **architecture strategy** — the acyclic package-dependency rule, and whether ARGUS ingest *wraps* the leaf readers vs. reimplements parsing. The spec cannot conflict on what it does not address; **for the as-built architecture, this document and [`docs/ARGUS_BOUNDARY.md`](ARGUS_BOUNDARY.md) are authoritative** (ADR-044). This file is a derived synthesis: it reconciles the spec's data/provenance contract with the as-built engine, the two math libraries, and the front-end; the migration is complete and its journal is archived at [`docs/dev/migration_horizon1/`](dev/migration_horizon1/).
>
> **How it was built.** Reverse-engineered from the actual source (`src/argus/`, `src/mp_analysis/`, `src/photometry_analysis/`), the catalogs/context/skills/notebooks, and the spec — module by module — then cross-checked against the readiness audit, the Phase 9.5 plan, and the public API export. A provenance/honesty note is at the end (§11).

---

## 1. Purpose and the one-sentence thesis

A scientist asks a question about their data in natural language and gets an accurate, publication-ready answer — figures, statistics, novel analyses — **without writing code and without the system ever being able to silently hand back a plausible-but-wrong number.**

ARGUS achieves that not by being clever about analysis but by being strict about *data*. The thesis, in one sentence:

> **ARGUS is a data + safety + provenance boundary that sits between data on disk and the validated math; the math libraries compute, the front-end presents, and nothing reaches the math except through the boundary.**

The "main threat is not code crashing; the main threat is code producing plausible but wrong results" ([INTENT_SCOPE_OVERVIEW_v0.35.md:29](dev/ARGUS_Design_v0.35_MD/INTENT_SCOPE_OVERVIEW_v0.35.md#L29)). The whole architecture is organized to make a specific list of wrong answers *structurally impossible* (§5).

---

## 2. The system as one machine: three layers

The unified system is exactly three layers with a strict, acyclic dependency rule. Everything in this document hangs off this picture.

```text
                    ┌─────────────────────────────────────────────────────────┐
   FRONT-END        │  catalogs/*.yaml   context/*.md   .claude/skills/*        │
   (read & present  │  task_schemas/     notebooks/*_argus.py   docs/guides/HOW_TO_*    │
    through ARGUS)    └───────────────────────────┬─────────────────────────────┘
                                                 │  reads ONLY through the Dataset facade
                                                 ▼
                    ┌─────────────────────────────────────────────────────────┐
   ARGUS ENGINE      │  Dataset · Selection · Grouping · Views · Flags          │
   (data + safety   │  AnalysisRun · EntityFeature · aggregate · grids         │
    + provenance)   │  ingest → canonical Parquet tables + HDF5 session store  │
                    │  validate_canonical_tables · two-function viz            │
                    └───────────────────────────┬─────────────────────────────┘
                                                 │  delegates ALL math (never reimplements)
                                                 ▼
                    ┌──────────────────────────┐   ┌──────────────────────────┐
   MATH LEAVES      │  mp_analysis             │   │  photometry_analysis     │
   (math + domain   │  WSLS, entropy, ITI,     │◄──│  preprocessing, epochs,  │
    figures only)   │  AUC, hierarchical means │   │  stats, correlation, QC  │
                    │  + 4-panel ITI figure    │   │  + PETH/waterfall figs   │
                    └──────────────────────────┘   └──────────────────────────┘
```

**Dependency rule (verified clean, no cycles):** `photometry_analysis` may import `mp_analysis`; never the reverse. Neither math leaf imports `argus`. `argus` imports from both. The front-end imports `argus` (and the math leaves only for domain figures / catalog parsing). *Verified: zero `import argus` in either math package.*

### 2.1 What each layer owns

| Layer | Owns | Must NOT |
|---|---|---|
| **ARGUS engine** (`src/argus/`) | Typed entity IDs, the ~25 canonical Parquet tables, session-time alignment, the HDF5 session store, `Dataset`/`Selection`/`Grouping`, views, flag policies, `AnalysisRun` + `EntityFeature` provenance, append-only partitioned writes, the audit/validation surface, and **exactly two** viz functions. | Implement any math (regression, permutation, peak-finder, ITI binning), be a plotting library (>2 viz functions), or expose backend file paths. |
| **Math leaves** (`mp_analysis`, `photometry_analysis`) | The Matlab-validated math (behavioral metrics, photometry signal processing, stats, correlation, QC) **and** the multi-panel domain figures (4-panel ITI, PETH, waterfall, …). | Access data directly for analysis, import `argus`, or hold canonical provenance. They are pure: DataFrame/array in → DataFrame/dict/Figure out, no side effects. |
| **Front-end** (catalogs, context, skills, notebooks) | The semantic layer (what varies per experiment), the AI-context layer (what data means + which functions exist), and the read/present surface. | Invent task semantics or anchor names, perform exclusions by dropping rows, join on `trial_number`/row position, open backends directly, or write canonical tables. Durable scalar outputs go through `begin_run`/`finish`. |

### 2.2 Why "parity < 1e-9" does not mean ARGUS replaced the math

When a journal says "B1 reproduces through ARGUS at < 1e-9," it means the *data* flowed through `Dataset.view(... flag_policy='default_view_v1')`, the selection/grouping/hierarchy used typed IDs, the **math underneath was still `mp_analysis`**, and the scalar landed in `entity_features.parquet` with run provenance. The match proves the **wrapping** is correct — not that ARGUS subsumed the math. The math leaves are exactly as alive after parity as before. This is the single most important framing to keep straight during cleanup: **the leaves are the architecture, not debt** ([ARGUS_BOUNDARY.md §7](ARGUS_BOUNDARY.md)).

---

## 3. End-to-end data flow (both modalities)

This is how the system works as a whole. Both modalities share the same write-side and facade; they diverge at the analysis surface (behavioral → the **trials view**; photometry → the **session store + snippets**).

### 3.1 Shared write-side (ingest → canonical tables)

A single operational entrypoint, `build_dataset(...)` ([src/argus/ingest/pipeline.py](../src/argus/ingest/pipeline.py)), rebuilds `<root>/tables/` and the HDF5 session store from catalogs + raw files, in spec order, recording one `ingest_runs` row per step and ending with `validate_canonical_tables(raise_on_error=True)`.

1. **Catalog → metadata.** `ingest_catalog` compiles one experiment YAML into `groups/animals/tasks/sessions/interventions/session_subjects/entity_flags` + `dataset_manifest.json`. Mints `session_id`, namespaced `group_id`.
2. **Task schema → anchors.** `compile_task_schemas` turns `catalogs/task_schemas/matching_pennies.yaml` into `task_schemas.parquet` (one row per event role). **Anchors come from here, never from notebooks or column-name guessing.**
3. **Raw files → content-hashed registry.** `ingest_raw_files` SHA-256-hashes every file, registers it as `RF_<sha256[:16]>`, and binds file→session by parsed `(animal_id, date)`. **File identity is the hash, never the folder** — "a wish wearing a directory path" is explicitly forbidden.
4. **Behavioral extraction.** `ingest_annotations` / `ingest_block_intervals` / `ingest_events` wrap `mp_analysis.io.load_session` (the one sanctioned raw-CSV read leaf) to emit trial+block **intervals** (half-open `[start,end)`) and ~10 **event** types in session seconds (`time_s = (ts_ms − t0)/1000`, `t0 = trial_start_ts[0]`). `validate_session_events` raises `MissingAnchorError`/`DuplicateAnchorError`/`RelationCardinalityError` on the first schema-violating trial.
5. **Typed relations, not row joins.** `ingest_entity_relations` classifies event→trial (`child_of`) and block→trial (`contains`) by `merge_asof` on time with half-open windows — **explicitly to avoid `trial_number` joins** — then `reconcile_event_trial_numbers` *derives* the denormalized `trial_number_in_session` column **from** the canonical relation, so the two can never disagree (ADR-019).
6. **Exclusions become flags, never deletions.** `ingest_entity_flags` materializes `warmup_trial` / `no_response_trial` / `low_trial_count_session` / catalog-excluded animals as `entity_flags` rows. A downstream **flag policy** decides drops at read time.
7. **Photometry (when the catalog has a `photometry:` section).** `ingest_clock_alignment` computes the TTL-based affine clock fit (status `provisional` or `failed`, never `approved` — approval/refusal is a downstream loader concern), `ingest_streams` registers one row per (session, channel), `ingest_photometry` writes one HDF5 file per session, and `condition_photometry` derives `{channel}_dff` streams via `isosbestic_dff` — all under per-step `AnalysisRun`s. Each wraps `photometry_analysis` loaders; no math is reimplemented.

### 3.2 Behavioral analysis path

`Dataset(resolve_data_root())` → `ds.view('trials', flag_policy='default_view_v1')` (asserts freshness, drops flagged trials, **recomputes `iti_s` over the survivors**) → `ds.trials(where=...)` typed `Selection` → `.bucket_consecutive(...)` → `TrialGrouping` → `ds.aggregate(metric='win_stay', by=['condition'], hierarchy=['trial','session','animal'])` which **delegates the hierarchical means to `mp_analysis._hierarchical_means`** and returns an `AggregatedMeasure` → `argus.viz.plot_group_features(...)`. Durable scalars are recorded through `ds.begin_run(...)` → a thin `compute_*` wrapper → `run.write_features(...)` → `run.finish()`. The 4-panel ITI domain figure is drawn by `mp_analysis.viz.plot_iti_full` fed from `ds.view('trials')` (ARGUS data → math-leaf figure; the figure stays in the leaf by design — ADR-034).

### 3.3 Photometry analysis path (built, single-rate 100 Hz)

`register_default_grids(ds)` (named, content-hashed `sampled_time_axis` grids) → `ds.snippets(selection, streams='green_dff', event='cue', grid='tone_photometry_100hz_v1')` returns a fixed-shape, self-describing `SnippetBatch` (refuses `status='failed'` alignment with `AlignmentNotApprovedError`) → the internal `_snippetbatch_to_epochdata` keystone adapts one stream into a `photometry_analysis.epochs.EpochData` → `ds.aggregate_trace(...)` (delegates to `group_mean`, pins B3) / `ds.summarize_epochs(...)` (delegates to `epoch_summary`, pins B4) → `argus.viz.plot_group_snippets(...)`. Split-by-behaviour uses `ds.event_trial_features(sel, ['win_stay'])` — a **typed-ID `child_of` join through `entity_relations`**, the replacement for the forbidden `merge_on='trial_number'`. QC runs through `ds.quality_report(session_id)`.

### 3.4 Where the two flows share and diverge

- **Shared:** the content-hash raw-file registry, the session-time origin convention, time-based `entity_relations` (never row joins), `entity_flags`-not-deletion, the single `build_dataset` entrypoint, `validate_canonical_tables`, the `Dataset` facade with its single sanctioned disk→DataFrame path (`argus.tables.read_table` + pandera-on-read), `Dataset.relate`/`event_trial_features` as the one cross-grain join, and durable scalar writes through `begin_run → write_features` into run-partitioned `entity_features.parquet`.
- **Diverge:** behavioral analysis centres on the **trials view** (materialized, flag-filtered at read time); photometry centres on the **session store + `SnippetBatch`** (clock-aligned signal slicing). Behavioral scalars resolve through 12 registered `compute_*` wrappers; the snippet→trace reduction uses `aggregate_trace`/`summarize_epochs` (separate spec primitives — note `aggregate()` itself takes a Selection/Grouping + scalar metric, **not** a `SnippetBatch`).

---

## 4. Module-by-module roles (the design reference)

For each module: **Role** (what it is for), **Owns** (its public surface), **Must-not** (the boundary it defends), and a current-status note. Implementation files are linked.

### 4.A The ARGUS engine (`src/argus/`)

#### 4.A.1 Ingest subsystem — [`src/argus/ingest/`](../src/argus/ingest/)
- **Role:** the write-side compiler: catalog YAML + content-hashed raw files → the ~25 canonical Parquet tables + HDF5 session store, in spec order.
- **Owns:** `build_dataset` (the operational entrypoint), `ingest_catalog`, `compile_task_schemas`/`validate_session_events`, `ingest_raw_files`, `ingest_annotations`/`ingest_block_intervals`/`ingest_events`/`ingest_entity_relations`/`ingest_source_record_map`/`reconcile_event_trial_numbers`, `ingest_entity_flags`, and the photometry chain `ingest_clock_alignment`/`ingest_streams`/`ingest_photometry`/`condition_photometry`.
- **Must-not:** reimplement math (it *wraps* `mp_analysis.io.load_session`, `block_analysis`, and the `photometry_analysis` loaders); link modalities by folder; delete canonical rows for exclusion.
- **Status:** built and validated. It is the one subsystem legitimately allowed to touch raw backends. Known seams: same-day-"merge" path implemented in `annotations.py` but stale "not implemented" comments remain in `metadata.py`; 5+ near-identical `_append_dedup` writers (whole-table read-modify-rewrite, not the spec's partition manifest); photometry session *discovery* still falls back to the legacy `data/photometry_sessions/` dir.

#### 4.A.2 Canonical data model — [`dataset.py`](../src/argus/dataset.py), [`ids.py`](../src/argus/ids.py), [`tables.py`](../src/argus/tables.py), [`schemas.py`](../src/argus/schemas.py), [`relations.py`](../src/argus/relations.py), [`store/`](../src/argus/store/)
- **Role:** the safety + data-access core. The single `Dataset` facade that reads every canonical table and view through typed IDs, resolves cross-grain joins via `entity_relations`, and gates writes through `AnalysisRun`.
- **Owns:** `Dataset` (`table`/`view`/`select`/`trials`/`events`/`intervals`/`relate`/`aggregate`/`features`/`snippets`/`segments`/`begin_run`/`grid` + provenance accessors); the typed-ID grammar (`format_/parse_/is_` for animal/session/interval/event/trial/run; `trial_id = <session_id>__T####` resolves to `interval_id`); `read_table` (the **only** sanctioned disk→DataFrame path, pandera-validated); the 25 pandera schemas + `SCHEMA_REGISTRY`; `relate` (4 of 8 relation kinds) + `event_trial_features`; `SessionStoreReader` (reader-only HDF5, returns in-memory copies with the handle closed before return).
- **Must-not:** expose backend handles/paths; join on row position or `trial_number` (the only `trial_number` token in `argus/` is a docstring describing the *legacy* pattern that `event_trial_features` replaces); compute math (`aggregate`/`aggregate_trace`/`quality_report`/`features` are thin delegators).
- **Status:** full and spec-faithful. Append-only writes realized in `runs.py::_write_partition` (fresh `run_id=<id>/part-NNN.parquet`, never `mode='append'`). Phase-10 methods (`build_feature_matrix`/`fit_model`/`fit_residual_model`) ship as honest `NotImplementedError` stubs pointing at ADR-007. Minor drift: `features(...)` defaults `version=None` (spec says `'approved'`); `read_draft_artifact` is a non-canonical second persistence channel (ADR-040 stop-gap).

#### 4.A.3 Selection / Grouping / Views / Flags — [`selection.py`](../src/argus/selection.py), [`grouping.py`](../src/argus/grouping.py), [`views/trials.py`](../src/argus/views/trials.py), [`flags.py`](../src/argus/flags.py)
- **Role:** the typed-entity-subset algebra (IDs, never copied rows), the named flag-policy exclusion mechanism, and the trials-view builder + content-hash freshness guard.
- **Owns:** `Selection` (frozen, IDs-only, `where`/`filter`/`order`/`rank_within`/`nth_within`/`bucket_consecutive`/set-ops; cross-kind ops raise `GrainMismatchError`); `Grouping`/`TrialGrouping`/… (the one object reused by aggregate/loaders/plotting); `build_trials_view(ds, task_schema, run)` (exact ADR-020 signature) + `view_manifest`; `FlagPolicy`/`default_view_v1`/`apply_flag_policy`/`flag_entity`/`resolve_flag`.
- **Must-not:** filter by ad-hoc boolean indexing (exclusions go through flags); read backends (resolution flows through `Dataset.view`/`table`).
- **Status:** the typed-subset algebra and view freshness are full; `bucket_consecutive` is value-based (parity with `add_trial_bins`). **Open seams:** flag-policy resolution is hard-coded to `default_view_v1()` in code (`flag_policies.parquet` is authored but never read; `strict_qc_v1`/`exploratory_include_review_v1` unbuilt); two parallel resolvers (`flags.apply_flag_policy` vs `Dataset._apply_default_view_v1`) can drift and the policy is applied twice on the inferential path; no `group_by`/outcome (wins-vs-losses) grouping factory exists though the docstring still advertises one; **the ITI/reinforcement formula is reimplemented inside `views/trials.py` rather than delegated to `mp_analysis._derived`** (a narrowly-scoped, intentional duplication — the inputs/units differ and ARGUS materializes `reinforcement_time_s` for the read-time policy-aware recompute; now **pinned by a bit-for-bit parity test**, `tests/regression_v035/test_argus_parity.py::test_argus_iti_formula_matches_leaf_compute_iti_bit_for_bit`).

#### 4.A.4 Derived data & provenance — [`runs.py`](../src/argus/runs.py), [`provenance.py`](../src/argus/provenance.py), [`provenance_accessors.py`](../src/argus/provenance_accessors.py), [`features.py`](../src/argus/features.py)
- **Role:** the "every persisted derived value goes through an `AnalysisRun`" contract, fed by thin `compute_*` wrappers.
- **Owns:** `AnalysisRunHandle` (`write_features` → run-partitioned `entity_features`; `save_table` → `draft_artifacts` stop-gap; `finish` → one `analysis_runs` row with composite `input_hash` + live git/env capture); the feature registry (`FeatureRecord`/`register_feature`/`resolve_feature_version`); **12 behavioral `compute_*` wrappers** (`compute_win_stay`, `compute_lose_switch`, `compute_session_*`, `compute_subject_iti_*`, `compute_condition_iti_*`) that read `ds.view`, delegate to `mp_analysis`, and record results; the read-only traceability accessors (`raw_files`/`source_files`/`source_map`/`trace_entity`/`interval_at`).
- **Must-not:** reimplement math (wrappers are wrappers — verified, no regression/permutation/peak-finder here); persist a model-class feature without a live run (raises `ProvenanceError`); treat decorators as authoritative provenance (capture is live, at `finish`).
- **Status:** the behavioral durability contract is complete and correct. **Two real seams:** (1) **photometry has zero `compute_*` wrappers** — no `photometry_analysis` import in this slice, so photometry-derived scalars (epoch peak/latency/AUC) have *no* `AnalysisRun`/`EntityFeature` path today; the provenance contract is behavior-only. (2) `parent_run_id` is permanently `None` (chained-run lineage not captured). The `DraftRun`/`promote_run` lifecycle is entirely absent (Horizon 3, by design).

#### 4.A.5 Aggregation / grids / trace — [`aggregate.py`](../src/argus/aggregate.py), [`grids.py`](../src/argus/grids.py), [`trace.py`](../src/argus/trace.py), [`_trace_adapter.py`](../src/argus/_trace_adapter.py)
- **Role:** the hierarchical group-statistics primitive (scalar `AggregatedMeasure` + photometry `AggregatedTrace`), the named-grid registry that separates clock alignment from resampling, and the `SnippetBatch → EpochData` keystone.
- **Owns:** `aggregate` (delegates means to `mp_analysis._hierarchical_means`); `aggregate_trace`/`summarize_epochs` (delegate to `photometry_analysis.epochs.group_mean`/`epoch_summary` via the S3 adapter); `GridSpec`/`make_sampled_grid`/`register_default_grids` (`sampled_time_axis`, content-hashed, registered under a run); `trace_sample` (per-sample provenance → 12 typed IDs — note: this is *provenance* tracing, not the signal trace).
- **Must-not:** resample ad hoc (named grids only; rate mismatch raises `ProjectionRequiredError`); reduce with NaN-unaware math silently (the adapter uses `drop_entity` to match the frozen reducers).
- **Status:** full for the single-rate 100 Hz pilot; locked by B3/B4 parity. **Seams:** the **projection/resampling layer is entirely unbuilt** (the other half of "separate alignment from resampling" — `ProjectionSpec`/`projection_specs.parquet`/`register_projection`; `projection_id` is always `None`; deferred, trigger = first cross-rate consumer); the ad-hoc `window=` axis differs from the named-grid axis by one sample (ADR-035 footgun — production paths should pass `grid=`).

#### 4.A.6 Public surface & utilities — [`loaders.py`](../src/argus/loaders.py), [`viz.py`](../src/argus/viz.py), [`quality.py`](../src/argus/quality.py), [`validation.py`](../src/argus/validation.py), [`config.py`](../src/argus/config.py), [`errors.py`](../src/argus/errors.py), [`__init__.py`](../src/argus/__init__.py)
- **Role:** the thin public skin: signal-batch contracts, the **exactly-two-function** viz surface, QC/validation/config accessors, the typed error taxonomy, and the curated public API.
- **Owns:** `SnippetBatch` (fixed-shape, `valid_mask`, self-describing) + `SegmentBatch` (ragged); `plot_group_features` + `plot_group_snippets` (**the entire ARGUS viz surface** — verified exactly two `def plot_`); `validate_canonical_tables` → `ValidationReport`; `session_quality_report`/`Dataset.quality_report`; `resolve_data_root` (explicit > env > `.env` > `./data`, ADR-042); the 15-class `ArgusError` taxonomy; the ARGUS same-day-policy catalog accessor (distinct from the math-leaf catalog parsers).
- **Must-not:** add a third viz function (ADR-034 reverted exactly that), do signal math in loaders (they slice raw samples by index; baseline normalization is caller-applied in `photometry_analysis`).
- **Status:** the two-function viz boundary is actively defended and holds. Minor: `CatalogValidationError` is defined but not re-exported from `__init__`; the ad-hoc `window=` off-by-one is only documented in an internal comment.

### 4.B The math leaves

#### 4.B.1 `mp_analysis` — [`src/mp_analysis/`](../src/mp_analysis/)
- **Role:** the frozen, Matlab-validated behavioral math + domain-figure leaf. A pure leaf (imports nothing upward; the only direct backend read is `pd.read_csv` in `load_session`, the raw-CSV ingest leaf).
- **Owns:** **math** — `win_stay`/`lose_switch`/`add_wsls`, `response_entropy` (Miller-Madow), `add_session_metrics`, `_hierarchical_means` (the engine `argus.aggregate` calls), ITI binning/regression/mediation (`run_iti_analysis`, `iti_mediated_effect`, `auc_comparison`), `stats.*`; **domain figures** — `plot_iti_full` (4-panel), `plot_session_overview`, `plot_metric_grid`, `plot_trial_binned`, `condition_color` (Wong palette); **legacy I/O** — `load_session` (KEEP, used by ingest), `load_experiment` (DEPRECATE-tier but kept as the external cross-validation anchor); catalog parsing, pandera schemas.
- **KEEP/DEPRECATE (ADR-033, shipped state):** ~14 KEEP-math-leaf + ~14 KEEP-scientific-tool + ~16 KEEP-test-only + ~10 KEEP-tooling; only **2 live `DeprecationWarning`s** (`load_experiment`, `data_quality_report`); 0 deletions (`CONDITION_COLORS` was demoted to internal, not removed). `block_analysis.py` and `modeling.py` are present but **parked** (Horizon-2 / deferred Phase-10).
- **Status:** clean by design. The cleanup here is "almost nothing to delete" — the frozen anchors stay.

#### 4.B.2 `photometry_analysis` — [`src/photometry_analysis/`](../src/photometry_analysis/)
- **Role:** the frozen photometry math/figure leaf (preprocessing, epochs, stats, correlation, QC, viz) + a legacy `.doric`/CSV→HDF5 I/O stack. Imports `mp_analysis`, never `argus`.
- **Owns:** **math** — detrending (lowpass/poly/exp/airPLS), IRLS `isosbestic_dff`, normalization, `EpochData` (**the S3 adapter keystone**), `group_mean` (pins B3) / `epoch_summary` (pins B4), cluster-permutation/RM-ANOVA/between-group stats, signal-signal & signal-behaviour correlation, SNR/bleaching/alignment QC; **13 domain figures** (PETH/waterfall/group/violin/session/QC — stay in the leaf by design); **legacy I/O** — `load_doric` + the TTL alignment family (KEEP, ARGUS ingest depends on them), `load_session`/`load_experiment`/`extract_epochs`/`PhotometrySession.get_signals` (superseded by ARGUS ingest + `ds.snippets`).
- **Status:** math leaves are clean and wrapped correctly. **The quarantine of the replaced I/O is now applied** (the cleanup track, §6): `@deprecated` covers `load_session`/`load_experiment`, `extract_epochs`, and the 5 ARGUS-replaced helpers (`quality_report`, `enrich_events`, `merge_epoch_behavior`, `signal_behavior_correlation`, `signal_behavior_by_group`) — `extract_epochs`/`quality_report` redirect to their ARGUS wrappers (`ds.snippets` / `session_quality_report`), the four `trial_number`-join helpers redirect to `ds.relate`. **`get_signals` is KEEP, not a deprecate-target** — it is a `PhotometrySession` method the validated B3 path calls internally, so deprecating it would warn inside ARGUS's own path (BOUNDARY #8: never deprecate a leaf fn ARGUS wraps; ADR-044 doc-authority decision, 2026-06-08). `load_integrated_session` (0-caller dead code) has been **removed** (the one clean deletion).

### 4.C The semantic + AI layer — [`catalogs/`](../catalogs/), [`catalogs/task_schemas/`](../catalogs/task_schemas/), [`context/`](../context/)
- **Role:** the human-authored semantic layer (per-experiment YAML + per-task schemas) and the AI-context layer (per-domain markdown) that tell ARGUS and the AI what the data means and which functions exist.
- **Owns:** catalogs (what *varies* per experiment — conditions/groups/animals/exclusions/`analysis:` params; photometry catalogs add the `photometry:` section); `task_schemas/matching_pennies.yaml` (event roles + cardinality/missing/reduction + anchor names — the source `build_trials_view` pivots against); 4 context docs per domain (`DATA_DICTIONARY`/`DOMAIN_KNOWLEDGE`/`ANALYSIS_MENU`/`FUNCTION_REGISTRY`).
- **Key invariants (held):** the catalog holds what changes; column mappings + ITI/WSLS/entropy formulas live in `DATA_DICTIONARY`, **never** in catalogs. The presence of a `photometry:` section is the routing switch (skills/rules import `photometry_analysis`) — routing lives entirely in the AI/skill layer, not in loader code.
- **Status:** behavioral context docs are ARGUS-aware (dual ARGUS + legacy path, ADR-033). **As of 2026-06-08 the four photometry context docs are ARGUS-native too** — `FUNCTION_REGISTRY` leads with the `Dataset` surface (`ds.snippets`/`aggregate_trace`/`summarize_epochs`/`ds.quality_report`/`ds.event_trial_features`) and reframes the leaf functions as frozen math ARGUS delegates to + DEPRECATE-tier loaders; `ANALYSIS_MENU`/`DATA_DICTIONARY`/`DOMAIN_KNOWLEDGE` route analysis through ARGUS. A vestigial `data.sessions_path` field straddles legacy and ARGUS ingest.

### 4.D The front-end — [`.claude/skills/`](../.claude/skills/), [`notebooks/`](../notebooks/), [`docs/guides/HOW_TO_*`](.)
- **Role:** the scientist/AI-facing surface that drives every analysis through `Dataset → Selection → Grouping → aggregate/features → audit → viz` and presents results, owning nothing canonical.
- **Owns:** the two canonical worked notebooks ([`clonidine_pilot_argus.py`](../notebooks/examples/clonidine_pilot_argus.py), [`photometry_mp_pilot_argus.py`](../notebooks/examples/photometry_mp_pilot_argus.py)) — genuinely ARGUS-native; **7 intent-verb analysis skills** (`analyze`/`ask`/`summarize`/`onboard`/`notebook`/`guide`/`validate`) + 3 merged code-gen rules (the 2026-06-04 `.claude` refactor); the ARGUS-native how-to guides; the `argus-boundary-guard.sh` enforcement hook (blocks `trial_number` joins everywhere + backend/retired loaders in `notebooks/`+`.claude/skills/`, with one `# argus-bypass-ok:` exemption).
- **Status (resolved 2026-06-08):** the front-end bypass is **closed**. The 2026-06-04 `.claude` refactor replaced the old skill set with 7 intent-verb skills that route every analysis through the `Dataset` surface (verified: every legacy-loader mention now in `.claude/` is either the `ds.*` surface or an explicit prohibition), merged the code-gen rules ARGUS-native, and renamed the hook to `argus-boundary-guard.sh`; the 2026-06-08 pass migrated the four photometry context docs (§4.C). Residual: the two legacy reference notebooks are **deleted in the working tree** (uncommitted `D`), contradicting the "keep-with-banner as parity anchor" decision and dangling prose references (§8-A.5).

---

## 5. The invariants — what makes wrong analysis structurally impossible

These are the contract the whole system is organized around, and the rubric §6 audits against. They are the 8 migration "hard rules" plus the load-bearing spec invariants.

1. **Session time is the shared coordinate.** Every event/interval/stream/snippet refers to a validated session clock via explicit alignment transforms.
2. **No row-position / `trial_number` joins.** Cross-grain operations go through `entity_relations` (`Dataset.relate`/`event_trial_features`), never positional alignment or a universal `trial_number` key. IDs are never inferred from row position.
3. **File identity is content-hash, not folder.** Raw files → `raw_file_id` (SHA-256) → `session_source_files` → `session_id`. Folder co-location is never an association mechanism.
4. **No ad-hoc resampling.** Native streams stored once; analyses request named, content-hashed `analysis_grids`. (The projection/downsampling half is deferred — §7.)
5. **Trials are an interval subtype, surfaced as a *view*, not a canonical grain.** `trial_id` aliases `interval_id`. The trials view is an ergonomic cache with a `view_manifest`; `assert_fresh` fails on staleness.
6. **Event pivots require a task schema.** Anchors are generated from `task_schemas`, never guessed from columns.
7. **Exclusions are reversible flags, never deletions.** `entity_flags` + named, versioned `flag_policies`; every inferential output records the policy used. No canonical row is ever deleted to exclude data.
8. **Loaders refuse failed/unapproved alignment** for inferential loading and **never expose backend paths**; every loaded object is self-describing (IDs, time axis, mask, grid/projection IDs, provenance) — no unlabeled arrays.
9. **Every persisted derived value goes through an `AnalysisRun`.** Scalars → `entity_features.parquet` (run-partitioned, append-only). Provenance (git/env/input/parameter hashes) is captured live, not via decorators.
10. **ARGUS never reimplements math and is not a plotting library.** All math lives in the leaves; the viz surface is exactly two functions; domain figures stay in the leaves.
11. **Append-only, partitioned writes.** Never `mode='append'` into a shared file; never delete a superseded partition. (Full `table_partitions` manifest is Horizon 3; the spirit applies now.)

---

## 6. Current state vs target — the audit baseline

### 6.1 Overall verdict

**Horizon-1 core (Phases 0–9) + Phase 9.5 complete; Phase 10 (modeling + non-scalar artifacts) deferred per ADR-007; not yet *uniformly fronted*.**

The system is **highly unified at the engine level and partially unified at the surface level.** The `ARGUS = data + safety + provenance` boundary is real and well-realized — the facade, typed IDs, canonical tables, freshness-checked view, `AnalysisRun`/`EntityFeature` persistence, scalar `aggregate`, named grids, and the two-function viz surface are all spec-faithful, and both math leaves are verified-clean DAGs that ARGUS delegates into without rewriting math. Phase 9.5 genuinely closed the in-scope through-ARGUS photometry analysis gaps (`aggregate_trace`, `summarize_epochs`, `plot_group_snippets`, `Dataset.quality_report`, `event_trial_features`).

**What keeps the system from being fully unified is now concentrated on a few engine seams, not the front-end or core:**
1. **Front-end: closed (2026-06-04 refactor + 2026-06-08 context migration).** All 7 skills, the 3 code-gen rules, and the four photometry context docs route through ARGUS; the legacy bypass the migration was retiring is gone. (Residual housekeeping: deleted legacy reference notebooks to resolve; a one-time CI grep sweep.)
2. Flag-policy resolution and partitioned ingest writes implement the **spirit but not the letter** of the spec (single hard-coded policy; whole-table rewrite instead of a partition manifest).
3. Alignment-refusal works, but there is **no human `approve_alignment` step**, so all photometry is `provisional` (with surfaced 61–72 ms residuals exceeding the 50 ms threshold).

Net: **a correct, safe canonical engine with a half-migrated presentation skin and accurate-but-slightly-stale state docs.**

### 6.2 Target → current gap matrix

Status legend: **full** = implemented & spec-faithful · **partial** = spirit-implemented, letter incomplete · **gap** = genuinely missing (in scope) · **deferred** = correctly out of scope now · **cruft** = present but should be removed/quarantined.

| Target concept | Status | Where / note |
|---|---|---|
| Canonical tables & grain (intervals, events, entity_relations, task_schemas, entity_flags, entity_features, analysis_runs, view_manifest, source_record_map, raw_files, streams, clock_*, session_alignment, metadata tables) | **full** | [schemas.py](../src/argus/schemas.py) (25 pandera schemas), written by ingest, validated on read |
| Typed entity IDs; `trial_id` → `interval_id` | **full** | [ids.py](../src/argus/ids.py); no row-position identity anywhere in `argus/` |
| Session-time alignment & **alignment-refusal** | **partial** | refusal on `status='failed'` works; ingest only ever writes `provisional` — no human `approve_alignment` (DEFERRED #22), so `approved_only` ≈ "not-failed" |
| `Dataset` facade (single public entry) | **full** | [dataset.py](../src/argus/dataset.py); Phase-10 methods are honest stubs |
| `Selection` (typed immutable ID subset) | **full** | [selection.py](../src/argus/selection.py); minor: `features()` default `version=None` vs spec `'approved'` |
| `Grouping` (the one reusable object) | **partial** | block-bin groupings work; **no `group_by`/outcome (wins-vs-losses) factory** though docstring advertises it |
| Trials view (`build_trials_view(ds, task_schema, run)`, content-hash freshness) | **full** | [views/trials.py](../src/argus/views/trials.py); ITI math intentionally reimplemented (inputs/units differ + read-time policy recompute) — **pinned by a bit-for-bit parity test** |
| Flag policies / `EntityFlag` (reversible, named, versioned) | **partial** | exclusions correctly become flags; **named-policy resolution hard-coded to `default_view_v1()`** (`flag_policies.parquet` authored but never read); two resolvers can drift; policy applied twice on inferential path |
| `AnalysisRun` + `EntityFeature` persistence (behavior) | **full** | [runs.py](../src/argus/runs.py), [features.py](../src/argus/features.py) (12 compute_* wrappers); `parent_run_id` always None |
| **Photometry `compute_*` / `EntityFeature` path** | **gap** | zero photometry `compute_*` wrappers; photometry scalars have no `AnalysisRun` path today — provenance contract is behavior-only |
| `aggregate` / hierarchical means (scalar) | **full** | [aggregate.py](../src/argus/aggregate.py) delegates to `mp_analysis._hierarchical_means`; only `[trial,session,animal]` chain wired |
| `aggregate_trace` / `summarize_epochs` (photometry reduction) | **full** | Phase-9.5; pins B3/B4; `drop_entity` only missing-policy |
| Named grids (`sampled_time_axis`, content-hashed) | **full** | [grids.py](../src/argus/grids.py); ad-hoc `window=` off-by-one vs grid axis (ADR-035) |
| Projection / resampling layer | **gap** *(deferred)* | unbuilt half of "separate alignment from resampling"; `projection_id` always None; rate mismatch raises `ProjectionRequiredError`; trigger = first cross-rate consumer (DEFERRED #25) |
| Exactly-two viz functions | **full** | [viz.py](../src/argus/viz.py); ADR-034 reverted proliferation |
| `validate_canonical_tables` / audit | **partial** | checks Phase 1–3 tables; Phase-6/8 FK checks not re-validated read-side; `AuditReport.dropped_by_flags` never populated |
| `mp_analysis` math leaf | **full** | clean leaf; all behavioral math delegated-to |
| `photometry_analysis` math leaf | **full** | clean DAG; `EpochData` is the S3 keystone |
| Catalog semantic layer + `photometry:` routing | **full** | routing in the AI/skill layer; no column mappings in catalogs |
| Task-schema anchors | **full** | one residual: `first_after_anchor` hardcodes `response_time_s` (no reference-anchor column) |
| Context / AI layer (4 docs/domain) | **full** | behavioral docs dual-path; **photometry context docs migrated ARGUS-native (2026-06-08)** |
| Notebook/skill-through-ARGUS | **full** | both `_argus` notebooks ARGUS-native; **skills + rules refactored ARGUS-native (2026-06-04)**; legacy reference notebooks deleted-on-branch to resolve |
| Append-only partitioned writes | **partial** | `entity_features` are run-partitioned & never overwritten; **ingest uses whole-table read-modify-rewrite**, not the `table_partitions` manifest (Horizon 3) |
| `DraftRun`/promotion lifecycle, non-scalar artifacts (Phase 10) | **deferred** | absent by design (ADR-007 / Horizon 3); `read_draft_artifact` is the scalar-table stop-gap |

### 6.3 Boundary integrity — where it holds, where it leaks

**Holds (affirm and keep):** no reverse imports (zero `import argus` in either leaf); `argus.viz` is exactly two functions; no `trial_number`/row-position joins in `argus/` code; the canonical scalar-feature write path goes through `AnalysisRun`; the single notebook eyeball-bypass is correctly scoped and `# argus-bypass-ok:`-flagged.

**Confirmed leaks (fix):**
1. ~~Front-end bypass~~ — **closed 2026-06-08.** The `.claude` refactor + photometry context-doc migration route skills/rules/context docs through ARGUS; verified no surviving legacy-load instruction (every `.claude/` legacy mention is the `ds.*` surface or an explicit prohibition). The edit-time hook (`argus-boundary-guard.sh`) covers new edits; a one-time CI grep sweep for any pre-existing bypass text *outside* `.claude/` remains (§8-A).
2. ~~ITI math in `argus/views/trials.py`~~ — **guarded 2026-06-08.** The reinforcement/`iti_s`/`log_iti_s` formula is intentionally reimplemented on the canonical columns (inputs/units differ from the leaf, and ARGUS materializes `reinforcement_time_s` for the read-time policy-aware recompute, so clean delegation isn't possible without touching frozen leaf math). It is now **pinned bit-for-bit to the Matlab-validated `mp_analysis.io._derived._compute_iti`** by `test_argus_iti_formula_matches_leaf_compute_iti_bit_for_bit`, so it can no longer silently drift.

**Risks (harden):** `aggregate()` globs `entity_features` partitions directly with a bare `except` (bypasses the canonical reader, can null provenance silently); `save_table`/`draft_artifacts` is a second non-canonical persistence channel (ADR-040 stop-gap); photometry has no provenance path (above); duplicate legacy-vs-ARGUS photometry I/O paths coexist (intended Horizon-1 parity duplication); the legacy reference notebooks are deleted on-branch, contradicting the decision log.

### 6.4 What is needed vs not needed

- **KEEP (the architecture, not debt):** both math leaves and all their domain figures; the frozen cross-validation anchors — `mp_analysis.load_experiment`/`data_quality_report`, `photometry_analysis.load_session`/`load_experiment`/`extract_epochs`/`get_signals`, and the `extract_all → data/photometry_sessions/` path (they keep B1–B5 + Matlab crossval green; **quarantine via `@deprecated` + hook, never delete** — hard rule #2; exception: `get_signals` is KEEP as an internal `PhotometrySession` method, *not* `@deprecated`, since ARGUS's validated path calls it); `CONDITION_COLORS` (internal, backs `condition_color`).
- **QUARANTINE (neutralize, don't delete):** the replaced I/O above — the asymmetric `@deprecated` set is now **complete** (`extract_epochs`, `quality_report`, and the four `trial_number`-join helpers carry `@deprecated`; `get_signals` stays KEEP — internal method, see §4); the legacy reference notebooks — restore-with-banner or write an ADR authorizing deletion (don't leave git silently contradicting the decision log).
- **REMOVE (genuinely not needed):** ~~the 8-skill + 2-rule legacy bypass instructions~~ (**done** — the `.claude` refactor + photometry context-doc migration replaced them with the ARGUS surface); `photometry_analysis.integration.load_integrated_session` (**removed** — was the one clean deletion); internal duplication (5+ `_append_dedup` writers → one; 3 git-SHA helpers → one; dead `_current_feature_versions`, `_compute_wall_clock_offset_s`, `streams.py` discarded `software_version`).
- **OUT OF SCOPE NOW (don't build, don't treat as a gap):** §7.

---

## 7. Explicitly deferred / out of scope (do not build; do not count as gaps)

These are reserved or deferred **by decision**, each with a trigger. The unified design must not treat them as missing.

| Item | Why deferred | Trigger to revisit |
|---|---|---|
| **Non-scalar artifact layer + general modeling** (`analysis_artifacts.parquet`, `feature_matrices`, `build_feature_matrix`/`fit_model`/`fit_residual_model`, `ModelSpec`/`ResidualModelSpec`) | ADR-007 — artifact lineage only matters at publication time. The *specific* ITI-mediation feature already writes with provenance; only the *general* framework is deferred. | Publishing an analysis that needs artifact lineage. `read_draft_artifact` (ADR-040) is the scalar-table stop-gap to migrate then. |
| **Projection / resampling layer** (`ProjectionSpec`, `projection_specs.parquet`, `PROJECTORS`, projection cache) | Single-rate 100 Hz pilot needs no resampling; building it now would be dead code. | First cross-rate consumer (video pose @30 Hz, LFP, spike-rate). |
| **`DraftRun`/promotion lifecycle, function-bound `promote_run`, `PolicySet` bundles, full append-only partition manifests** | Horizon 3 operational hardening. | Lab handoff / multi-contributor / publication-grade provenance demand. |
| **`approve_alignment` human-approval workflow** | All photometry currently auto-`provisional`; the loader already refuses `failed`. | Publication-grade photometry claims (the 61–72 ms residuals are surfaced as warnings now). |
| **CI / automated regression gate** | Solo developer; a CI built today would skip B3/B4 (861 MB `.doric` uncommitted). Gate enforced manually per-step. | 2nd contributor or lab handoff (DEFERRED #33). |
| **Named flag policies beyond `default_view_v1`** (`strict_qc_v1`, `exploratory_include_review_v1`), additional `relate` kinds, `nan_with_mask` snippet policy, configurable hierarchy chains | No current consumer; the frozen reducers aren't NaN-aware. | A concrete analysis that needs them. |
| **Video / pose / spikes / units / LFP modalities; omics; cross-experiment harmonization** | Horizon 2; outside the behavior+photometry slice. The spec *reserves* their signatures so later work doesn't fork the framework — keep the seams, don't build the bodies. | Each modality's onboarding. |

---

## 8. The cleanup / refactor backlog (toward one honest system)

Derived from §6. This is the work that turns "engine + half-migrated skin" into "one system." Ordered by leverage. **The non-negotiable constraint throughout: never rewrite frozen math; never delete a parity anchor — quarantine it.**

**A. Close the front-end bypass — DONE (2026-06-04 `.claude` refactor + 2026-06-08 context migration).** Remaining sub-items are housekeeping, not bypass:
1. ✅ Skills refactored to 7 intent-verb skills (`analyze`/`ask`/`summarize`/`onboard`/`notebook`/`guide`/`validate`) + 3 merged code-gen rules, routing behavioral analysis through `ds.view('trials', flag_policy='default_view_v1')` and photometry through `ds.snippets`+`aggregate_trace`/`summarize_epochs`/`plot_group_snippets`/`ds.quality_report`. (The old `new-notebook`/`help-scientist`/`review-analysis` roles are now `notebook`/`guide`/`validate`, derived from the two `_argus.py` notebooks.)
2. ✅ The four photometry context docs migrated ARGUS-native (mirroring the ADR-033 behavioral treatment) so AI-generated code discovers the through-ARGUS surface.
3. **Pending:** a one-time CI grep sweep for any pre-existing bypass text *outside* `.claude/` (the edit-time hook only catches new edits).
4. Photometry **quarantine** — **done**: `@deprecated` now covers `extract_epochs`, `quality_report`, and the four `trial_number`-join helpers (`enrich_events`, `merge_epoch_behavior`, `signal_behavior_correlation`, `signal_behavior_by_group`); `get_signals` is KEEP (internal `PhotometrySession` method ARGUS's validated path uses — BOUNDARY #8). **Still pending:** the one-time CI grep sweep for pre-existing skill/notebook text (the edit-time hook can't catch it).
5. Resolve the deleted legacy notebooks (restore-with-banner or ADR) and repoint the dangling references (e.g. to `tests/regression_v035/test_argus_parity.py`, where parity actually lives).

**B. Engine seams & consistency (medium leverage):**
6. Decide the photometry provenance design: add photometry `compute_*` wrappers (mirroring behavioral) **or** explicitly document that photometry scalars stay outside `entity_features` for now.
7. Collapse the two flag-policy resolvers into one (`flags.apply_flag_policy`), fix the double-apply / dropped-count-at-wrong-layer issue, and either wire named-policy resolution to `flag_policies.parquet` or mark the authoring API explicitly deferred.
8. ✅ Canonical-view derived-formula duplications in `views/trials.py` — **done (2026-06-08).** Both intentional reimplementations are now pinned bit-for-bit to their Matlab-validated leaves by parity tests (delegation rejected — the leaves read legacy `*_ts` columns/ms and ARGUS reads canonical `*_time_s`/`well_off` events, so delegating would force an adapter touching frozen leaf math): `test_argus_iti_formula_matches_leaf_compute_iti_bit_for_bit` (ITI/`reinforcement_time_s`) and `test_argus_sampled_both_wells_matches_leaf_compute_bit_for_bit` (`sampled_both_wells`).
9. Route `aggregate()`'s feature-version lookup through the canonical reader and narrow its bare `except`.
10. Hoist the 5+ `_append_dedup` writers and 3 git-SHA helpers into one shared helper each; delete the verified-dead code. (`load_integrated_session` removed.)
11. Add `CatalogValidationError` to the package `__init__` export for parity with the other 14 errors; populate `AuditReport.dropped_by_flags`.

**C. Doc & state hygiene (low risk, high navigational value):**
12. **Obsolete (2026-06).** Earlier backlog references to `outputs/S9_CLAUDE_CHANGESET.md`, `docs/CLEANUP_PLAN.md`, and a `phase-9.5-complete` git tag are dead — those artifacts were removed in the 2026-06-04 docs cleanup and will not be recreated. The frozen `dev/migration_horizon1/` trackers disclaim their own internal dead links in that folder's README.
13. Fix the stale "merge not implemented" comments in `ingest/metadata.py`. *(The `MP_ANALYSIS_CONSOLIDATION_INVENTORY` reconciliation is moot — that inventory doc was deleted in the 2026-06-04 cleanup.)*
14. ✅ **Done (2026-06).** The docs 3-layer reorg (lab `guides/` + dev `dev/` + the durable flat refs) is live.

**D. Spec-contradiction resolutions to pin (record once, in OPEN_QUESTIONS / a journal):**
15. Error taxonomy name disagreement between the two spec docs (`AlignmentNotApprovedError` vs `AlignmentError`, etc.) — the implementation follows `FUNCTIONS_AND_OBJECTS_SPEC`; record the alias.
16. `promote_run` default policy disagreement (`PublicationPolicy` vs `DefaultExploratoryPolicy`) — pin the strict default when Horizon 3 opens.
17. `validate_canonical_tables` is a boundary-doc/implementation name, not a spec signature (the spec mandates a `validation.py` module + 12 checks) — record the naming origin so the audit baseline attributes it correctly.

---

## 9. Appendix A — canonical tables (grain & role)

The durable record. Written by ingest/runs, read only through `read_table` (pandera-validated). Heavy signal data lives in the per-session HDF5 store, **not** in Parquet.

| Table | Grain | Role |
|---|---|---|
| `raw_files` | one immutable raw file | content-hash identity (`RF_<sha256[:16]>`); folder is never identity |
| `ingest_runs` | one import/build action | ingest-side provenance anchor |
| `session_source_files` | session ↔ raw file | the canonical replacement for folder co-location |
| `source_record_map` | canonical entity ↔ source row | per-entity lineage back to raw file + row |
| `groups`/`animals`/`tasks`/`sessions`/`session_subjects`/`interventions` | metadata | who/what/when; `session_subjects` even for single-animal sessions |
| `task_schemas` | one event role per task | anchors + cardinality/missing/reduction; drives the trials view |
| `intervals` | one bounded span (trial or block) | half-open `[start,end)`; `trial`/`block` are `interval_type` subtypes |
| `events` | one point event | session-seconds timestamps |
| `entity_relations` | one directed typed relation | the **only** cross-grain join (`child_of`/`contains`/`within`/`nearest_preceding`) |
| `entity_flags` | one (entity, flag) | reversible exclusions/QC; never delete canonical rows |
| `flag_policies` | one named policy | versioned flag→action rules (authored; `default_view_v1` is the only one consulted today) |
| `entity_features` | one scalar per (entity, feature, version) | durable scalars; partitioned by `run_id`, append-only |
| `feature_registry` | one feature name | controlled vocabulary |
| `analysis_runs` | one derived-output run | provenance: code/git/env + composite `input_hash` + flag policy |
| `view_manifest` | one view build | source-table hashes + feature versions → freshness checking |
| `clock_sources`/`clock_transforms`/`session_alignment` | per-session clock | native→session-time mapping + status (`provisional`/`failed`) |
| `streams` | one (session, channel) | stream registry; `backend_path` into the HDF5 store (never a notebook path) |
| `analysis_grids` | one named grid | content-hashed `sampled_time_axis`; resampling-free snippet axis |
| `dataset_manifest.json` | dataset | top-level integrity anchor |
| *(deferred)* `analysis_artifacts`, `feature_matrices`, `projection_specs`, `table_partitions`, `units` | — | Phase 10 / projection layer / Horizon 2 — **not built** |

## 10. Appendix B — the public API surface (`from argus import ...`)

`Dataset` · `Selection`/`AuditReport` · `Grouping`/`TrialGrouping`/`IntervalGrouping`/`EventGrouping` · `AggregatedMeasure`/`aggregate` · `AggregatedTrace`/`aggregate_trace`/`summarize_epochs` · `session_quality_report` · `AnalysisRunHandle`/`FeatureRecord`/`EntityFeatureRow` + feature registry + the 12 `compute_*` wrappers · `FlagPolicy`/`default_view_v1`/`apply_flag_policy`/`flag_entity`/`resolve_flag` · 14 `ArgusError` subclasses · `ValidationReport`/`validate_canonical_tables` · `plot_group_features`/`plot_group_snippets` · `resolve_data_root`/`ARGUS_DATA_ROOT_ENV`. (Verified against [`src/argus/__init__.py`](../src/argus/__init__.py).)

**Constraining ADRs:** ADR-006 (12 stages → 10 phases / 3 horizons) · ADR-007 (Phase 10 deferred) · ADR-020 (design folder = SSOT; per-step protocol) · ADR-026 (catalog same-day policy) · ADR-033 (mp tier inventory) · ADR-034 (`argus.viz` = exactly 2 functions) · ADR-039/041/042/043 (clock re-parameterization; `build_dataset`; `ARGUS_DATA_ROOT`; raw under data root) · ADR-040 (Phase 9.5 + bypass-surface reshape).

## 11. Provenance & honesty note

**How this document was produced.** A multi-agent reverse-engineering pass read the full source of `src/argus/`, `src/mp_analysis/`, `src/photometry_analysis/`, the catalogs/context/task-schemas, the skills/notebooks/how-tos, and the supervisor spec, producing one structured dossier per subsystem plus a boundary-integrity audit, an end-to-end dataflow trace, and the target-vs-current gap matrix. Findings carrying file:line evidence were spot-confirmed by reading source.

**Verified directly by the author** (not just reported): the public API export ([`src/argus/__init__.py`](../src/argus/__init__.py) shows `aggregate_trace`/`summarize_epochs`/`plot_group_snippets`/`session_quality_report` shipped); the readiness verdict and gap list (the Horizon-1 readiness audit, since archived); the Phase 9.5 plan and completion declaration (the migration journal, archived at [`docs/dev/migration_horizon1/ARGUS_v0.35_PROGRESS.md`](dev/migration_horizon1/ARGUS_v0.35_PROGRESS.md)); the deletion of both legacy notebooks (git status: `D notebooks/clonidine_pilot.py`, `D notebooks/photometry_mp_pilot.py`); the boundary thesis ([ARGUS_BOUNDARY.md](ARGUS_BOUNDARY.md)). **Re-confirmed by grep for this document:** (at the 2026-06-04 snapshot) **8** skills carried legacy backend-load calls and only `analyze-photometry` imported `argus`/`Dataset`, and all **4** photometry context docs contained **0** ARGUS mentions — **both superseded 2026-06-08** by the `.claude` refactor + photometry context-doc migration (§4.C/§4.D, §6.3); `photometry_analysis.integration.load_integrated_session` has **0** callers (the one clean deletion); `argus.viz` defines exactly **two** `plot_*` functions.

**Reported by the reverse-engineering pass and treated as accurate but not independently re-run here:** the internal-duplication counts (5+ `_append_dedup` writers, 3 git-SHA helpers, the named dead methods); the exact per-skill bypass line numbers. Confirm these with a quick grep before acting on the §8-B backlog — none changes the overall verdict.

**The single most important caveat:** "Horizon 1 complete" is precise only as **"Horizon-1 core (Phases 0–9) + Phase 9.5 complete; Phase 10 deferred per ADR-007"** — the engine is correct and verified, and **as of 2026-06-08 the §8-A front-end migration has landed** (skills/rules refactored 2026-06-04 + photometry context docs migrated), so the system is now fronted through ARGUS; the residuals are housekeeping (deleted legacy reference notebooks; a one-time CI grep sweep), not a bypass.
