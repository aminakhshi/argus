# Domain Knowledge — Matching Pennies Task (Gruber Lab)

> **AI-context layer.** The ARGUS skills read this when writing your analysis code — you don't open it directly. Human how-tos live in [`docs/guides/`](../../docs/guides/).

This file records the behavioral neuroscience context needed to interpret analysis
results correctly.  It is meant to be read by an AI assistant before generating
figures, statistics, or novel analyses.

---

## 1. The Matching Pennies Task

Rats perform a spatial version of the **matching pennies** game:

- Each trial, the rat enters either the **left (L) or right (R)** reward well.
- A computer opponent predicts the rat's choice and rewards the *opposite* well.
- The rat **wins** (gets sucrose reward) if it chooses the unpredicted well.
- The rat **loses** (no reward; house light signals error) if it chooses the predicted well.

**Optimal strategy**: be completely random (50/50 L/R, no predictable patterns).  A
sophisticated opponent will exploit any bias or pattern.

**Session structure**:
- First trial = "exploration" trial (`rewarded_well = E`).  Always rewarded regardless
  of choice.  **Exclude before any analysis.**
- Remaining trials = normal pennies trials.
- Sessions typically last 20–45 minutes and contain 60–200 trials.
- Data is recorded per-trial as CSV files (one file per session per animal).

---

## 2. Key Behavioral Metrics

### Win-Stay / Lose-Switch (WSLS)

The most important behavioral metrics in this task.

| Metric        | Definition | Interpretation |
|---------------|------------|----------------|
| `win_stay`    | Probability that animal repeats its choice after winning | Tracks whether the animal "chases" rewards |
| `lose_switch` | Probability that animal switches choice after losing | Tracks whether the animal responds to negative feedback |

**Chance level = 0.5** for both metrics (randomly choosing to stay or switch).

**Well-trained animals** typically show:
- `win_stay` ≈ 0.5–0.7 (some tendency to repeat successful choices)
- `lose_switch` ≈ 0.5–0.7 (appropriate response to losses)

**Critically**, high `lose_switch` is adaptive — it means the animal is sensitive to
outcomes and adjusts behavior.  Low `lose_switch` means the animal ignores negative
feedback ("rigid" strategy).

**NaN semantics**: `win_stay` is NaN for loss trials; `lose_switch` is NaN for win
trials.  When computing session means, use `nanmean` (or pandas `skipna=True`).

### Session Performance

`session_performance` = fraction of trials won (= 1 − mean error rate).

| Range     | Interpretation                |
|-----------|-------------------------------|
| < 0.55    | Near-chance; poorly trained   |
| 0.55–0.65 | Moderately trained            |
| 0.65–0.75 | Well-trained                  |
| > 0.75    | Highly trained / possible bias |

Performance above 0.75 often reflects a side bias being exploited by the static
opponent rather than true skill.

### Response Entropy

`session_entropy` = Shannon entropy of choice *patterns* (non-overlapping windows of
4 consecutive choices), in bits.

| Range   | Interpretation                     |
|---------|------------------------------------|
| ≥ 0.9   | Near-random; optimal strategy      |
| 0.7–0.9 | Somewhat predictable               |
| < 0.7   | Highly predictable; easy to exploit|

Maximum entropy = 4 bits (all 16 possible 4-choice patterns equally likely).
Entropy is computed with a Miller-Madow finite-sample correction.

### ITI Effect

The inter-trial interval (ITI) strongly modulates WSLS behavior:

- **Short ITI** (< 5 s): animal remembers the previous trial outcome → strong WSLS
  effect (high `lose_switch`, appropriate `win_stay`).
- **Long ITI** (> 10 s): animal "forgets" the previous outcome → WSLS reverts toward
  0.5 (chance level).

This is the **ITI-mediated effect**: the drug or manipulation may affect behavior
*through* changing ITI distributions, rather than directly altering decision-making.
The `iti_mediated_effect()` function separates these.

### Timing Metrics

| Metric          | Typical range  | Notes |
|-----------------|----------------|-------|
| `react_time`    | 100–500 ms     | Time from go-signal to leaving odor port. Outliers > 2 s = equipment issues. |
| `response_time` | 200–800 ms     | Time from leaving odor port to entering reward well. |
| `init_time`     | 500–3000 ms    | Time from trial start to entering odor port. Reflects motivation/arousal. |

---

## 3. Expected Value Ranges (Quick Reference)

Use these to sanity-check output.  Values outside these ranges should prompt
investigation before including in a paper.

| Metric                      | Expected range       | Flag if outside  |
|-----------------------------|----------------------|------------------|
| `win_stay` (trial mean)     | 0.4 – 0.75           | > 0.85 or < 0.3  |
| `lose_switch` (trial mean)  | 0.4 – 0.75           | > 0.85 or < 0.3  |
| `session_performance`       | 0.50 – 0.75          | > 0.80           |
| `session_entropy`           | 0.70 – 1.0 (bits/4)  | < 0.60           |
| `iti` (median, ms)          | 5000 – 15000 ms      | > 30000 ms       |
| `response_time`             | 200 – 800 ms         | > 2000 ms        |
| `react_time`                | 100 – 500 ms         | > 1000 ms        |

---

## 4. Drug Effects — Clonidine

Clonidine is an **alpha-2 adrenergic agonist** (reduces norepinephrine release).
Typical dose: 40 µg/kg IP.

**Expected behavioral effects**:
- **Reduces `lose_switch`**: animals are less sensitive to negative feedback → more
  "rigid" strategy (stay even after losing).
- **Reduces ITI-mediated forgetting**: clonidine may reduce how much ITI affects
  WSLS, possibly by suppressing noradrenergic modulation of working memory.
- **May increase `win_stay`** (if anything).
- Does **not** generally impair motor ability at typical doses (response time
  unchanged or slightly increased).

**Interpreting a clonidine result**:
1. If `lose_switch` is lower in clonidine vs. saline → expected drug effect.
2. Check ITI distribution first: if clonidine changes movement (longer ITIs), the
   WSLS change might be ITI-mediated rather than direct.
3. Use `iti_mediated_effect()` to separate the two components.

---

## 5. Common Analysis Questions and Approaches

| Question | Approach |
|----------|----------|
| Does drug X change win-stay or lose-switch? | Session-level WSLS means + paired t-test |
| How do metrics change over the course of a session? | Trial-binned means across conditions |
| Does ITI drive the behavioral effect? | `iti_mediated_effect()` |
| Is the ITI regression slope different between conditions? | `run_iti_analysis()` + AUC comparison |
| Do individual animals show consistent effects? | `plot_errorbar_comparison` with connecting lines |
| Did behavior change over the course of the experiment? | `plot_session_overview()` with timeline |

> For the ARGUS recipe that produces each of these, see `context/behavioral/ANALYSIS_MENU.md` (question → ARGUS recipe) and `FUNCTION_REGISTRY.md` (which function computes what).

---

## 6. Common Analysis Pitfalls

1. **Including E trials**: The exploration trial at the start of each session must be
   removed before computing WSLS, entropy, or any behavioral metric.  `load_experiment()`
   does this automatically.

2. **Cross-session WSLS**: Never use the last trial of session N to compute the
   win-stay or lose-switch for the first trial of session N+1.  `add_wsls()` enforces
   this by setting the first trial of each session to NaN.

3. **Hardcoding parameters**: Bin sizes, ITI ranges, WSLS variants, and minimum trial
   counts vary per experiment.  Always read from the catalog:
   `defaults = mp_catalog.get_analysis_defaults(catalog)`.

4. **Using `performance` or `choices` columns from raw CSV**: These are *cumulative*
   running totals, not per-trial values.  Use `error_flg` for per-trial performance.

5. **Averaging WSLS across all trials vs. within session first**: The correct
   aggregation order is trial → session → animal → condition (hierarchical averaging),
   matching the Matlab `makeDS` function.  `compute_trial_bin_means()` does this
   automatically.

6. **NaN handling in WSLS means**: `win_stay` and `lose_switch` are NaN on half the
   trials by design.  Use `nanmean` / `skipna=True`.  If a session has many NaN rows
   (e.g., many no-go trials), the effective N is smaller.

7. **ITI of 0**: Raw `iti = 0` usually means a computation failure (e.g., missing
   timestamp).  Values of 0 are unrealistic (impossible for a rat to respond
   instantaneously).  Treat as NaN for ITI regression.

8. **Confusing session_prob_win_stay with mean(win_stay)**: These differ.
   `session_prob_win_stay` = (number of wins where next trial stayed) / (total wins).
   `mean(win_stay)` = mean over trial-level 0/1 values (NaN excluded).  Both are valid
   but measure slightly different things.  The Matlab code reports
   `session_prob_win_stay`.
