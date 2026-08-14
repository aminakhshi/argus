# ARGUS Boundary — what ARGUS is, what it isn't, and who owns what

*Read this once if you find yourself thinking "ARGUS does the analysis" or "ARGUS is replacing mp_analysis." Both are wrong. The math layer stays alive by design.*

Canonical source: [`ARGUS_Design_v0.35_MD/INTENT_SCOPE_OVERVIEW_v0.35.md`](dev/ARGUS_Design_v0.35_MD/INTENT_SCOPE_OVERVIEW_v0.35.md) and [`ARGUS_Design_v0.35_MD/AI_DESIGN_CONTEXT_v0.35.md`](dev/ARGUS_Design_v0.35_MD/AI_DESIGN_CONTEXT_v0.35.md). If this note disagrees with the design folder, the design folder wins.

---

## 1. What ARGUS is

ARGUS is a **safety + data-access + provenance layer**. Its purpose, from [INTENT_SCOPE_OVERVIEW_v0.35.md:5](dev/ARGUS_Design_v0.35_MD/INTENT_SCOPE_OVERVIEW_v0.35.md#L5):

> "A structured analysis layer that lets humans explore quickly, then promote useful analyses into durable, reproducible artifacts."

And from [INTENT_SCOPE_OVERVIEW_v0.35.md:29](dev/ARGUS_Design_v0.35_MD/INTENT_SCOPE_OVERVIEW_v0.35.md#L29):

> "The main threat is not code crashing. The main threat is code producing plausible but wrong results."

ARGUS exists to prevent specific failure modes: row-position joins between modalities, off-by-one trial indexing, misaligned clocks, silent resampling, hidden exclusions, stale views, and untraceable derived artifacts. It is a **boundary**, not a math library.

## 2. What ARGUS is not

- **Not a math library.** It does not compute WSLS, run regressions, fit mediation models, or implement ITI binning logic.
- **Not a plotting library.** Its viz surface is exactly two functions ([FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md:1044-1045](dev/ARGUS_Design_v0.35_MD/FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md#L1044)): `plot_group_features(result, x, y, group=None)` and `plot_group_snippets(batch, reducer, ...)`. Domain-specific multi-panel figures stay in `mp_analysis.viz` and `photometry_analysis.viz` **by design**, not as a gap to close ([MIGRATION_PLAN_v0.35.md:314](dev/ARGUS_Design_v0.35_MD/MIGRATION_PLAN_v0.35.md#L314): "Do not build before core works: ... every possible plotting wrapper.").
- **Not a replacement for `mp_analysis` or `photometry_analysis`.** Those packages are the Matlab-validated math leaves. Hard rule #1 of the migration: never rewrite math.
- **Not a notebook helper.** It is a structured layer with typed IDs, AnalysisRuns, flag policies, and view manifests. Convenience comes from disciplined primitives, not from collapsing the boundary.

## 3. What `argus/` owns

The canonical layer between data on disk and the math.

- **Typed entity IDs:** `trial_id` (resolves to `interval_id` with `interval_type='trial'`), `session_id`, `animal_id`, `interval_id`, `event_id`, `stream_id`.
- **Canonical tables:** `intervals.parquet`, `events.parquet`, `entity_relations.parquet`, `task_schemas.parquet`, `entity_flags.parquet`, `entity_features.parquet`, `analysis_runs.parquet`, `view_manifest.parquet`, `source_record_map.parquet`, `raw_files.parquet`.
- **Session time alignment:** canonical clocks; loaders refuse failed alignment for inferential analysis.
- **The public surface:** `Dataset`, `Selection`, `Grouping`, `Dataset.view(...)`, `Dataset.select(...)`, `Dataset.trials(...)`, `Dataset.relate(...)`, `Dataset.aggregate(...)`, `Dataset.begin_run(...)` / `AnalysisRun.finish()`, `validate_canonical_tables(...)`.
- **The two-function viz surface:** `argus.viz.plot_group_features` (ships), `argus.viz.plot_group_snippets` (Phase 8).
- **Registered `compute_*` wrappers** (e.g. `compute_subject_iti_mediation`): thin functions that read through `Dataset.view`, delegate math to `mp_analysis`/`photometry_analysis`, and record the result as an `EntityFeature` with `run_id` provenance. **They are wrappers, not math.**
- **Flag policies, view manifests, append-only partitioned writes, provenance hashing, audit reports.**

If a `argus/` module starts implementing a regression, a permutation test, or a peak-finder, it has crossed the boundary.

## 4. What `mp_analysis/` owns

The Matlab-validated behavioral math + domain-figure leaf.

- **Math:** WSLS / lose-switch / win-stay computation, response entropy, ITI quantile bins, ITI regression (`run_iti_analysis`), ITI mediation (`iti_mediated_effect`), AUC comparison, hierarchical means (`_hierarchical_means`), bootstrap CIs, Matlab cross-validation references.
- **Domain figures:** `plot_iti_full` (the 4-panel ITI figure), `plot_session_overview`, `plot_metric_grid`, `plot_trial_binned`, `condition_color` (Wong palette).
- **Legacy I/O:** `load_experiment`, `load_session` — DEPRECATE-tier in production, but kept callable because `tests/mp_analysis/test_crossval_*.py` and `tests/regression_v035/freeze_baseline.py` (B1, B5) use it as the **external anchor** that proves ARGUS is computing the right thing. See ADR-033 round-4 deliberation.
- **Catalog parsing**, statistics helpers, scientific tools the lab might wire into ARGUS later (KEEP-tier; not deprecated).

ARGUS `compute_*` functions call into here. Never the reverse.

## 5. What `photometry_analysis/` owns

The Matlab-validated photometry math + domain-figure leaf.

- **Math:** detrending (lowpass, polynomial, exponential, airPLS), IRLS isosbestic correction, normalization (dF/F, z-score, minmax), epoch extraction, peak/latency/AUC summary metrics, hierarchical group averaging, cluster-permutation tests, RM-ANOVA, cross-correlation, signal–behavior correlation.
- **Domain figures:** PETH plots, waterfall heatmaps, group PETH, violin/dot summaries, session traces, quality diagnostics.
- **Legacy I/O:** `.doric` and CSV loaders, HDF5 session-store I/O, TTL alignment, extraction pipeline.
- **Quality reports:** SNR, bleaching, saturation, alignment grading.

`photometry_analysis` may import from `mp_analysis`. Never the reverse. Neither imports from `argus`. ARGUS imports from both.

## 6. What notebooks own

Reading and presenting — nothing canonical.

- **Notebooks read through ARGUS**, not through `mp_io.load_experiment` or `h5py.File(...)`. The canonical pattern is `Dataset → Selection → Grouping → aggregate / features → audit`, then call `argus.viz.plot_group_features` or `mp_viz.plot_*` for figures.
- **Notebooks do not write canonical tables.** Drafts may land in scratch; durable scalar outputs go through `Dataset.begin_run(...) / run.finish()` so they land in `entity_features.parquet` with `run_id` provenance.
- **Notebooks may bypass ARGUS for explicit ARGUS-vs-legacy eyeball comparisons** (see `clonidine_pilot_argus.py` cell 9), flagged inline as a deliberate exception.
- **Notebooks do not invent task semantics, anchor names, exclusion policies, or resampling.** Anchors come from task schemas; exclusions go through `EntityFlag` + `FlagPolicy`; resampling goes through named `analysis_grids` + `projection_specs`.

If a notebook starts implementing math inline beyond a one-liner over an `AggregatedMeasure.frame`, that math belongs in `mp_analysis` or `photometry_analysis`, not in the notebook.

## 7. Why behavior parity does not mean "ARGUS equals `mp_analysis`"

When a journal says "B1 reproduces through ARGUS at < 1e-9," it means:

1. The data flowed through `Dataset.view('trials', flag_policy='default_view_v1')` — ARGUS's safety boundary.
2. The selection / grouping / hierarchy used typed entity IDs and `ds.aggregate` — ARGUS's primitives.
3. The math underneath was `mp_analysis.iti_analysis.iti_mediated_effect` (or equivalent) — **unchanged**, still the validated Matlab-cross-checked function.
4. The scalar result was recorded as an `EntityFeature` row with `run_id` provenance — ARGUS's durability contract.

The match at < 1e-9 proves the **wrapping** is correct. It does not prove (and is not intended to prove) that ARGUS has subsumed the math layer. The math layer is exactly as alive after parity as before. ADR-033's tier inventory makes this explicit: 14 KEEP-math-leaf + 14 KEEP-scientific-tool + 10 KEEP-tooling functions stay; only 3 user-facing wrappers are DEPRECATE-tier.

**Sloppy framings to avoid in journals, ADRs, and chat:**

- ❌ "ARGUS does B1 end-to-end" → ✅ "B1 flows through ARGUS's canonical loaders; math still runs in `mp_analysis`."
- ❌ "We're replacing `mp_analysis` with ARGUS" → ✅ "ARGUS sits on top of `mp_analysis` as a safety boundary."
- ❌ "Phase 9 closes the math migration" → ✅ "Phase 9 closes the photometry parity gate; the math libraries stay."

## 8. How to recognize future scope drift

Scope drift means the ARGUS/math boundary is collapsing. Stop and re-read this doc if you notice any of:

- **A function named `argus.<something>` contains a regression, bootstrap, permutation test, peak-finder, smoothing kernel, or anything matplotlib beyond axes-and-error-bars.** That math belongs in `mp_analysis` or `photometry_analysis`; the `argus/` function should delegate.
- **A new module under `src/argus/` reimplements something that already exists in `mp_analysis/` or `photometry_analysis/`** — even "just to make it cleaner." Hard rule #1: don't rewrite math.
- **A proposal to add a third or fourth viz function to `argus.viz`.** The canonical surface is two. Adding `plot_iti_*`, `plot_session_*`, `plot_metric_grid`, etc. to `argus/` was the exact mistake ADR-034 caught and reverted. Domain figures stay in the math packages.
- **A proposal to deprecate a `mp_analysis` or `photometry_analysis` function that ARGUS `compute_*` wrappers call into.** The leaf math is KEEP-tier permanently. Only user-facing wrappers ARGUS duplicates are DEPRECATE-tier.
- **An ADR or journal entry says "ARGUS now handles X" where X is a computation, not a data-access or provenance concern.** Re-frame: ARGUS provides the boundary; the math handles X.
- **Notebook code that uses `pd.read_parquet`, `h5py.File`, or `mp_io.load_experiment` outside the deliberate-bypass test-fixture pattern.** Hard rule #4: backends are accessed only through public loaders.
- **A claim that "ARGUS is finished" before all data modalities flow through it.** ARGUS is finished when every production analysis path reads through `Dataset` and writes through `AnalysisRun`. Until Phase 9 closes, photometry doesn't; that's not drift, that's the calendar.

When in doubt: the boundary is **ARGUS = data + safety + provenance; `mp_analysis` / `photometry_analysis` = math + domain figures**. If a change blurs that, it needs an ADR before it ships.
