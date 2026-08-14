# Analysis Menu

> **AI-context layer.** The ARGUS skills read this when writing your analysis code — you don't open it directly. Human how-tos live in [`docs/guides/`](../../docs/guides/).

Available analyses for matching pennies experiments. Ask any of these questions (or variations) and the system will generate the appropriate figures and statistics.

All analyses read parameters (bin sizes, ITI ranges, WSLS variant, etc.) from the experiment's YAML catalog — nothing is hardcoded. To change analysis parameters for a specific experiment, edit its catalog file in `catalogs/`.

**How to read each item.** Every entry gives a **ARGUS path** — the canonical pipeline through `Dataset` / `Selection` / `Grouping` / registered `compute_*` functions, with provenance captured automatically and results durable via `entity_features.parquet` or `save_table`. **Always write the ARGUS path.** See [`docs/guides/HOW_TO_ANALYZE_VIA_ARGUS.md`](../../docs/guides/HOW_TO_ANALYZE_VIA_ARGUS.md) for the canonical pattern.

A **Legacy path** line appears only as a fallback for the handful of items where no ARGUS one-liner exists yet; it composes the validated `mp_analysis` leaf functions directly (those leaves are KEEP-tier and not going away). Prefer it over inventing new code — but never use it to bypass the boundary: data still comes through `Dataset`, exclusions still go through the flag policy, and cross-grain joins still use typed IDs (never `merge on='trial_number'`, never `load_experiment` / `data_quality_report`). The deprecation / KEEP-vs-DEPRECATE policy is documented once in [`FUNCTION_REGISTRY.md`](FUNCTION_REGISTRY.md).

---

## Comparing Conditions

**How does [metric] compare between conditions across trials?**
Line plot showing how a metric evolves within a session, one line per condition with SEM error bars. Good for seeing whether an effect emerges early or late.

*Output:* Single figure with x = trial bin, y = metric mean ± SEM, one colored line per condition.
*ARGUS path:* `sel.bucket_consecutive(size, within='session', order_by='trial_number_in_session')` → `ds.aggregate(grouping, metric=<feature_name>, by=['condition'], hierarchy=['trial','session','animal'])` → `argus.plot_group_features(measure, x='trial_bin', y='mean', group='condition')`. The plot function follows the canonical spec signature (`FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md:1045`); see [ADR-034](../../docs/dev/ARGUS_v0.35_DECISIONS.md) for the anti-wrapper rule that keeps ARGUS's viz surface to two functions only (`plot_group_features` for behavior, `plot_group_snippets` for photometry — Phase 8).
*Legacy path:* `compute_trial_bin_means()` → `plot_trial_binned()`

- "Show me win-stay across trial bins for each condition"
- "Compare performance between drug and no-drug over the session"
- "How does lose-switch change over trials?"

**How does [metric] change over time within a session?**
Same as above but with elapsed minutes on the x-axis instead of trial number. Good for detecting time-on-task effects (fatigue, satiation, drug onset/offset).

*Output:* Single figure with x = elapsed minutes, y = metric mean ± SEM, one colored line per condition.
*ARGUS path:* not yet — `bucket_consecutive` is value-based on trial-number; time-bin grouping doesn't have a one-liner equivalent. Either use the legacy path, or compute `time_bin = floor(session_elapsed_time_s / bin_seconds)` as a series and pass it to `ds.aggregate(metric=series, by=['condition', 'time_bin'], ...)`. Trigger to formalize: first user needs it.
*Legacy path:* `compute_time_bin_means()` → `plot_time_binned()`

- "Plot lose-switch over session time for both conditions"
- "Does performance drift as the session goes on?"

**Show me multiple metrics at once**
Grid of subplots showing several metrics side-by-side, either trial-binned or time-binned. Gives a comprehensive overview in a single figure.

*Output:* N-panel subplot grid (default 3 columns), each panel showing one metric with condition lines.
*ARGUS path:* loop over feature_names, build per-metric `AggregatedMeasure`s, hand to `mp_viz.plot_metric_grid` (the multi-panel grid stays in `mp_analysis.viz` by design per [ADR-034](../../docs/dev/ARGUS_v0.35_DECISIONS.md) — ARGUS's viz surface ships only the canonical `plot_group_features` / `plot_group_snippets`; rich multi-panel figures are explicitly relegated to lower priority per `MIGRATION_PLAN_v0.35.md:314`).
*Legacy path:* `plot_metric_grid()`

- "Show me all the standard metrics across trial bins"
- "Give me a multi-panel overview of how metrics change over time"

---

## ITI Analysis

**What does the ITI regression look like for [metric]?**
Multi-panel diagnostic figure showing how behavior depends on the time between trials. This is the core analysis — it reveals whether short vs. long delays change strategy.

*Output:* 4-panel figure per metric: (1) ITI histogram by condition, (2) ITI CDF with KS test annotation, (3) scatter + polynomial regression curve per condition, (4) trial counts per ITI bin.
*ARGUS path:* open an `AnalysisRunHandle`; call `compute_condition_iti_binned(ds, sel, run=run, metric=..., condition=..., iti_params=...)` per condition + `compute_condition_iti_regression(ds, sel, run=run, metric=..., conditions=[...], iti_params=...)`. Both write to `data/draft_artifacts/<run_id>/` via `run.save_table(...)`. Reading back from a notebook is gated on a stop-gap reader (hard rule #4 forbids `pd.read_parquet`); until that lands, use the legacy path for the figure and inspect the `MANIFEST.json` for provenance.
*Legacy path:* `run_iti_analysis()` → `plot_iti_full()`

- "Show me the ITI regression for lose-switch"
- "How does win-stay depend on inter-trial interval?"
- "Plot the ITI analysis for both conditions"

**Is the drug effect on [metric] mediated by ITI?**
Decomposes the treatment effect into: (1) what the ITI shift alone would predict, and (2) the direct behavioral effect independent of timing. Answers whether the drug changed behavior because it made animals slower, or because it directly altered their strategy.

*Output:* Summary table with three t-tests (observed, ITI-predicted, direct effect) and a plain-English interpretation.
*ARGUS path:* `compute_subject_iti_mediation(ds, sel, run=run, metric=..., baseline_condition=..., treatment_condition=..., iti_params=...)` writes 4 per-animal `entity_features` (`subject_iti_observed[baseline]`, `subject_iti_observed[treatment]`, `subject_iti_predicted`, `subject_iti_direct_effect`) + 2 cohort t-test tables via `save_table`. Read per-animal slots via `ds.features(animals_sel, name, version=...)`; see [`notebooks/examples/clonidine_pilot_argus.py`](../../notebooks/examples/clonidine_pilot_argus.py) cell `q_b1_subject_features_via_argus` for the version-discovery pattern.
*Legacy path:* `iti_mediated_effect()`

- "Is the clonidine effect on lose-switch explained by ITI changes?"
- "Separate the ITI-mediated and direct effects on win-stay"

**Compare the area under the ITI regression curve between conditions**
Per-animal AUC comparison — a single number capturing the overall ITI-behavior relationship for each animal in each condition. Good for statistical comparison.

*Output:* Per-animal AUC table, percent change, and one-sample t-test on percent AUC change.
*ARGUS path:* `compute_subject_iti_auc(ds, sel, run=run, metric=..., condition=..., iti_params=...)` per condition → `compute_subject_iti_auc_pct_change(ds, sel, run=run, metric=..., baseline_condition=..., treatment_condition=..., iti_params=...)`. Each writes per-animal `entity_features`; read via `ds.features(...)`. The cohort t-test is a one-liner on the resulting per-animal vector.
*Legacy path:* `auc_comparison()` → paired statistics

- "Compare the AUC of ITI curves between conditions"
- "Is the ITI regression area different with treatment?"

---

## Statistical Tests

**Is there a significant difference in [metric] between conditions?**
Within-subject comparison of session-level metrics. Shows individual animal data so you can see whether the effect is consistent or driven by outliers.

*Output:* Violin plot with individual animal dots and within-subject connecting lines, plus paired t-test results (t-statistic, p-value, 95% CI).
*ARGUS path:* read per-session features via `ds.features(sel_sessions, 'session_<metric>')`; collapse to per-animal via groupby on `animal_id`; hand to `mp_stats.paired_ttest` + `mp_viz.plot_group_summary` (violin plots stay in `mp_analysis.viz` per [ADR-034](../../docs/dev/ARGUS_v0.35_DECISIONS.md) — they are not wrapped into ARGUS by design).
*Legacy path:* `paired_ttest()` → `plot_group_summary()`

- "Is session performance significantly different between conditions?"
- "Test whether clonidine affects entropy"
- "Compare win-stay rates between drug and no-drug"

---

## Individual Animals

**How does each animal respond to the treatment?**
Per-animal connecting lines across conditions, showing whether the effect is consistent or driven by outliers. Essential for small-N studies.

*Output:* Grouped error-bar or dot plot with per-animal connecting lines across conditions.
*ARGUS path:* read per-animal features (`subject_iti_*` etc.) or per-session features via `ds.features(...)`; reshape to (animal × condition) wide; hand to `mp_viz.plot_errorbar_comparison` or `plot_group_summary`.
*Legacy path:* `grouped_summary()` → `plot_errorbar_comparison()` or `plot_group_summary()`

- "Show me individual animal responses for lose-switch"
- "Do all animals respond the same way to clonidine?"
- "Plot per-animal performance across conditions"

---

## Session Overview

**Show me the experiment timeline**
Multi-panel figure showing session-level metrics over the experiment's calendar, with condition periods marked. Good for spotting trends, outliers, or adaptation effects across the entire experiment.

*Output:* One subplot per metric (performance, entropy, win-stay, lose-switch, trial count), x-axis = session dates, one line per animal, condition background shading.
*ARGUS path:* read per-session features via `ds.features(sel_sessions, [...])` for the 5 session-grain features baked in Phase 7 (`session_performance`, `session_entropy`, `session_prob_r`, `session_prob_win_stay`, `session_prob_lose_switch`); join with `sessions.parquet` for session dates + conditions; hand to `mp_viz.plot_session_overview` (multi-panel session-overview figure stays in `mp_analysis.viz` per [ADR-034](../../docs/dev/ARGUS_v0.35_DECISIONS.md) — not wrapped into ARGUS by design).
*Legacy path:* `add_session_metrics()` → `plot_session_overview()`

- "Give me a session overview"
- "Show how metrics change across the experiment timeline"

---

## Data Quality

**Is my data complete and correct?**
Cross-references raw CSV files, catalog expectations, and loaded data to surface issues: missing sessions, excluded animals, filtered sessions, duplicate files, unlabeled dates.

*Output:* Formatted report with issue counts, session matrix (animals × dates), and detailed issue lists.
*ARGUS path:* `from argus import validate_canonical_tables; r = validate_canonical_tables(ds.root); print(r.ok, r.errors, r.warnings, r.counts)`. For per-entity issues, scan `entity_flags.parquet` via `argus.tables.read_table` — every excluded session / artifact / low-quality flag is documented there with a `reason` field. This is *different* from legacy `data_quality_report`: ARGUS's view is post-ingest (canonical-tables-level), legacy is pre-ingest (file-level). Both have their use; until they converge, run both during ingest cycles.
*Legacy path:* `data_quality_report()`

- "Show me the data quality report"
- "Are there any missing sessions?"

---

## Custom Analysis

**Analyze a metric not in the standard set**
Any continuous column in the data (response time, reaction time, lick counts, etc.) can be summarized and compared between conditions using the same tools as the standard metrics.

*ARGUS path:* if the column is on the trials view, `ds.aggregate(grouping, metric='<column_name>', by=..., hierarchy=...)` works directly via the column path. If the metric is new (not on the view, not a registered feature), pass it as a `pd.Series` indexed by `trial_id`: `ds.aggregate(grouping, metric=my_series, ...)`. To make the new metric durable + audit-trackable, register it as a `compute_*` function in `src/argus/features.py` — see existing functions for the pattern, or ask the AI to scaffold one.
*Legacy path:* same patterns as standard metrics; pass any column name to `compute_trial_bin_means(..., metric_col='<column>')`.

- "What's the average response time per condition?"
- "Compare reaction times between drug and no-drug"
- "Show me init_time across trial bins"

**Answer a novel question**
Questions that combine metrics, require new computations, or go beyond the standard figures. The system writes new analysis code using the library functions.

*ARGUS path:* same shape as any analysis — start from `Dataset("data")`, build typed `Selection`s, use `ds.relate(...)` to cross entity kinds explicitly (never `merge on='trial_number'` — hard rule #3), aggregate or read features, audit. The HOW_TO doc's §1 shape diagram is the pattern.
*Legacy path:* compose `mp_analysis` functions ad-hoc; less rigorous, no provenance.

- "Is there an interaction between time-in-session and drug condition?"
- "How does choice probability change in the first 20 vs last 20 trials?"
- "What's the correlation between entropy and performance?"
