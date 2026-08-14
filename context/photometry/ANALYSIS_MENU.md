# Photometry Analysis Menu

> **AI-context layer.** The ARGUS skills read this when writing your analysis code — you don't open it directly. Human how-tos live in [`docs/guides/`](../../docs/guides/).

Available analyses for fiber photometry experiments. Ask any of these in plain language and the system writes the analysis into your notebook.

Everything runs **through ARGUS**: data is read via the `Dataset` facade (`ds.snippets`, `ds.quality_report`, …), events are anchored by typed ID, and behaviour splits use `ds.event_trial_features` (never `trial_number`). All parameters (channels, events, windows, preprocessing, baseline) come from the experiment's YAML catalog — nothing is hardcoded. The *"Powered by"* line names the ARGUS surface each analysis uses; full signatures are in [`FUNCTION_REGISTRY.md`](FUNCTION_REGISTRY.md).

> First step for any photometry session: `register_default_grids(ds)`, then a QC check (below). Today's pilot sessions are `provisional` alignment → snippets use `alignment_policy="allow_provisional"`.

---

## Quality and Diagnostics (do this first)

**"Run a quality check on this session"**
Per-channel SNR, bleaching, saturation, and alignment residual — with warnings.
*Powered by:* `ds.quality_report(session_id)`

**"Compare signal quality across all sessions"**
Run the QC report per session and tabulate `alignment_quality` / `signal_quality`.
*Powered by:* `ds.quality_report(session_id)` per session

---

## Peri-Event Analyses (PETH)

**"Show me the dopamine response aligned to [event]"**
Mean trace + SEM aligned to any event (tone onset, reward/well entry, cue). Baseline-normalized per epoch.
*Powered by:* `ds.snippets(sel, streams=[...], grid=...)` → `plot_group_snippets(...)`

**"Show me the response to wins vs losses"**
Overlaid mean ± SEM for two trial groups, split by a behavioural feature attached via typed IDs.
*Powered by:* `ds.event_trial_features(sel, ["outcome"])` → per-group `ds.snippets(...)` → `aggregate_trace(...)` / `plot_group_snippets(...)`

**"Compare responses to different events"**
Overlaid PETHs anchored to different event types (e.g. tone vs well entry).
*Powered by:* one `ds.snippets(grid=...)` per event type → `plot_group_snippets(...)`

---

## Per-Trial Metrics

**"Give me peak amplitude / latency / AUC per trial"**
Per-trial scalar metrics over the epoch window.
*Powered by:* `summarize_epochs(batch)` → `[peak_amplitude, peak_latency, mean_in_window, auc]`

**"Show me the peak amplitude distribution by condition"**
Per-subject metric summarized and plotted by condition.
*Powered by:* `summarize_epochs(batch)` → `ds.aggregate(...)` → `plot_group_features(...)`

---

## Group Analyses

**"Compare the group average across animals"**
Hierarchical mean PETH (trial → session → animal) with SEM across animals.
*Powered by:* `ds.snippets(...)` (all animals) → `aggregate_trace(batch, by="animal")` → `plot_group_snippets(batch, by="animal")`

---

## Behavioural Integration (the ARGUS way)

**"Split the PETH by win-stay instead of outcome"**
Attach the behavioural feature to each event **by typed ID** (event → parent trial), then build one PETH per group.
*Powered by:* `ds.event_trial_features(sel, ["win_stay"])` → per-group `ds.snippets(...)` → `aggregate_trace(...)`

**"How does ITI relate to the dopamine response?"**
Join per-trial epoch metrics with the trial's ITI by typed ID, then correlate or bin.
*Powered by:* `summarize_epochs(batch)` + `ds.event_trial_features(sel, ["iti"])`, joined on `event_id`/`trial_id`

**"Is dopamine response correlated with win-stay behaviour?"**
Correlate a per-trial photometry metric with a behavioural feature from the joined frame.
*Powered by:* `summarize_epochs(batch)` + `ds.event_trial_features(...)` → correlation on the joined frame

---

## Statistical Tests

Run on data obtained through ARGUS (`ds.snippets` / `summarize_epochs`); the frozen domain stats live in `photometry_analysis.stats`.

**"Is the signal during reward different from baseline?"**
Paired t-test (or Wilcoxon) of mean signal in an event window vs a baseline window.
*Powered by:* `photometry_analysis.stats.test_event_vs_baseline(...)` on ARGUS snippets

**"Are wins and losses statistically different?"**
Windowed t-test, or a cluster-permutation test across timepoints (multiple-comparison corrected).
*Powered by:* `test_trial_types(method="t_test" | "permutation")`

**"Is there a time × condition interaction?"**
Repeated-measures ANOVA on time-binned peri-event data.
*Powered by:* `anova_epoch_binned(...)`

**"Compare photometry between groups of animals"**
Independent t-test / Mann-Whitney on per-subject summaries.
*Powered by:* `test_between_groups(...)`

---

## Signal–Signal Correlation

**"How does VS dopamine correlate with DS dopamine?"**
Cross-correlation of continuous channels (with lag), or per-timepoint correlation in event windows.
*Powered by:* `photometry_analysis.correlation.cross_correlation(...)` / `epoch_correlation(...)` on ARGUS streams

**"Does VS track DS across the session?"**
Sliding-window correlation over the session.
*Powered by:* `sliding_correlation(...)`

---

## Advanced figures (via `/ask`)

The richer single-session figures — trial-by-trial **waterfall** and 3D "mountain-range", full-session traces, channel/preprocessing comparison panels — live in `photometry_analysis.viz` (the leaf domain figures, kept by design). They operate on the leaf `EpochData`/`PhotometrySession`, so a clean one-line ARGUS bridge isn't wired yet; ask via `/ask` and the system adapts a ARGUS `SnippetBatch` for them.

*Leaf figures:* `plot_peth_with_waterfall`, `plot_waterfall` / `plot_waterfall_3d`, `plot_session_trace`, `plot_channel_comparison`, `plot_signal_quality`, `plot_preprocessing_comparison`.

---

## Preprocessing

Preprocessing (dF/F, detrending, isosbestic correction) is applied by **ARGUS ingest** from the catalog's `preprocessing` block — the `{channel}_dff` streams are derived once into the canonical store, and `ds.snippets` reads them. To try a different method, change the catalog's `preprocessing.method` and rebuild (`python scripts/build_dataset.py`); the frozen math is `photometry_analysis.preprocessing.preprocess(...)`.
