# Function Registry

> **AI-context layer.** The ARGUS skills read this when writing your analysis code — you don't open it directly. Human how-tos live in [`docs/guides/`](../../docs/guides/).

Complete reference for all `mp_analysis` public functions **and** the registered `argus.compute_*` functions that wrap them with provenance + canonical-table writes.

**Which one to call?** Per ADR-033, the `argus.compute_*` family is the canonical path for new analyses; `mp_analysis` functions remain as the underlying math leaves (KEEP-tier, untouched) plus user-facing wrappers (DEPRECATE-tier — still work, will emit `DeprecationWarning` post-7.5.C, removed only after Phase 9). See [`docs/guides/HOW_TO_ANALYZE_VIA_ARGUS.md`](../../docs/guides/HOW_TO_ANALYZE_VIA_ARGUS.md) for the canonical patterns. **In `notebooks/` and `.claude/skills/`, the retired leaf loaders (`load_experiment`, `data_quality_report`, `extract_epochs`, `get_signals`) are BLOCKED by the boundary guard** — read through `ds.view('trials', flag_policy='default_view_v1')` and `ds.quality_report(session_id)` there instead. The rows below document the leaf signatures for reference; they are not the analysis-surface entry points.

## `mp_analysis.catalog`

| Function | Signature | Returns | Notes |
|---|---|---|---|
| `load_catalog` | `(yaml_path: str \| Path) -> dict` | Parsed catalog dict | Validates required keys; raises `FileNotFoundError` / `ValueError` |
| `get_condition_for_date` | `(catalog: dict, date: str \| date) -> str \| None` | Condition label or `None` | `None` = date not in any condition -> exclude from analysis |
| `get_analysis_defaults` | `(catalog: dict) -> dict` | `catalog["analysis"]` block | ITI bins, WSLS variant, entropy window, trial limits |
| `get_animals` | `(catalog: dict, group: str = "all") -> list[str]` | Animal ID list | Raises `KeyError` if group absent |
| `get_excluded_animals` | `(catalog: dict) -> list[str]` | Excluded animal IDs | Empty list if no exclusions defined |

## `mp_analysis.io`

| Function | Signature | Returns | Notes |
|---|---|---|---|
| `load_session` | `(filepath: str \| Path) -> pd.DataFrame` | One row per trial | Strips column names + string values; converts `error_flg` to float; adds `animal_id`, `session_date`, `session_id`, `trial_number`, `session_elapsed_time` |
| `load_experiment` | `(data_dir: str \| Path, catalog: dict, compute_extended: bool = False) -> pd.DataFrame` | All sessions concatenated | Adds `condition`, `iti` (ms), `sampled_both_wells`, `react_time`, `response_time`, `init_time`; applies catalog filters. When `compute_extended=True`: adds ITI by outcome, lick/poke metrics, time_in_well, poke_before_light, test_day_idx, consec_trial_idx, cumulative_elapsed, session_countdown, num_rewards, prob_no_resp, prob_same |

## `mp_analysis.metrics`

**WSLS** (all respect session boundaries; first trial of each session = NaN)

| Function | Signature | Returns | Notes |
|---|---|---|---|
| `win_stay` | `(df: pd.DataFrame, variant: str = "all") -> pd.Series` | Float Series | NaN after loss or at session start; `"NoMultWellResp"` additionally NaNs multi-well trials if `sampled_both_wells` column present |
| `lose_switch` | `(df: pd.DataFrame, variant: str = "all") -> pd.Series` | Float Series | NaN after win or at session start; same variant logic |
| `add_wsls` | `(df: pd.DataFrame, variant: str = "all") -> pd.DataFrame` | Copy of `df` + `win_stay` + `lose_switch` cols | Calls `win_stay` + `lose_switch`; does not mutate input |

**Rolling metrics**

| Function | Signature | Returns | Notes |
|---|---|---|---|
| `performance` | `(outcomes: pd.Series, window: int = 10) -> pd.Series` | Rolling win rate [0, 1] | `1 - error_flg` rolling mean; `min_periods=1` |
| `choice_probability` | `(choices: pd.Series, window: int = 10) -> pd.Series` | Rolling P(R) [0, 1] | L=0, R=1; rolling mean; `min_periods=1` |

**Entropy**

| Function | Signature | Returns | Notes |
|---|---|---|---|
| `response_entropy` | `(choices: pd.Series, window: int = 4) -> float` | Entropy in bits | Non-overlapping `window`-trial patterns -> decimal index -> Shannon entropy + Miller-Madow correction using `n_trials` (not `n_windows`); returns `nan` if fewer than `window` valid choices |

**Session-level metrics**

| Function | Signature | Returns | Notes |
|---|---|---|---|
| `add_session_metrics` | `(df: pd.DataFrame, entropy_window: int = 4, wsls_variant: str = "all") -> pd.DataFrame` | Copy of `df` + 6 session-level columns | Computes per-session: `session_entropy`, `session_performance`, `session_prob_r`, `session_prob_win_stay`, `session_prob_lose_switch`, `session_num_trials`; broadcasts as constant columns within each session. Matches Matlab session-level properties (`RespEntropy`, `PercentCorrectChoice`, etc.) |

**Binning**

| Function | Signature | Returns | Notes |
|---|---|---|---|
| `add_trial_bins` | `(df: pd.DataFrame, bin_size: int = 20) -> pd.Series` | Int Series | `floor((trial_number - 1) / bin_size) + 1`; trials 1-20 -> bin 1, etc. |
| `add_time_bins` | `(df: pd.DataFrame, bin_seconds: int = 300) -> pd.Series` | Int Series | `floor((session_elapsed_time - 1) / bin_seconds) + 1`; clipped >= 1; first trial (t=0) clips to bin 1 |
| `compute_trial_bin_means` | `(df, metric_col: str, bin_size: int = 20, group_cols: list[str] \| None = None) -> pd.DataFrame` | `[*group_cols, mean, sem, count]` | Default `group_cols=["condition", "trial_bin"]`; **hierarchical averaging**: session->animal->condition (matches Matlab `makeDS` with `avgLevel={'Ses_id'}`); `mean`/`sem` are across animals; `count` = number of animals (or sessions if no `animal_id`) |
| `compute_time_bin_means` | `(df, metric_col: str, bin_seconds: int = 300, group_cols: list[str] \| None = None) -> pd.DataFrame` | `[*group_cols, mean, sem, count]` | Default `group_cols=["condition", "time_bin"]`; same hierarchical averaging as `compute_trial_bin_means` |

## `mp_analysis.iti_analysis`

| Function | Signature | Returns | Notes |
|---|---|---|---|
| `make_iti_bins` | `(start_ms: float, step_ms: float, end_ms: float) -> np.ndarray` | 1-D float array of edges | Equivalent to Matlab `start:step:end`; uses `np.arange(start, end+1, step)` |
| `iti_binned_summary` | `(df, metric_col: str, bin_edges: np.ndarray, min_trials: int = 60, hierarchical: bool = False, filter_nan_metric: bool = True) -> pd.DataFrame` | `[bin_idx, right_edge_ms, x, mean, sem, count, n_total]` | x = log10(right_edge_ms/1000); `filter_nan_metric=True` drops NaN metric rows before binning (matches Matlab pre-filtering); `hierarchical=False` (default) pools all trials (matches Matlab `logITIvsParam_v2`); `hierarchical=True` does session->animal->bin averaging |
| `iti_regression` | `(binned_df, poly_order: int = 1, max_time_ms: float = 11000.0, weighted: bool = False) -> dict` | `{coef, r2, r2_adj, n_bins}` | Filter: strictly `0 < x < log10(max_time_ms/1000)`; requires >= `poly_order+2` bins or returns NaN; `poly_order=0` -> OLS `[intercept, slope]`; `poly_order>=1` -> polyfit `[a_n,...,a_0]` highest-power first; `weighted=True` uses `w = n_total/10^x` |
| `run_iti_analysis` | `(df, metric_col: str, iti_params: dict) -> dict` | `{condition: {binned, regression}}` | Reads all params from catalog's `analysis.iti.<metric>` block; auto-weights when `poly_order > 0`; uses pooled trial-level means with NaN pre-filtering (matching Matlab) |
| `make_quantile_iti_bins` | `(iti_values: np.ndarray, n_bins: int = 10) -> np.ndarray` | 1-D float array of edges | Replaces Matlab `-QuantBins`; creates edges from quantiles so bins have equal trial counts |
| `compute_auc` | `(x, y, x_min=None, x_max=None) -> float` | Area under curve | Trapezoidal integration; NaN if < 2 valid points |
| `compute_subject_auc` | `(df, metric_col, iti_params, conditions=None) -> pd.DataFrame` | `[animal_id, condition, auc]` | Per-subject AUC from ITI regression curves |
| `auc_comparison` | `(df, metric_col, iti_params, baseline_condition, treatment_condition) -> dict` | `{subject_auc, pct_change, ttest, mean_pct_change, sem_pct_change}` | Replaces Matlab `compute_diffAUC_LogITIstruct`; percent AUC change + one-sample t-test |
| `iti_mediated_effect` | `(df, metric_col, iti_params, baseline_condition, treatment_condition, model_func=None) -> dict` | `{subject_data, observed_ttest, predicted_ttest, direct_effect_ttest}` | Replaces Matlab `comp_DiffParamITI`; separates ITI-mediated vs direct treatment effects; `model_func` overrides polynomial prediction |
| `confidence_bands` | `(x_eval, coef, poly_order, x_data, y_data, weights=None, alpha=0.05) -> tuple` | `(y_pred, y_lower, y_upper)` | Scheffe simultaneous confidence bands for regression mean |
| `run_iti_analysis_per_subject` | `(df, metric_col, iti_params) -> pd.DataFrame` | `[animal_id, condition, coef_0, ..., r2, r2_adj, n_bins]` | Per-subject ITI regression coefficients |

## `mp_analysis.block_analysis`

| Function | Signature | Returns | Notes |
|---|---|---|---|
| `set_block_by_probability` | `(df) -> pd.DataFrame` | Copy + `block_id`, `block_type` | Block ID from L/R reward probability changes |
| `set_block_by_magnitude` | `(df, min_trials=1) -> pd.DataFrame` | Copy + `block_id`, `block_type` | Block from reward magnitude (Big_R/Big_L/Neutral) |
| `set_block_gonogo` | `(df, min_trials=1) -> pd.DataFrame` | Copy + `block_id`, `block_type` | Go/no-go block classification |
| `add_block_trial_index` | `(df) -> pd.DataFrame` | Copy + `block_trial_idx` | Within-block trial number (requires `block_id`) |
| `high_value_well` | `(df) -> pd.DataFrame` | Copy + `high_value_well` | Which well has higher reward ("L"/"R"/NaN) |
| `low_effort_choice` | `(df, low_effort_map) -> pd.DataFrame` | Copy + `low_effort_choice` | 1.0 if chose the low-effort option |
| `stim_previous_trial` | `(df) -> pd.DataFrame` | Copy + `stim_prev_trial` | Shift of stimulation flag by 1 trial |

## `mp_analysis.modeling`

| Function | Signature | Returns | Notes |
|---|---|---|---|
| `fit_qlearning` | `(choices, rewards, n_actions=2, bounds=None) -> dict` | `{alpha, beta, log_likelihood, bic, q_values, choice_probabilities, accuracy}` | Q-learning with softmax; multi-start L-BFGS-B optimization |
| `logistic_choice_regression` | `(df, n_back=5, session_col="session_id") -> pd.DataFrame` | `[predictor, coefficient, se, z_stat, p_value]` | Logistic regression on past choices/rewards; replaces Matlab `computeLogitRegression_symmetricRew` |

## `mp_analysis.schemas`

| Class / Function | Description |
|---|---|
| `RawSessionSchema` | Validates `load_session()` output: `animal_id`, `session_date` (YYYY-MM-DD), `session_id`, `trial_number` (>=1), `error_flg` ({0.0,1.0}), `session_elapsed_time` (>=0). Extra CSV columns allowed. |
| `ExperimentSchema` | Extends `RawSessionSchema` with `condition` (nullable str), `iti` (float, nullable), `sampled_both_wells` ({0.0,1.0}, nullable). Validates `load_experiment()` output. |
| `WSLSSchema` | Extends `ExperimentSchema` with `win_stay` and `lose_switch` ({0.0,1.0}, nullable). Validates `add_wsls()` output. |
| `BinnedMeansSchema` | Validates `compute_trial_bin_means()` / `compute_time_bin_means()` output: `mean` (nullable), `sem` (>=0, nullable), `count` (>=1). Extra columns (condition, bin) allowed. |
| `ExtendedExperimentSchema` | Extends `ExperimentSchema` with `iti_after_win`, `iti_after_lose`, `test_day_idx`, `consec_trial_idx`, `prob_same`, `prob_no_resp`. Validates `load_experiment(compute_extended=True)` output. |
| `BlockAnalysisSchema` | Extends `ExperimentSchema` with `block_id` (>=1, nullable), `block_trial_idx` (>=1, nullable). Validates block analysis output. |
| `ITIBinnedSchema` | Validates `iti_binned_summary()` output: `bin_idx`, `right_edge_ms` (>0), `x`, `mean`, `sem` (>=0), `count`, `n_total`. Cross-column check: `n_total >= count`. |
| `validate_dataframe(df, schema, *, head=None, lazy=False)` | Convenience wrapper: validates *df* against *schema*; prints warning + re-raises `SchemaError`. `head=` limits rows; `lazy=True` collects all errors. |

## `mp_analysis.stats`

| Function | Signature | Returns | Notes |
|---|---|---|---|
| `grouped_summary` | `(df, metric_col, group_cols, avg_levels=None, stat_func="mean") -> pd.DataFrame` | `[*group_cols, mean, sem, count]` | Replaces Matlab `makeDS`; flexible hierarchical averaging; `avg_levels=["session_id"]` matches Matlab `avgLevel={'Ses_id'}` |
| `rsquare` | `(y_actual, y_predicted, with_constant=True) -> dict` | `{r2, rmse}` | Replaces Matlab `rsquare.m`; supports centered and uncentered R-squared |
| `correlation` | `(df, x_col, y_col, group_col=None) -> pd.DataFrame` | `[group?, slope, intercept, r2, r2_adj, f_stat, p_value, n]` | Replaces Matlab `corr.m`; OLS regression with optional per-group fits |
| `paired_ttest` | `(x, y, alternative="two-sided") -> dict` | `{t_stat, p_value, n, mean_diff, sem_diff, ci_95}` | Wraps `scipy.stats.ttest_rel`; `alternative` = "two-sided", "less", or "greater" |
| `one_sample_ttest` | `(x, popmean=0.0, alternative="two-sided") -> dict` | `{t_stat, p_value, n, mean, sem, ci_95}` | Wraps `scipy.stats.ttest_1samp`; `alternative` = "two-sided", "less", or "greater" |
| `ks_test` | `(x, y) -> dict` | `{statistic, p_value}` | Wraps `scipy.stats.ks_2samp` for ITI distribution comparison |
| `cross_predict` | `(coef, x_test, y_test, poly_order=1) -> dict` | `{r2, rmse, y_pred, residuals}` | Evaluate polynomial model on test data; replaces Matlab `testOfFit_nlmObjs.m` |
| `rm_anova` | `(df, dv, within, subject, between=None) -> dict` | `{source, ddof1, ddof2, F, p_value, np2, eps, sphericity_p}` | Repeated-measures ANOVA via pingouin; supports mixed designs with `between` |

## `mp_analysis.quality`

| Function | Signature | Returns | Notes |
|---|---|---|---|
| `data_quality_report` | `(data_dir: str \| Path, catalog: dict, df: pd.DataFrame) -> dict` | See keys below | Cross-references raw CSV files, catalog expectations, and loaded DataFrame to surface data issues |

**Return dict keys:**

| Key | Type | Description |
|---|---|---|
| `files_scanned` | `int` | Total CSV files found in data_dir |
| `sessions_found` | `int` | Unique (animal, date) pairs in file inventory |
| `sessions_loaded` | `int` | Unique sessions in final df |
| `trials_loaded` | `int` | Total rows in df |
| `excluded_animals` | `list[dict]` | Each: `{id, reason, files_skipped}` |
| `duplicate_files` | `list[dict]` | Each: `{animal_id, date, n_files, action}` |
| `missing_sessions` | `list[dict]` | Each: `{animal_id, date, condition}` |
| `filtered_sessions` | `list[dict]` | Each: `{animal_id, date, condition, reason}` |
| `unlabelled_dates` | `list[dict]` | Each: `{date, animals}` |
| `session_matrix` | `pd.DataFrame` | Animals (rows) x dates (cols), status strings as values |

## `mp_analysis.viz`

| Function | Signature | Returns | Notes |
|---|---|---|---|
| `condition_color` | `(label: str) -> str` | Hex color string | Wong colorblind-safe palette with deterministic fallback |
| `plot_session_summary` | `(df, session_id, window=10) -> Figure` | 3-panel figure | Choice scatter + rolling performance + rolling P(R) |
| `plot_trial_binned` | `(df, metric_col, bin_size=20, title=None, color_map=None) -> Figure` | Line plot | One line per condition with SEM error bars |
| `plot_time_binned` | `(df, metric_col, bin_seconds=300, title=None, color_map=None) -> Figure` | Line plot | Same as trial_binned but x-axis in minutes |
| `plot_group_summary` | `(df, metric_col, title=None) -> Figure` | Violin + dots | Per-condition violin with individual animal dots and within-subject lines |
| `plot_iti_regression` | `(binned_summary, regression_result, ..., show_bands=False) -> Axes` | Single axes | Scatter + regression curve for one condition; `show_bands=True` adds confidence bands |
| `plot_iti_comparison` | `(df, metric_col, iti_params, conditions=None, title=None, show_bands=False) -> Figure` | Combined figure | All conditions overlaid on single axes; `show_bands=True` adds confidence bands |
| `plot_errorbar_comparison` | `(summary_df, x_col, group_col=None, ..., style="errorbar") -> Figure` | Grouped comparison | Replaces Matlab `plot_plotStruct`; styles: "errorbar", "bar"; supports individual overlays and subject connecting lines |
| `plot_iti_full` | `(df, metric_col, iti_params, conditions=None, title=None) -> Figure` | 4-panel figure | Replaces full Matlab `logITIvsParam_v2` output: histogram, CDF, regression, trial counts; KS test annotation |
| `plot_session_overview` | `(df, catalog=None, metrics=None) -> Figure` | Multi-panel figure | Session-level metrics over experiment timeline; auto-computes session metrics |
| `plot_metric_grid` | `(df, metric_cols, mode="trial_binned", bin_size=20, bin_seconds=300, group_cols=None, avg_levels=None, ncols=3, figsize=None, title=None, color_map=None) -> Figure` | N-panel subplot grid | Three modes: `"trial_binned"` (mean+/-SEM vs trial bin), `"time_binned"` (mean+/-SEM vs elapsed min), `"session"` (per-animal connecting lines across conditions). Missing columns skipped with `UserWarning`; all missing raises `ValueError`. |
| `plot_session_detailed` | `(df, session_id, panels=None, window=10) -> Figure` | Multi-panel figure | Selectable panels: "choice", "performance", "prob_r", "response_time", "licks", "lr_summary". Missing columns -> skip panel with warning |
| `plot_correlation` | `(df, x_col, y_col, group_col=None) -> Figure` | Scatter + OLS | Per-group regression lines with R-squared annotation |
| `plot_slope_histogram` | `(slopes, group_labels=None) -> Figure` | Histogram | Per-subject slope distribution + t-test annotation |
| `plot_coefficient_scatter` | `(coef_df, x_coef, y_coef) -> Figure` | Scatter | Regression coefficient scatter, one dot per subject |
| `plot_iti_per_subject` | `(df, metric_col, iti_params) -> Figure` | Overlay plot | Each subject's ITI regression curve, colored by condition |
| `plot_iti_effect_comparison` | `(effect_result) -> Figure` | 2-panel figure | Observed vs predicted from `iti_mediated_effect()` |
| `plot_auc_comparison` | `(auc_result) -> Figure` | Errorbar + dots | % AUC change with individual subject dots |

---

## Registered ARGUS `compute_*` functions

Phase 7 wrapped the math leaves above with `argus.compute_*` functions that write feature rows or table artifacts into the canonical data layer with full provenance (input/parameter/environment hashes, git commit + dirty flag, `flag_policy_id`). All take a `Dataset`, a `Selection`, and a required `run: AnalysisRunHandle` kwarg. Math delegation per ADR-031 (math-layer names win over spec names).

**Calling pattern** — open a run, call any number of `compute_*` functions, finish:

```python
run = ds.begin_run(name="my_analysis", parameters={...},
                   flag_policy="default_view_v1")
compute_subject_iti_auc(ds, sel, run=run,
                        metric="lose_switch", condition="clon",
                        iti_params=iti_params)
run.finish()
```

Results land in `data/tables/entity_features/run_id=<run_id>/part-NNN.parquet` (or `data/draft_artifacts/<run_id>/<rel_path>` for table-writers). Read them back via `ds.features(sel, name, version=...)`.

| Function | Entity kind | Required kwargs | Persisted via | Feature version pattern | Math source |
|---|---|---|---|---|---|
| `compute_win_stay` | interval (trial) | `variant` | entity_features | `v1+<variant>` | `mp_metrics.add_wsls` |
| `compute_lose_switch` | interval (trial) | `variant` | entity_features | `v1+<variant>` | `mp_metrics.add_wsls` |
| `compute_session_performance` | session | — | entity_features | `v1` | `mp_metrics.add_session_metrics` |
| `compute_session_entropy` | session | `entropy_window` | entity_features | `v1+w<window>` | `mp_metrics.add_session_metrics` |
| `compute_session_prob_r` | session | — | entity_features | `v1` | `mp_metrics.add_session_metrics` |
| `compute_session_prob_win_stay` | session | — | entity_features | `v1` | `mp_metrics.add_session_metrics` |
| `compute_session_prob_lose_switch` | session | — | entity_features | `v1` | `mp_metrics.add_session_metrics` |
| `compute_subject_iti_auc` | animal | `metric`, `condition`, `iti_params` | entity_features | `v1+m:<metric>+cond:<cond>` | `mp_iti.auc_comparison` |
| `compute_subject_iti_auc_pct_change` | animal | `metric`, `baseline_condition`, `treatment_condition`, `iti_params` | entity_features | `v1+m:<metric>+base:<b>+treat:<t>` | `mp_iti.auc_comparison` |
| `compute_subject_iti_mediation` | animal | `metric`, `baseline_condition`, `treatment_condition`, `iti_params` | entity_features (4 slots) + save_table (2 t-test tables) | `v1+m:<metric>+base:<b>+treat:<t>` per slot | `mp_iti.iti_mediated_effect` |
| `compute_condition_iti_binned` | — | `metric`, `condition`, `iti_params` | save_table → `draft_artifacts/<run_id>/condition_iti_binned__<metric>__<cond>.parquet` | n/a | `mp_iti._binning` |
| `compute_condition_iti_regression` | — | `metric`, `conditions`, `iti_params` | save_table → `draft_artifacts/<run_id>/condition_iti_regression__<metric>.parquet` | n/a | `mp_iti._regression.run_iti_analysis` (the wrapper, not the leaf — applies `weighted = poly_order > 0` per Matlab `fitnlm`) |

**Required kwargs are enforced** — calling without them raises `TypeError` with a pointer to the catalog field that supplies the parameter (e.g. `wsls_variant` for `compute_win_stay`).

**Reading multi-slot features** (`subject_iti_mediation` writes 4 slots per condition pair). The `compute_*` function returns a `dict[slot_name → feature_version]`; pass each version into a separate `ds.features(sel, name, version=v)` call. Or discover available versions on disk by scanning `entity_features.parquet` with `argus.tables.read_table` and filtering on `feature_name` + a substring match on `feature_version`. See [`notebooks/examples/clonidine_pilot_argus.py`](../../notebooks/examples/clonidine_pilot_argus.py) cell `q_b1_subject_features_via_argus` for the pattern.

**Reading save_table artifacts.** `compute_condition_iti_binned` / `compute_condition_iti_regression` write Parquet files into `data/draft_artifacts/<run_id>/`. No public ARGUS reader exists yet (Phase 10's `AnalysisArtifactRecord` lands the registry); hard rule #4 forbids `pd.read_parquet` from notebooks. For now, inspect via the per-run `MANIFEST.json` (`saved_tables` array carries `rel_path`, `function_id`, `parameters` per saved table). Tracked: post-Phase-10 retrofit.

## Dataset / Selection / Grouping (the argus public surface)

Phase 7 also delivered the user-facing typed-selection surface. Quick reference; full canonical spec in [`ARGUS_Design_v0.35_MD/FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`](../../docs/dev/ARGUS_Design_v0.35_MD/FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md).

| Method | Returns | Notes |
|---|---|---|
| `Dataset(root)` | `Dataset` | Opens the canonical data root (`data/`). Reads tables on demand. |
| `Dataset.view(name, *, flag_policy='default_view_v1', assert_fresh=True)` | `pd.DataFrame` | Materialized view (only `'trials'` in Phase 7). Raises `StaleViewError` if sources have changed. |
| `Dataset.assert_fresh(view_name)` | `None` | Raises `StaleViewError` if any source-table or feature-version is newer than the view's build. |
| `Dataset.rebuild_view('trials', *, run=None)` | `view_build_id: str` | Folds latest entity_features into the view; updates `view_manifest`. |
| `Dataset.trials(task=None, where=None, order_by=None, flag_policy=...)` | `Selection(kind='trial')` | Convenience wrapper over `select(kind='trial', ...)`. `where` accepts a pandas-query string. |
| `Dataset.intervals(...)` / `Dataset.events(...)` | `Selection` | Same shape for non-trial kinds. |
| `Dataset.select(kind, where=None, *, view=None, order_by=None, label=None, flag_policy=...)` | `Selection` | Generic typed Selection constructor. `subset=` is NotImplementedError (DEFERRED). |
| `Dataset.selection_from_ids(kind, ids, *, label=None, order_by=None, flag_policy=...)` | `Selection` | Build from raw entity-id array. Caller responsible for ID order if `order_by` set. |
| `Dataset.relate(source, target_kind, relation, *, where=None, target_selection=None, cardinality='many', label=None)` | `Selection(kind=target_kind)` | Phase 7 ships 4 of 8 relations: `child_of`, `parent_of`, `within`, `nearest_preceding`. The others raise NotImplementedError. **Not transitive** — trial's `parent_of` is session, not animal. |
| `Dataset.aggregate(selection_or_grouping, metric, *, by, hierarchy, missing='drop', flag_policy=...)` | `AggregatedMeasure` | `metric` may be a column name, registered feature_name, or a `pd.Series` indexed by entity_id. `hierarchy` in Phase 7 restricted to `['trial','session','animal']`. |
| `Dataset.features(sel, names, *, version=None)` | `pd.DataFrame` (entity_id + one col per name) | Reads `entity_features.parquet`. `version=None` → latest; `version=str` → pinned; `version=dict` → per-feature pins. |
| `Dataset.begin_run(name, parameters, flag_policy='default_view_v1', *, created_by='argus')` | `AnalysisRunHandle` | Opens a run; capture environment + git state happens at `.finish()`. |
| `Selection.where(**equalities)` | `Selection` | Filter by `column=value` on source table OR feature_name fall-through. |
| `Selection.filter(where_callable, label=None)` | `Selection` | Per-row callable predicate. Slower than `where`; use when equality isn't enough. |
| `Selection.order(by)` | `Selection` | Mark as ordered. Required before `nth_within(order_by=None)`. |
| `Selection.rank_within(parent, by, where=None)` | `Selection` | Sort within each parent by `by`. |
| `Selection.nth_within(parent, n, order_by=None, where=None)` | `Selection` | 1-based n-th per parent. Raises `OrderedSelectionRequiredError` if not pre-ordered and no `order_by`. |
| `Selection.bucket_consecutive(size, within, order_by=None)` | `Grouping` (typed by kind) | Value-based bucketing (parity with `mp_metrics.add_trial_bins`). |
| `Selection.table(columns=None)` | `pd.DataFrame` | Source rows in selection order. Use `.table()['animal_id'].unique()` to get animal IDs (audit only gives counts). |
| `Selection.features(names, *, version=None)` | `pd.DataFrame` | Delegates to `Dataset.features(self, ...)`. |
| `Selection.audit()` | `AuditReport` | Fields: `n_entities`, `n_animals`, `n_sessions`, `n_blocks`, `flag_policy`, `view_build_id`, `dropped_by_flags`, `missing_required_anchor`. Does NOT carry the IDs themselves. |
| `Selection & other` / `\|` / `-` | `Selection` | Set ops on same-kind Selections. Cross-kind raises `GrainMismatchError`. |
| `Grouping.audit()` | `GroupingAuditReport` | Per-group + rollup counts; `flag_policy='mixed'` if member selections disagree. |
| `AggregatedMeasure.to_dataframe(include_counts=True)` | `pd.DataFrame` | Flat (group, by_col, mean, sem, n_trials, n_sessions, n_animals). |
| `AggregatedMeasure.provenance` | `dict` | Carries `metric_kind` ∈ {`'column'`, `'feature'`, `'series'`} + `feature_versions: dict[name, version]` (empty when `metric_kind='column'` — then check `view_manifest.feature_versions_json`). |

**Stubs still deferred (Phase 10 — modeling artifacts):** `Dataset.build_feature_matrix`, `Dataset.fit_model`, `Dataset.fit_residual_model`. *(The Phase-8 photometry surface — `Dataset.snippets`, `Dataset.segments`, `Selection.signals`, `Grouping.load_all_signals` — has SHIPPED and is fully implemented; see `context/photometry/FUNCTION_REGISTRY.md` for signatures.)*
