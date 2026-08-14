# How to add a photometry experiment to ARGUS

A step-by-step walkthrough for bringing a **new fiber-photometry experiment**
into ARGUS, from raw `.doric` files to canonical, analyzable data — entirely
through the ARGUS path, no legacy extraction step.

> **The shape of it.** ARGUS reads your raw `.doric` directly. You author a
> small *catalog* (the recipe — what the channels mean, which animals, what
> varies), drop the raw data under `data/raw/<id>/`, and run one build command.
> ARGUS does the rest: it reads each `.doric` (wrapping the validated
> `photometry_analysis` reader), writes the canonical session store + tables,
> and records provenance. See [`DATA_MANAGEMENT.md`](DATA_MANAGEMENT.md) for how
> data lives in the repo.

> **Behavioral only (no photometry)?** Use the behavioral walkthrough instead —
> [`HOW_TO_ADD_A_BEHAVIORAL_EXPERIMENT.md`](HOW_TO_ADD_A_BEHAVIORAL_EXPERIMENT.md).
> It's the same flow without the `.doric` channels and sync.

---

## Prerequisites: the raw-data layout

Place one **folder per recording session** under your experiment's raw dir, each
containing that session's `.doric` and behavioral CSV:

```text
data/raw/<experiment_id>/
  P7763_2026_03_20_15_17_59_S01_Medium/
    P7763_2026_03_20_15_17_59_Photometry.doric
    P7763_2026_03_20_15_17_59_BEH.csv
  P7761_2026_03_21_19_49_56_S01_Long/
    ...
```

The **file stem** must start with the lab convention **`RatID_YYYY_MM_DD_HH_MM_SS_...`**
(e.g. the `P7763_2026_03_20_15_17_59` in `P7763_2026_03_20_15_17_59_Photometry.doric`).
ARGUS discovers sessions by recursively globbing the raw dir and parsing the
**file stem** of each `.doric`/`.csv` for the animal ID and date — not the folder
name. Keep the blessed one-folder-per-session layout above (it keeps things
tidy), but it's the *file* names that drive discovery. It reads the *names*, not
the heavy bytes, so this works even before the large `.doric` is synced.

> Heavy `.doric`/video are large and stay out of git (gitignored); only the
> light behavioral CSVs are committed. Where the heavy raw lives long-term is a
> config choice (`ARGUS_DATA_ROOT`) — see [`DATA_MANAGEMENT.md`](DATA_MANAGEMENT.md).

> **Not in this layout yet?** `/stage-data <source_path> <experiment_id>` will
> inspect a source folder read-only and copy it into the layout above (pairing
> each `.doric` with its session's `BEH.csv`, one folder per session). It
> recognizes the Doric NC500 layout; a different rig routes you to a maintainer
> for a channel map rather than guessing. (The photometry staging path is newer
> and less battle-tested than the behavioral one — eyeball the plan it shows you.)

---

## Step 0 — Inspect the raw data

Before authoring anything, see what your files actually contain:

```bash
python scripts/inspect_dataset.py data/raw/<experiment_id>
```

It's **read-only** and reports, per session:

- the `.doric` **analog channels** + **digital/sync lines** + sampling rate + duration,
- the **behavioral CSV columns** (with `*_ts` timestamp columns flagged as
  `sync.behavioral_event` candidates),

and ends with a **catalog-readiness checklist** — what ARGUS can infer for you
(animals, channels, digital lines) vs. what you must author (the biological and
experimental meaning). If your rig matches the Doric NC500 layout it names the
channels directly (`green`, `red_VS`, `red_DS`, `control`); if not, it prints
the raw HDF5 structure so you can build a custom channel map.

Keep the inspector output open — you fill the catalog from it.

---

## Step 1 — Author the catalog

Copy the template and fill it in:

```bash
cp catalogs/_photometry_template.yaml catalogs/<experiment_id>.yaml
```

The fields that matter most for photometry (fill from the inspector report):

```yaml
photometry:
  system: doric_nc500
  channels:                 # one entry per analog channel the inspector found
    green:
      indicator: GCaMP8m    # YOU supply: the biology
      measures: calcium
      region: VS
    red_VS:
      indicator: rDA3m
      measures: dopamine
      region: VS
    control:
      type: isosbestic
      wavelength_nm: 425
  sync:
    digital_channel: DIO02       # which digital line carries the behavioral TTL
    behavioral_event: tone_on_ts # which CSV `*_ts` column the TTL aligns to
    gap_threshold_s: null        # null = auto-detect

data:
  source_path: "data/raw/<experiment_id>"   # the raw dir from Step 0

analysis:
  preprocessing: { method: isosbestic_dff, lowpass_cutoff_hz: 2.0, isosbestic_method: irls, normalization: dff }
  default_channel: green
  default_event: tone_on_s
  peth_window: [-5, 10]
  baseline_window: [-5, -1]
```

Also set the recipe-level fields the template marks with `<PLACEHOLDER>`: `id`,
`year`, `animals`, `groups`, and `conditions` (what varies across sessions).
See [`catalogs/photometry_mp_pilot.yaml`](../../catalogs/photometry_mp_pilot.yaml)
for a complete, working example.

Validate the catalog — use the same gate the `/onboard` skill and the catalog-format
rule use. It checks the photometry contract **plus** ARGUS's data-contract rules (`id`
must match the filename stem, ISO dates, etc.) that the bare leaf loader skips, and
prints a friendly summary or a numbered list of problems with no traceback:

```bash
python scripts/validate_catalog.py catalogs/<experiment_id>.yaml
```

---

## Step 2 — Build the dataset

```bash
python scripts/build_dataset.py
```

This sequences the canonical ingest for **all** catalogs (yours included): it
reads each `.doric`, writes the canonical session store
(`data/session_store/{animal}/{session}.h5`), builds the canonical tables and
the trials view, records one provenance row per step, and self-validates.
`ingest_photometry` wraps the validated `photometry_analysis.io.doric.load_doric`
reader — the photometry math is unchanged; ARGUS only adds canonical structure +
provenance.

> No separate extraction step. The old `scripts/_legacy/setup_photometry_data.py`
> (→ `data/photometry_sessions/`) is a legacy parity anchor, **not** part of
> this path — don't use it for a new experiment.

If a `.doric` referenced by a discovered session is missing, fix the path or the
file stem and re-run; the build self-validates and reports what it couldn't
ingest.

---

## Step 3 — Analyze through ARGUS

Open the dataset, confirm it's consistent, and see your canonical streams:

```python
from argus import Dataset, validate_canonical_tables, resolve_data_root

root = resolve_data_root()                  # honors ARGUS_DATA_ROOT / .env (default <repo>/data)
print(validate_canonical_tables(root).ok)   # cross-table invariants -> True

ds = Dataset(root)
print(ds.table("sessions"))                 # your sessions are now canonical
print([s for s in ds.table("streams")["stream_id"] if s.endswith("_green_dff")][:3])
```

Event-aligned snippets come through
`ds.snippets(selection, streams=["green_dff"], grid=...)`: build an event
selection (`ds.selection_from_ids("event", cue_event_ids)`), then pull the dF/F
stream(s) on a registered time grid. For a complete worked example today, see
the B3 path in
[`tests/regression_v035/test_argus_parity.py`](../../tests/regression_v035/test_argus_parity.py)
(events table → `selection_from_ids` → `ds.snippets(...)`). The behavioral
analog — a full worked ARGUS notebook — is
[`notebooks/examples/clonidine_pilot_argus.py`](../../notebooks/examples/clonidine_pilot_argus.py).

> **The photometry analysis surface is shipped.** Ingest, `ds.snippets`, and
> the turnkey reducers (`aggregate_trace`, `summarize_epochs`,
> `plot_group_snippets`) all run through ARGUS, with a scientist photometry
> notebook (`notebooks/examples/photometry_mp_pilot_argus.py`) and the `/analyze` skill.
> For the full analysis walkthrough — QC, PETH, epoch metrics, and PETH split by
> win-stay, all through `Dataset` — see
> [`HOW_TO_ANALYZE_PHOTOMETRY_VIA_ARGUS.md`](HOW_TO_ANALYZE_PHOTOMETRY_VIA_ARGUS.md).

---

## Current limitations (honest)

- **Per-session condition labels for photometry.** Discovery currently leaves
  `condition` NULL for photometry sessions (you split by condition in analysis).
  Auto-assigning condition from the folder suffix (e.g. `_Medium`/`_Long`) is a
  planned accuracy improvement; for now, declare conditions in the catalog and
  filter downstream.
- **Same-rig assumption.** Step 0's clean channel naming assumes the Doric NC500
  layout. A different acquisition system prints the raw HDF5 tree instead — that
  case needs a custom channel map (and possibly a new reader); bring the
  inspector output to a maintainer.
- **Heavy raw + sharing.** A from-scratch build needs each session's `.doric`
  present locally (or under `ARGUS_DATA_ROOT`). The long-term shared-store
  decision is pending (see [`DATA_MANAGEMENT.md`](DATA_MANAGEMENT.md)).

---

## The one-screen version

```bash
# 0. look at the data
python scripts/inspect_dataset.py data/raw/<experiment_id>
# 1. author the recipe
cp catalogs/_photometry_template.yaml catalogs/<experiment_id>.yaml   # then edit
# 2. build (ARGUS reads the .doric directly)
python scripts/build_dataset.py
# 3. analyze
python -c "from argus import validate_canonical_tables, resolve_data_root; print(validate_canonical_tables(resolve_data_root()).ok)"
```
