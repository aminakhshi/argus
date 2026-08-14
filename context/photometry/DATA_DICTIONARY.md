# Data Dictionary — Fiber Photometry (Gruber Lab)

> **AI-context layer.** The ARGUS skills read this when writing your analysis code — you don't open it directly. Human how-tos live in [`docs/guides/`](../../docs/guides/).

This file describes the **data formats shared across all photometry experiments**.
Experiment-specific information (channels, regions, preprocessing choice) lives in each experiment's catalog YAML.

This file covers what does **not** change between experiments:
- Source file formats (.doric, preprocessed CSV, behavioral CSV)
- Extracted and preprocessed HDF5 file formats
- Events table columns
- Preprocessing methods and when to use each
- Alignment protocol
- Sample data at each pipeline stage

---

## Source Files

### Doric .doric (HDF5)

Raw recording from Doric NC500 photometry system. ~900 MB each.

**HDF5 structure:**
```
DataAcquisition/NC500/Signals/Series0001/
├── LockInAOUT01/           # Isosbestic control (425 nm)
│   ├── Time  (n_samples,)  # seconds, photometry clock
│   └── AIN01 (n_samples,)  # raw fluorescence
├── LockInAOUT02/           # Green channel (GCaMP)
│   ├── Time  (n_samples,)
│   └── AIN01 (n_samples,)
├── LockInAOUT03/           # Red channels (dopamine sensor)
│   ├── Time  (n_samples,)
│   ├── AIN02 (n_samples,)  # Ventral Striatum
│   └── AIN06 (n_samples,)  # Dorsal Striatum
└── DigitalIO/              # TTL sync signals
    ├── Time  (n_digital,)  # may differ from signal time (100 Hz or 10 kHz)
    ├── DIO02 (n_digital,)  # Audio/trial sync (tone_on_ts)
    └── DIO08 (n_digital,)  # Video trigger
```

**Filename:** `NC500_Acq_{YYYYMMDD}_M_{ANIMAL}_{REGION}_{HALLWAY}_{NUM}.doric`
- `M` = male
- `REGION` = e.g. `VSDS` (ventral + dorsal striatum)
- `HALLWAY` = `M` (medium) or `L` (long) — hallway length, NOT hemisphere
- `NUM` = recording number (usually `0000` or `0001`)

**Sampling rates:** Signals always 100 Hz. Digital I/O either 100 Hz or 10 kHz depending on recording settings.

### Preprocessed CSV (legacy)

Output of the original `preprocess_signals.py`. ~640 MB each. Used for backward compatibility only.

**Format:**
- Row 0: column headers
- Row 1: sampling rate annotations (`fs=100.0Hz,,,,,fs=10000.0Hz,,`)
- Rows 2+: data with two independent time axes padded with NaN

**Columns:** `time_photometry`, `green_signal`, `red_signalVS`, `red_signalDS`, `control_signal`, `time_digital`, `ts_signal`, `audts_signal`

Note: signal columns contain **preprocessed** values (detrended + z-scored + scaled). The `control_signal` column is raw (unprocessed).

### Behavioral CSV

Identical format to other mp_analysis experiments. See `context/behavioral/DATA_DICTIONARY.md` for full column descriptions.

**Filename:** `P{ANIMAL}_{YYYY}_{MM}_{DD}_{HH}_{MM}_{SS}.csv`

**Key columns for photometry integration:**
- `tone_on_ts` — trial onset timestamp (ms), used for alignment
- `well_on_ts` — feeder entry timestamp (ms)
- `error_flg` — 0=win, 1=loss
- `well_id` — L or R (choice)

---

## Pipeline Stages

> **Through ARGUS (the canonical path):** `python scripts/build_dataset.py` (ARGUS ingest) reads the raw `.doric` + behavioural CSV **directly** into the canonical session store — no separate extract/preprocess step — and derives the `{channel}_dff` streams at ingest from the catalog's `preprocessing` block. Analysis then reads event-anchored windows via `ds.snippets(...)` → `SnippetBatch`. The file formats below are the **legacy leaf pipeline** (`photometry_analysis.io`): still valid for standalone direct use and useful for understanding what the data contains, but **not** the path analysis code takes.

### Extracted .h5 (Step 1)

Compact checkpoint (~4-8 MB) containing raw signals + aligned events. Produced by the legacy `extract_session()` (ARGUS ingest writes the canonical session store instead).

```
signals/
├── time_s        (n,)    float64  # photometry clock, seconds
├── green         (n,)    float64  # RAW fluorescence
├── red_VS        (n,)    float64  # RAW
├── red_DS        (n,)    float64  # RAW
└── control       (n,)    float64  # RAW isosbestic

events/
├── trial_number  (t,)    int64    # 1-indexed
├── outcome       (t,)    float64  # 0=win, 1=loss
├── choice        (t,)    string   # "L" or "R"
├── tone_on_s     (t,)    float64  # in photometry time (seconds)
├── well_on_s     (t,)    float64  # feeder entry, photometry time
├── animal_id     (t,)    string
├── session_id    (t,)    string
└── (all other _ts columns converted to _s)

metadata (HDF5 attrs):
├── animal_id, session_date, session_id, fs
├── alignment_scale, alignment_offset, alignment_residual_ms
├── alignment_event: "tone_on_ts"
└── source_photometry, source_behavioral, source_type
```

### Preprocessed .h5 (Step 2)

Working file for the legacy leaf path (~7 MB). Self-contained: includes raw + processed. Produced by the legacy `preprocess_session()`. (Under ARGUS, dF/F streams live in the canonical session store and are read via `ds.snippets`.)

```
raw/                    # RAW signals (kept for re-preprocessing)
├── time_s, green, red_VS, red_DS, control

processed/              # What analysis functions use
├── green, red_VS, red_DS, control

events/                 # Same as extracted

preprocessing (HDF5 attrs):
├── method              # e.g. "isosbestic_dff"
└── timestamp           # when preprocessing was run

metadata (HDF5 attrs):  # Same as extracted
```

### PhotometrySession (in memory, legacy leaf)

The leaf session container, loaded by the deprecated `load_session()`. **Under ARGUS you don't load this** — `ds.snippets` reads the canonical store directly. Shown to explain what the data holds:
- `signals` — DataFrame: `time_s` + processed channels
- `raw` — DataFrame: `time_s` + raw channels
- `events` — DataFrame: trial-level events in photometry time
- `metadata` — dict: animal_id, session_date, fs, alignment params
- `preprocessing` — dict: method, timestamp, parameters

### EpochData (in memory, legacy leaf) → ARGUS `SnippetBatch`

The leaf epoch container from the deprecated `extract_epochs()`. The **ARGUS equivalent is `SnippetBatch`** (from `ds.snippets`): `data (n_entities, n_streams, n_timepoints)`, `time_axis_s`, `valid_mask`, `entity_ids`, `session_ids`. EpochData fields, for reference:
- `epochs` — ndarray `(n_trials, n_timepoints)`: signal windows
- `time` — ndarray: seconds relative to alignment event
- `trial_info` — DataFrame: outcome, choice, animal_id, session_id, all event times

---

## Preprocessing Methods

| Method | Pipeline | When to use |
|--------|----------|-------------|
| `isosbestic_dff` | lowpass → IRLS isosbestic correction → dF/F → z-score | **Recommended default** when control channel exists |
| `moving_avg_zscore` | moving average detrend → z-score → minmax scale | No control channel available |
| `detrend_isosbestic_dff` | moving average detrend → IRLS isosbestic → dF/F → z-score | Alternative when lowpass introduces artifacts |
| `identity` | no-op (raw signals) | Testing only |

**IRLS rationale:** Iteratively reweighted least squares downweights neural transients during the isosbestic fit, so the correction removes only shared artifacts (motion, bleaching), not the signal of interest (Keevers & Jean-Richard-dit-Bressel, 2025, Neurophotonics).

---

## Alignment Protocol

The photometry system and behavioral system run on independent clocks. Alignment uses TTL sync pulses:

1. **Detect bursts** in digital signal (DIO02): each trial produces a burst of alternating pulses. First falling edge of each burst = trial sync point.
2. **Match trial counts**: photometry burst count should equal behavioral trial count (±1).
3. **Linear fit**: `phot_time = scale * (beh_time_ms / 1000) + offset`
   - Typical scale: ~1.0006 (612 ppm clock drift)
   - Typical residual: ~2.5 ms at 10 kHz, ~27 ms at 100 Hz
4. **Convert all behavioral timestamps** to photometry time using the linear mapping.

**Gap threshold for burst detection:** Auto-detected from sampling rate (0.01s for ≥1 kHz, 0.3s for <1 kHz).

**Quality grades:** good (<10 ms residual), acceptable (<50 ms), poor (≥50 ms).

---

## File Matching Convention

Photometry and behavioral files are matched by `(animal_id, date_YYYYMMDD)`:
- Doric: extract from filename pattern `NC500_Acq_{DATE}_.._{ANIMAL}_...doric`
- Behavioral: extract from filename pattern `{ANIMAL}_{YYYY}_{MM}_{DD}_...csv`
