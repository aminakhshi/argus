# ARGUS v0.35 - Conversation Design Context

This file records the ARGUS v0.35 design constraints and decisions that came from the user conversation and subsequent critical review.

---

## Problem setting

The lab is multimodal and frequently combines several of the following in the same study and sometimes in the same animals:

- operant choice behavior;
- lesions;
- pharmacology;
- optogenetics;
- photometry;
- electrophysiology;
- multi-photon or single-photon imaging;
- proteomics;
- occasional genetics;
- video tracking and pose estimation;
- force/EMG;
- post-mortem physiology and molecular assays.

The dominant workload remains trial-based behavior with many sessions, many trials, blocks, cues, responses, reward outcomes, delays, interventions, and neural recordings.

The framework must also support non-trial and continuous workflows:

- open field;
- social interaction;
- fear/cue;
- sleep;
- replay/reactivation;
- continuous LFP/video/pose/force streams.

---

## Priority order

1. **Avoid failure modes and errant results.** Silent but plausible wrong answers are the primary risk.
2. **Maintain usability.** Trial-based analyses should remain easy and familiar.
3. **Avoid overly complex syntax.** Common operations should not require fragile nested queries.
4. **Keep complexity low.** Use the smallest set of canonical abstractions that safely supports the workload.
5. **Generalize beyond trials.** Non-trial workflows must not require fake trials or parallel systems.
6. **Support future AI analysis.** The data model should support safe API boundaries, provenance, flags, manifests, and audit trails.

---

## Decisions retained from v0.35

### 1. Session-centered architecture

Session time remains the universal coordinate for aligned data.

### 2. Events and intervals are canonical

Trials, blocks, zones, cue epochs, sleep states, and replay windows are intervals. Cues, rewards, responses, licks, ripple peaks, and stimulation onsets are events.

### 3. Trial table remains ergonomic

The system should expose `trials.parquet` because trial-based workflows are dominant. However, this is a materialized view, not the deepest canonical representation.

### 4. One session store for heavy data

Continuous and sparse session-aligned data should live in one logical session store per session and be accessed through one public loader layer.

### 5. Separate annotations, features, flags, and provenance

The architecture must not conflate when something happened, what property it had, whether it should be excluded, and how a derived/model output was produced.

---

## New v0.35 decisions

### 1. Trial is a public alias, not a second canonical grain

A trial is canonically an interval where `interval_type == 'trial'`. Public code can use `trial` for ergonomics, but internal storage and feature attachment should avoid duplicate trial/interval identities.

### 2. Add `entity_relations`

A single `parent_interval_id` is not sufficient for overlapping biological and experimental structure. Relations such as `within`, `contains`, `child_of`, `overlaps`, and `paired_with` must be represented explicitly.

### 3. Add task schemas

The trial view and named anchors must be generated from task schemas defining event roles, cardinality, missing-data policy, and reductions.

### 4. Strengthen time semantics

Intervals use half-open boundaries `[start, end)`. Integer time fields are recommended alongside seconds to prevent floating-point boundary errors.

### 5. Add flag policies

Flags are resolved by named, versioned policies. An analysis must record which policy it used.

### 6. Add view manifests

Materialized views must record source table hashes, feature versions, flag policy, schema version, and build ID. Stale views should fail freshness checks.

### 7. Add artifact/matrix layer

Scalar features remain in `EntityFeature`. High-dimensional results such as gene-expression matrices, PCA inputs, embeddings, connectivity matrices, spectrograms, manifolds, and models use artifacts.

### 8. Add session subjects

Multi-animal sessions, social interaction, and paired recordings require `session_subjects` rather than assuming every session has exactly one animal.

### 9. Add interventions

Drugs, optogenetic stimulation, lesions, surgery, shock, and temporally localized manipulations should be represented as intervention metadata plus events/intervals when time-specific.

### 10. Promote safe selection helpers

Common operations such as "third win-stay trial in each block" and "groups of 20 consecutive trials" should be first-class helper methods.

---

## Specific user concerns addressed

### Trial number in block and across sessions

The `trials` view must include:

- `trial_number_in_session`;
- `trial_number_in_animal`;
- `block_id`;
- `block_number_in_session`;
- `trial_number_in_block`;
- `trials_since_block_start`.

### Delay fields

The `trials` view should include, when applicable:

- `np_delay_time_s`;
- `reward_delay_time_s`;
- `iti_s`;
- `session_elapsed_time_s`.

### Third win-stay trial in each block

This should be expressed directly:

```python
third_ws = (
    ds.trials(task='choice_task')
      .where(win_stay=True)
      .nth_within(parent='block', n=3, order_by='trial_number_in_block')
)
```

### Groups of consecutive trials

This should be expressed directly:

```python
bins = ds.trials(task='choice_task').bucket_consecutive(
    size=20,
    within='session',
    order_by='trial_number_in_session'
)
```

### Dynamic dopamine bump

A shifting dopamine bump should be detected as a derived event with provenance, then used as a normal anchor.

### Residualization

Regressing out ITI or session-time effects requires explicit model specs with `fit_scope`, `score_scope`, `observation_grain`, and output feature provenance.

### Continuous workflows

Open field, fear/cue, and sleep are represented through intervals, events, features, streams, relations, and artifacts, not fake trial rows.

---

## One-sentence design brief

Build a **session-centered, annotation-driven, trial-friendly** analysis framework that prioritizes correctness over unnecessary complexity, keeps common user operations simple, and can extend to continuous, high-dimensional, and multimodal neuroscience data without splitting into separate systems.



---

# v0.35 conversation additions

The user clarified two important requirements after v0.2:

1. Raw files may have unique animal-date-time names, but database exports must preserve explicit links to the proper behavior and signal files. Folder co-location is not acceptable as the association mechanism.
2. Different signal streams have different sampling rates. The system should not rely on resampling ad hoc on every run, nor should it force all data into one universal binning scheme at ingest.

The resulting decisions are:

- add raw-file, ingest-run, session-source, and source-record provenance tables;
- treat filenames and folders as claims or hints, not truth;
- align all streams to canonical session time through clock transforms;
- preserve native or near-native sampling in the session store;
- define named reusable analysis grids and projection specs;
- cache common projections and validate cache freshness by hashes and alignment IDs;
- require fixed shape for snippet outputs only when a fixed grid is declared;
- allow native/ragged segment output for variable-duration intervals.

# v0.35 conversation additions

Recent review identified four operational risks:

1. Low-level projection APIs could become too verbose if users must pass many individual policy objects.
2. Draft exploratory runs could leave abandoned scratch directories and quietly consume storage.
3. Promotion from notebook state could create artifacts without reproducible code provenance.
4. Concurrent workers could corrupt or deadlock canonical Parquet writes if they target shared master files.

v0.35 resolves these by adding policy bundles, draft cleanup, callable-bound promotion, and append-only partitioned writes.


## v0.35 update

Registered functions are now a roadmap feature with schema hooks from the first phases, but they are not required for quick exploratory `DraftRun` work. Durable derived data are now explicitly stored as `EntityFeature` rows or `AnalysisArtifact` records with parent dependencies.
