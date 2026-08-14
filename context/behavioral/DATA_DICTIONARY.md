# Data Dictionary — Matching Pennies Task (Gruber Lab)

> **AI-context layer.** The ARGUS skills read this when writing your analysis code — you don't open it directly. Human how-tos live in [`docs/guides/`](../../docs/guides/).

This file describes the **raw data format shared across all experiments**.
It is written once and applies to every experiment in the system.

Experiment-specific information (what conditions mean, which animals to
include, what parameters to use) lives in each experiment's catalog YAML.

This file covers everything that does **not** change between experiments:
- CSV file structure and column definitions
- Filename conventions
- Known data quirks
- How derived fields are computed
- Variable naming conventions

---

## CSV File Format

### Filename Convention

Pattern: `{AnimalID}_{YYYY}_{MM}_{DD}_{HH}_{MM}_{SS}.csv`
Example: `P3316_2024_05_13_12_30_45.csv`

- **Animal ID**: `P` followed by digits (e.g., `P3316`). Extract with: `^(P\d+)_`
- **Session date**: `YYYY_MM_DD` portion. Extract with: `_(\d{4})_(\d{2})_(\d{2})_`
- **Session ID**: Constructed as `{AnimalID}_{YYYY-MM-DD}` (unique per animal per day)

### Known Quirks (apply to ALL experiments)

1. **Leading spaces in column names AND values.** Every column has a leading
   space (e.g., `" well_id"`), and every string value also has a leading
   space (e.g., `" L"`, `" 0"`, `" E"`). Strip whitespace from all column
   names **and** all object-typed column values on load.

2. **Last row is empty.** The final row of every CSV has NaN/blank values.
   Drop it.

3. **Timestamps are in milliseconds.** All `*_ts` columns are integer
   milliseconds.

4. **Same-day double acquisitions.** Occasionally two files exist for the
   same animal + date (acquisition software was restarted, equipment swap,
   or a deliberate re-run with parameter changes). The lab's folder
   convention names these `…_HH_MM_SS_S01_…/` and `…_HH_MM_SS_S02_…/` —
   each folder is a distinct acquisition.

   - **`mp_analysis` (legacy):** treats the two acquisitions as the same
     `session_id` and merges them by concatenating trials and shifting
     the second file's timestamps:

     ```
     shift = last_timestamp_of_file1 + mean(ITI_of_file1)
     file2_timestamps += shift
     merged = concat(file1_trials, file2_timestamps_shifted)
     ```

   - **ARGUS v0.35 (canonical, ADR-016):** treats the two acquisitions as
     **distinct sessions** with their own `session_id` and
     `recording_start_time`. P3319 / 2024-05-16 produces `P3319_S003`
     (15:40:14) and `P3319_S004` (15:53:56); later P3319 sessions
     cascade-renumber. Each acquisition's CSV is bound to exactly one
     `session_id` in `session_source_files`, and `source_record_map`
     points each event/interval to that exact `raw_file_id`. No merging
     happens at ingest time. Phase 7 will provide a behavior-parity
     adapter for analyses that previously consumed the merged form.

---

## Column Definitions

One row = one trial. The table below covers the columns used by the analysis
library. Additional columns may exist in the CSV but are not currently used.

### Trial Identity (extracted from filename, not CSV columns)

| Semantic Name   | Source   | Description                              |
|-----------------|----------|------------------------------------------|
| `animal_id`     | filename | Rat identifier, e.g., `P3316`            |
| `session_date`  | filename | Date of session, e.g., `2024-05-13`      |
| `session_id`    | derived  | `{animal_id}_{session_date}`             |

### Choice and Outcome

| Semantic Name  | Raw Column      | Values                              | Description |
|----------------|-----------------|-------------------------------------|-------------|
| `choice`       | `well_id`       | `L`, `R`, or empty                  | Which reward well the animal entered. Empty = no response (no-go trial). |
| `rewarded_well`| `rewarded_well` | `L`, `R`, `E`                       | Which well was correct. `E` = exploration (trial 1 of each session, always rewarded). **Exclude `E` trials before any metric computation.** |
| `error`        | `error_flg`     | `0` = win, `1` = lose               | Whether the animal chose incorrectly. Includes both wrong-choice and no-go errors. |
| `error_type`   | `error_string`  | `wrong_choice_chose_L`, `wrong_choice_chose_R`, `no_go`, blank | Type of error. Blank = correct trial. |

### Timestamps (all in milliseconds)

| Semantic Name       | Raw Column           | Description |
|---------------------|----------------------|-------------|
| `trial_start_ts`    | `trial_start_ts`     | Software trial start. Used for session elapsed time, **NOT** for ITI. |
| `odor_port_on_ts`   | `odor_port_on_ts`    | Animal poked into odor port. **START reference for ITI.** |
| `odor_port_off_ts`  | `odor_port_off_ts`   | Animal left odor port. |
| `tone_on_ts`        | `tone_on_ts`         | Go signal. `ReactTime = odor_port_off_ts − tone_on_ts`. |
| `well_on_ts`        | `well_on_ts`         | Animal entered chosen well. `ResponseTime = well_on_ts − odor_port_off_ts`. |
| `house_light_on_ts` | `house_light_on_ts`  | House light on. On loss/timeout trials, this is the trial-end marker. |
| `L_reward_ts`       | `L_reward_ts`        | Left well reward delivery. `0` or NaN if no left reward. |
| `R_reward_ts`       | `R_reward_ts`        | Right well reward delivery. `0` or NaN if no right reward. |

### Multi-Well Sampling

| Semantic Name        | Raw Column           | Description |
|----------------------|----------------------|-------------|
| `L_well_all_off_ts`  | `L_well_all_off_ts`  | All left-well exit timestamps within this trial (may be array/comma-separated). |
| `R_well_all_off_ts`  | `R_well_all_off_ts`  | All right-well exit timestamps within this trial. |

### Other

| Semantic Name             | Raw Column    | Description |
|---------------------------|---------------|-------------|
| `L_clicks`                | `L_clicks`    | Lick count at left well. |
| `R_clicks`                | `R_clicks`    | Lick count at right well. |
| `choices_cumulative`      | `choices`     | Running total in `L#:R#` format. **NOT** per-trial choice — use `well_id` instead. No-go trials don't increment this counter. |
| `performance_cumulative`  | `performance` | Cumulative percent correct. Running average, not per-trial. |

---

## Derived Fields

These are **computed** by the loader or metrics module, not present in the raw CSV.

### Inter-Trial Interval (ITI) — CRITICAL

```
ITI[trial k] = odor_port_on_ts[k]
             - max(house_light_on_ts[k-1],
                   L_reward_ts[k-1],
                   R_reward_ts[k-1])
```

**Rules:**

- Only computed **within the same session**. Cross-session ITI = `NaN`.
- **First trial of every session = `NaN`.**
- Reward timestamps may be `0` or `NaN` when that well was not rewarded.
  Treat `0` and `NaN` as `−∞` in the `max()` so they never "win."
- Uses `odor_port_on_ts` (animal's active engagement), **not** `trial_start_ts`.
- The `max()` selects the latest trial-end event: reward delivery on win
  trials, house light on loss/timeout trials.
- **Unit: milliseconds.**

### Other Timing Fields

| Field                  | Formula                                               | Unit    |
|------------------------|-------------------------------------------------------|---------|
| `react_time`           | `odor_port_off_ts − tone_on_ts`                       | ms      |
| `response_time`        | `well_on_ts − odor_port_off_ts`                       | ms      |
| `init_time`            | `odor_port_on_ts − trial_start_ts`                    | ms      |
| `session_elapsed_time` | `(trial_start_ts − trial_start_ts[first in session]) / 1000` | seconds |

---

### Win-Stay / Lose-Switch — CRITICAL

Core logic (per-trial, within session only):

```python
choice_switched    = (choice[k] != choice[k-1])
previous_was_loss  = (error[k-1] == 1)
previous_was_win   = (error[k-1] == 0)

lose_switch = previous_was_loss AND choice_switched
win_stay    = previous_was_win  AND NOT choice_switched
```

**Three variants:**

| Variant Name          | Rule |
|-----------------------|------|
| All trials            | Compute for every trial |
| No multi-well         | Set to `NaN` if animal sampled both wells before choosing |
| Out-of-trial response | Uses last well checked before trial instead of in-trial choice |

The experiment's catalog specifies which variant to use (typically `NoMultWellResp`).

**NaN semantics:** In the `NoMultWellResp` variant, excluded trials get `NaN`
(not `0`). The Matlab code uses this to separate win vs loss trials: if
`lose_switch` is `NaN` and the trial is not otherwise excluded, it was a win
trial.

**Session boundaries:** First trial of every session = `NaN`. Never use the
last trial of session N to compute WSLS for the first trial of session N+1.

### Multi-Well Sampling Detection

```
sampled_both_wells = True if the animal poked both L and R wells before
the current trial's odor_port_on_ts (during the pre-trial period OR after
the previous trial ended).

Computed from L_well_all_off_ts and R_well_all_off_ts by checking
timestamps against the current trial's odor_port_on_ts and the previous
trial's odor_port_on_ts.
```

---

### Response Entropy

This is **not** simple sliding-window binary entropy. It measures the entropy
of choice *patterns* (sequences).

```
1. Binary-encode choices: L=0, R=1
2. Group into non-overlapping windows of `len` trials (default len=4)
3. Convert each window to a decimal index: [L,R,R,L] → 0110₂ → 6
4. Compute Shannon entropy: H = −Σ p_i × log₂(p_i)
5. Apply finite-sample correction:
       H += (2^len − 1) / (1.3863 × N)
   where N = number of trials (original sequence length, before windowing)
   Note: this is NOT the number of complete windows. Source: Matlab
   `CompEntropyOnBinSeq.m` line `(k-1)/(1.3863*length(x))` where `x`
   is the full binary sequence.
```

With `len=4`: 16 possible patterns, max entropy = 4 bits.
High entropy = animal is unpredictable (good strategy).
Low entropy = animal has a stereotyped pattern.

---

### Trial Binning

**By trial number:**
```
bin = floor((trial_number_in_session − 1) / bin_size) + 1
```
Trials 1–20 → bin 1, 21–40 → bin 2, etc. No overlap.

**By time:**
```
bin = floor((session_elapsed_time_seconds − 1) / bin_seconds) + 1
```

---

### ITI Regression

The x-axis is `log10(bin_center_ms / 1000)` — i.e., `log10(seconds)`.
The regression is fit on this log scale. Each experiment's catalog specifies
bin edges, polynomial order, minimum trials per bin, and maximum ITI for
inclusion.

---

## Variable Naming Conventions (from Matlab)

| Pattern    | Meaning                              |
|------------|--------------------------------------|
| `*_ts`     | Timestamp in **milliseconds**        |
| `*_flg`    | Boolean flag (`0`/`1`) or `NaN`      |
| `*_indx`   | Integer index                        |
| `*_id`     | Identifier (string)                  |

---

## Sample Data

These rows illustrate the exact format at each pipeline stage.

### Raw CSV (as it appears on disk)

Column names have a leading space. String values have a leading space. Timestamps in milliseconds.

```
 rewarded_well, well_id, error_flg, trial_start_ts, odor_port_on_ts, tone_on_ts, odor_port_off_ts, well_on_ts, house_light_on_ts, L_reward_ts, R_reward_ts, L_well_all_off_ts, R_well_all_off_ts
 E, L, 0,10000,13000,13500,13700,14000,14500,14200,,,
 L, L, 0,20000,23000,23500,23700,24000,24500,24200,,,
 L, L, 0,30000,33000,33500,33700,34000,34500,34200,,,
 R, R, 0,40000,43000,43500,43700,44000,44500,,44200,,
 L, R, 1,50000,53000,53500,53700,54000,54500,,,,
 R, R, 0,60000,63000,63500,63700,64000,64500,,64200,,
```

Notes:
- Row 1 (`rewarded_well=E`): exploration trial — always kept for loading but **excluded** before any metric computation.
- `L_reward_ts` has a value when left well was rewarded; `R_reward_ts` has a value when right well was rewarded.
- Last row of every real file is blank (all NaN) — dropped on load.

---

### After `load_experiment()` — experiment-level DataFrame

Whitespace stripped, timestamps converted, E trials removed, derived fields added.
The `condition` column comes from the catalog by matching `session_date`.

| animal_id | session_id        | session_date | condition | trial_number | well_id | rewarded_well | error_flg | iti    | sampled_both_wells | react_time | response_time | session_elapsed_time |
|-----------|-------------------|--------------|-----------|--------------|---------|---------------|-----------|--------|--------------------|------------|---------------|----------------------|
| P3316     | P3316_2024-05-13  | 2024-05-13   | saline    | 1            | L       | L             | 0.0       | NaN    | 0.0                | 200.0      | 300.0         | 0.0                  |
| P3316     | P3316_2024-05-13  | 2024-05-13   | saline    | 2            | L       | L             | 0.0       | 9000.0 | 0.0                | 200.0      | 300.0         | 10.0                 |
| P3316     | P3316_2024-05-13  | 2024-05-13   | saline    | 3            | R       | R             | 0.0       | 9000.0 | 0.0                | 200.0      | 300.0         | 20.0                 |
| P3316     | P3316_2024-05-13  | 2024-05-13   | saline    | 4            | R       | L             | 1.0       | 9000.0 | 0.0                | 200.0      | 300.0         | 30.0                 |
| P3316     | P3316_2024-05-13  | 2024-05-13   | saline    | 5            | R       | R             | 0.0       | 9000.0 | 0.0                | 200.0      | 300.0         | 40.0                 |

Notes:
- `trial_number` is re-indexed from 1 after removing the E trial.
- `iti` for trial 1 is always `NaN` (no prior trial in this session).
- `iti` is in **milliseconds** (9000 ms = 9 s is typical).
- `session_elapsed_time` is in **seconds**, computed from `trial_start_ts`.

---

### After `add_wsls()` — with WSLS columns added

`win_stay` and `lose_switch` are `NaN` when not defined (first trial, or "wrong" outcome type for that trial).

| trial_number | well_id | error_flg | win_stay | lose_switch |
|--------------|---------|-----------|----------|-------------|
| 1            | L       | 0.0       | NaN      | NaN         |
| 2            | L       | 0.0       | 1.0      | NaN         |
| 3            | R       | 0.0       | 0.0      | NaN         |
| 4            | R       | 1.0       | 1.0      | NaN         |
| 5            | L       | 1.0       | NaN      | 1.0         |
| 6            | R       | 0.0       | NaN      | 1.0         |

Reading the table row by row:
- **Trial 1**: first trial of session → both NaN.
- **Trial 2** (L, win): previous was a win (t1, L) → `win_stay` defined; t1=L, t2=L → same → `win_stay=1`. `lose_switch=NaN`.
- **Trial 3** (R, win): previous was a win (t2, L) → `win_stay` defined; t2=L, t3=R → different → `win_stay=0`. `lose_switch=NaN`.
- **Trial 4** (R, loss): previous was a win (t3, R) → `win_stay` defined; t3=R, t4=R → same → `win_stay=1`. `lose_switch=NaN`.
- **Trial 5** (L, loss): previous was a loss (t4, R) → `lose_switch` defined; t4=R, t5=L → different (switched) → `lose_switch=1`. `win_stay=NaN`.
- **Trial 6** (R, win): previous was a loss (t5, L) → `lose_switch` defined; t5=L, t6=R → different (switched) → `lose_switch=1`. `win_stay=NaN`.
