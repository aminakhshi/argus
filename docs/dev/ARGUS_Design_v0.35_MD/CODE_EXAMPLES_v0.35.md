# ARGUS v0.35 - Code Examples

This document illustrates how to use **ARGUS** v0.35. The examples prefer safe helper methods over long query strings, to keep user-facing analysis readable and maintainable.

The examples are intentionally parallel across trial-based, interval-based, event-based, and high-dimensional workflows.

---

## 0. Setup

```python
from argus import Dataset

ds = Dataset(root='data')

# Views are ergonomic caches. Freshness is checked by default.
trials_view = ds.view('trials')
sessions_view = ds.view('sessions')
intervals_view = ds.view('intervals')
events_view = ds.view('events')
```

---

## 1. Trial-based selection still feels natural

Preferred helper style:

```python
wins = ds.trials(task='choice_task').where(win_stay=True)
wins.audit()

rows = wins.table(columns=[
    'animal_id',
    'session_id',
    'session_number_in_animal',
    'trial_number_in_session',
    'trial_number_in_animal',
    'response_time_s',
])

print(rows.head())
```

Expert query-string style remains available:

```python
wins = ds.select(
    'trial',
    "task_id == 'choice_task' and win_stay == True",
    view='trials',
    label='win_stay'
)
```

---

## 2. Third win-stay trial in each block

This is a first-class helper pattern. Do not require nested manual selections for routine block-relative logic.

```python
third_ws = (
    ds.trials(task='choice_task')
      .where(win_stay=True)
      .nth_within(parent='block', n=3, order_by='trial_number_in_block')
)

third_ws.audit()

print(third_ws.table(columns=[
    'animal_id',
    'session_id',
    'block_id',
    'block_number_in_session',
    'trial_number_in_block',
    'win_stay',
    'reward_delivered',
]).head())
```

---

## 3. Groups of 20 consecutive trials within session

```python
trial_bins = (
    ds.trials(task='choice_task')
      .bucket_consecutive(
          size=20,
          within='session',
          order_by='trial_number_in_session'
      )
)

for group in trial_bins:
    print(group.label, len(group))
```

Aggregate response time across bins:

```python
rt_by_bin = ds.aggregate(
    trial_bins,
    metric='response_time_s',
    by=['bucket_number_in_session', 'group_id'],
    hierarchy=['trial', 'session', 'animal', 'group']
)

print(rt_by_bin.data.head())
```

---

## 4. Average reaction time over several sessions for one animal

This is the hierarchical averaging case.

```python
p1 = ds.trials(task='choice_task').where(animal_id='P0001')

rt = ds.aggregate(
    p1,
    metric='response_time_s',
    by='animal',
    hierarchy=['trial', 'session', 'animal']
)

print(rt.data)
print(rt.counts)
```

Interpretation:

- trial values are summarized within each session;
- session summaries are summarized within the animal;
- sessions with more trials do not dominate the animal estimate.

---

## 5. Trial 2 of session 2 across animals

```python
session2_trial2 = (
    ds.trials(task='choice_task')
      .where(session_number_in_animal=2, trial_number_in_session=2)
)

rows = session2_trial2.table(columns=[
    'animal_id',
    'session_id',
    'session_number_in_animal',
    'trial_number_in_session',
    'trial_number_in_animal',
    'session_elapsed_time_s',
])

print(rows)
```

The raw timestamps can differ across animals. What is shared is the ordinal meaning.

Load dopamine aligned to a common event role:

```python
da = ds.snippets(
    session2_trial2,
    streams=['DA_L'],
    anchor='stimulus_onset',
    window=(-2, 4)
)

print(da.data.shape)
print(da.entity_ids[:5])
```

---

## 6. Global trial order across sessions

```python
subset = (
    ds.trials(task='choice_task')
      .where(animal_id='P0001')
      .filter("session_number_in_animal <= 2")
      .order('trial_number_in_animal')
)

print(subset.table(columns=[
    'session_number_in_animal',
    'trial_number_in_session',
    'trial_number_in_animal',
]).head(15))
```

`trial_number_in_animal` is the authoritative longitudinal order field.

---

## 7. Photometry on trial subsets

```python
rewarded = ds.trials(task='choice_task').where(reward_delivered=True)

reward_da = ds.snippets(
    rewarded,
    streams=['DA_L', 'GCaMP_MSN_L'],
    anchor='reward',
    window=(-2, 4)
)

print(reward_da.data.shape)       # (n_trials, n_streams, n_timebins)
print(reward_da.stream_ids)
print(reward_da.time_axis_s[:5])
```

The loader output carries entity IDs, stream IDs, time axes, dropped rows, and provenance.

---

## 8. Signal-first workflow: high dopamine reward trials

```python
rewarded = ds.trials(task='choice_task').where(reward_delivered=True)

da = ds.snippets(
    rewarded,
    streams=['DA_L'],
    anchor='reward',
    window=(0, 3)
)

peak = da.data[:, 0, :].max(axis=-1)
threshold = np.quantile(peak, 0.75)

high_da = ds.selection_from_ids(
    kind='trial',
    ids=rewarded.ids[peak > threshold],
    label='high_DA_reward',
    order_by=rewarded.order_by
)

high_da.audit()
print(high_da.table(columns=['win_stay', 'response_time_s']).head())
```

If the peak should become a reusable feature, write it through an `AnalysisRun`.

---

## 9. Dynamic dopamine bump during feeder approach

A moving, emergent bump should be detected once and stored as derived events.

```python
trials = ds.trials(task='choice_task')

run = ds.begin_run(
    name='detect_da_approach_bump',
    parameters={
        'stream': 'DA_L',
        'search_window': ['feeder_approach_start', 'reward'],
        'method': 'local_peak_v1',
        'min_prominence_z': 1.0,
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

run.finish(notes='Detected DA approach-bump events for aligned trial snippets.')
```

Then load snippets normally:

```python
da_bump = ds.snippets(
    bump_events,
    streams=['DA_L'],
    anchor='self',
    window=(-0.5, 0.5)
)
```

Write bump amplitude as a feature:

```python
bump_peak = da_bump.data[:, 0, :].max(axis=-1)

run = ds.begin_run(
    name='write_da_bump_peak_feature',
    parameters={'source_event_type': 'da_approach_bump_peak'}
)

run.write_features(
    selection=bump_events,
    feature_name='da_approach_bump_peak_value',
    values=bump_peak,
    feature_class='derived'
)

run.finish()
```

---

## 10. Open field: fixed windows and zone visits

```python
of_windows = ds.intervals(
    task='open_field',
    interval_type='fixed_time_window',
    order_by=['session_id', 'ordinal_in_session']
)

of_windows.audit()

features = of_windows.features([
    'distance_traveled_cm',
    'mean_speed_cm_s',
    'center_dwell_fraction',
])

print(features.head())
```

Within-session change:

```python
within = ds.aggregate(
    of_windows,
    metric='distance_traveled_cm',
    by=['ordinal_in_session', 'group_id'],
    hierarchy=['interval', 'session', 'animal', 'group']
)
```

Across-session longitudinal change:

```python
longitudinal = ds.aggregate(
    of_windows,
    metric='distance_traveled_cm',
    by=['ordinal_in_animal', 'group_id'],
    hierarchy=['interval', 'animal', 'group']
)
```

Zone visit segments:

```python
center_visits = ds.intervals(
    task='open_field',
    interval_type='zone_visit',
    label='center'
)

pos = ds.segments(
    center_visits,
    streams=['position_xy'],
    resample_to=50
)
```

---

## 11. Fear/cue: cue epochs and freezing

```python
cue_epochs = ds.intervals(
    task='fear_cue',
    interval_type='cue_epoch',
    order_by=['session_id', 'ordinal_in_session']
)

freezing = cue_epochs.features([
    'freeze_fraction',
    'mean_speed_cm_s',
    'latency_to_freeze_s',
])

print(freezing.head())
```

Photometry around cue onset:

```python
da_cue = ds.snippets(
    cue_epochs,
    streams=['DA_L'],
    anchor='start',
    window=(-10, 30)
)
```

---

## 12. Sleep-state intervals and ripple events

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

nrem_ripples.audit()
```

LFP snippets around ripple peaks:

```python
ripple_lfp = ds.snippets(
    nrem_ripples,
    streams=['CA1_LFP'],
    anchor='self',
    window=(-0.2, 0.2)
)
```

Full NREM LFP segments:

```python
nrem_lfp = ds.segments(
    nrem,
    streams=['CA1_LFP'],
    resample_to=1000
)
```

---

## 13. Behavioral model: slope of shift-after-loss versus ITI

This is an intentional trial-concatenation case, not hierarchical pre-averaging.

```python
loss_trials = ds.trials(task='choice_task').where(previous_reward_delivered=False)

spec = ModelSpec(
    selection=loss_trials,
    outcome='shift',
    predictors=['log_iti_s'],
    family='binomial',
    fit_scope='animal',
    observation_grain='trial',
    aggregation_before_fit=None,
    output_name='shift_after_loss_vs_log_iti_slope'
)

slope_result = ds.fit_model(spec)
print(slope_result.summary_table)
```

---

## 14. Residualized lose-shift score correcting for ITI

```python
loss_trials = ds.trials(task='choice_task').where(previous_reward_delivered=False)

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

animal_scores = ds.features(
    ds.select('animal'),
    ['lose_shift_residual_iti_corrected']
)
```

---

## 15. PCA trajectory of multivariate behavior features

```python
animals = ds.select('animal')

matrix = ds.build_feature_matrix(
    selection=animals,
    features=[
        'p_win_stay',
        'p_lose_shift',
        'mean_response_time_s',
        'response_entropy',
        'center_dwell_fraction_open_field',
        'da_peak_reward',
    ],
    row_kind='animal',
    missing='drop_with_report'
)

pca = ds.fit_dimensionality_reduction(
    matrix,
    method='pca',
    n_components=3
)

print(pca.embedding.head())
print(pca.provenance)
```

---

## 16. Multi-task feature comparison

Decision-task behavior versus open-field anxiety-like metrics:

```python
animals = ds.select('animal')

features = ds.features(animals, [
    'p_win_stay',
    'p_lose_shift',
    'mean_response_time_s',
    'open_field_center_dwell_fraction',
])

corr = features[['p_win_stay', 'open_field_center_dwell_fraction']].corr()
print(corr)
```

For inferential outputs, record the analysis run and entity counts.

---

## 17. Gene-expression matrix joined to behavior

Assay data should be represented as matrices/artifacts, then joined by animal ID.

```python
gene_matrix = ds.load_feature_matrix(
    artifact_type='assay_matrix',
    assay_type='gene_expression',
    region='NAc'
)

behavior = ds.features(ds.select('animal'), [
    'p_exploration',
    'p_win_stay',
    'mean_da_peak_reward',
])

joined = ds.join_matrix_to_features(
    matrix=gene_matrix,
    features=behavior,
    on='animal_id'
)

model = ds.fit_model(ModelSpec(
    data=joined,
    outcome='p_exploration',
    predictors='gene_matrix',
    model='regularized_regression',
    fit_scope='global'
))
```

---

## 18. Functional connectivity over session quartiles

Reserved but intended shape:

```python
units = ds.select('unit', "brain_region == 'NAc' and quality_status == 'ok'")
quartiles = ds.trials(task='choice_task').bucket_consecutive(
    size='quartile',
    within='session',
    order_by='trial_number_in_session'
)

conn = ds.compute_functional_connectivity(
    units=units,
    windows=quartiles,
    signal='spike_rate_20ms',
    method='noise_correlation'
)

print(conn.artifact_id)
```

This should write a connectivity matrix artifact, not thousands of scalar feature rows unless specific summaries are extracted.

---

## 19. View freshness and provenance checks

```python
ds.assert_fresh('trials')

run = ds.begin_run(
    name='reward_da_win_stay_summary',
    parameters={
        'selection': 'rewarded choice trials',
        'stream': 'DA_L',
        'anchor': 'reward',
        'window': [0.0, 1.0],
        'aggregation': 'trial->session->animal',
    }
)

rewarded = ds.trials(task='choice_task').where(reward_delivered=True)
da_peak = ds.aggregate(
    rewarded,
    metric={
        'type': 'snippet_metric',
        'stream': 'DA_L',
        'anchor': 'reward',
        'window': (0.0, 1.0),
        'func': 'max',
    },
    by='animal'
)

run.save_table('reward_da_peak_by_animal.parquet', da_peak.data)
run.finish(notes='Reward-aligned dopamine peak by animal.')
```

---

## 20. Summary

ARGUS v0.35 supports:

- trial-based choice-task workflows;
- block-relative selection such as third win-stay per block;
- consecutive trial buckets;
- event-aligned photometry;
- dynamic anchors as derived events;
- open field windows and zone visits;
- fear/cue epochs;
- sleep states and ripple events;
- residualized behavioral scores;
- feature matrices, PCA, and future manifold/connectivity analyses;
- gene/proteomic/assay integration by animal and region.

The common pattern is explicit identity, explicit time, explicit relations, explicit feature versions, explicit flags, and explicit provenance.



---

# v0.35 examples: provenance, sampling grids, and cacheable projections

## Registering raw files

```python
from argus import Dataset

ds = Dataset('data')

raw = ds.register_raw_files('/raw/experiment_12')
print(raw[['raw_file_id', 'modality', 'original_filename', 'content_hash_sha256']])
```

The resulting raw-file IDs are used later to prove where behavior events and photometry streams came from. Folder location is only a discovery hint.

## Linking behavior and photometry files to a session

```python
session_id = ds.create_or_match_session(
    animal_id='P001',
    date='2026-04-21',
    start_time='14:30:22'
)

ds.link_source_file(session_id, behavior_file_id,
                    role='primary_behavior',
                    link_method='embedded_metadata',
                    confidence='exact')

ds.link_source_file(session_id, photometry_file_id,
                    role='photometry',
                    link_method='ttl_sync',
                    confidence='ttl_confirmed')
```

## Ingesting behavior events and trial intervals

```python
run = ds.begin_ingest(
    name='ingest_choice_behavior_v1',
    parameters={'parser': 'custom_rig_csv_v1'}
)

ds.ingest_behavior(session_id, behavior_file_id, run_id=run.run_id)
run.finish()
```

After this, `events.parquet`, `intervals.parquet`, and `source_record_map.parquet` can trace each event/trial back to the raw behavior file and source row.

## Ingesting photometry and alignment

```python
run = ds.begin_ingest(
    name='ingest_photometry_v1',
    parameters={'sync': 'ttl_pulse_match_v1'}
)

alignment_id = ds.solve_alignment(
    session_id,
    source_files=[behavior_file_id, photometry_file_id],
    method='ttl_pulse_match_v1',
    run_id=run.run_id
)

ds.ingest_photometry(
    session_id,
    photometry_file_id,
    alignment_id=alignment_id,
    streams=['DA_L', 'GCaMP_NAc'],
    run_id=run.run_id
)
run.finish()
```

## Checking which files produced a session

```python
ds.source_files('P001_S03')
```

Expected output includes behavior, photometry, video, sync, and later ephys files with confidence and link method.

## Loading reward-aligned photometry on a named grid

```python
rewarded = ds.trials(task='choice_task').where(reward_delivered=True)

da = ds.snippets(
    rewarded,
    streams=['DA_L'],
    anchor='reward',
    grid='reward_photometry_50hz_v1',
    projection='photometry_linear_50hz_v1'
)

print(da.data.shape)       # n_trials x n_streams x n_timepoints
print(da.valid_mask.shape) # same shape
print(da.grid_id)
print(da.projection_id)
```

Every row has a trial ID, every stream has a stream ID, and every sample has a relative time axis.

## Tracing one photometry sample back to raw files

```python
trace = ds.trace_sample(da, entity_index=10, stream='DA_L', time_index=150)
print(trace)
```

Expected contents:

```text
entity_id: trial ID
stream_id: photometry stream ID
session_id: session ID
animal_id: animal ID
absolute_session_time_s: exact sample time
anchor_event_id: reward event ID
signal_source_file_id: raw photometry file
behavior_source_file_id: raw behavior file
alignment_id: approved alignment solution
clock_transform_id: stream clock transform
```

## Finding the trial/block for an arbitrary photometry time

```python
trial = ds.interval_at('P001_S03', 123.40, interval_type='trial')
block = ds.interval_at('P001_S03', 123.40, interval_type='block')
```

The interval convention is half-open: `[start_time_s, end_time_s)`. Thus boundary behavior is deterministic, an exotic luxury in scientific computing.

## Video pose on its own grid

```python
approach_trials = ds.trials(task='choice_task').where(reward_delivered=True)

pose = ds.snippets(
    approach_trials,
    streams=['nose_xy', 'body_center_xy'],
    anchor='reward',
    grid='reward_video_pose_30hz_v1',
    projection='video_pose_linear_30hz_v1'
)
```

The vector length differs from 50 Hz photometry, but is fixed within the video grid.

## Spike counts on a bin grid

```python
spk = ds.snippets(
    rewarded,
    streams=['probe0_units'],
    anchor='reward',
    grid='reward_spike_rate_50ms_v1',
    projection='spike_rate_50ms_gaussian_v1'
)
```

Sparse spikes are not interpolated. They are counted or smoothed into bins according to the projection spec.

## LFP band power instead of raw resampling

```python
theta = ds.snippets(
    rewarded,
    streams=['CA1_LFP'],
    anchor='reward',
    grid='reward_lfp_power_100ms_v1',
    projection='lfp_theta_power_100ms_v1'
)
```

For LFP, the projection spec must declare filtering and downsampling. Silent downsampling is banned, as it should be in any society with plumbing and statistics.

## Cache behavior

```python
# Use cache if valid.
da1 = ds.snippets(rewarded, streams=['DA_L'], anchor='reward',
                  grid='reward_photometry_50hz_v1', cache='use_if_valid')

# Force rebuild.
da2 = ds.snippets(rewarded, streams=['DA_L'], anchor='reward',
                  grid='reward_photometry_50hz_v1', cache='rebuild')

# Require existing projection cache.
da3 = ds.snippets(rewarded, streams=['DA_L'], anchor='reward',
                  grid='reward_photometry_50hz_v1', cache='require')
```

The loader provenance must say whether the data came from cache or were freshly projected.

# v0.35 examples: policy bundles, drafts, promotion, and partitioned writes

## Low-level projection with a policy bundle

```python
snips = project(
    ds,
    stream="DA_L",
    anchors=reward_times,
    grid="reward_photometry_50hz_v1",
    projection="photometry_linear_50hz_v1",
    policy=DefaultStrictPolicy(),
)
```

The long-form component policies still exist for internals, but ordinary analysis code should use named bundles. Humans have enough ways to mistype things already.

## Exploratory draft analysis

```python
draft = ds.begin_draft(
    "try_dopamine_peak_thresholds",
    policy=DefaultExploratoryPolicy(),
)

rewarded = ds.trials(task="choice_task", reward_delivered=True)

da = ds.snippets(
    rewarded,
    streams=["DA_L"],
    anchor="reward",
    grid="reward_photometry_50hz_v1",
    run=draft,
)

peaks = da.data.max(axis=-1)
```

The draft can hold scratch outputs. It does not create official feature rows.

## Cleaning abandoned drafts

```python
report = cleanup_drafts(ds, older_than_days=7, dry_run=True)
print(report)

cleanup_drafts(ds, older_than_days=7, dry_run=False)
```

Promoted drafts must be skipped.

## Publication-grade promotion

```python
def dopamine_reward_peak_analysis(ds, selection, params):
    da = ds.snippets(
        selection,
        streams=params["streams"],
        anchor="reward",
        grid=params["grid"],
        policy=PublicationPolicy(),
    )
    return {
        "da_peak_reward": da.data.max(axis=-1),
        "entity_ids": da.entity_ids,
    }

params = {
    "streams": ["DA_L"],
    "grid": "reward_photometry_50hz_v1",
}

outputs = dopamine_reward_peak_analysis(ds, rewarded, params)

run = promote_run(
    ds,
    draft,
    analysis_function=dopamine_reward_peak_analysis,
    parameters=params,
    outputs=outputs,
    policy=PublicationPolicy(),
)

write_features(
    ds,
    selection=rewarded,
    feature_name="da_peak_reward",
    values=outputs["da_peak_reward"],
    run=run,
)
```

`promote_run` records function hash, environment hash, input hash, parameter hash, and git state.

## Partitioned feature writes

The feature write creates a run-owned partition:

```text
data/tables/entity_features/run_id=RUN_2026_001/part-000.parquet
```

and registers it in:

```text
data/tables/table_partitions.parquet
```

Analysts still read normally:

```python
features = ds.features(rewarded, ["da_peak_reward"])
```

Behind the curtain, ARGUS scans the active partitions. The curtain exists because users deserve ergonomics, not a lecture every time they want a column.


---

# v0.35 examples: Registered functions and multi-level derived data

## Quick exploration without registration

```python
draft = DraftRun(ds)

preview = quick_pca_preview(
    ds,
    trials,
    features=["lose_shift_residual", "da_peak_reward"],
    run=draft,
)

promote_run(
    ds,
    draft,
    analysis_function=quick_pca_preview,
    outputs=preview,
    policy=DefaultExploratoryPolicy(),
)
```

## Publication-grade registered function

```python
@register_analysis_function(
    function_id="fit_learning_pca_v1",
    inputs={
        "entity_kind": "animal_session_epoch",
        "required_features": ["lose_shift_residual", "da_peak_reward"],
    },
    outputs={
        "artifacts": ["feature_matrix", "pca_model", "latent_scores"],
    },
    allowed_contexts=["publication"],
)
def fit_learning_pca(ds, analysis_dataset, *, run):
    ...
    return artifacts
```

## Multi-experiment latent trajectory pipeline

```python
run1 = ds.begin_run(name="build_cross_experiment_dataset")
analysis_dataset = build_analysis_dataset(
    ds,
    experiments=["exp_male", "exp_female", "exp_lesion"],
    feature_versions="approved",
    flag_policy=DefaultStrictPolicy(),
    run=run1,
)
run1.finish()

run2 = ds.begin_run(name="learning_feature_matrix")
feature_matrix = build_feature_matrix(
    ds,
    analysis_dataset,
    rows="animal_session_epoch",
    features=["lose_shift_residual", "response_time_residual", "da_peak_reward"],
    run=run2,
)
run2.finish()

run3 = ds.begin_run(name="fit_learning_pca")
pca_artifacts = fit_learning_pca(ds, feature_matrix, n_components=3, run=run3)
run3.finish()

run4 = ds.begin_run(name="compute_learning_trajectories")
traj = compute_latent_trajectories(
    ds,
    pca_artifacts.latent_scores,
    trajectory_entity="animal",
    order_by="session_number_in_animal",
    run=run4,
)
run4.write_features(
    entity_kind="animal",
    entity_ids=traj.animal_ids,
    feature_name="trajectory_length",
    values=traj.lengths,
    parent_artifact_ids=[traj.artifact_id],
)
run4.finish()
```

---

# v0.35 examples

## Promote an exploratory run without decorators

```python
def fit_learning_pca(ds, selection, params, *, run=None):
    matrix = build_feature_matrix(ds, selection, params["features"], run=run)
    model, scores = fit_pca(matrix, n_components=params["n_components"])
    return {"matrix": matrix, "model": model, "scores": scores}

draft = DraftRun(ds)
result = fit_learning_pca(ds, learning_epochs, params, run=draft)

promoted = promote_run(
    ds,
    draft,
    fit_learning_pca,
    outputs=result,
    policy=DefaultExploratoryPolicy(),
)
```

`promote_run()` captures source and environment at promotion time.

## Generate a function registration contract

```python
contract_source = generate_contract(ds, promoted.run_id)
print(contract_source)
```

The user reviews and commits the generated `register_analysis_function(...)` block before publication-grade promotion.

## Compact partitions

```python
compact_partitions(ds, "entity_features", dry_run=True)
compact_partitions(ds, "entity_features")
```

The compacted snapshot is added to `table_partitions.parquet`, and superseded partitions remain available for audit.
