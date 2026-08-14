# Photometry Function Registry

> **AI-context layer.** The ARGUS skills read this when writing your analysis code — you don't open it directly. Human how-tos live in [`docs/guides/`](../../docs/guides/).

Reference for photometry analysis **through ARGUS**, plus the underlying `photometry_analysis` math leaves that ARGUS delegates to.

**Which one to call?** For any new photometry analysis, use the **ARGUS `Dataset` surface** below (§1) — it reads the canonical session store, anchors on typed event IDs, and carries provenance. The `photometry_analysis` package is the **frozen math + domain-figure leaf** ARGUS calls into (§2–§4, KEEP-tier, never reimplemented) plus a handful of **DEPRECATE-tier loaders** that ARGUS has replaced (§5 — still importable for direct/standalone use, but **never** in notebooks or generated analysis code; the boundary-guard hook blocks `extract_epochs()` / `load_experiment()` / `.get_signals()` / `data_quality_report()` there). Canonical patterns: [`docs/guides/HOW_TO_ANALYZE_PHOTOMETRY_VIA_ARGUS.md`](../../docs/guides/HOW_TO_ANALYZE_PHOTOMETRY_VIA_ARGUS.md) and the `analyze` skill's photometry workflow.

Read data **only** through `Dataset` (`ds.snippets`, `ds.quality_report`, …). Never `h5py` / `pd.read_parquet`. Cross-modal joins use typed IDs (`ds.event_trial_features`), **never** `trial_number`.

---

## 1. ARGUS canonical photometry surface (use these)

### `Dataset` methods

| Method | Signature | Returns | Notes |
|---|---|---|---|
| `Dataset.snippets` | `(selection, streams, *, anchor="self", window=(-1.0, 1.0), grid=None, sample_rate_hz=None, alignment_policy="approved_only") -> SnippetBatch` | `SnippetBatch` | Event-anchored, fixed-shape signal windows (PETH-ready). Replaces `extract_epochs`. `selection` = an **event** Selection; `streams` e.g. `["green_dff"]`. Prefer a named `grid=` over an ad-hoc `window`. Today's pilot sessions are `provisional` → pass `alignment_policy="allow_provisional"`. |
| `Dataset.quality_report` | `(session_id) -> dict` | QC dict | Per-session QC. Keys: `signal_quality` (per-channel SNR/bleaching/saturation), `alignment_quality` (`grade`, `rms_residual_error_ms`, `max_residual_error_ms`, `status`), `warnings`, `n_trials`, `duration_s`. Frozen QC math through canonical alignment. Replaces `quality_report(session)` / `data_quality_report`. |
| `Dataset.event_trial_features` | `(events, feature_names, *, require_one=True) -> pd.DataFrame` | `[event_id, trial_id, *feature_names]` | Attach parent-trial behavioral features (e.g. `win_stay`, `iti`) to events **by typed ID** (event → trial via `entity_relations`). Replaces `enrich_events`. Input order preserved. **This is how you split a PETH by behaviour.** |

### ARGUS-native trace/scalar functions (`from argus import ...`)

| Function | Signature | Returns | Notes |
|---|---|---|---|
| `aggregate_trace` | `(batch, *, by="animal", hierarchy=None, reducer="group_mean", flag_policy="default_view_v1", dataset=None) -> AggregatedTrace` | `AggregatedTrace` | Hierarchical group reduction of a `SnippetBatch` → per-timepoint mean ± SEM. `by="animal"` does trial→session→animal (SEM across animals); `by="session"` needs no dataset. Delegates to frozen `epochs.group_mean`. Single stream only. |
| `summarize_epochs` | `(batch, *, window=None) -> pd.DataFrame` | `[entity_id, session_id, peak_amplitude, peak_latency, mean_in_window, auc]` | Per-trial scalar epoch metrics — scalar counterpart to `aggregate_trace`. Delegates to frozen `epochs.epoch_summary`. Single stream only. |
| `plot_group_snippets` | `(batch, reducer="group_mean", *, title=None, xlabel=None, ylabel=None, by="session", dataset=None, color=None) -> Figure` | mpl `Figure` | The ARGUS PETH figure: mean + SEM band + event-onset line. Reduces via `aggregate_trace`. |
| `plot_group_features` | `(result, x, y, group=None, *, yerr=None, title=None, xlabel=None, ylabel=None, color_map=None) -> Figure` | mpl `Figure` | Single-axes line/errorbar plot for scalar aggregated measures (e.g. per-trial photometry metrics, or behavioral). `result` = `AggregatedMeasure` or `DataFrame`. |
| `session_quality_report` | `(ds, session_id) -> dict` | QC dict | Function form of `Dataset.quality_report` (same dict). |

### Grids (named, reusable time axes)

| Function / Type | Signature | Returns | Notes |
|---|---|---|---|
| `register_default_grids` | `(ds) -> list[str]` | grid_ids | Idempotent; registers `tone_photometry_100hz_v1`, `reward_photometry_100hz_v1`, `cue_photometry_100hz_v1` (100 Hz, `[-5, 10]` s, `extract_epochs` sampling convention). **Call once before `ds.snippets(grid=...)`.** |
| `GridSpec` | frozen dataclass | — | A named target time axis (`grid_id`, `anchor_role`, `window`, `sample_rate_hz`, `n_samples`, `time_axis_s`). Pass `grid=GRID_ID` (str) to `ds.snippets`. |

### Types returned by the surface

| Type | Key fields | Notes |
|---|---|---|
| `SnippetBatch` | `data (n_entities, n_streams, n_timepoints)`, `valid_mask`, `entity_ids`, `stream_ids`, `session_ids`, `time_axis_s`, `anchor_times_s`, `grid_id`, `provenance` | Output of `ds.snippets`. Frozen dataclass. Baseline-normalize **on the batch** before reducing (see workflow). |
| `AggregatedTrace` | `data [time_s, mean, sem]`, `metric_names`, `counts [n_groups, n_trials, n_sessions]`, `provenance`; `.to_dataframe()` | Output of `aggregate_trace`. |
| `AggregatedMeasure` | `.to_dataframe(include_counts=True)`, `.provenance` | Scalar aggregation output (from `ds.aggregate`); feed to `plot_group_features`. |

### Canonical end-to-end workflow (from the `analyze` skill)

```python
from argus import Dataset, resolve_data_root, aggregate_trace, summarize_epochs, plot_group_snippets
from argus.grids import register_default_grids
import numpy as np, dataclasses

ds = Dataset(resolve_data_root(project_root=PROJECT_ROOT))
register_default_grids(ds)                       # idempotent; do this first

# (A) Per-session QC — always first
rep = ds.quality_report(session_id)
aq = rep["alignment_quality"]                    # warn if max_residual_error_ms > 50 (smears signals)

# (B) Tone/cue-aligned PETH (mean ± SEM)
STREAM, EVENT_TYPE, GRID = "green_dff", "cue", "tone_photometry_100hz_v1"
ev = ds.table("events")
cue = ev[(ev["event_type"] == EVENT_TYPE) & (ev["animal_id"] == animal_id)]
sel = ds.selection_from_ids("event", cue["event_id"].to_numpy())

def baseline_normalize(batch, lo=0, hi=400):     # idx 0:400 == [-5,-1] s @ 100 Hz
    d = batch.data.copy()
    d -= np.nanmean(d[:, :, lo:hi], axis=2, keepdims=True)
    return dataclasses.replace(batch, data=d)

batch = baseline_normalize(ds.snippets(sel, streams=[STREAM], grid=GRID,
                                       alignment_policy="allow_provisional"))
fig = plot_group_snippets(batch, by="session", title="Tone-aligned PETH")

# (C) Per-trial epoch metrics
metrics = summarize_epochs(batch)                # peak_amplitude, peak_latency, mean_in_window, auc

# (D) Split by behaviour (win-stay vs lose-shift) — typed-ID join, never trial_number
feats = ds.event_trial_features(sel, ["win_stay"])
ws = dict(zip(feats["event_id"], feats["win_stay"]))
for label, want in [("win-stay", True), ("lose-shift", False)]:
    ids = np.array([e for e in sel.ids if ws.get(e) == want])
    b = baseline_normalize(ds.snippets(ds.selection_from_ids("event", ids),
                                       streams=[STREAM], grid=GRID, alignment_policy="allow_provisional"))
    trace = aggregate_trace(b, by="session")     # trace.data: [time_s, mean, sem]

# (E) Group average across animals
trace_all = ds.aggregate_trace(batch, by="animal")  # trial→session→animal, SEM across animals
                                                     # (by="animal" needs the dataset — use the ds.* bound form)
```

Durable scalars cited in results should be wrapped in a run: `run = ds.begin_run(name=..., parameters=...)` → … → `run.finish()`.

---

## 2. Leaf math ARGUS delegates to (frozen — KEEP, never reimplemented)

ARGUS calls these internally; you generally don't. They're listed so you know the validated math behind the surface. Calling them directly on **ARGUS-obtained arrays** is fine (they're not data loaders); never reimplement them.

### `photometry_analysis.preprocessing` (dF/F + detrending math)

| Function | Signature | Notes |
|---|---|---|
| `preprocess` | `(signal, control=None, time=None, fs=None, method="isosbestic_dff", **kwargs) -> ndarray` | Main entry. Methods: `isosbestic_dff`, `moving_avg_zscore`, `detrend_isosbestic_dff`, `identity`. ARGUS ingest calls this to derive `{channel}_dff` streams. |
| `preprocess_detailed` | `(signal, control, time, fs, method, **kwargs) -> dict` | Returns intermediates for diagnostics. |
| `lowpass_filter` | `(signal, fs, cutoff_hz=2.0, order=3) -> ndarray` | Zero-phase Butterworth. |
| `moving_average_detrend` | `(signal, fs, cutoff_hz=0.5) -> ndarray` | Window = `int(2*fs/cutoff_hz)`. |
| `polynomial_detrend` | `(signal, time, order=2) -> ndarray` | Low-order polyfit subtraction. |
| `exponential_detrend` | `(signal, time) -> ndarray` | Biexponential photobleaching fit. |
| `airpls_detrend` | `(signal, lambda_=1e7, n_iter=10) -> ndarray` | Adaptive baseline. Slow (~3 s/session). |
| `fit_isosbestic` | `(control, signal, method="irls", tuning_constant=4.685) -> ndarray` | `ols`/`irls`; IRLS downweights neural transients. |
| `correct_isosbestic` | `(signal, control, method="irls") -> ndarray` | `signal - fit_isosbestic(...)`. |
| `dff` / `dff_isosbestic` | `(signal, baseline=None)` / `(signal, fitted_control)` | dF/F variants. |
| `zscore` / `minmax_scale` | `(signal, ...)` | Normalizations. |

### `photometry_analysis.epochs` (trace + scalar reducers ARGUS wraps)

| Function | Signature | Notes |
|---|---|---|
| `group_mean` | `(epoch_data, group_col="animal_id") -> dict` | Hierarchical trial→session→animal averaging. **Wrapped by `aggregate_trace`** (pins B3). |
| `epoch_summary` | `(epoch_data, window=None) -> DataFrame` | Per-trial `peak_amplitude`, `peak_latency`, `mean_in_window`, `auc`. **Wrapped by `summarize_epochs`** (pins B4). |
| `filter_epochs` / `split_epochs` / `sort_epochs` / `concat_epochs` | … | EpochData manipulation (leaf-direct; the ARGUS path uses `event_trial_features` + selections to split). |
| `EpochData` | dataclass `.epochs (n_trials × n_time)`, `.time`, `.trial_info` | Leaf epoch container. The ARGUS equivalent is `SnippetBatch`. |

### `photometry_analysis.stats` (frozen domain statistics — leaf-only)

| Function | Signature | Notes |
|---|---|---|
| `test_event_vs_baseline` | `(epoch_data, event_window, baseline_window=None, method="paired_t") -> dict` | Paired/Wilcoxon event-vs-baseline. |
| `test_trial_types` | `(epochs_a, epochs_b, method="permutation", window=None, n_perms=1000) -> dict` | `t_test` or cluster `permutation`. |
| `cluster_permutation_test` | `(data_a, data_b, n_perms=1000, threshold=0.05) -> dict` | Timepoint clusters + corrected p-values. |
| `anova_epoch_binned` | `(epoch_data, time_bins, factors, subject_col="animal_id", between=None) -> dict` | RM-ANOVA via pingouin. |
| `test_between_groups` | `(summary_a, summary_b, metric_col, method="t_test") -> dict` | Independent t-test / Mann-Whitney on subject summaries. |

### `photometry_analysis.correlation` (signal-signal correlation — leaf-only)

| Function | Signature | Notes |
|---|---|---|
| `cross_correlation` | `(signal_a, signal_b, fs, max_lag_s=5.0) -> dict` | Continuous cross-correlation + lag. |
| `sliding_correlation` | `(signal_a, signal_b, fs, window_s=60.0, step_s=10.0) -> DataFrame` | Correlation over the session. |
| `epoch_correlation` | `(epochs_a, epochs_b) -> dict` | Per-timepoint correlation in event windows. |
| `trial_correlation` | `(summary_a, summary_b, metric_col, merge_on="trial_number") -> dict` | Per-trial summary correlation between **two photometry channels** (same-grain, intra-photometry — not a behaviour join). |

> Signal↔behaviour correlation: get the photometry metric via `summarize_epochs(batch)` and the behavioural feature via `ds.event_trial_features(sel, [...])`, join on `event_id`/`trial_id`, then correlate. (`signal_behavior_correlation` / `signal_behavior_by_group` are DEPRECATE-tier — §5.)

---

## 3. Leaf domain figures (`photometry_analysis.viz` — KEEP, stay in the leaf by design)

ARGUS ships exactly two figures (`plot_group_snippets`, `plot_group_features`, §1). The richer photometry figures below stay in the leaf **by design** (not deprecated). They operate on `EpochData` / `PhotometrySession`; reaching them from a ARGUS `SnippetBatch` is not yet a public one-liner (known wiring gap), so for now use them via `/ask` custom code that adapts ARGUS output, or note the gap.

| Function | Signature | Notes |
|---|---|---|
| `plot_peth` | `(epoch_data, groups=None, ci="sem", title=None) -> Figure` | Mean + SEM traces; `groups` from `split_epochs()`. |
| `plot_peth_comparison` | `(epoch_dict, title=None) -> Figure` | Overlaid PETHs. |
| `plot_waterfall` | `(epoch_data, sort_by="trial_order", cmap="RdBu_r", title=None) -> Figure` | Trial × time heatmap. |
| `plot_waterfall_3d` | `(epoch_data, sort_by="trial_order", cmap="coolwarm", title=None, elev=30, azim=-60, fill=True, stride=1) -> Figure` | 3D ridge-line "mountain range". |
| `plot_peth_with_waterfall` | `(epoch_data, sort_by="trial_order", title=None) -> Figure` | Waterfall + mean PETH (canonical figure). |
| `plot_waterfall_comparison` | `(epoch_dict, sort_by="trial_order", title=None) -> Figure` | Side-by-side, shared color scale. |
| `plot_group_peth` | `(group_epochs, group_col="condition", title=None) -> Figure` | Hierarchical average PETH. |
| `plot_group_summary` | `(summary_df, metric_col, group_col, title=None) -> Figure` | Violin + dots. |
| `plot_session_trace` | `(session, channels=None, events=None, title=None) -> Figure` | Full-session trace + event lines. |
| `plot_channel_comparison` | `(session, title=None) -> Figure` | Stacked channel panels. |
| `plot_signal_quality` | `(session, title=None) -> Figure` | 4-panel diagnostics. |
| `plot_preprocessing_comparison` | `(sessions_dict, event, channel, window, baseline) -> Figure` | PETH overlay across methods. |

---

## 4. Catalog parsing (`photometry_analysis.catalog` — display/defaults only, not data I/O)

Reading the catalog for parameters is allowed (it's config, not data). ARGUS ingest also reads it.

| Function | Returns | Notes |
|---|---|---|
| `load_photometry_catalog(yaml_path)` | dict | Validates `id`, `groups`, `photometry`, `data`. |
| `get_photometry_channels(catalog)` | dict | Indicator/measures/region per channel. |
| `get_preprocessing_params(catalog)` | dict | Defaults to `isosbestic_dff` + IRLS. |
| `get_alignment_params(catalog)` | dict | `digital_channel`, `behavioral_event`, `gap_threshold_s`. |
| `get_analysis_defaults(catalog)` | dict | `default_channel`, `default_event`, `peth_window`, `baseline_window`, `waterfall_sort`. |
| `get_data_paths(catalog)` | dict | `source_path`, `sessions_path`. |
| `get_animals(catalog, group="all")` / `get_excluded_animals(catalog)` | list | Group membership / exclusions. |

---

## 5. DEPRECATE-tier leaf loaders & helpers (do NOT use in analysis code)

These carry `@deprecated` and are **blocked by the boundary-guard hook** in `notebooks/` and `.claude/skills/`. They remain importable only as frozen cross-validation anchors / for standalone direct use. Use the ARGUS replacement.

| Deprecated | Replacement (use this) |
|---|---|
| `photometry_analysis.epochs.extract_epochs(session, event, channel, window, baseline)` | `Dataset.snippets(sel, streams=[...], grid=...)` → `SnippetBatch` |
| `photometry_analysis.io.load_session(path)` | `Dataset.snippets(...)` (ARGUS reads the canonical session store internally) |
| `photometry_analysis.io.load_experiment(session_dir)` | `Dataset(...)` + `Dataset.snippets(...)` |
| `PhotometrySession.get_signals(method)` | `Dataset.snippets(...)` on the `{channel}_dff` stream (ARGUS derives dF/F at ingest). *(`get_signals` itself is KEEP as an internal leaf method — just don't call it from analysis code.)* |
| `photometry_analysis.quality.quality_report(session)` | `Dataset.quality_report(session_id)` |
| `photometry_analysis.integration.enrich_events(session, beh_df, merge_on="trial_number")` | `Dataset.event_trial_features(events, feature_names)` — **typed-ID join** |
| `photometry_analysis.integration.merge_epoch_behavior(...)` | `summarize_epochs(batch)` + `ds.event_trial_features(...)`, joined on `event_id`/`trial_id` |
| `photometry_analysis.correlation.signal_behavior_correlation(...)` / `signal_behavior_by_group(...)` | `summarize_epochs` + `event_trial_features`, then `photometry_analysis.stats` / a correlation on the joined frame |

> `photometry_analysis.io.{extract_session, extract_all, preprocess_session, preprocess_all}` and the raw readers (`load_doric`, `load_behavioral`, alignment helpers) are the **leaf's standalone pipeline / the parsers ARGUS ingest wraps**. They are not deprecated, but **analysis code never calls them** — `python scripts/build_dataset.py` (ARGUS ingest) turns raw `.doric` + CSV into the canonical store, and analysis reads via `ds.snippets`. `load_integrated_session` was removed (0 callers).
