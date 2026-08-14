# ARGUS v0.35 - Analysis Operations

This document defines how analyses are performed in **ARGUS** v0.35. The API is designed to be small enough for humans to use comfortably, strict enough to prevent common indexing failures, and explicit enough for future AI-assisted analysis.

The public API should feel trial-friendly, but internally it must remain session-time, event, interval, relation, feature, and provenance based.

---

## Mental model

Analysts should need only a few concepts:

1. **Select typed entities.** Trials, intervals, events, sessions, animals, units.
2. **Inspect safe tables and scalar features.** Views are ergonomic, not canonical.
3. **Relate entity kinds explicitly.** Cross-grain logic goes through relations.
4. **Load signals through public loaders.** Never open backend files directly.
5. **Aggregate or model with declared intent.** State the hierarchy or model scope.
6. **Audit counts and provenance.** Every serious output should explain what it used and what it dropped.

The implementation may be sophisticated. The notebook should remain clear and reviewable.

---

## Core objects

### `Dataset`

The entry point to the framework.

Responsibilities:

- locate canonical tables, views, manifests, artifacts, and session stores;
- validate schema versions and view freshness;
- resolve public aliases such as `trial`;
- apply named flag policies;
- enforce grain-safe operations;
- load snippets and segments through the session store;
- create provenance records;
- write scalar features and artifacts through controlled paths.

Illustrative interface:

```python
class Dataset:
    def view(self, name: str, *, assert_fresh: bool = True) -> pd.DataFrame: ...
    def assert_fresh(self, view_name: str) -> None: ...
    def table(self, selection_or_kind, ids=None, columns=None) -> pd.DataFrame: ...

    def select(self, kind: str, where=None, *, view=None, subset=None,
               order_by=None, label=None, flag_policy='default_view_v1') -> Selection: ...

    def trials(self, *, task=None, where=None, order_by=None,
               flag_policy='default_view_v1') -> Selection: ...
    def intervals(self, *, task=None, interval_type=None, label=None,
                  where=None, order_by=None, flag_policy='default_view_v1') -> Selection: ...
    def events(self, *, event_type=None, label=None, where=None,
               order_by=None, flag_policy='default_view_v1') -> Selection: ...

    def relate(self, source: 'Selection', target_kind: str, relation: str,
               *, where=None, target_selection=None, cardinality='many',
               label=None) -> Selection: ...

    def features(self, selection: 'Selection', names, *, version='approved') -> pd.DataFrame: ...

    def snippets(self, selection: 'Selection', streams, *, anchor='self',
                 window=(-1, 1), sample_rate_hz=None,
                 alignment_policy='approved_only') -> SnippetBatch: ...

    def segments(self, selection: 'Selection', streams, *, resample_to=None,
                 alignment_policy='approved_only') -> SegmentBatch: ...

    def aggregate(self, selection: 'Selection', metric, *, by='animal',
                  hierarchy=None, missing='drop',
                  flag_policy='default_view_v1') -> AggregatedMeasure: ...

    def fit_model(self, spec: 'ModelSpec') -> 'ModelResult': ...
    def fit_residual_model(self, spec: 'ResidualModelSpec') -> 'ModelResult': ...
    def build_feature_matrix(self, spec: 'FeatureMatrixSpec') -> 'FeatureMatrix': ...
    def begin_run(self, name: str, parameters: dict,
                  flag_policy='default_view_v1') -> AnalysisRunHandle: ...
```

### `Selection`

A typed, immutable, ordered subset of entity IDs.

```python
@dataclass(frozen=True)
class Selection:
    kind: str
    ids: np.ndarray
    label: str
    order_by: tuple[str, ...] | None
    is_ordered: bool
    flag_policy: str
    provenance: dict
```

Rules:

1. A selection stores IDs only, not copied rows.
2. IDs are unique unless the object is explicitly an `ObservationSet`.
3. Order-sensitive operations require `is_ordered == True`.
4. Loader output must preserve selection order exactly.
5. Set operations are allowed only when `kind` matches.
6. Cross-kind operations go through `Dataset.relate()`.

Recommended methods:

```python
sel.table(columns=None)
sel.features(names, version='approved')
sel.audit()
sel.where(**simple_equalities)
sel.filter(where, label=None)
sel.order(order_by)
sel.rank_within(parent, by, where=None)
sel.nth_within(parent, n, order_by=None, where=None)
sel.bucket_consecutive(size, within, order_by=None)
sel.within(target_selection)
```

### `Grouping`

An ordered collection of selections of the same kind.

```python
@dataclass(frozen=True)
class Grouping:
    kind: str
    name: str
    selections: tuple[Selection, ...]
    labels: tuple[str, ...]
    description: str = ''
    provenance: dict = field(default_factory=dict)
```

All plotting and statistics helpers should accept `Grouping` rather than parallel arrays. Parallel arrays should be avoided because they separate data from labels, ordering, and provenance.

### `SnippetBatch`

Output of `Dataset.snippets()`.

```python
@dataclass
class SnippetBatch:
    data: np.ndarray                 # (n_entities, n_streams, n_timepoints)
    valid_mask: np.ndarray           # same shape as data, or broadcast-compatible
    entity_ids: np.ndarray
    stream_ids: list[str]
    session_ids: np.ndarray
    time_axis_s: np.ndarray
    anchor_times_s: np.ndarray
    anchor_event_ids: np.ndarray | None
    grid_id: str
    projection_id: str | None
    source_map: pd.DataFrame
    provenance: dict
```

The source map must be able to answer: which raw behavior file, which raw signal file, which ingest run, and which alignment transform produced each row/stream combination.

### `SegmentBatch`

Output of `Dataset.segments()`.

```python
@dataclass(frozen=True)
class SegmentBatch:
    data: list[np.ndarray]        # one array per selected interval unless resampled
    entity_ids: np.ndarray
    stream_ids: tuple[str, ...]
    time_axes_s: list[np.ndarray] | np.ndarray
    dropped: pd.DataFrame
    provenance: dict
```

### `AggregatedMeasure`

Scalar summary produced by hierarchical aggregation.

```python
@dataclass(frozen=True)
class AggregatedMeasure:
    entity_kind: str
    data: pd.DataFrame
    metric_names: tuple[str, ...]
    counts: pd.DataFrame
    dropped: pd.DataFrame
    provenance: dict
```

### `AnalysisRunHandle`

Context object for provenance-controlled writes.

```python
class AnalysisRunHandle:
    run_id: str
    def write_features(self, selection, feature_name, values,
                       feature_class='derived', version=None): ...
    def write_events(self, events_df, event_type): ...
    def write_intervals(self, intervals_df, interval_type): ...
    def write_artifact(self, artifact_type, path, metadata): ...
    def save_table(self, path, df): ...
    def save_figure(self, path, fig): ...
    def finish(self, notes=''): ...
```

---

## Query style

### String queries are allowed but should not be the only path

Expert users may write:

```python
wins = ds.select('trial', "task_id == 'choice_task' and win_stay == True")
```

But recommended human-facing code should prefer safer helpers where possible:

```python
wins = ds.trials(task='choice_task').where(win_stay=True)
```

The helper path is easier to validate and less likely to turn into a 180-character query string held together by optimism.

---

## Common trial helpers

### Third win-stay trial in each block

The user should not need "select on a select" for this common pattern.

```python
third_ws = (
    ds.trials(task='choice_task')
      .where(win_stay=True)
      .nth_within(parent='block', n=3, order_by='trial_number_in_block')
)
```

This should return the third matching win-stay trial per block, not the third trial of each block after a global filter ambiguity.

### Groups of consecutive trials

```python
bins = (
    ds.trials(task='choice_task')
      .bucket_consecutive(size=20, within='session', order_by='trial_number_in_session')
)
```

The returned grouping should carry:

- `bucket_id`
- `bucket_number_in_session`
- `start_trial_number`
- `end_trial_number`
- `n_trials`

### Rank within parent

```python
ranked = ds.trials(task='choice_task').rank_within(
    parent='session',
    by='response_time_s'
)
```

---

## Audit behavior

Every selection, grouping, loader, aggregation, and model should expose audit information.

Example:

```python
third_ws.audit()
```

Recommended output:

```text
Selection: third_win_stay_per_block
kind: trial
n_entities: 184
n_animals: 31
n_sessions: 96
n_blocks: 184
flag_policy: default_view_v1
dropped_by_flags: 7
missing_required_anchor: 2
view_build_id: VIEW_trials_2026_04_24_0003
```

For AI-generated analyses, audit output is mandatory before inference or saved results.

---

## Relation operations

Cross-kind operations must be explicit.

Supported relation types:

- `child_of`
- `parent_of`
- `within`
- `contains`
- `overlaps`
- `nearest_preceding`
- `nearest_following`
- `paired_with`

Examples:

```python
reward_events = ds.relate(
    wins,
    target_kind='event',
    relation='child_of',
    where="event_type == 'reward_delivery'",
    cardinality='zero_or_one',
    label='reward_events_of_wins'
)
```

```python
nrem = ds.intervals(interval_type='sleep_state', label='NREM')
ripples = ds.events(event_type='ripple_peak')

nrem_ripples = ds.relate(
    ripples,
    target_kind='interval',
    relation='within',
    target_selection=nrem,
    label='ripples_in_nrem'
)
```

The implementation may use indexes or SQL internally. Analysis code must express the relation.

---

## Loading signals

There are two main loading modes.

### Snippets

Use when entities align to an anchor.

```python
da = ds.snippets(
    wins,
    streams=['DA_L'],
    anchor='reward',
    window=(-2.0, 4.0)
)
```

Anchor rules:

- event selections default to `anchor='self'`;
- interval selections support `start`, `end`, `center`;
- trial selections resolve named anchors through task schemas;
- dynamic anchors must be stored as derived events before loading.

### Segments

Use when intervals define full variable-length windows.

```python
pos = ds.segments(
    center_visits,
    streams=['position_xy'],
    resample_to=50
)
```

Without resampling, output is ragged.

### Loader safety rules

1. Output includes entity IDs.
2. Output includes stream IDs.
3. Output includes time axes.
4. Output preserves input selection order exactly.
5. Output records dropped entities and reasons.
6. Loaders refuse unapproved alignment under inferential policies.
7. Loaders do not silently pad, crop, or resample unless requested.
8. Analysis code never bypasses loaders.

---

## Dynamic anchors and derived events

Dynamic phenomena should be detected in a provenance-tracked step and written as events.

```python
run = ds.begin_run(
    name='detect_da_approach_bump',
    parameters={
        'stream': 'DA_L',
        'search_window': ['feeder_approach_start', 'reward'],
        'method': 'local_peak_v1'
    }
)

bump_events = ds.detect_events(
    selection=trials,
    stream='DA_L',
    event_type='da_approach_bump_peak',
    search_window=('feeder_approach_start', 'reward'),
    method='local_peak_v1',
    run=run
)

da_at_bump = ds.snippets(
    bump_events,
    streams=['DA_L'],
    anchor='self',
    window=(-0.5, 0.5)
)
```

This keeps the anchor auditable and reusable.

---

## Features

Scalar features are accessed through the registry.

```python
feat = ds.features(
    wins,
    ['response_time_s', 'da_peak_reward', 'win_stay'],
    version='approved'
)
```

Recommended behavior:

- latest approved version is resolved deterministically;
- modeled features require an `AnalysisRun`;
- returned tables include `entity_id` and feature-version metadata;
- missing feature values are reported.

---

## Aggregation

### Default hierarchy

| Source kind | Default hierarchy |
|---|---|
| trial | trial -> session -> animal |
| event | event -> session -> animal |
| interval | interval -> session -> animal |
| unit_event | event -> unit -> session |

Default hierarchical aggregation prevents animals or sessions with more observations from dominating inferential summaries.

### Example

```python
rt = ds.aggregate(
    ds.trials(task='choice_task'),
    metric='response_time_s',
    by='animal',
    hierarchy=['trial', 'session', 'animal']
)
```

### Intentional concatenation

Some analyses intentionally concatenate trial-level data before fitting, such as slope of `p(shift|loss)` versus ITI. These require explicit model specs.

```python
spec = ModelSpec(
    selection=loss_trials,
    outcome='shift',
    predictors=['log_iti_s'],
    model='logistic',
    fit_scope='animal',
    observation_grain='trial',
    aggregation_before_fit=None
)

slope_by_animal = ds.fit_model(spec)
```

The key point: concatenation should be deliberate, not an accidental side effect of skipping aggregation.

---

## Modeling and residualization

Use explicit model specs for nuisance regression, residual scores, prediction, PCA, clustering, and manifold analyses.

```python
spec = ResidualModelSpec(
    selection=loss_trials,
    outcome='shift',
    predictors=['log_iti_s', 'session_elapsed_time_s'],
    family='binomial',
    fit_scope='global',
    score_scope='animal',
    observation_grain='trial',
    output_feature='lose_shift_residual_iti_corrected'
)

model = ds.fit_residual_model(spec)
model.write_feature()
```

Recommended model spec fields:

| Field | Meaning |
|---|---|
| `selection` | Input entities |
| `outcome` | Dependent variable |
| `predictors` | Feature names |
| `family/model` | Linear, logistic, mixed model, etc. |
| `fit_scope` | `global`, `group`, `animal`, `session` |
| `score_scope` | Entity grain for residual/score output |
| `observation_grain` | Grain of rows used to fit |
| `aggregation_before_fit` | Explicit, nullable |
| `flag_policy` | Named policy |
| `output_feature` | Feature name to write, if any |

---

## Feature matrices and artifacts

High-dimensional data should use artifact/matrix interfaces.

```python
matrix = ds.build_feature_matrix(
    selection=animals,
    features=['p_win_stay', 'p_lose_shift', 'mean_response_time_s', 'da_peak_reward'],
    row_kind='animal'
)

pca = ds.fit_dimensionality_reduction(
    matrix,
    method='pca',
    n_components=3
)
```

Assay/gene data should enter as assay samples and matrices, then be joined to animal/session summaries through explicit entity IDs.

---

## Flag policies

Every loader, aggregation, and model applies a named flag policy.

Recommended default:

```text
default_view_v1
```

Default actions:

- drop active `exclude` flags;
- drop signal samples/intervals marked `artifact` for signal loading;
- warn on `manual_review_required`;
- drop provisional annotations for inferential analyses;
- report all dropped and warned entities.

Provenance must record the policy ID.

---

## View freshness

Materialized views must be checked against `view_manifest`.

```python
ds.assert_fresh('trials')
trials = ds.view('trials')
```

If canonical tables or feature versions changed since the view build, the system should raise an error rather than return stale results.

---

## Rules for AI-generated analysis code

These are mandatory.

1. Use public `Dataset` APIs only.
2. Never align data by row position.
3. Never use `trial_number` as a universal key.
4. Never open session-store files directly.
5. Always use typed `Selection` or `Grouping` before loading data.
6. Use `Dataset.relate()` for cross-grain operations.
7. Prefer scalar features before loading heavy streams.
8. Respect alignment status and flag policy.
9. Treat `trials` as a view, not canonical truth.
10. Do not drop rows to perform exclusions; use flags or explicit filtered selections.
11. Report entity counts at each filtering, loading, aggregation, and modeling stage.
12. Record modeled outputs through `AnalysisRun`.
13. Use task schemas for anchors and trial-view pivots.
14. Use explicit aggregation/model specs for inferential outputs.
15. Refuse or escalate when required anchors, feature versions, or manifests are ambiguous.

---

## First implementation scope

Implement first:

- ordered `Selection`;
- `Grouping`;
- `Dataset.select`, `.trials`, `.intervals`, `.events`;
- `Dataset.relate` using `entity_relations`;
- `Dataset.snippets` and `Dataset.segments`;
- `Dataset.aggregate` with count reporting;
- `Dataset.begin_run` and feature writing;
- view freshness checks;
- named flag policies;
- helpers: `where`, `nth_within`, `rank_within`, `bucket_consecutive`, `audit`.

Reserve but do not fully implement immediately:

- population manifolds;
- functional connectivity;
- spike-field locking;
- high-throughput assay modeling;
- autonomous AI exploration.



---

# v0.35 operations: provenance-aware loading and reusable grids

## New analysis objects

### `RawFileRecord`

Python-facing representation of one row in `raw_files.parquet`.

```python
@dataclass(frozen=True)
class RawFileRecord:
    raw_file_id: str
    modality: str
    original_filename: str
    content_hash_sha256: str
    status: str
```

### `GridSpec`

Reusable target time or bin grid.

```python
@dataclass(frozen=True)
class GridSpec:
    grid_id: str
    grid_type: str              # sampled_time_axis, bin_edges, normalized_interval
    anchor_role: str | None
    window: tuple[float, float] | None
    sample_rate_hz: float | None
    bin_width_s: float | None
    n_samples: int | None
    time_axis_s: np.ndarray | None = None
    edges_s: np.ndarray | None = None
```

### `ProjectionSpec`

How a stream is projected onto a grid.

```python
@dataclass(frozen=True)
class ProjectionSpec:
    projection_id: str
    grid_id: str
    modality: str
    method: str
    filter_policy: str | None
    missing_policy: str
    edge_policy: str
    parameters: dict
```

## Required loader signatures

```python
ds.snippets(
    selection,
    streams,
    *,
    anchor='self',
    window=None,
    grid: str | GridSpec | None = None,
    projection: str | ProjectionSpec | None = None,
    cache='use_if_valid',
    missing='nan_with_mask'
)
```

```python
ds.segments(
    selection,
    streams,
    *,
    mode='native',
    grid: str | GridSpec | None = None,
    projection: str | ProjectionSpec | None = None,
    resample_to=None,
    cache='use_if_valid',
    missing='nan_with_mask'
)
```

## Datapoint traceability

A loaded photometry value should trace as:

```text
batch row + stream + time index
  -> entity_id, stream_id, anchor_time_s, relative_time_s
  -> absolute session_time_s
  -> session_id
  -> containing trial/block interval if requested
  -> source photometry raw_file_id
  -> source behavior raw_file_id
  -> alignment_id / clock_transform_id
  -> animal_id / group_id
```

Convenience helpers:

```python
ds.trace_sample(batch, entity_index=10, stream='DA_L', time_index=150)
ds.interval_at(session_id, time_s, interval_type='trial')
ds.source_files(session_id, role=None)
ds.source_map(selection, streams=None)
```

## Shape consistency

- `snippets(..., grid='reward_photometry_50hz_v1')` must return fixed length for every entity.
- Missing data are represented with `valid_mask`, not by shortening vectors.
- `segments(..., mode='native')` may return ragged arrays.
- `segments(..., grid='normalized_trial_101_v1')` must return fixed length.

## Cache behavior

Loader cache modes:

| Mode | Behavior |
|---|---|
| `use_if_valid` | Use projection cache if hashes, alignment IDs, grid, and projection match |
| `rebuild` | Ignore cache and rebuild projection |
| `require` | Fail if valid cache does not exist |
| `off` | Do not use or write cache |

Every cache hit must record the `cache_id` in loader provenance. Every cache miss must say why: no cache, stale source stream, stale alignment, stale grid, stale projection, or selection mismatch.

## Human-facing rule

Most analysts should not think about resampling. They should select entities and name a grid:

```python
rewarded = ds.trials(task='choice_task').where(reward_delivered=True)
da = ds.snippets(rewarded, streams=['DA_L'], anchor='reward', grid='reward_photometry_50hz_v1')
```

The grid and projection records carry the nasty details. Nasty details belong in manifests, not in every notebook cell like little reproducibility landmines.

# v0.35 operations: safer ergonomics and durable promotion

## Policy bundles for low-level projection

Low-level projection may still support individual policies, but ordinary users should pass a bundle:

```python
project(
    ds,
    stream,
    anchors,
    grid,
    projection,
    policy=DefaultStrictPolicy(),
)
```

Equivalent verbose form, mostly for internals and tests:

```python
project(
    ds,
    stream,
    anchors,
    grid,
    projection,
    missing_policy=MissingNaNMask(),
    edge_policy=EdgePadNaN(),
    alignment_policy=RequireApprovedAlignment(),
    cache_policy=CacheIfMissing(),
    flag_policy=DefaultFlagPolicy(),
)
```

Wrappers such as `snippets()` should default to `DefaultStrictPolicy()` for inferential work and may use `DefaultExploratoryPolicy()` inside a `DraftRun`.

## DraftRun workflow

Exploration should be easy but contained:

```python
draft = ds.begin_draft(
    name="try_reward_pca_thresholds",
    policy=DefaultExploratoryPolicy(),
)

snips = ds.snippets(
    rewarded,
    streams=["DA_L"],
    anchor="reward",
    grid="reward_photometry_50hz_v1",
    run=draft,
)

model = fit_quick_pca(snips)
```

Draft outputs are not official. They may be stored in memory or scratch storage, but they cannot create approved feature rows or canonical artifacts.

Clean them:

```python
cleanup_drafts(ds, older_than_days=7, dry_run=True)
cleanup_drafts(ds, older_than_days=7, dry_run=False)
```

## Function-bound promotion

Promotion requires an analysis callable:

```python
def reward_pca_analysis(ds, selection, params):
    snips = ds.snippets(
        selection,
        streams=params["streams"],
        anchor="reward",
        grid=params["grid"],
        policy=PublicationPolicy(),
    )
    return fit_pca_artifact(snips, n_components=params["n_components"])

outputs = reward_pca_analysis(ds, rewarded, params)

run = promote_run(
    ds,
    draft,
    analysis_function=reward_pca_analysis,
    parameters=params,
    outputs=outputs,
    policy=PublicationPolicy(),
)
```

`promote_run()` must hash the callable source using `inspect.getsource()` when possible. Publication-grade promotion should require the callable to live in a tracked `.py` module or registered analysis script. Notebook-only source capture is acceptable for exploratory/provisional records, not final publication records.

## Partitioned canonical writes

Feature and artifact writers must write to run-owned partitions:

```python
write_features(
    ds,
    selection=animals,
    feature_name="lose_shift_residual_iti_corrected",
    values=residuals,
    run=run,
)
```

The writer creates something like:

```text
data/tables/entity_features/run_id=RUN_2026_001/part-000.parquet
```

It must then update `table_partitions.parquet` or an equivalent manifest atomically. Reads use logical union, not a physically appended master file.

## User-facing rule

Exploration may be loose, but only inside a draft. Promotion must be callable-bound and partition-written. This keeps notebooks fast without turning final provenance into theater.


---

# v0.35 update: Registry-ready API and derived-data objects

## Function registration API, optional in early phases

Registered functions are supported from the start but not required for quick `DraftRun` exploration.

```python
from argus import register_analysis_function

@register_analysis_function(
    function_id="fit_lose_shift_residual_v1",
    inputs={
        "entity_kind": "trial",
        "required_features": ["lose_shift", "log_iti_s"],
    },
    outputs={
        "entity_kind": "animal",
        "features": ["lose_shift_residual_iti_corrected"],
    },
    allowed_contexts=["draft", "promoted", "publication"],
)
def fit_lose_shift_residual(ds, selection, params, *, run=None):
    ...
    return result
```

Promotion behavior:

```python
promote_run(
    ds,
    draft,
    analysis_function=quick_pca_preview,
    outputs=result,
    policy=DefaultExploratoryPolicy(),
)
```

Rules:

```text
DefaultExploratoryPolicy: permits unregistered functions but records source hash/status.
PublicationPolicy: requires registered active function and hash match.
AIRunPolicy: requires registered active function and contract match.
```

Python source capture should use `inspect.getsource()` and hashing when possible. Publication-grade promotion should prefer functions defined in tracked `.py` modules rather than transient notebook cells.

## Derived artifact API

```python
artifact = run.write_artifact(
    artifact_type="feature_matrix",
    data=matrix,
    row_entity_kind="animal_session_epoch",
    row_entity_ids=ids,
    dimensions=dims,
    backend_format="arrow",
)
```

```python
scores = run.write_artifact(
    artifact_type="latent_scores",
    data=scores_df,
    parent_artifact_ids=[feature_matrix_artifact.artifact_id, pca_model_artifact.artifact_id],
    backend_format="parquet",
)
```

Scalar summaries extracted from artifacts may be written to entity features:

```python
run.write_features(
    entity_kind="animal",
    entity_ids=animal_ids,
    feature_name="trajectory_length",
    values=values,
    parent_artifact_ids=[trajectory_artifact.artifact_id],
)
```

## Querying dependencies

Add dependency helpers:

```python
ds.parents(artifact_id)
ds.children(artifact_id)
ds.lineage(artifact_id)
ds.artifacts(artifact_type="feature_matrix", status="promoted")
ds.features(selection, names, version="approved")
```

Draft outputs must not be dependencies of durable runs unless promoted.
