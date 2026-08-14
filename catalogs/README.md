# `catalogs/` — how to describe an experiment to ARGUS

A **catalog** is one YAML file per experiment that tells ARGUS what your data *means*:
which animals, which conditions, which sessions, and the analysis defaults. It is the
**one artifact you (or the AI) must author** to onboard an experiment. Everything else —
the canonical tables, the trials view, the photometry store — is *built from* the catalog
plus your raw files.

This file is the authoring guide. It is the canonical "how to write a catalog" reference;
the per-field comments live inside the two templates, and the column meanings / formulas
live in `context/*/DATA_DICTIONARY.md` (never in the catalog).

---

## The fastest path: let the AI write it

You don't have to edit YAML by hand. In Claude Code:

```
/onboard <experiment_id>
```

The assistant interviews you (name, animals, conditions, dates, …), writes a correct
catalog from the template, validates it, and tells you the next steps. The rest of this
doc is for understanding what it produced — or for authoring one yourself.

---

## What's in this folder

| Path | What it is |
|---|---|
| `_template.yaml` | **Behavioral** experiment template. Copy it; the `_` prefix means "template, don't ingest me." |
| `_photometry_template.yaml` | **Photometry** experiment template (behavioral fields **plus** a `photometry:` section). |
| `clonidine_pilot.yaml` | A complete, working **behavioral** example. |
| `photometry_mp_pilot.yaml` | A complete, working **photometry** example. |
| `task_schemas/` | Event-role schemas, one per task (e.g. `matching_pennies.yaml`). The catalog *names* a task; the schema defines its events. See "New task" below. |

**Naming rule:** the file is `<experiment_id>.yaml` and its `id:` field must match the
filename stem exactly (e.g. `muscimol_dms.yaml` → `id: muscimol_dms`). The validator
enforces this — it's how an experiment stays addressable by id.

---

## Author one by hand (4 steps)

1. **Copy the right template** into `catalogs/<experiment_id>.yaml`:
   ```bash
   cp catalogs/_template.yaml catalogs/<experiment_id>.yaml              # behavioral
   cp catalogs/_photometry_template.yaml catalogs/<experiment_id>.yaml   # photometry
   ```
   (Photometry? Inspect your raw files first: `python scripts/inspect_dataset.py data/raw/<experiment_id>`.)

2. **Fill in every `<PLACEHOLDER>`.** The template comments explain each field. A scientist
   who ran the experiment can do this in 15–30 minutes without knowing Python.

3. **Validate** — the single authoring gate (the `/onboard` skill runs this for you):
   ```bash
   python scripts/validate_catalog.py catalogs/<experiment_id>.yaml
   ```
   It prints a friendly summary on success, or a numbered list of problems with no
   traceback. Fix and re-run until it's clean. **Always validate before building.**

4. **Build the canonical layer** from the catalog + raw files:
   ```bash
   python scripts/build_dataset.py
   ```
   This also bakes the standard behavioral features (win_stay + lose_switch + the
   session metrics), so the standard analysis works immediately. Re-run it after
   *any* catalog change. Then `/notebook <experiment_id>` and ask away.

   *(Optional)* For the per-animal ITI-mediation analysis, also run
   `python scripts/bake_features.py --catalog catalogs/<experiment_id>.yaml`.

---

## Field reference

The catalog holds **what varies per experiment**. Column names, the ITI/WSLS/entropy
formulas, and signal definitions live in `context/*/DATA_DICTIONARY.md` — **never** put a
column mapping or a formula in the catalog.

### Required (the build fails without these)

| Key | Both / Behavioral / Photometry | Notes |
|---|---|---|
| `id` | both | Must equal the filename stem. |
| `groups` | both | At least one group; use a single `all:` group for within-subject designs. List every animal. |
| `conditions.values` | both | **At least one condition.** Each session is assigned a condition from here. Date-driven experiments list `dates:` per condition; others (e.g. hallway length) can omit dates and let sessions be discovered from files. Omitting `conditions` entirely is the most common authoring mistake — the validator now rejects it instead of letting the build crash. |
| `data` | both | `data.path` (behavioral) or `data.source_path` (photometry) → `data/raw/<experiment_id>`. Resolves under `ARGUS_DATA_ROOT` (see `docs/guides/DATA_MANAGEMENT.md`), not literally under the repo. |
| `analysis` | behavioral | Analysis defaults (bins, WSLS variant, ITI params). |
| `photometry.channels` + `photometry.sync` | photometry | Channel → `{indicator, measures, region}` or `{type: isosbestic}`; sync → `{digital_channel, behavioral_event, gap_threshold_s}`. |

### Recommended (used for display / provenance; the AI reads them for context)

`name`, `year`, `pi`, `description`, `research_question`, `intervention_type`,
`brain_region`, `species`, `sex`, `task`, `session_timeline`, `notes`.

### Controlled vocabularies (must match exactly — a typo is silently wrong)

- `wsls_variant`: `all` | `NoMultWellResp` | `BasedOnOutOfTrialResp`
- `sex`: `male` | `female` | `mixed`
- `design.type`: `within_subject` | `between_subject` | `mixed` *(documentary — not consumed by the pipeline; it just helps the AI reason about your stats)*
- `preprocessing.method` (photometry): `isosbestic_dff` | `moving_avg_zscore` | `detrend_isosbestic_dff` | `identity`

Dates are always ISO `YYYY-MM-DD`.

---

## Two pitfalls worth knowing

- **A new task needs a schema.** The templates set `task: matching_pennies`. If your
  experiment uses a *different* task, the build stops with "create
  `catalogs/task_schemas/<task_id>.yaml`" — authoring an event-role schema needs domain
  knowledge of the task's events. Bring a new task to a maintainer rather than guessing.
- **Photometry has no separate extraction step.** ARGUS reads each `.doric` directly during
  `build_dataset.py`. The `data.sessions_path` field and `scripts/setup_photometry_data.py`
  are legacy parity anchors — not part of onboarding a new experiment.

---

## Where to go next

- Full behavioral onboarding walkthrough: `docs/guides/HOW_TO_ADD_A_BEHAVIORAL_EXPERIMENT.md`
- Full photometry onboarding walkthrough: `docs/guides/HOW_TO_ADD_A_PHOTOMETRY_EXPERIMENT.md`
- How raw files live / what's committed vs. kept in the lab store: `docs/guides/DATA_MANAGEMENT.md`
- What each catalog field means in detail: the comments in `_template.yaml` / `_photometry_template.yaml`
- Column meanings & formulas (not in the catalog): `context/behavioral/DATA_DICTIONARY.md`, `context/photometry/DATA_DICTIONARY.md`
