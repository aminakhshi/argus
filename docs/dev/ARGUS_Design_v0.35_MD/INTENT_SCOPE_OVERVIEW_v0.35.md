# ARGUS v0.35 — Intent, Scope, Risks, and Overall Scheme

## Intent

ARGUS is the Python-oriented implementation of the Gruber Lab Analysis Machine: a safe, trial-friendly, session-centered analysis framework for multimodal neuroscience. The goal is to make common behavioral and neural analyses easy while preventing silent errors from misaligned clocks, wrong joins, stale derived data, undocumented exclusions, and untraceable intermediate results.

ARGUS is not intended to be a loose notebook helper. It is a structured analysis layer that lets humans explore quickly, then promote useful analyses into durable, reproducible artifacts. Quick exploration remains allowed through `DraftRun`; durable and publication-grade outputs require stronger provenance.

## Scope and signaling modalities

The core scope is rodent neuroscience experiments that combine behavioral tasks and neural recordings across many animals, sessions, blocks, trials, and treatment conditions. The first implementation focuses on behavior, then adds photometry, video, ensemble spikes, and local fields.

Supported or planned modalities include:

- behavioral events from custom rigs: cues, responses, rewards, licks, trial starts, trial ends, block transitions;
- trial and block intervals for operant tasks;
- photometry streams from multiple colors, channels, and brain regions;
- video-derived position, speed, orientation, zone occupancy, and later pose features;
- single-unit spike timestamps and binned firing-rate representations;
- ensemble features such as population matrices, functional connectivity, and latent trajectories;
- local field potentials, spectral power, coherence, and spike-field measures;
- treatments, interventions, drugs, optogenetic stimulation, and task epochs;
- post-hoc derived scalar features and multivariate artifacts used in longitudinal and cross-experiment analyses.

The system remains neuroscience-specific in its first product form. It does not try to become a general-purpose analytics platform in this document set.

## Primary problems the design prevents

The main threat is not code crashing. The main threat is code producing plausible but wrong results. The design specifically guards against:

- row-position alignment between behavior and photometry;
- off-by-one trial indexing;
- linking raw files merely because they are in the same folder;
- misaligned clocks from different acquisition systems;
- drift, offset, and sync errors between behavioral, photometry, video, spike, and LFP equipment;
- inconsistent vector lengths from streams sampled at different rates;
- silent resampling differences across runs;
- unapproved alignment being used for inferential loading;
- event-grain data being joined directly to trial-grain or animal-grain data;
- stale materialized views;
- stale feature versions;
- hidden data exclusion or deletion;
- exploratory intermediate files becoming permanent without provenance;
- durable artifacts with no traceable code, parameters, environment, inputs, or parent artifacts;
- append-only partitions accumulating until read performance decays.

## High-level scheme

ARGUS uses session time as the shared coordinate system. Behavioral events, trial intervals, photometry traces, video streams, spikes, and LFP are all mapped into validated session time through explicit alignment records. Trials are represented canonically as interval entities, while a human-friendly `trials` view is generated for ordinary trial analysis.

Raw files are registered first. File identity is based on stable IDs and content hashes, not folder location. Ingestion creates canonical metadata tables, events, intervals, stream records, source-record maps, and alignment records. Heavy streams live in a session store and are accessed only through loaders.

Different sampling rates are handled by separating clock alignment from analysis grids. Native or near-native streams are stored once. Analyses request named `TimeGrid`, `BinGrid`, or `NormalizedGrid` objects plus named projection specifications. Common projections may be cached, but caches are rebuildable artifacts rather than truth.

Selections and groupings carry typed entity IDs. A `Grouping{Trial}` can represent wins versus losses, win-stay versus lose-shift, block bins, or custom trial groups, and the same object is interpreted by loaders, plotting, aggregation, and statistics functions. This avoids parallel arrays and manually synchronized labels.

Derived outputs are separated by kind. Scalar values attached to entities are written as `EntityFeature` partitions. Matrices, snippets, latent scores, models, trajectories, figures, and cross-experiment datasets are written as `AnalysisArtifact` records and artifact files. Draft outputs remain in scratch space until explicitly promoted. Durable outputs record run provenance, function/source information when available, input hashes, parameter hashes, environment hashes, parent artifacts, and table partition lineage.

The design favors low-friction exploration, but durable science must be auditable. Computers are already fast at being wrong; ARGUS exists to make being wrong less convenient.
