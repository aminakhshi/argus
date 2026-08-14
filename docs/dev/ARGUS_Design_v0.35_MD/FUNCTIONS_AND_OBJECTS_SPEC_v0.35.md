# ARGUS v0.35 - Functions and Objects Specification

This document defines the minimum objects and functions the **ARGUS v0.35** analysis package should expose. It is deliberately stricter than the architecture prose because implementation drift is a major source of inconsistent behavior.

---

## 1. Required package shape

Recommended minimal module tree:

```text
argus/
  __init__.py
  dataset.py
  selection.py
  grouping.py
  relations.py
  loaders.py
  aggregation.py
  features.py
  runs.py
  models.py
  artifacts.py
  validation.py
  views.py
  schemas.py
  errors.py
```

The package may add modules, but public imports should remain stable:

```python
from argus import Dataset, Selection, Grouping
from argus.specs import ModelSpec, ResidualModelSpec, FeatureMatrixSpec
```

---

## 2. Core objects

### `Selection`

Typed immutable subset of entity IDs.

Required fields:

```python
@dataclass(frozen=True)
class Selection:
    kind: str
    ids: np.ndarray
    label: str = ''
    order_by: tuple[str, ...] | None = None
    is_ordered: bool = False
    flag_policy: str = 'default_view_v1'
    provenance: dict = field(default_factory=dict)
```

Required methods:

```python
__len__()
__iter__()
table(columns=None) -> pd.DataFrame
features(names, version='approved') -> pd.DataFrame
audit() -> AuditReport
where(**equalities) -> Selection
filter(where, label=None) -> Selection
order(order_by) -> Selection
rank_within(parent, by, where=None) -> Selection
nth_within(parent, n, order_by=None, where=None) -> Selection
bucket_consecutive(size, within, order_by=None) -> Grouping
signals(streams, anchor=None, window=None, mode='snippet')
```

Set operations:

```python
selection_a & selection_b
selection_a | selection_b
selection_a - selection_b
```

Allowed only when `kind` matches.

### `Grouping`

Ordered collection of selections of the same kind.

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

Required methods:

```python
__len__()
__iter__()
load_all_table(columns=None) -> dict[str, pd.DataFrame]
load_all_signals(streams, anchor=None, window=None, mode='snippet') -> dict[str, SnippetBatch | SegmentBatch]
audit() -> AuditReport
```

### `Dataset`

Required methods:

```python
view(name, *, assert_fresh=True) -> pd.DataFrame
assert_fresh(view_name) -> None
table(selection_or_kind, ids=None, columns=None) -> pd.DataFrame
select(kind, where=None, *, view=None, subset=None, order_by=None, label=None,
       flag_policy='default_view_v1') -> Selection
selection_from_ids(kind, ids, *, label=None, order_by=None,
                   flag_policy='default_view_v1') -> Selection
trials(task=None, where=None, order_by=None,
       flag_policy='default_view_v1') -> Selection
intervals(task=None, interval_type=None, label=None, where=None, order_by=None,
          flag_policy='default_view_v1') -> Selection
events(event_type=None, label=None, where=None, order_by=None,
       flag_policy='default_view_v1') -> Selection
relate(source, target_kind, relation, *, where=None, target_selection=None,
       cardinality='many', label=None) -> Selection
features(selection, names, *, version='approved') -> pd.DataFrame
snippets(selection, streams, *, anchor='self', window=(-1, 1),
         sample_rate_hz=None, alignment_policy='approved_only') -> SnippetBatch
segments(selection, streams, *, resample_to=None,
         alignment_policy='approved_only') -> SegmentBatch
aggregate(selection_or_grouping, metric, *, by='animal', hierarchy=None,
          missing='drop', flag_policy='default_view_v1') -> AggregatedMeasure
begin_run(name, parameters, flag_policy='default_view_v1') -> AnalysisRunHandle
build_feature_matrix(spec) -> FeatureMatrix
fit_model(spec) -> ModelResult
fit_residual_model(spec) -> ModelResult
```

### `SnippetBatch`

```python
@dataclass
class SnippetBatch:
    data: np.ndarray
    valid_mask: np.ndarray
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

Shape contract:

```text
data.shape == (len(entity_ids), len(stream_ids), len(time_axis_s))
```

### `SegmentBatch`

```python
@dataclass(frozen=True)
class SegmentBatch:
    data: list[np.ndarray] | np.ndarray
    entity_ids: np.ndarray
    stream_ids: tuple[str, ...]
    time_axes_s: list[np.ndarray] | np.ndarray
    dropped: pd.DataFrame
    provenance: dict
```

If `resample_to is None`, `data` is ragged. If resampled, it may be dense.

### `AggregatedMeasure`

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

Required methods:

```python
merge(other) -> AggregatedMeasure
join_metadata(columns=None) -> pd.DataFrame
to_dataframe(include_counts=True) -> pd.DataFrame
```

### `FeatureMatrix`

```python
@dataclass(frozen=True)
class FeatureMatrix:
    matrix: np.ndarray
    row_entity_kind: str
    row_entity_ids: np.ndarray
    column_names: tuple[str, ...]
    artifact_id: str | None
    provenance: dict
```

### `AnalysisRunHandle`

Required methods:

```python
write_features(selection, feature_name, values, *, feature_class='derived', version=None)
write_events(events_df, *, event_type, source='model-derived')
write_intervals(intervals_df, *, interval_type, source='model-derived')
write_artifact(artifact_type, path, metadata)
save_table(path, df)
save_figure(path, fig)
finish(notes='')
```

---

## 3. Spec objects

### `AggregationSpec`

```python
@dataclass(frozen=True)
class AggregationSpec:
    metric: str | dict
    by: str | list[str]
    hierarchy: list[str] | None
    missing: str = 'drop'
    flag_policy: str = 'default_view_v1'
```

### `ModelSpec`

```python
@dataclass(frozen=True)
class ModelSpec:
    selection: Selection | None = None
    data: pd.DataFrame | FeatureMatrix | None = None
    outcome: str = ''
    predictors: list[str] | str = field(default_factory=list)
    model: str = 'linear'
    family: str | None = None
    fit_scope: str = 'global'
    score_scope: str | None = None
    observation_grain: str | None = None
    aggregation_before_fit: list[str] | None = None
    flag_policy: str = 'default_view_v1'
    output_name: str | None = None
```

### `ResidualModelSpec`

```python
@dataclass(frozen=True)
class ResidualModelSpec(ModelSpec):
    output_feature: str | None = None
```

### `FeatureMatrixSpec`

```python
@dataclass(frozen=True)
class FeatureMatrixSpec:
    selection: Selection
    features: list[str]
    row_kind: str
    version: str = 'approved'
    missing: str = 'drop_with_report'
    standardize: bool = False
    flag_policy: str = 'default_view_v1'
```

---

## 4. Required helper functions

### Selection and grouping

```python
select(kind, where=None, within=None, order_by=None)
group_by(kind, conditions, name='custom')
subset_from_mask(selection, mask, label)
rank_within(selection, parent, by, where=None)
nth_within(selection, parent, n, order_by=None, where=None)
bucket_consecutive(selection, size, within, order_by=None)
```

### Trial-friendly wrappers

Required because trial tasks are the dominant use case:

```python
TrialSelection
TrialGrouping
group_by_outcome()
group_by_condition()
group_by_session_quartile()
group_by_block_position()
group_by_switch_window(n_trials, include_switch=True)
bucket_trials(size, within='session'|'block'|'animal')
nth_trial_matching(condition, parent, n)
```

The wrappers may be thin aliases around `Selection` and `Grouping`; they should not create a second canonical trial data model.

### Table/view access

```python
table(selection, columns=None)
materialize_trials_view(task_schema, flag_policy='default_view_v1')
assert_fresh(view_name)
```

### Signal access

```python
signal(selection, streams, anchor=None, window=None, mode='snippet')
load_snippets(selection, streams, anchor, window)
load_segments(selection, streams, resample_to=None)
load_sparse(selection, units, anchor, window)
```

### Aggregation

```python
aggregate(selection, metric, by='animal', hierarchy=None)
aggregate_signal(selection, streams, anchor, window, reducer, by='animal', hierarchy=None)
```

### Modeling

```python
fit_model(spec: ModelSpec)
fit_residual_model(spec: ResidualModelSpec)
apply_residual_model(model, selection_or_matrix)
build_feature_matrix(spec: FeatureMatrixSpec)
fit_dimensionality_reduction(matrix, method='pca', n_components=3)
cluster_trajectories(matrix_or_embedding, method='kmeans')
```

### Population analyses

Reserved interfaces:

```python
compute_pairwise_measure(...)
compute_functional_connectivity(...)
compute_manifold(...)
compare_manifolds(...)
```

### Time-frequency and spike-field

Reserved interfaces:

```python
extract_spectral_features(...)
compute_coherence(...)
compute_spike_field_locking(...)
```

---

## 5. Required materialized views

Required:

- `trials.parquet`
- `sessions.parquet`
- `animals.parquet`
- `intervals.parquet`
- `events.parquet`
- `units.parquet`

The `trials` view must include:

- `trial_id` alias;
- `interval_id` canonical ID;
- `animal_id`;
- `session_id`;
- `task_id`;
- `trial_number_in_session`;
- `trial_number_in_animal`;
- `block_id`;
- `block_number_in_session`;
- `trial_number_in_block`;
- `trials_since_block_start`;
- `np_delay_time_s`;
- `reward_delay_time_s`;
- `iti_s`;
- `session_elapsed_time_s`;
- common behavior and photometry scalar features;
- `view_build_id` metadata.

---

## 6. Required validation checks

Every public function that merges, relates, loads, aggregates, models, or writes must validate:

1. entity grain compatibility;
2. ID uniqueness before merge;
3. relation cardinality when requested;
4. explicit sort order before order-sensitive operations;
5. view freshness for view-backed selections;
6. alignment approval for inferential signal loading;
7. flag-policy application;
8. feature-version resolution;
9. no modeled feature writes without valid `AnalysisRun`;
10. artifact matrix dimensions match entity IDs and axis metadata;
11. no direct backend paths exposed to notebooks;
12. required anchors exist according to task schema.

---

## 7. Required error classes

```python
class ArgusError(Exception): ...
class SchemaValidationError(ArgusError): ...
class GrainMismatchError(ArgusError): ...
class RelationCardinalityError(ArgusError): ...
class MissingAnchorError(ArgusError): ...
class DuplicateAnchorError(ArgusError): ...
class AlignmentNotApprovedError(ArgusError): ...
class StaleViewError(ArgusError): ...
class FeatureVersionError(ArgusError): ...
class FlagPolicyError(ArgusError): ...
class ProvenanceError(ArgusError): ...
class OrderedSelectionRequiredError(ArgusError): ...
class BackendAccessError(ArgusError): ...
```

Use typed errors, not vague `ValueError` confetti.

---

## 8. Acceptance criteria for early implementation

The early implementation is sufficient when it can:

1. build canonical tables from a small current dataset;
2. build a session store for behavior + photometry;
3. populate intervals, events, and relations;
4. materialize a fresh `trials` view;
5. select the third win-stay trial in each block using one helper chain;
6. bucket 20 consecutive trials within session;
7. load dopamine snippets aligned to reward;
8. reject loading from unapproved alignment;
9. report dropped entities from flags/missing anchors;
10. aggregate response time trial -> session -> animal;
11. intentionally fit trial-level lose-shift vs ITI without pre-averaging;
12. write a residualized animal-level feature with `AnalysisRun` provenance;
13. express one open-field fixed-window analysis without fake trials;
14. express one sleep ripple-in-NREM event analysis;
15. store one feature matrix artifact.

---

## 9. Sufficient now vs reserved soon

### Sufficient now

- behavior;
- photometry;
- trial/block/session/animal grouping;
- snippets and segments;
- flags, policies, and run provenance;
- residualization;
- feature matrices;
- basic dimensionality reduction;
- cross-task merges.

### Reserved soon

- single-unit support;
- ensemble connectivity/manifold support;
- LFP and spike-field support;
- rich pose and force integration;
- ROI/imaging longitudinal tracking;
- assay/gene/proteomics matrix models.

The architecture must reserve these now so later work does not fork the system. Forked analysis frameworks are how technical debt learns to reproduce.



---

# v0.35 Python functions and object additions

## New required objects

- `RawFileRecord`
- `IngestRunRecord`
- `SessionSourceFileLink`
- `SourceRecordMap`
- `ClockSource`
- `ClockTransform`
- `GridSpec`
- `TimeGrid`
- `BinGrid`
- `NormalizedGrid`
- `ProjectionSpec`
- `ProjectionCacheRecord`
- `SourceMap`

## Required public methods on `Dataset`

```python
class Dataset:
    def raw_files(self, *, session_id=None, animal_id=None, modality=None) -> pd.DataFrame: ...
    def source_files(self, session_id: str, *, role=None) -> pd.DataFrame: ...
    def source_map(self, selection: Selection, streams=None) -> pd.DataFrame: ...
    def trace_entity(self, entity_id: str) -> dict: ...
    def trace_sample(self, batch, *, entity_index: int, stream, time_index: int) -> dict: ...
    def interval_at(self, session_id: str, time_s: float, *, interval_type: str) -> Selection: ...

    def grid(self, grid_id: str) -> GridSpec: ...
    def projection(self, projection_id: str) -> ProjectionSpec: ...
    def register_grid(self, spec: GridSpec, *, run_id: str) -> str: ...
    def register_projection(self, spec: ProjectionSpec, *, run_id: str) -> str: ...
    def projection_cache_status(self, *, selection, streams, grid, projection) -> pd.DataFrame: ...
```

## Stream-specific projection functions

The Python implementation may use registries rather than Julia dispatch, but every method must be explicit.

```python
PROJECTORS[("photometry", "dense_uniform", "sampled_time_axis")] = project_photometry_dense
PROJECTORS[("video_pose", "dense_uniform", "sampled_time_axis")] = project_video_pose_dense
PROJECTORS[("spikes", "sparse_timestamps", "bin_edges")] = project_spike_counts
PROJECTORS[("lfp", "dense_uniform", "sampled_time_axis")] = project_lfp_resampled
PROJECTORS[("lfp", "dense_uniform", "spectrogram")] = project_lfp_spectrogram
```

Each projector must return:

```python
data, valid_mask, time_axis_or_edges, projection_metadata
```

and must record filtering, interpolation, binning, and missing-data policy.

## Required failure checks

1. Raw files without hashes cannot be ingested.
2. Session-source links with `confidence='inferred'` require explicit approval before inferential loading.
3. Streams with unapproved alignment cannot be loaded for inferential analysis.
4. Downsampling without an explicit filter policy must fail.
5. Snippet loaders with named fixed grids must return fixed vector lengths.
6. Cache use must validate source stream hashes, selection hash, grid hash, projection version, and alignment IDs.
7. A loaded batch must never lose entity IDs, stream IDs, time axes, or source map references.
8. Native ragged segments must advertise raggedness explicitly.
9. Fixed-grid segments must return fixed shape plus mask.
10. No public loader may rely on row position as identity.

# v0.35 Python functions and object additions

## PolicySet

```python
@dataclass(frozen=True)
class PolicySet:
    name: str
    missing_policy: MissingPolicy
    edge_policy: EdgePolicy
    alignment_policy: AlignmentPolicy
    cache_policy: CachePolicy
    flag_policy: FlagPolicy
    write_policy: WritePolicy
```

Required constructors:

```python
DefaultStrictPolicy()
DefaultExploratoryPolicy()
PublicationPolicy()
NoCachePolicy()
```

Required behavior:

- `Dataset.snippets`, `Dataset.segments`, and low-level `project` accept `policy: PolicySet`.
- Individual policies may be overridden only with explicit keyword arguments.
- The resolved policy bundle must be recorded in provenance.

## DraftRun

```python
@dataclass
class DraftRun:
    draft_id: str
    name: str
    created_at: datetime
    created_by: str | None
    scratch_dir: Path
    policy: PolicySet
    status: Literal["active", "promoted", "abandoned", "cleaned"]
    expires_at: datetime | None
    outputs: dict
```

Required methods/functions:

```python
Dataset.begin_draft(name: str, *, policy=DefaultExploratoryPolicy(), scratch_dir=None) -> DraftRun
cleanup_drafts(ds, *, older_than_days=7, dry_run=True) -> CleanupReport
promote_run(ds, draft, *, analysis_function, parameters, outputs, policy=PublicationPolicy()) -> AnalysisRunHandle
```

`DraftRun` may write scratch artifacts, but not canonical table partitions.

## Function-bound promotion

`promote_run` must require `analysis_function` unless the run is explicitly marked provisional and non-publication.

Required captured fields:

```python
analysis_function_name
analysis_function_hash
analysis_source_path
git_commit
worktree_status
environment_hash
input_hash
parameter_hash
promotion_policy
```

Recommended implementation helpers:

```python
hash_callable(function) -> str
capture_environment_hash() -> str
capture_git_state(path) -> GitState
validate_promotable_source(function, policy) -> None
```

## Append-only partition writers

Required writer functions:

```python
write_partitioned_table(ds, logical_table, rows, *, owner_id, partition_kind, schema_version)
register_table_partition(ds, partition_record)
scan_logical_table(ds, logical_table, *, filters=None)
```

Required partitioned tables:

```text
entity_features
analysis_artifacts
analysis_runs
entity_flags
events
intervals
view_manifest
```

Writers must not concurrently modify a shared master Parquet file. Readers may expose a master-like logical table by scanning active partitions.

## CleanupReport

```python
@dataclass
class CleanupReport:
    scanned: int
    eligible: int
    deleted: int
    skipped_promoted: int
    errors: list[str]
    dry_run: bool
```

## New required tests

- policy bundle resolves to expected component policies;
- explicit override changes only the requested component;
- draft outputs cannot write canonical partitions;
- abandoned drafts are cleaned, promoted drafts are preserved;
- promotion without callable fails for publication policy;
- callable hash changes when source changes;
- dirty worktree is recorded or rejected according to policy;
- concurrent feature writes create separate partitions;
- logical table scan unions active partitions only.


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

---

# v0.35 API additions

Required new functions:

```python
promote_run(ds, draft, analysis_function, *, outputs, policy=DefaultExploratoryPolicy())
generate_contract(ds, promoted_run_id)
compact_partitions(ds, table: str, policy=DefaultCompactionPolicy(), dry_run=False)
```

`promote_run()` captures callable source and environment state at promotion time. Decorators are optional convenience only, not provenance truth. `generate_contract()` emits a reviewable registration block from a successful promoted run. `compact_partitions()` creates optimized active table snapshots from many small append-only partitions and records compaction lineage.


---

# v0.35 Comprehensive object, type, and function inventory

This inventory is intended to replace vague placeholder examples. It lists the expected public and near-public ARGUS objects, types, and functions. Individual table columns and internal class fields are not exhaustively listed here; those remain in the architecture and implementation contract documents.

## Entity kinds and identity objects

- `EntityKind`
- `Animal`, `Group`, `Cohort`
- `Session`, `SessionEpoch`
- `Interval`, `Trial`, `Block`, `TaskEpoch`, `TreatmentEpoch`, `SleepState`, `ZoneVisit`, `ArtifactInterval`
- `Event`, `CueEvent`, `ResponseEvent`, `RewardEvent`, `OmissionEvent`, `LickEvent`, `ZoneEntryEvent`, `RippleEvent`, `SpindleEvent`, `StimEvent`
- `Stream`, `PhotometryStream`, `VideoStream`, `PoseStream`, `SpeedStream`, `SpikeStream`, `RateStream`, `LFPStream`, `ForceStream`, `EMGStream`
- `Unit`, `ProbeUnit`, `ROIUnit`
- `RawFile`, `IngestRun`, `Alignment`, `ClockTransform`, `AnalysisGrid`, `Projection`, `AnalysisRun`, `DraftRun`, `AnalysisArtifact`, `EntityFeature`, `EntityFlag`
- ID aliases or wrappers: `AnimalID`, `GroupID`, `SessionID`, `IntervalID`, `TrialID`, `EventID`, `StreamID`, `UnitID`, `RawFileID`, `IngestRunID`, `AlignmentID`, `ClockTransformID`, `GridID`, `ProjectionID`, `RunID`, `DraftID`, `ArtifactID`, `FunctionID`, `PartitionID`

## Core dataset and table objects

- `Dataset`
- `TableStore`
- `TablePartitionManifest`
- `SessionStore`
- `RawFileRegistry`
- `IngestRegistry`
- `FeatureRegistry`
- `FunctionRegistry`
- `ViewManifest`
- `ArtifactManifest`
- `EntityIndex`
- `SourceRecordMap`

## Selection and grouping objects

- `Selection`
- `OrderedSelection`
- `ObservationSet`
- `Grouping`
- `TrialGrouping`
- `IntervalGrouping`
- `EventGrouping`
- `UnitGrouping`
- `GroupedSelection`
- `ContrastSpec`
- `GroupDisplaySpec`
- `AuditReport`

## Relation and schema objects

- `RelationSpec`
- `Within`, `Contains`, `Overlaps`, `ChildrenOf`, `ParentOf`, `NearestPreceding`, `NearestFollowing`, `PairedWith`, `DerivedFrom`
- `RelationCardinality`
- `TaskSchema`
- `AnchorSchema`
- `EventRole`
- `IntervalRole`
- `CardinalityRule`
- `DomainVocabulary`

## Stream, clock, grid, and projection objects

- Sampling kinds: `DenseUniform`, `DenseIrregular`, `SparseTimestamps`, `Ragged`
- Modalities: `Behavior`, `Photometry`, `Video`, `Pose`, `Speed`, `SpikeTimes`, `BinnedRates`, `LFP`, `SpectralPower`, `Force`, `EMG`
- `ClockSource`
- `ClockTransform`
- `AlignmentSolution`
- `StreamSpec`
- `TimeGrid`
- `BinGrid`
- `NormalizedGrid`
- `ProjectionSpec`
- Projection methods: `LinearInterpolation`, `NearestSample`, `BinCounts`, `BinRates`, `GaussianSmoothRates`, `BandPower`, `SpectrogramProjection`, `NoProjection`
- Projection cache objects: `ProjectionCacheKey`, `ProjectionCacheEntry`, `ProjectionCacheManifest`

## Policy objects

- `PolicySet`
- `DefaultStrictPolicy`
- `DefaultExploratoryPolicy`
- `PublicationPolicy`
- `NoCachePolicy`
- Missing policies: `MissingDrop`, `MissingNaNMask`, `MissingError`, `MissingInterpolateAllowed`
- Edge policies: `EdgePadNaN`, `EdgeDropEntity`, `EdgeError`
- Alignment policies: `RequireApprovedAlignment`, `AllowProvisionalAlignment`, `RejectFailedAlignment`
- Cache policies: `CacheIfMissing`, `ForceRecompute`, `UseCacheOnly`, `NoCache`
- Flag policies: `DefaultFlagPolicy`, `StrictFlagPolicy`, `ExploratoryFlagPolicy`, `PublicationFlagPolicy`

## Load and output objects

- `SnippetBatch`
- `GroupedSnippetBatch`
- `SegmentBatch`
- `GroupedSegmentBatch`
- `SparseEventBatch`
- `RateMatrix`
- `FeatureMatrix`
- `AggregatedMeasure`
- `AggregatedTrace`
- `GroupedAggregatedMeasure`
- `GroupedAggregatedTrace`
- `ModelResult`
- `ResidualModelResult`
- `DimensionalityResult`
- `ClusteringResult`
- `ConnectivityResult`
- `SpectralResult`
- `TrajectoryResult`

## Provenance and derived-data objects

- `DraftRun`
- `AnalysisRunHandle`
- `AnalysisRunRecord`
- `RunContext`
- `InputHash`
- `ParameterHash`
- `EnvironmentHash`
- `FunctionHash`
- `AnalysisArtifactRecord`
- `ArtifactLineage`
- `ArtifactDependencyGraph`
- `GeneratedContract`
- `RegisteredFunctionSpec`
- `InputContract`
- `OutputContract`
- `PromotionReport`
- `CompactionReport`

## Core dataset functions and methods

- `Dataset(root)`
- `open_dataset(root)`
- `close_dataset(ds)`
- `table(ds, kind_or_name, ids=None, columns=None, policy=None)`
- `view(ds, name, assert_fresh=True)`
- `assert_fresh(ds, view_name)`
- `audit(selection_or_grouping)`
- `trace_entity(ds, entity_id)`
- `trace_sample(ds, batch, entity_index, stream, time_index)`
- `source_files(ds, session_id, role=None)`
- `raw_files(ds, session_id=None, animal_id=None, modality=None)`
- `source_map(ds, selection, streams=None)`

## Selection and grouping functions

- `select(ds, kind, filters=None, order_by=None, policy=None)`
- `trials(ds, **filters)`
- `intervals(ds, **filters)`
- `events(ds, **filters)`
- `sessions(ds, **filters)`
- `animals(ds, **filters)`
- `units(ds, **filters)`
- `where(ds, selection, **filters)`
- `order_by(selection, columns)`
- `intersect(selection_a, selection_b)`
- `union(selection_a, selection_b)`
- `setdiff(selection_a, selection_b)`
- `selection_from_ids(ds, kind, ids, label=None)`
- `group_by(ds, kind, groups, name=None, order=None)`
- `group_trials(ds, groups, name=None, order=None)`
- `group_by_outcome(ds, task)`
- `group_by_condition(ds, task, condition)`
- `group_by_win_stay_lose_shift(ds, task)`
- `group_by_block_position(ds, task, bins)`
- `group_by_session_quartile(ds, task)`
- `group_by_trial_bucket(ds, task, size, within)`
- `rank_within(selection, parent, by)`
- `nth_within(selection, parent, n, order_by)`
- `bucket_consecutive(selection, size, within, order_by)`

## Relation functions

- `relate(ds, source, target, relation)`
- `within(ds, source, target)`
- `contains(ds, source, target)`
- `overlaps(ds, source, target)`
- `children_of(ds, source, target_kind)`
- `parent_of(ds, source, target_kind)`
- `nearest_preceding(ds, source, target)`
- `nearest_following(ds, source, target)`
- `interval_at(ds, session, time, interval_type)`
- `events_in_intervals(ds, events, intervals)`
- `trials_in_blocks(ds, trials, blocks)`

## Stream loading and projection functions

- `streams(ds, session_id=None, modality=None, name=None)`
- `grid(ds, grid_id)`
- `projection(ds, projection_id)`
- `register_grid(ds, grid, run)`
- `register_projection(ds, projection, run)`
- `project(ds, stream, anchors, grid, projection, policy)`
- `snippets(ds, selection_or_grouping, streams, anchor, grid, projection, policy, run=None)`
- `segments(ds, selection_or_grouping, streams, grid=None, projection=None, policy=None, run=None)`
- `load_continuous(ds, session, stream, t0, t1, policy=None)`
- `load_sparse(ds, selection, units, anchor, grid, policy=None)`
- `projection_cache_status(ds, selection, streams, grid, projection)`
- `materialize_projection(ds, selection, streams, grid, projection, policy, run)`
- `invalidate_projection_cache(ds, reason, selection, streams, grid, projection)`

## Feature, artifact, and run functions

- `features(ds, selection, names, version='approved', policy=None)`
- `write_feature(run, selection, feature_name, values, feature_class, version)`
- `write_artifact(run, artifact_type, data, metadata=None, parent_artifact_ids=None)`
- `artifact(ds, artifact_id)`
- `artifacts(ds, run_id=None, artifact_type=None, status=None)`
- `lineage(ds, artifact_or_run_id)`
- `begin_run(ds, name, parameters, policy=None)`
- `DraftRun(ds, label=None, scratch_dir=None)`
- `save_draft_artifact(draft, obj, name, artifact_type, format)`
- `cleanup_drafts(ds, older_than_days=7, dry_run=True)`
- `promote_run(ds, draft, analysis_function, outputs, policy)`
- `generate_contract(ds, promoted_run_id)`
- `register_analysis_function(ds, function, function_id, input_contract, output_contract, allowed_contexts)`
- `compact_partitions(ds, table, older_than=None, target_size_mb=None, dry_run=True)`

## Aggregation, statistics, and modeling functions

- `aggregate(ds, selection_or_grouping, metric, by, hierarchy, policy=None)`
- `aggregate_trace(ds, batch, by, hierarchy, reducer, policy=None)`
- `compare_groups(result, contrast, test, correction=None)`
- `plot_group_snippets(batch, reducer, title=None, xlabel=None, ylabel=None)`
- `plot_group_features(result, x, y, group=None)`
- `fit_residual_model(ds, selection, outcome, predictors, fit_scope, score_scope, family, run)`
- `apply_residual_model(ds, model, selection, score_scope, run)`
- `build_feature_matrix(ds, rows, features, policy, run)`
- `fit_dimensionality_reduction(ds, matrix, method, parameters, run)`
- `project_latent(ds, model_artifact, matrix, run)`
- `compute_trajectories(ds, latent_scores, order_by, entity, run)`
- `cluster_trajectories(ds, trajectories, method, run)`
- `compute_pairwise_measure(ds, units, selection, metric, grid, run)`
- `compute_functional_connectivity(ds, units, selection, grid, method, run)`
- `compute_manifold(ds, units, selection, grid, method, run)`
- `compare_manifolds(ds, artifact_a, artifact_b, method, run)`
- `extract_spectral_features(ds, selection, streams, bands, grid, run)`
- `compute_coherence(ds, selection, streams, grid, method, run)`
- `compute_spike_field_locking(ds, units, lfp_streams, selection, grid, run)`

## View and ingestion functions

- `register_raw_file(ds, path, modality, claimed_metadata=None)`
- `ingest_behavior(ds, raw_file_id, parser, run)`
- `ingest_photometry(ds, raw_file_id, parser, run)`
- `ingest_video(ds, raw_file_id, parser, run)`
- `ingest_spikes(ds, raw_file_id, parser, run)`
- `ingest_lfp(ds, raw_file_id, parser, run)`
- `link_session_source_file(ds, session_id, raw_file_id, role, evidence, run)`
- `solve_alignment(ds, session_id, sources, method, run)`
- `build_trials_view(ds, task_schema, run)`
- `build_events_view(ds, run)`
- `build_intervals_view(ds, run)`
- `build_units_view(ds, run)`
- `rebuild_view(ds, view_name, run)`
