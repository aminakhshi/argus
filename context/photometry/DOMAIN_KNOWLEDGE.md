# Domain Knowledge — Fiber Photometry in Matching Pennies

> **AI-context layer.** The ARGUS skills read this when writing your analysis code — you don't open it directly. Human how-tos live in [`docs/guides/`](../../docs/guides/).

## What Fiber Photometry Measures

Fiber photometry records population-level fluorescence from genetically encoded sensors through an implanted optical fiber. It measures **bulk activity** in a brain region — not single neurons.

**Channels in this system:**
- **GCaMP (green):** Calcium indicator. Reflects aggregate neural population activity. Slow dynamics (~1-3s rise, ~2-5s decay). Signals are always positive (fluorescence increase = more activity).
- **rDA / dLight (red_VS, red_DS):** Dopamine sensor. Reflects extracellular dopamine concentration. Faster dynamics (~0.5-2s). Dopamine signals can be transient (phasic bursts) or sustained (tonic changes).
- **Isosbestic control (425 nm):** Excites the fluorophore at its isosbestic point where fluorescence does not depend on analyte binding. Captures motion artifacts and photobleaching without neural signal. Used for correction.

## Expected Signal Shapes

### Dopamine (reward-related)
- **Win trial:** Positive transient peak at reward delivery (~0.5-2s duration). Peak amplitude typically 1-3 z-scored dF/F units.
- **Loss trial:** Possible dip below baseline at expected reward time, or no response. The win-loss difference is the key signal.
- **Cue response:** Smaller positive deflection at trial onset (tone) reflecting reward expectation.

### Calcium (population activity)
- **Slower dynamics** than dopamine. Broader peaks (~2-5s).
- **Sustained elevation** possible during task engagement.
- Less trial-type specificity expected compared to dopamine.

## Effect Sizes

After `isosbestic_dff` preprocessing (z-scored dF/F):
- **Robust effect:** peak > 2 z-units, p < 0.001
- **Moderate effect:** peak 0.5–2 z-units, p < 0.05
- **Weak/absent:** peak < 0.5 z-units

With `identity` (raw signals): effects are in raw fluorescence units (~0.001–0.01) and may not be visually apparent without preprocessing.

## Common Pitfalls

1. **Photobleaching:** Exponential decay of fluorescence over session. First 5-10 minutes show steepest decline. The `isosbestic_dff` method handles this through the control channel. Check with `ds.quality_report(session_id)` — bleaching >20% warrants attention.

2. **Motion artifacts:** Sharp transients in both signal and control channels simultaneously. IRLS isosbestic correction handles this better than OLS because it downweights large shared deflections.

3. **Saturated fibers:** Signal clipped at max/min detector range. Check `saturation_frac` in quality report. Saturated data cannot be corrected.

4. **Isosbestic overcorrection:** If the control channel contains residual neural signal (imperfect isosbestic wavelength), correction can remove real signal. Compare `isosbestic_dff` vs `moving_avg_zscore` to check.

5. **Alignment errors:** If TTL sync quality is poor (>50 ms residual), event-locked analyses will be temporally smeared. Always check `alignment_quality` in the quality report.

6. **Session length effects:** Longer sessions (>30 min) have more bleaching and potential drift. Quality warnings appear automatically for severe cases.

## Interpreting PETH Figures

A peri-event time histogram (PETH) shows the average signal aligned to an event (e.g., tone onset, reward delivery):

- **Peak at t=0:** Signal increases at the event. For reward-aligned data, this indicates a phasic dopamine response to reward.
- **Peak before t=0:** Anticipatory signal. For tone-aligned data, a pre-tone peak suggests the previous trial's reward response (if ITI was short).
- **Sustained elevation (t=0 to t=3s):** Prolonged response, common for calcium signals.
- **Dip below baseline:** Negative prediction error (expected reward not received) or inhibition.
- **No response (flat):** Channel does not encode this event, or preprocessing removed the signal.

**Comparing win vs loss:** The key comparison. Wins should show larger positive peaks than losses for dopamine in reward-related regions. The difference reflects reward prediction error encoding.

## Multi-Region Interpretation

- **Correlated VS and DS dopamine:** Both regions receive dopamine from overlapping midbrain sources. High trial-by-trial correlation (r > 0.5) suggests shared input.
- **Dissociated VS and DS:** Different response patterns suggest region-specific computations. VS is more associated with reward prediction error; DS with action selection and vigor.
- **Cross-correlation lag:** A consistent lag between regions may indicate directional information flow.

## Integration with Behavioral Metrics

Photometry epoch metrics (peak amplitude, AUC, mean) can be correlated with trial-level behavioral metrics from `mp_analysis`:

- **Peak amplitude vs win_stay:** Does dopamine signal predict whether the animal repeats its choice?
- **Peak amplitude vs ITI:** Does prior ITI (memory decay) affect the neural response?
- **AUC vs response_time:** Does signal magnitude relate to response speed?
- **Split by entropy:** Do animals with more random strategies show different neural signatures?

Attach behavioral metrics to photometry events **by typed ID** with `ds.event_trial_features(events, [...])`, then split the PETH by that variable (per-group `ds.snippets` → `aggregate_trace`).
