# How to analyze fiber photometry **through ARGUS**

*Scientist quickstart for the ARGUS photometry surface. The companion
to [`HOW_TO_ANALYZE_VIA_ARGUS.md`](HOW_TO_ANALYZE_VIA_ARGUS.md) (behavioral). The
canonical worked notebook is [`notebooks/examples/photometry_mp_pilot_argus.py`](../../notebooks/examples/photometry_mp_pilot_argus.py).*

> **What "through ARGUS" means.** Signals are read with `Dataset.snippets` (the
> canonical session store), reduced/drawn/QC'd/split entirely through the ARGUS
> public surface — never `photometry_analysis.io.load_experiment` /
> `extract_epochs` / `get_signals`, and never a `trial_number` merge. The
> validated math still runs underneath (frozen `photometry_analysis` leaves);
> ARGUS is the seatbelt around it.

---

## The surface

| Step | ARGUS call | Wraps (frozen) |
|---|---|---|
| Extract signal windows | `ds.snippets(selection, streams=[...], grid=...)` | session-store reader (Phase 8) |
| Reduce to a mean ± SEM trace | `ds.aggregate_trace(batch, by=...)` | `epochs.group_mean` |
| Per-trial scalar metrics | `argus.summarize_epochs(batch)` | `epochs.epoch_summary` |
| PETH figure | `argus.plot_group_snippets(batch, ...)` | thin matplotlib over `aggregate_trace` |
| Quality report | `ds.quality_report(session_id)` | `photometry_analysis.quality.*` |
| Split/correlate by behaviour | `ds.event_trial_features(events, [...])` | typed `entity_relations` join (no `trial_number`) |
| Provenance | `ds.begin_run(...)` → `.finish()` | AnalysisRun (Phase 6) |

---

## 1. Open the dataset and register grids

```python
from argus import Dataset, plot_group_snippets, summarize_epochs, resolve_data_root
from argus.grids import register_default_grids

ds = Dataset(resolve_data_root())
register_default_grids(ds)          # idempotent; registers tone_photometry_100hz_v1
```

> **Current scope: 100 Hz, `[-5, 10]` s grids only (ADR-035).** The shipped default
> grids are native 100 Hz over a `[-5, 10]` s window — anchored to the one validated
> photometry pilot. An experiment recorded at a different sample rate, or whose catalog
> `peth_window` differs, has **no matching grid yet**: `ds.snippets(grid=...)` raises
> (it never silently rescales), and the notebook asserts the batch axis matches the
> catalog window. The baseline is derived from the batch's *actual* time axis plus the
> catalog `baseline_window`, so it stays correct on any registered grid. To onboard a
> non-100 Hz / non-`[-5,10]` experiment, register a grid matching its rate/window first
> (extend `register_default_grids`). Photometry is less battle-tested than the
> behavioral path — generalize deliberately.

Constants for the matching-pennies pilot (read the rest from the catalog):
`STREAM_DFF = "green_dff"`, `EVENT_TYPE = "cue"` (the catalog's `tone_on_s`),
`GRID_ID = "tone_photometry_100hz_v1"`, window `(-5, 10)` s, baseline `(-5, -1)` s.

## 2. Build the anchor Selection (typed IDs)

```python
ev = ds.table("events")
cue = ev[(ev["event_type"] == "cue") & (ev["animal_id"] == "P7763")]
sel = ds.selection_from_ids("event", cue["event_id"].to_numpy())
```

## 3. Quality first

```python
rep = ds.quality_report("P7763_S001")
print(rep["alignment_quality"]["quality"], rep["warnings"])
```

Run QC before analysis. A max alignment residual > 50 ms (surfaced as a warning)
smears event-locked signals; bleaching > 20 % flags a fading signal.

## 4. Extract snippets + the baseline pre-step

`aggregate_trace` / `summarize_epochs` are **baseline-free by spec** — apply the
per-epoch baseline yourself before reducing (mirrors the legacy
`extract_epochs(baseline=...)`):

```python
import dataclasses, numpy as np
batch = ds.snippets(sel, streams=["green_dff"], grid="tone_photometry_100hz_v1",
                    alignment_policy="allow_provisional")
data = batch.data.copy()
data -= np.nanmean(data[:, :, 0:400], axis=2, keepdims=True)   # 0:400 == [-5,-1] @100 Hz
batch = dataclasses.replace(batch, data=data)
```

## 5. PETH (mean ± SEM)

```python
fig = plot_group_snippets(batch, by="session", title="Tone-aligned PETH (P7763)")
```

`by="session"` gives SEM across the animal's sessions (use `by="animal"` for
cross-animal SEM, ≥2 animals). This reproduces the frozen B3 PETH.

## 6. Per-trial epoch metrics

```python
summary = summarize_epochs(batch)   # peak_amplitude / peak_latency / mean_in_window / auc per trial
```

These are per-entity scalars — feed them into `ds.aggregate(...)` for
animal-level rollups (this reproduces the frozen B4 epoch summary).

## 7. Split by behaviour (win-stay vs lose-shift)

The behavioral label is attached **by typed ID**, not a `trial_number` merge:

```python
feats = ds.event_trial_features(sel, ["win_stay"])     # event_id -> parent trial's win_stay
ws = dict(zip(feats["event_id"], feats["win_stay"]))
win_ids = np.array([e for e in sel.ids if ws.get(e) == True])
batch_win = ds.snippets(ds.selection_from_ids("event", win_ids), streams=["green_dff"],
                        grid="tone_photometry_100hz_v1", alignment_policy="allow_provisional")
tr_win = ds.aggregate_trace(batch_win, by="session")   # tr_win.data: time_s, mean, sem
```

Repeat for `== False` (lose-shift) and plot the two `tr.data` traces. See the
`peth_by_win_stay` cell in the worked notebook for the full figure.

## 8. Record provenance

```python
run = ds.begin_run("my_photometry_peth", parameters={"animal": "P7763", "stream": "green_dff"})
# ... analysis ...
run.finish(notes="Tone-aligned green_dff PETH.")
```

`begin_run` captures the git commit, working-tree status, and environment at run
time; `finish` writes the `analysis_runs` row, making the analysis traceable.

---

## Current limits (honest)

- **Single-session SEM:** `aggregate_trace`'s SEM is across the final group
  (sessions/animals). A single-session batch has SEM ≈ 0 — use an animal with
  ≥2 sessions (e.g. P7763) for a meaningful band.
- **Rich figures / stats stay in the leaf:** waterfalls (`plot_peth_with_waterfall`,
  `plot_waterfall_3d`) and the statistical tests (`test_event_vs_baseline`,
  `test_trial_types`) are not yet ARGUS-native. Call them on the
  legacy `EpochData` path if needed; the standard PETH / epoch-summary /
  split-by-WSLS pipeline above is fully ARGUS-native.
- **Grids must be registered** (`register_default_grids(ds)`) — a one-time
  idempotent setup; a future `build_dataset` step may fold this in.

## Reference

- Worked notebook: [`notebooks/examples/photometry_mp_pilot_argus.py`](../../notebooks/examples/photometry_mp_pilot_argus.py)
- API: [`context/photometry/FUNCTION_REGISTRY.md`](../../context/photometry/FUNCTION_REGISTRY.md)
- Boundary (what stays in the math leaf): [`docs/ARGUS_BOUNDARY.md`](../ARGUS_BOUNDARY.md)
- Parity anchors: B3 (PETH) + B4 (epoch summary) in `tests/regression_v035/`.
