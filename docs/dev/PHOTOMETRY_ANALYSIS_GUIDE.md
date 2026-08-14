# Photometry Analysis — Complete System Guide

> ⚠️ **This guide predates ARGUS and documents the legacy direct-`photometry_analysis` path.**
> It is an accurate, deep reference for the **frozen math layer** (`photometry_analysis`) — pipeline,
> modules, and analysis building blocks — but it is **not ARGUS-aware**: it knows nothing about
> `Dataset`, `ds.snippets`, `aggregate_trace`, or provenance. To bring a photometry experiment in
> *through* ARGUS, start at [`HOW_TO_ADD_A_PHOTOMETRY_EXPERIMENT.md`](../guides/HOW_TO_ADD_A_PHOTOMETRY_EXPERIMENT.md).
> The turnkey photometry analysis surface through ARGUS has shipped (`Dataset.snippets`,
> `aggregate_trace`, `summarize_epochs`, `plot_group_snippets`); see
> [`HOW_TO_ANALYZE_PHOTOMETRY_VIA_ARGUS.md`](../guides/HOW_TO_ANALYZE_PHOTOMETRY_VIA_ARGUS.md). This
> document remains the deep reference for the frozen `photometry_analysis` math layer — use it as the
> math reference, not as the onboarding path.

This document is a thorough, end-to-end explanation of the [`photometry_analysis`](../src/photometry_analysis/) package: what it contains, how it processes a fiber-photometry dataset from raw recording files all the way to publication-ready figures and statistics, and how the AI assistant uses the package (together with catalogs, skills, and context documents) to translate a scientist's natural-language question into runnable analysis code.

It is intended to be the single reference a new user (or a future agent) can read to build a complete mental model of the system without having to spelunk through every source file.

---

## Table of Contents

1. [System Overview](#1-system-overview)
2. [The Three-Stage Data Pipeline](#2-the-three-stage-data-pipeline)
3. [Package Layout & Module Map](#3-package-layout--module-map)
4. [Stage 1 — Extraction (`io`)](#4-stage-1--extraction-io)
5. [Stage 2 — Preprocessing (`preprocessing`)](#5-stage-2--preprocessing-preprocessing)
6. [Stage 3 — Analysis Building Blocks](#6-stage-3--analysis-building-blocks)
7. [Behavioral Integration](#7-behavioral-integration)
8. [Statistics](#8-statistics)
9. [Correlation](#9-correlation)
10. [Quality Control](#10-quality-control)
11. [Visualization](#11-visualization)
12. [Catalogs & Schemas](#12-catalogs--schemas)
13. [How the AI Uses the Package](#13-how-the-ai-uses-the-package)
14. [End-to-End Walkthrough](#14-end-to-end-walkthrough)
15. [Glossary of Data Types](#15-glossary-of-data-types)

---

## 1. System Overview

[`photometry_analysis`](../src/photometry_analysis/) is one of two analysis libraries in this project. The other is [`mp_analysis`](../src/mp_analysis/), which handles purely behavioral data from the matching-pennies task. The two are designed to interoperate:

- `mp_analysis` knows about trials, choices, win-stay/lose-switch, ITI regression, response entropy, etc.
- `photometry_analysis` knows about fluorescence channels, isosbestic correction, peri-event time histograms (PETHs), waterfall heatmaps, cluster permutation tests, etc.
- `photometry_analysis` may import from `mp_analysis` (never the reverse). The bridge lives in [`integration.py`](../src/photometry_analysis/integration.py).

Both packages share the same core design rules:

- **DataFrame as the universal interface.** No exotic classes for raw data — pandas everywhere.
- **YAML catalogs as the semantic layer.** What changes per experiment (channels, regions, animals, conditions, default windows) lives in `catalogs/<experiment_id>.yaml`. What is shared across all experiments (file formats, alignment protocol, preprocessing methods) lives in `context/photometry/`.
- **Catalog routes the AI.** If a catalog has a `photometry:` section, the AI imports from `photometry_analysis`; otherwise it uses `mp_analysis` only.
- **AI works through code, not direct data access.** The AI reads catalogs, function registries, and code patterns, then writes Python code that operates on the full dataset.
- **All analysis functions return DataFrames or Figures with no side effects.** Plots never call `plt.show()` — they always return a `Figure`.

The user-facing front end is **Marimo notebooks** under [`notebooks/`](../notebooks/). The scientist opens a notebook, asks a question in natural language, and the AI writes a new cell that imports the right `photometry_analysis` functions, reads parameters from the catalog, and renders the figure inline.

---

## 2. The Three-Stage Data Pipeline

A photometry session passes through three distinct files before it becomes an analyzable in-memory object:

```
                ┌─────────────────────┐
                │ Source files        │
                │  - .doric  (~900MB) │
                │  - behavioral .csv  │
                └─────────┬───────────┘
                          │  extract_session()
                          │   (TTL alignment + event table)
                          ▼
                ┌─────────────────────┐
                │ Extracted .h5       │
                │  ~4–8 MB            │
                │  raw signals +      │
                │  events in phot.    │
                │  time + metadata    │
                └─────────┬───────────┘
                          │  preprocess_session()
                          │   (lowpass, isosbestic, dF/F, z-score, …)
                          ▼
                ┌─────────────────────┐
                │ Preprocessed .h5    │
                │  ~7 MB              │
                │  raw + processed +  │
                │  events + preproc   │
                │  parameters         │
                └─────────┬───────────┘
                          │  load_session()  (~15 ms)
                          ▼
                ┌─────────────────────┐
                │ PhotometrySession   │
                │  (in-memory dataclass)
                │  signals, raw,      │
                │  events, metadata,  │
                │  preprocessing      │
                └─────────────────────┘
```

The motivation for the three-file design:

- **The .doric file is large and expensive to parse** (HDF5 with multiple time axes, digital I/O, etc.). It is only touched once during extraction.
- **The extracted .h5 is the "source of truth" checkpoint.** It contains raw signals plus events already converted into the photometry clock. It can be re-preprocessed any number of times without re-touching the .doric.
- **The preprocessed .h5 is what every analysis function consumes.** It is small, self-contained, and loads in milliseconds. Crucially, it carries `raw/`, `processed/`, `events/`, and `preprocessing/` parameters all in one file — so a session is fully reproducible from one path.

The AI's golden rule (enforced in [`.claude/rules/photometry-code-generation.md`](../.claude/rules/photometry-code-generation.md)) is:

> Always load from preprocessed .h5, never from raw .doric in analysis code. `extract_session` and `preprocess_session` are setup steps run once.

---

## 3. Package Layout & Module Map

```
src/photometry_analysis/
├── __init__.py              version only
│
├── io/                      Stage 1 + Stage 2 file I/O
│   ├── doric.py             Low-level .doric (HDF5) loader
│   ├── preprocessed_csv.py  Legacy CSV loader (back-compat only)
│   ├── behavioral.py        Behavioral CSV loader (wraps mp_analysis)
│   ├── alignment.py         TTL detection + clock mapping + event table
│   ├── extract.py           Step 1: source files → extracted .h5
│   ├── preprocess_io.py     Step 2: extracted .h5 → preprocessed .h5
│   └── session.py           load_session / load_experiment / PhotometrySession
│
├── preprocessing/           Signal-processing primitives + named pipelines
│   ├── detrend.py           lowpass, moving avg, polynomial, exponential, airPLS
│   ├── isosbestic.py        OLS / IRLS isosbestic regression
│   ├── normalize.py         dF/F, z-score, minmax_scale
│   └── pipeline.py          Named pipelines + dispatcher (preprocess())
│
├── epochs.py                Peri-event extraction, filtering, splitting,
│                            sorting, summary, multi-session aggregation
│
├── integration.py           Behavioral ↔ photometry bridge
│
├── stats.py                 4 statistical patterns + cluster permutation engine
│
├── correlation.py           Signal–signal and signal–behavior correlation
│
├── quality.py               Per-channel SNR/bleaching, alignment grade, report
│
├── catalog.py               YAML catalog loader + accessors
│
├── schemas.py               Pandera validation schemas
│
└── viz/                     Matplotlib figures (always return Figure)
    ├── peth.py              plot_peth, plot_peth_comparison
    ├── waterfall.py         plot_waterfall, plot_peth_with_waterfall,
    │                        plot_waterfall_3d, plot_waterfall_comparison
    ├── summary.py           plot_group_peth, plot_group_summary (violin+dots)
    ├── session.py           plot_session_trace, plot_channel_comparison
    └── quality.py           plot_signal_quality, plot_preprocessing_comparison
```

Public API surface (what `from photometry_analysis.X import …` exposes) is documented in [`.claude/rules/photometry-function-registry.md`](../.claude/rules/photometry-function-registry.md). That registry is also loaded into the AI's context, so it can find the right function before writing any computation from scratch.

---

## 4. Stage 1 — Extraction (`io`)

### 4.1 Inputs

A session begins as **two files**:

1. **Photometry source** — either a Doric `.doric` (HDF5, ~900 MB) or a legacy preprocessed CSV (~640 MB). The .doric structure (channels, lock-in groups, digital I/O, sampling rates) is documented in [`context/photometry/DATA_DICTIONARY.md`](../context/photometry/DATA_DICTIONARY.md).
2. **Behavioral CSV** — same format as the rest of `mp_analysis` (one row per trial). Critical columns: `tone_on_ts` (used for alignment), `well_on_ts`, `error_flg`, `well_id`.

The standard 4-channel Doric NC500 layout is hard-coded in [`io/doric.py:12`](../src/photometry_analysis/io/doric.py#L12-L17):

| Standardized name | Doric group | Dataset | Meaning |
|---|---|---|---|
| `control` | `LockInAOUT01` | `AIN01` | Isosbestic (425 nm) |
| `green`   | `LockInAOUT02` | `AIN01` | GCaMP / calcium |
| `red_VS`  | `LockInAOUT03` | `AIN02` | Dopamine sensor, ventral striatum |
| `red_DS`  | `LockInAOUT03` | `AIN06` | Dopamine sensor, dorsal striatum |

Custom channel maps are supported. The series path is auto-detected if the standard `DataAcquisition/NC500/Signals/Series0001` is missing.

### 4.2 Alignment

The photometry rig and the behavioral rig run on **independent clocks**. They are synchronized via TTL pulses on a digital channel (default `DIO02` → `audts_signal`). Each trial produces a **burst of alternating high/low pulses**; the first falling edge of each burst marks the trial sync point.

[`io/alignment.py`](../src/photometry_analysis/io/alignment.py) implements three steps:

1. **`detect_trial_events()`** — find falling edges in the digital signal, group them into bursts using a gap threshold (auto = 0.01 s for ≥1 kHz, 0.3 s for <1 kHz), and return one onset time per burst. `min_edges` filters spurious single-pulse noise (defaults to 2 for 10 kHz, 1 for 100 Hz).

2. **`compute_time_mapping()`** — fit a linear model `phot_time = scale * (beh_time_ms / 1000) + offset` between matched bursts and `tone_on_ts`. Returns `{scale, offset, residual_ms, max_residual_ms, n_matched}`. Typical values: scale ≈ 1.0006 (612 ppm clock drift), residual ≈ 2.5 ms at 10 kHz / ~27 ms at 100 Hz. If the trial counts differ by more than 1, it raises; if they differ by exactly 1, it trims the longer array and warns. If max residual exceeds 50 ms, it warns about sync quality.

3. **`build_event_table()`** — convert every numeric `*_ts` (millisecond) column in the behavioral DataFrame into a `*_s` column in photometry seconds, dropping the original `_ts` columns. This is the only place behavioral time becomes photometry time. Downstream code only ever sees `*_s`.

### 4.3 `extract_session()`

[`io/extract.py:37`](../src/photometry_analysis/io/extract.py#L37) glues this all together:

1. Auto-detect source (`.doric` vs CSV) and load it.
2. Load the behavioral CSV via `io/behavioral.py`, which wraps `mp_analysis.io.load_session` and adds `outcome` (0/1) and `choice` (L/R/NaN).
3. Detect trial events from the digital signal.
4. Compute the linear time mapping from photometry events to `tone_on_ts`.
5. Build the event table in photometry seconds.
6. Write a compact HDF5 with three groups:
   - `signals/` — `time_s` + raw fluorescence channels (gzipped).
   - `events/` — every trial-info column (string columns are encoded as variable-length UTF-8).
   - HDF5 attributes — `animal_id`, `session_date`, `session_id`, `fs`, the alignment `scale` / `offset` / `residual_ms`, `alignment_event`, source paths, source type.

`extract_all()` walks a directory tree, matches `(animal_id, date)` from photometry filenames (`NC500_Acq_YYYYMMDD_..._P####_…`) and behavioral filenames (`P####_YYYY_MM_DD_…`), runs `extract_session` for each match, skips already-extracted files unless `force=True`, and returns a per-pair status report (`extracted` / `skipped` / `failed`).

---

## 5. Stage 2 — Preprocessing (`preprocessing`)

The extracted .h5 contains raw signals. The preprocessing stage turns them into **clean, normalized traces** that downstream analysis functions consume.

### 5.1 Building blocks

[`preprocessing/`](../src/photometry_analysis/preprocessing/) provides composable primitives. None of them have side effects — they take 1-D ndarrays and return 1-D ndarrays.

**Detrending** ([`detrend.py`](../src/photometry_analysis/preprocessing/detrend.py)):

| Function | What it does |
|---|---|
| `lowpass_filter(signal, fs, cutoff_hz=2.0, order=3)` | Zero-phase Butterworth low-pass via `sosfiltfilt`. Recommended *before* isosbestic regression to remove high-frequency noise while preserving slow dynamics shared between channels. |
| `moving_average_detrend(signal, fs, cutoff_hz=0.5)` | Subtracts a uniform moving-average baseline. Window = `int(2 * fs / cutoff_hz)`. Port of the original Matlab pipeline. |
| `polynomial_detrend(signal, time, order=2)` | Subtracts a low-order polyfit. |
| `exponential_detrend(signal, time)` | Fits `a·e^(-bt) + c·e^(-dt) + e` (biexponential), falls back to single exponential. Removes photobleaching drift. |
| `airpls_detrend(signal, lambda_=1e7, n_iter=10)` | Adaptive iteratively reweighted penalized least squares baseline (Zhang et al. 2010). Slow (~3 s/session) but very robust to large transients. |

**Isosbestic correction** ([`isosbestic.py`](../src/photometry_analysis/preprocessing/isosbestic.py)):

The isosbestic (425 nm) control channel is excited at the wavelength where the fluorophore's emission is independent of analyte binding — so it captures **motion + photobleaching** but not the neural signal. Regressing it out of the signal channel removes shared artifacts.

- `fit_isosbestic(control, signal, method="irls")` — fits `signal = a·control + b`. `"ols"` is plain linear regression; `"irls"` (default) uses iteratively reweighted least squares with **Huber weights** (tuning constant 4.685) to downweight large residuals (the neural transients) so the fit captures only the shared component. Reference: Keevers & Jean-Richard-dit-Bressel (2025), *Neurophotonics*.
- `correct_isosbestic(signal, control, method="irls")` — convenience wrapper: `signal − fit_isosbestic(...)`.

**Normalization** ([`normalize.py`](../src/photometry_analysis/preprocessing/normalize.py)):

| Function | Formula |
|---|---|
| `dff(signal, baseline=None)` | `(F − F0)/F0`, F0 = mean of baseline (or full signal). |
| `dff_isosbestic(signal, fitted_control)` | `(F − Fc)/Fc` — recommended when a control channel is available. |
| `zscore(signal, baseline_mask=None)` | Subtract mean, divide by std (optional baseline mask). |
| `minmax_scale(signal, scalemax=5.0)` | Z-score → shift positive → scale to `[0, scalemax]`. Port of the original Matlab `zscorescale`. |

### 5.2 Named pipelines

[`preprocessing/pipeline.py`](../src/photometry_analysis/preprocessing/pipeline.py) provides a single dispatcher `preprocess(signal, control, time, fs, method, **kwargs)` that wires the building blocks into named recipes. The four available methods are:

| Method | Pipeline | When to use |
|---|---|---|
| **`isosbestic_dff`** | `lowpass → fit_isosbestic(IRLS) → dff_isosbestic → zscore` | **Recommended default** when a control channel exists. |
| `moving_avg_zscore` | `moving_average_detrend → zscore → minmax_scale` | Fallback when no control channel. |
| `detrend_isosbestic_dff` | `moving_average_detrend (sig+ctrl) → correct_isosbestic(IRLS) → zscore` | Alternative when the lowpass step introduces artifacts. |
| `identity` | no-op (raw passthrough) | Testing only. |

Override defaults via kwargs: `lowpass_cutoff_hz`, `isosbestic_method`, `detrend_cutoff_hz`, `scalemax`. A parallel `preprocess_detailed()` returns all intermediate steps in a dict for diagnostic plots.

### 5.3 `preprocess_session()`

[`io/preprocess_io.py`](../src/photometry_analysis/io/preprocess_io.py) takes an extracted .h5 (or a previously preprocessed .h5 — both have raw signals) and writes a new file with:

- **`raw/`** — copies of `time_s` and every raw channel.
- **`processed/`** — each of `green`, `red_VS`, `red_DS` run through the chosen method. The `control` channel is copied raw (never preprocessed).
- **`events/`** — copied verbatim from the input.
- **All input HDF5 attrs** — passed through.
- **`preprocessing/` group attrs** — `method`, ISO-format `timestamp`, and every kwarg parameter so the run is fully reproducible.

`preprocess_all()` is the batch equivalent. Output filenames embed the method: `{stem}__{method}.h5`.

### 5.4 `load_session()` and `PhotometrySession`

[`io/session.py`](../src/photometry_analysis/io/session.py) is the entry point for analysis code. It loads a preprocessed .h5 in ~15 ms into a frozen dataclass:

```python
@dataclass
class PhotometrySession:
    signals: pd.DataFrame      # processed: time_s + green/red_VS/red_DS/control
    raw: pd.DataFrame          # raw: time_s + same channels
    events: pd.DataFrame       # one row per trial; *_s timestamps in photometry time
    metadata: dict             # animal_id, session_date, fs, alignment_*, source_*
    preprocessing: dict        # method, timestamp, kwargs
```

`load_experiment(session_dir)` loads every `*.h5` in a directory and returns the list sorted by `(animal_id, session_date)`.

**This is the object every analysis function operates on.** From here forward, no code touches HDF5 or the file system.

---

## 6. Stage 3 — Analysis Building Blocks

Once a session is loaded, the analysis revolves around one core data type: **`EpochData`** — peri-event windows of one channel's signal, plus per-trial metadata.

### 6.1 `EpochData`

```python
@dataclass
class EpochData:
    epochs: np.ndarray           # shape (n_trials, n_timepoints)
    time: np.ndarray             # seconds relative to event; time[0] = window start
    trial_info: pd.DataFrame     # one row per trial, row order matches epochs
```

`trial_info` carries every column from `session.events` for the surviving trials — `outcome`, `choice`, `animal_id`, `session_id`, all `*_s` timestamps, plus any behavioral columns added via [`enrich_events()`](#7-behavioral-integration). This is what makes `split_epochs` work uniformly across "outcome", "choice", "win_stay", "iti_quantile", or any other column.

### 6.2 `extract_epochs(session, event, channel, window=(-5, 10), baseline=(-5, -1))`

Defined in [`epochs.py:48`](../src/photometry_analysis/epochs.py#L48). For each event time in `session.events[event]`:

1. Find the nearest sample index in `session.signals["time_s"]`.
2. Slice the signal `[idx − n_pre : idx + n_post]` where `n_pre = round(|pre_s| · fs)` and `n_post = round(post_s · fs)`.
3. Trials with NaN event times or windows that fall off the edge of the session are dropped (their `trial_info` row is also dropped).
4. **Baseline-normalize** by subtracting the mean of the epoch over the baseline window (default `[-5, -1]` s relative to event). Set `baseline=None` to skip.

The relative time vector is `np.arange(-n_pre, n_post) * (1/fs)`, so `time = 0` is exactly the event sample.

### 6.3 Filter / split / sort

| Function | Purpose |
|---|---|
| `filter_epochs(ed, column, value)` | Subset rows where `trial_info[column] == value`. e.g. `filter_epochs(ed, "outcome", 0.0)` for wins. |
| `split_epochs(ed, column)` | Split into a `dict[str, EpochData]` keyed by unique values of the column. The string keys make it convenient for plotting (`plot_peth(ed, groups=split)`). |
| `sort_epochs(ed, by)` | Reorder rows for waterfall display. Special values: `"trial_order"` (no-op), `"peak_amplitude"` (by `np.max` of each row), `"peak_latency"` (by `np.argmax`). Any other value is treated as a `trial_info` column name. |

### 6.4 `epoch_summary(ed, window=None)`

Computes per-trial scalar metrics — the bridge from neural traces to standard statistical analysis. Returns a DataFrame with:

- `peak_amplitude` — max signal in window.
- `peak_latency` — time of the peak (seconds relative to event).
- `mean_in_window` — mean signal in window.
- `auc` — trapezoidal area under the curve (`np.trapezoid`).
- All columns from `trial_info` (outcome, choice, animal_id, session_id, every `*_s` timestamp, plus any enriched behavioral columns).

This DataFrame is what `merge_epoch_behavior()`, `signal_behavior_correlation()`, `trial_correlation()`, and `test_between_groups()` consume.

### 6.5 Multi-session aggregation

| Function | Purpose |
|---|---|
| `concat_epochs(epoch_list)` | Stack epochs from multiple sessions. Time vectors must match (checked with `np.allclose`). Concatenates `trial_info` so `animal_id` and `session_id` are preserved. |
| `extract_group_epochs(sessions, event, channel, window, baseline)` | Convenience: `extract_epochs` for each session, then `concat_epochs`. |
| `group_mean(ed, group_col="animal_id")` | **Hierarchical averaging**: trial → session → animal (or any group column). Returns `{mean, sem, n, time}`. Critical because sessions with more trials would otherwise dominate a flat mean. |

The hierarchy is: average within each session first → average those means within each animal → take mean and SEM across animals. This matches the `mp_analysis` behavioral averaging convention (cf. Matlab `makeDS` with `avgLevel={'Ses_id'}`).

---

## 7. Behavioral Integration

[`integration.py`](../src/photometry_analysis/integration.py) is the bridge between `photometry_analysis` and `mp_analysis`. There are three functions:

**`enrich_events(session, behavioral_df, merge_on="trial_number")`**

Left-joins behavioral columns into `session.events`. After enrichment, the photometry session's events table contains `win_stay`, `lose_switch`, `iti`, `session_entropy`, etc. Now `extract_epochs` produces `EpochData` whose `trial_info` carries those columns, and `split_epochs(ed, "win_stay")` works directly. Returns a *new* `PhotometrySession` (signals, raw, metadata, preprocessing are shared references — only events is replaced).

**`merge_epoch_behavior(epoch_summary_df, behavioral_df, on="trial_number")`**

Joins the per-trial epoch summary (peak amplitude, AUC, …) with behavioral metrics into a single DataFrame ready for correlation, regression, or grouping.

**`load_integrated_session(...)`** — *removed (was a thin convenience wrapper). Compose it from the parts that remain (see the example below), or analyze through ARGUS: [`HOW_TO_ANALYZE_PHOTOMETRY_VIA_ARGUS.md`](../guides/HOW_TO_ANALYZE_PHOTOMETRY_VIA_ARGUS.md).*

Equivalent manual flow: load the photometry session, load the behavioral CSV via `mp_analysis`, run `add_wsls` and `add_session_metrics` (using catalog parameters if available), then call `enrich_events`.

This is what makes statements like *"split trials by win-stay instead of outcome"* trivial:

```python
enriched = enrich_events(session, beh_df)
ed = extract_epochs(enriched, "tone_on_s", "green", window=(-5, 10))
split = split_epochs(ed, "win_stay")
plot_peth(ed, groups=split)
```

---

## 8. Statistics

[`stats.py`](../src/photometry_analysis/stats.py) implements four statistical patterns plus the cluster permutation engine. These cover the canonical questions a photometry experiment asks.

### 8.1 `test_event_vs_baseline(epoch_data, event_window, baseline_window=None, method="paired_t")`

*"Is the signal during reward different from baseline?"*

- For each trial, compute the mean signal in `event_window` and in `baseline_window`.
- Run a paired t-test (default) or Wilcoxon signed-rank test on the per-trial differences.
- Returns `{t_stat (or w_stat), p_value, effect_size, n, event_mean, baseline_mean, ci_95}`.
- Effect size is Cohen's d (paired) or `w_stat / (n(n+1)/2)` (Wilcoxon). 95% CI via normal approximation.

### 8.2 `test_trial_types(epochs_a, epochs_b, method="permutation", window=None, n_perms=1000)`

*"Are wins and losses statistically different?"*

Two modes:

- **`"t_test"`** — independent t-test on trial-mean signal in `window`. Returns `{t_stat, p_value, mean_a, mean_b, effect_size, n_a, n_b}`. Cohen's d uses pooled standard deviation.
- **`"permutation"`** — cluster-based permutation test on the **full time course** (no need to pre-specify a window). This is the right tool for "where in time do they differ?" questions and properly corrects for multiple comparisons across timepoints.

### 8.3 `cluster_permutation_test(data_a, data_b, n_perms=1000, threshold=0.05)`

The engine. Algorithm:

1. Compute per-timepoint independent t-statistic between groups.
2. Threshold at the t critical value for the requested cluster-forming p (`scipy.stats.t.ppf(1 − threshold/2, df=n_a+n_b−2)`).
3. Find contiguous supra-threshold runs → these are the **observed clusters**. Each cluster's "mass" is `Σ |t|` over its timepoints.
4. Build a null distribution: for `n_perms` iterations, randomly relabel trials, repeat steps 1–3, and store the **maximum** cluster mass.
5. Each observed cluster's corrected p-value is the fraction of permutations whose max-cluster mass exceeded that cluster's mass.

Returns `{clusters: list[(start_idx, end_idx)], p_values: list[float], t_values: ndarray}`. `test_trial_types` adds `time` and `significant_times` (boolean mask of timepoints in any cluster with p < 0.05).

The RNG is seeded with `42` for reproducibility.

### 8.4 `anova_epoch_binned(epoch_data, time_bins, factors, subject_col="animal_id", between=None)`

*"Is there a time × condition interaction?"*

1. For each trial, compute the mean signal in each `time_bin` (a list of `(start_s, end_s)` tuples).
2. Average within `subject × factor × time_bin` (and `between` group if mixed design).
3. Run repeated-measures ANOVA via **pingouin** with `time_bin` and the user's `factors` as within-subject factors.
4. If any main effect is significant (p < 0.05), run pairwise post-hoc tests.

Returns `{anova_table, post_hoc, binned_means}`. Tolerant to pingouin's `p-unc` vs `p_unc` column-naming variation across versions.

### 8.5 `test_between_groups(summary_a, summary_b, metric_col, method="t_test")`

*"Compare a metric between two groups of animals."*

Operates on **per-subject** summaries (one row per animal/condition). Runs independent t-test (default) or Mann-Whitney U. Returns test statistic, p-value, effect size (Cohen's d or rank-biserial r), `group_means`, `group_sems`, `n_a`, `n_b`.

---

## 9. Correlation

[`correlation.py`](../src/photometry_analysis/correlation.py) splits into two domains.

### 9.1 Signal–signal

| Function | Question it answers |
|---|---|
| `cross_correlation(a, b, fs, max_lag_s=5.0)` | "How does VS dopamine relate to DS dopamine, and what is the lag?" Returns `{lags, correlation, peak_lag, peak_r}`. Internally normalizes both signals before `np.correlate(mode="full")`. |
| `sliding_correlation(a, b, fs, window_s=60, step_s=10)` | "Does the VS-DS coupling change over the session?" Returns a DataFrame `[time, r, p_value]`. |
| `epoch_correlation(epochs_a, epochs_b)` | "At each timepoint of the peri-event window, do the two channels correlate across trials?" Requires matched trial counts. Returns `{r, p_value}` per timepoint. |
| `trial_correlation(summary_a, summary_b, metric_col, merge_on="trial_number")` | "Trial-by-trial, do the peak amplitudes correlate?" Merges two per-trial summaries on `trial_number`, returns `{r, p_value, slope, intercept, n}`. |

### 9.2 Signal–behavior

| Function | Question it answers |
|---|---|
| `signal_behavior_correlation(epoch_summary_df, behavioral_df, signal_metric, behavior_metric)` | "Does dopamine peak amplitude correlate with response time?" If `behavior_metric` is already in `epoch_summary_df` (i.e., from enriched events), it skips the merge. Returns Pearson r, p, OLS slope/intercept, n, and the merged DataFrame. |
| `signal_behavior_by_group(epoch_summary_df, behavioral_df, signal_metric, behavior_metric, group_col="condition")` | Same correlation per group/condition. Returns one row per group. |

---

## 10. Quality Control

[`quality.py`](../src/photometry_analysis/quality.py) provides **automated diagnostics analogous to `mp_analysis.quality.data_quality_report` but for photometry**. The AI is instructed to run this *before* any analysis when looking at new sessions.

### 10.1 `check_signal_quality(session)`

Returns per-channel metrics:

- **`snr`** — signal-to-noise ratio. Implementation: smooth raw signal with a 2-second box filter, residual = raw − smoothed, then `std(smoothed) / std(residual)`. A simple but effective high-pass-based estimate.
- **`bleaching_pct`** — percent drop from the first 10% to the last 10% of the raw signal. > 20% triggers a warning.
- **`saturation_frac`** — fraction of samples within 0.1% of the rail. > 1% triggers a warning. A flat signal counts as fully saturated.
- **`std_raw`**, **`std_processed`**, **`n_samples`**.

### 10.2 `check_alignment_quality(session)`

Reads alignment metadata from the session and grades it:

- **`good`** — residual < 10 ms
- **`acceptable`** — residual < 50 ms
- **`poor`** — residual ≥ 50 ms

Also reports `clock_drift_ppm = (scale − 1) × 1e6`, `n_matched`, and which `alignment_event` was used.

### 10.3 `quality_report(session)`

Combines the two and generates **human-readable warnings**:

- bleaching > 20% (per channel)
- saturation > 1% (per channel)
- SNR < 0.5 (per channel)
- alignment quality `poor`

Returns a dict with `animal_id`, `session_date`, `session_id`, `preprocessing_method`, `n_trials`, `duration_s`, `signal_quality`, `alignment_quality`, and a `warnings` list.

The AI's `analyze-photometry` skill explicitly invokes this and refuses to proceed (or warns the user) when alignment is poor or bleaching is severe.

---

## 11. Visualization

Every plotting function lives under [`viz/`](../src/photometry_analysis/viz/), uses the **Wong colorblind-safe palette**, returns a `matplotlib.figure.Figure`, and **never calls `plt.show()`**. (Internally each function calls `plt.close(fig)` so the figure object is the only handle.)

### 11.1 PETH plots

[`viz/peth.py`](../src/photometry_analysis/viz/peth.py)

| Function | Output |
|---|---|
| `plot_peth(epoch_data, groups=None, …)` | Mean trace + shaded SEM. If `groups` (a `dict[str, EpochData]` from `split_epochs`) is provided, overlays each group with a different color. Vertical dashed line at t=0. |
| `plot_peth_comparison(epoch_dict, …)` | Convenience wrapper that overlays multiple epoch datasets — used to compare conditions, preprocessing methods, or alignment events. |

### 11.2 Waterfall plots

[`viz/waterfall.py`](../src/photometry_analysis/viz/waterfall.py)

| Function | Output |
|---|---|
| `plot_waterfall(epoch_data, sort_by="trial_order", cmap="RdBu_r", …)` | Pseudocolor heatmap (rows = trials, cols = time). Color scale auto-set symmetrically around 0 using the 95th percentile. |
| `plot_peth_with_waterfall(epoch_data, sort_by, …)` | **The canonical photometry figure.** Waterfall on top (3:1 height ratio), mean PETH below, shared time axis. |
| `plot_waterfall_3d(epoch_data, sort_by, cmap="coolwarm", elev=30, azim=-60, fill=True, stride=1, …)` | 3D ridge-line waterfall. Time on x-axis, trial index on y-axis, signal amplitude on z-axis. Each trial drawn as its own amplitude trace; optional `Poly3DCollection` shading underneath. The "mountain range" view. `stride` thins dense datasets. |
| `plot_waterfall_comparison(epoch_dict, sort_by, …)` | Side-by-side panels (e.g., win | loss) with a **shared color scale** computed across all panels. |

### 11.3 Group summaries

[`viz/summary.py`](../src/photometry_analysis/viz/summary.py)

| Function | Output |
|---|---|
| `plot_group_peth(group_epochs, group_col="condition", …)` | Hierarchical group average PETH. Internally splits by `group_col`, runs `group_mean` (trial → session → animal) per group, plots mean + SEM across animals. |
| `plot_group_summary(summary_df, metric_col, group_col, …)` | Violin + individual-animal dot plot via seaborn. Same style as `mp_analysis.viz.plot_group_summary`. |

### 11.4 Session-level

[`viz/session.py`](../src/photometry_analysis/viz/session.py)

- `plot_session_trace(session, channels=None, events=None, …)` — full-session continuous trace with vertical event markers.
- `plot_channel_comparison(session, …)` — all channels in stacked subpanels with shared x-axis.

### 11.5 Quality / diagnostics

[`viz/quality.py`](../src/photometry_analysis/viz/quality.py)

- `plot_signal_quality(session, …)` — 4-panel diagnostic: raw vs processed, control trace, raw signal-vs-control scatter (with Pearson r), processed-signal PSD up to 20 Hz.
- `plot_preprocessing_comparison(sessions: dict[str, PhotometrySession], event, channel, window, baseline, …)` — overlay PETHs from the same raw data preprocessed with different methods. Used to validate preprocessing choices.

---

## 12. Catalogs & Schemas

### 12.1 The catalog

A **photometry catalog** is a YAML file in `catalogs/` that contains everything experiment-specific. Required top-level keys: `id`, `groups`, `photometry`, `data`. Required `photometry:` sub-keys: `channels`, `sync`. The full template is at [`catalogs/_photometry_template.yaml`](../catalogs/_photometry_template.yaml); a working example is [`catalogs/photometry_mp_pilot.yaml`](../catalogs/photometry_mp_pilot.yaml).

Key sections:

```yaml
photometry:
  system: doric_nc500
  channels:
    green:    {indicator: GCaMP8m, measures: calcium,  region: VS}
    red_VS:   {indicator: rDA3m,   measures: dopamine, region: VS}
    red_DS:   {indicator: rDA3m,   measures: dopamine, region: DS}
    control:  {type: isosbestic,   wavelength_nm: 425}
  sync:
    digital_channel: DIO02
    behavioral_event: tone_on_ts
    gap_threshold_s: null   # null = auto-detect

data:
  source_path:   "data/Photometry"          # raw .doric + behavioral CSVs
  sessions_path: "data/photometry_sessions" # extracted .h5 files, one per session

analysis:
  preprocessing:
    method: isosbestic_dff
    lowpass_cutoff_hz: 2.0
    isosbestic_method: irls
    normalization: dff
  default_channel: green
  default_event: tone_on_s
  peth_window: [-5, 10]
  baseline_window: [-5, -1]
  waterfall_sort: trial_order
```

[`catalog.py`](../src/photometry_analysis/catalog.py) provides typed accessors so analysis code never touches dict keys directly:

| Function | Returns |
|---|---|
| `load_photometry_catalog(path)` | Parsed and validated catalog. |
| `get_photometry_channels(catalog)` | `{name: {indicator, measures, region, …}}` |
| `get_preprocessing_params(catalog)` | `{method, lowpass_cutoff_hz, isosbestic_method, normalization, …}` (with defaults). |
| `get_alignment_params(catalog)` | `{digital_channel, behavioral_event, gap_threshold_s}` |
| `get_analysis_defaults(catalog)` | `{default_channel, default_event, peth_window, baseline_window, waterfall_sort}` |
| `get_data_paths(catalog)` | `{source_path, sessions_path}` — `sessions_path` holds extracted .h5 files; preprocessing is applied on demand. |
| `get_animals(catalog, group="all")` | List of animal IDs in a group. |
| `get_excluded_animals(catalog)` | List (or `[]`). |

The AI is forbidden by [`.claude/rules/photometry-code-generation.md`](../.claude/rules/photometry-code-generation.md) and [`.claude/rules/ai-code-generation.md`](../.claude/rules/ai-code-generation.md) from hardcoding any of these — every analysis cell must call `get_analysis_defaults()` and use whatever the catalog says.

### 12.2 Schemas

[`schemas.py`](../src/photometry_analysis/schemas.py) defines pandera schemas for the three key DataFrame stages:

- **`ExtractedSignalSchema`** — `time_s ≥ 0` plus optional `green`, `red_VS`, `red_DS`, `control` columns.
- **`EventTableSchema`** — requires `trial_number ≥ 1`, `outcome ∈ {0, 1}` (nullable), `animal_id`, `session_id`. Other columns allowed.
- **`EpochSummarySchema`** — requires `trial_number`, `peak_amplitude`, `peak_latency`, `mean_in_window`, `auc`. Other columns allowed.

`validate_dataframe(df, schema, head=None, lazy=False)` is the convenience wrapper — it validates, prints a warning if validation fails, and re-raises the schema error.

---

## 13. How the AI Uses the Package

This is the core question of the second half of your request. The AI is not free-styling Python — it operates within a tightly scaffolded system that turns natural-language questions into reproducible analysis cells.

### 13.1 The four context layers

When you ask a question, the AI consults (in order):

1. **`CLAUDE.md`** — project-wide architecture: that there are two packages, that the catalog routes between them, that DataFrames are the universal interface, that ITI/WSLS rules apply, etc.
2. **`.claude/rules/`** — strict rules that override defaults:
   - [`photometry-code-generation.md`](../.claude/rules/photometry-code-generation.md) — package routing, what to load from, how to extract epochs, how to compare conditions, how to interpret signal direction (e.g., "after `isosbestic_dff` peaks > 2 z-units are robust").
   - [`photometry-function-registry.md`](../.claude/rules/photometry-function-registry.md) — a complete table of every public function with signatures and notes. The AI is told to **check this registry before writing any computation**.
   - [`ai-code-generation.md`](../.claude/rules/ai-code-generation.md) — universal rules: use library functions, read parameters from the catalog, assert after every step, state expected ranges, prefix cell-local variables with `_`, one figure per Marimo cell.
   - [`catalog-format.md`](../.claude/rules/catalog-format.md) — what catalogs must contain.
3. **`context/photometry/`** — domain knowledge that helps the AI interpret what it sees:
   - [`DATA_DICTIONARY.md`](../context/photometry/DATA_DICTIONARY.md) — file formats, HDF5 structure, preprocessing methods table, alignment protocol, file-matching convention.
   - [`DOMAIN_KNOWLEDGE.md`](../context/photometry/DOMAIN_KNOWLEDGE.md) — what dopamine and calcium signals look like, expected effect sizes, common pitfalls (photobleaching, motion, isosbestic overcorrection, alignment errors), how to read a PETH, how to interpret VS vs DS dopamine.
   - [`ANALYSIS_MENU.md`](../context/photometry/ANALYSIS_MENU.md) — a **scientist-facing** plain-language menu. Each entry has a question, a one-line description, and the function chain that powers it. This is what lets the AI map "show me wins vs losses" → `extract_epochs → split_epochs("outcome") → plot_peth`.
4. **The catalog** — the experiment-specific facts (which animals, which channels, default windows, paths).

### 13.2 The skill system

User-invocable skills in [`.claude/skills/`](../.claude/skills/) are the operational playbooks. The two photometry skills are:

- **`/photometry-quick-look <experiment_id>`** — text-only summary: experiment overview, per-session trial counts and durations, per-channel SNR and bleaching, alignment quality grades, list of warnings. No figures, no notebook editing. The AI uses this to triage data before any analysis.
- **`/analyze-photometry <experiment_id>`** — full analysis pipeline. Reads the catalog, loads sessions, runs `quality_report` first, then writes new Marimo cells (one per figure) using the **inner function pattern** (see below). It contains 8 ready-made code patterns covering PETH win/loss, waterfall, 3D waterfall, side-by-side comparison, group PETH, event-vs-baseline test, cluster permutation, behavioral integration, and signal quality.

The skill insists on three things:

1. **Never overwrite existing cells.** Each new figure gets a new cell with a descriptive name (e.g. `fig_peth_win_loss`).
2. **Read every parameter from the catalog.** Channel, event, window, baseline — all from `get_analysis_defaults(catalog)`.
3. **Always include a markdown explanation** with each figure: a heading, a "What this shows" sentence, a "Why it matters" sentence, and a "How to read it" sentence. So the figure is interpretable without speaking to the AI.

### 13.3 The inner-function cell pattern

Every figure cell uses this idiom (lifted directly from the `analyze-photometry` skill):

```python
@app.cell
def fig_peth_win_loss(sessions, catalog):
    def _():
        """PETH: win vs loss trials."""
        from photometry_analysis.epochs import extract_epochs, split_epochs
        from photometry_analysis.viz import plot_peth
        from photometry_analysis.catalog import get_analysis_defaults

        _defaults = get_analysis_defaults(catalog)
        _channel = _defaults["default_channel"]
        _event   = _defaults["default_event"]
        _window  = tuple(_defaults["peth_window"])
        _baseline = tuple(_defaults["baseline_window"])

        _session = sessions[0]
        _epochs  = extract_epochs(_session, _event, _channel,
                                  window=_window, baseline=_baseline)
        _split   = split_epochs(_epochs, "outcome")

        _fig = plot_peth(_epochs, groups=_split,
                         title=f"PETH: Win vs Loss ({_channel}, {_event})")

        return mo.vstack([
            mo.md("""
            ### PETH: Win vs Loss
            **What this shows:** Mean signal + SEM for win and loss trials, aligned to the event onset.
            **Why it matters:** Differential responses to win vs loss reflect reward prediction error.
            **How to read it:** Shaded region = SEM; separation between traces = outcome discrimination.
            """),
            _fig,
        ])

    _()
    return
```

The leading `_` on every variable prevents marimo from leaking them into other cells (marimo enforces no name collisions across cells). The inner function `_()` keeps the cell namespace clean.

### 13.4 How a question becomes a cell

A request like *"Show me the dopamine response to wins vs losses for VS"* triggers this chain inside the AI:

1. **Recognize the experiment is photometry.** The catalog has a `photometry:` section → import from `photometry_analysis`.
2. **Look up the question in `ANALYSIS_MENU.md`.** Finds the entry: "Show me the dopamine response to wins vs losses" → powered by `extract_epochs → split_epochs("outcome") → plot_peth`.
3. **Look up the functions in the function registry.** Finds signatures and required arguments.
4. **Read catalog defaults.** `get_analysis_defaults()` gives the default channel, event, window, baseline. The user said "VS dopamine" → override `default_channel = "red_VS"` only for this specific cell.
5. **Write the cell** using the inner-function pattern, including:
   - Imports inside the function (so they don't pollute the notebook namespace).
   - Catalog reads (no hardcoding).
   - The three-line analysis (extract → split → plot).
   - An assertion that `epochs.epochs.shape[0] > 0`.
   - A markdown explanation block.
6. **Verify the cell** by running `python .claude/tools/verify_cell.py notebooks/<id>.py <cell_name>` (the skill mandates this).
7. **Apply domain knowledge** from `DOMAIN_KNOWLEDGE.md` when interpreting results: dopamine peaks should be sharp (~200–500 ms latency), > 2 z-units = robust effect, etc. If the data looks wrong, fall back to `quality_report` first.

The same chain handles the harder questions:

- *"Are wins and losses statistically different?"* → the AI knows from `ANALYSIS_MENU.md` that the right tool is `test_trial_types(method="permutation")` because the question is about *where in time* they differ, not just whether the means in some pre-specified window are different. It writes a cell that calls the cluster permutation test, prints each cluster's timepoint range and corrected p-value, and overlays the significant time bands on the PETH.
- *"Does dopamine peak amplitude predict win-stay?"* → the AI recognizes this as signal–behavior correlation, follows the integration pattern (`enrich_events` → `extract_epochs` → `epoch_summary` → `signal_behavior_correlation`), and writes a regression scatter cell.

### 13.5 What the AI does *not* do

The rules and skill design intentionally prevent several anti-patterns:

- **No reimplementation.** If a function exists in the registry, the AI uses it. No hand-rolled mean/SEM, no inline cluster detection, no custom HDF5 readers.
- **No raw .doric in analysis.** Extraction and preprocessing are setup steps run once via `extract_session` / `preprocess_session`. Analysis only loads the preprocessed .h5.
- **No hardcoded channels, events, windows, or animal IDs.** Everything goes through the catalog accessors.
- **No silent failures.** Every cell asserts that epochs were extracted, p-values are in range, etc. The AI is told to state expected ranges as comments (e.g., `# peak: expect 1–3 z-units; if <0.5, suspect preprocessing or alignment`).
- **No bundling multiple figures into one cell.** One figure per cell. This is a marimo constraint and a code-review constraint.
- **No overwriting existing cells.** New analyses always create new, descriptively named cells.

---

## 14. End-to-End Walkthrough

A complete trip through the system, from raw recording to a published figure, looks like this:

### Setup (one time per session)

```python
from photometry_analysis.io import extract_session

# Source files → extracted .h5  (~10 s, runs once per session)
extract_session(
    phot_path="data/Photometry/NC500_Acq_20260315_M_P7763_VSDS_M_0000.doric",
    beh_path="data/Photometry/P7763_2026_03_15_10_22_03.csv",
    output_path="data/photometry_sessions/P7763_20260315.h5",
    sync_channel="audts_signal",
    sync_event="tone_on_ts",
)
```

Or batch:

```python
from photometry_analysis.io import extract_all
extract_all("data/Photometry", "data/photometry_sessions")
```

Preprocessing happens on demand at analysis time — there is no
"preprocess files to disk" step in the normal workflow. For the rare
case where you do want a frozen on-disk snapshot (e.g., sharing a
specific published preprocessing), `preprocess_session` /
`preprocess_all` remain available as opt-in utilities.

### Analysis (every session, every question)

```python
from photometry_analysis.catalog import (
    load_photometry_catalog, get_analysis_defaults, get_data_paths,
)
from photometry_analysis.io import load_experiment
from photometry_analysis.quality import quality_report
from photometry_analysis.epochs import extract_epochs, split_epochs
from photometry_analysis.viz import plot_peth_with_waterfall
from photometry_analysis.stats import test_trial_types

# 1. Catalog and sessions
catalog = load_photometry_catalog("catalogs/photometry_mp_pilot.yaml")
defaults = get_analysis_defaults(catalog)
paths = get_data_paths(catalog)
sessions = load_experiment(paths["sessions_path"])

# 2. Quality first
for s in sessions:
    report = quality_report(s)
    if report["warnings"]:
        print(s.metadata["session_id"], "→", report["warnings"])

# 3. Extract epochs using catalog defaults
ed = extract_epochs(
    sessions[0],
    event=defaults["default_event"],          # "tone_on_s"
    channel=defaults["default_channel"],      # "green"
    window=tuple(defaults["peth_window"]),    # (-5, 10)
    baseline=tuple(defaults["baseline_window"]),  # (-5, -1)
)
assert ed.epochs.shape[0] > 0

# 4. The canonical figure
fig = plot_peth_with_waterfall(ed, sort_by=defaults["waterfall_sort"],
                                title="Tone-aligned green channel")

# 5. The canonical statistic
split = split_epochs(ed, "outcome")
result = test_trial_types(split["0.0"], split["1.0"],
                          method="permutation", n_perms=1000)
for cl, p in zip(result["clusters"], result["p_values"]):
    t_start = ed.time[cl[0]]
    t_end = ed.time[cl[1] - 1]
    print(f"Cluster {t_start:.2f}–{t_end:.2f} s, p={p:.4f}")
```

### Behavioral integration

```python
from photometry_analysis.io import load_session as load_phot_session
from photometry_analysis.integration import enrich_events
from photometry_analysis.epochs import extract_epochs, split_epochs
from mp_analysis.io import load_session as load_beh_session
from mp_analysis.metrics import add_wsls, add_session_metrics

session = load_phot_session("data/photometry_sessions/P7763_20260315.h5")
beh_df = load_beh_session("data/Photometry/P7763_2026_03_15_10_22_03.csv")
beh_df = add_session_metrics(add_wsls(beh_df))
session = enrich_events(session, beh_df, merge_on="trial_number")
# session.events now contains win_stay, lose_switch, iti, session_entropy, …

ed = extract_epochs(session, "tone_on_s", "green",
                    window=(-5, 10), baseline=(-5, -1))
split = split_epochs(ed, "win_stay")   # ← works because of enrichment
```

### Group analysis

```python
from photometry_analysis.epochs import extract_group_epochs, epoch_summary
from photometry_analysis.viz import plot_group_peth, plot_group_summary

group_ed = extract_group_epochs(sessions, "tone_on_s", "green",
                                window=(-5, 10), baseline=(-5, -1))
fig_peth = plot_group_peth(group_ed, group_col="condition")

# Per-trial → per-subject summary for violin plot
per_trial = epoch_summary(group_ed, window=(0, 2))
per_subj = per_trial.groupby(["animal_id", "condition"], as_index=False)["peak_amplitude"].mean()
fig_summary = plot_group_summary(per_subj, "peak_amplitude", "condition")
```

---

## 15. Glossary of Data Types

| Type | Source | Contents |
|---|---|---|
| **`.doric` file** | Doric NC500 rig | Raw HDF5 with multiple LockIn groups, two time axes (signal + digital), ~900 MB. |
| **Behavioral CSV** | Matching-pennies rig | One row per trial with `*_ts` (ms) timestamps, `error_flg`, `well_id`. |
| **Extracted `.h5`** | `extract_session()` | `signals/` (raw + time_s), `events/` (in photometry seconds), HDF5 attrs (alignment + source paths). ~4–8 MB. |
| **Preprocessed `.h5`** | `preprocess_session()` | `raw/`, `processed/`, `events/`, `preprocessing/` group with `method` + params. ~7 MB. |
| **`PhotometrySession`** | `load_session()` | In-memory dataclass: `signals`, `raw`, `events` (DataFrames) + `metadata`, `preprocessing` (dicts). |
| **`EpochData`** | `extract_epochs()` | `epochs` (n_trials × n_timepoints ndarray), `time` (relative seconds), `trial_info` (DataFrame, row-aligned). |
| **Epoch summary** | `epoch_summary()` | Per-trial DataFrame with `peak_amplitude`, `peak_latency`, `mean_in_window`, `auc`, plus all `trial_info` columns. |
| **Quality report** | `quality_report()` | Dict: `signal_quality` (per-channel SNR/bleaching/saturation), `alignment_quality` (residual + grade), `warnings` list. |
| **Catalog** | `load_photometry_catalog()` | Parsed YAML dict with `id`, `groups`, `photometry` (channels + sync), `data` (paths), `analysis` (preprocessing + defaults). |

---

## Where to look next

- **Source of truth for available functions:** [`.claude/rules/photometry-function-registry.md`](../.claude/rules/photometry-function-registry.md)
- **Code-generation rules the AI follows:** [`.claude/rules/photometry-code-generation.md`](../.claude/rules/photometry-code-generation.md) + [`.claude/rules/ai-code-generation.md`](../.claude/rules/ai-code-generation.md)
- **Plain-language menu of analyses:** [`context/photometry/ANALYSIS_MENU.md`](../context/photometry/ANALYSIS_MENU.md)
- **File formats and pipeline stages in detail:** [`context/photometry/DATA_DICTIONARY.md`](../context/photometry/DATA_DICTIONARY.md)
- **Signal interpretation and pitfalls:** [`context/photometry/DOMAIN_KNOWLEDGE.md`](../context/photometry/DOMAIN_KNOWLEDGE.md)
- **The skill that runs the standard pipeline:** [`.claude/skills/analyze-photometry/SKILL.md`](../.claude/skills/analyze-photometry/SKILL.md)
- **The skill for triage:** [`.claude/skills/photometry-quick-look/SKILL.md`](../.claude/skills/photometry-quick-look/SKILL.md)
- **A working catalog:** [`catalogs/photometry_mp_pilot.yaml`](../catalogs/photometry_mp_pilot.yaml)
- **A blank catalog template:** [`catalogs/_photometry_template.yaml`](../catalogs/_photometry_template.yaml)
