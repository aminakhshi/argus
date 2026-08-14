# How to add a behavioral experiment to ARGUS

A step-by-step walkthrough for bringing a **new behavioral matching-pennies
experiment** into ARGUS, from raw session CSVs to canonical, analyzable data —
entirely through the ARGUS path.

> **The shape of it.** You author a small *catalog* (the recipe — which animals,
> which conditions, which session dates), drop your raw session folders under
> `data/raw/<id>/`, and run one build command. ARGUS does the rest: it reads each
> behavioral CSV, builds the canonical tables and the trials view, and records
> provenance. See [`DATA_MANAGEMENT.md`](DATA_MANAGEMENT.md) for how data lives in
> the repo.

> **Has photometry?** Use the photometry walkthrough instead —
> [`HOW_TO_ADD_A_PHOTOMETRY_EXPERIMENT.md`](HOW_TO_ADD_A_PHOTOMETRY_EXPERIMENT.md).
> It covers the same flow plus the `.doric` channels and sync. (The line that
> decides which path you're on is the catalog's `photometry:` section: present →
> photometry, absent → behavioral.)

---

## Prerequisites: the raw-data layout

Place one **folder per recording session** under your experiment's raw dir, each
containing that session's behavioral CSV:

```text
data/raw/<experiment_id>/
  P3316_2024_05_13_13_55_04_S01_Baseline/
    P3316_2024_05_13_13_55_04_BEH.csv
  P3316_2024_05_16_15_49_02_S01_Clonidine/
    P3316_2024_05_16_15_49_02_BEH.csv
  ...
```

The **CSV file stem** must start with the lab convention
**`RatID_YYYY_MM_DD_HH_MM_SS_...`** (e.g. the `P3316_2024_05_13_13_55_04` in
`P3316_2024_05_13_13_55_04_BEH.csv`). ARGUS discovers sessions by recursively
globbing the raw dir and parsing the **file stem** of each CSV for the animal ID
and session date — not the folder name. Keep the blessed one-folder-per-session
layout above (it keeps things tidy), but it's the *file* names that drive
discovery. The trailing label (`_Baseline`, `_Clonidine`, …) is for your eyes;
**ARGUS assigns the condition from the session's date**, not the label (see Step 1).

> Behavioral CSVs are small and *are* the science, so they're committed to git
> (unlike heavy photometry `.doric`/video, which stay out). The original `.mat`
> next to each CSV, if present, is ignored — ARGUS reads the CSV.

### Not in this layout yet? Stage it with `/stage-data`

Real and legacy data rarely arrive in the exact layout above — it may be grouped
by date, named without the `_BEH` suffix, carry redundant `.mat` siblings, or sit
on a USB drive or your Desktop. **`/stage-data <source_path> <experiment_id>`** is
the front door that bridges that gap:

- It **inspects your source folder read-only**, classifies it, and shows a plan
  (which file maps to which destination, what's dropped) — writing **nothing**
  until you confirm.
- On confirmation it **copies (never moves)** the files into
  `data/raw/<experiment_id>/` in the layout above — one folder per session,
  `<stem>_BEH.csv` inside — and drops redundant `.mat`/`.json` re-encodings.
- It **refuses** if the format/task is wrong (and says what a maintainer would
  need to do — a column map, a new task schema) or if `data/raw/<experiment_id>/`
  already exists (no silent overwrite).
- It stages **faithfully** — *every* parseable session, including empty or
  partial ones. It does **not** silently skip "bad" sessions: that curation is
  the canonical layer's job (next steps), where it's recorded and reversible.

If your data is *already* in the layout above, skip this and just drop it into
`data/raw/<experiment_id>/`.

---

## Step 0 — (Optional) Inspect the raw data

Behavioral onboarding usually doesn't need an inspection step — you already know
your CSVs. But if you want to confirm ARGUS parses your CSV file names and see which
animals and sessions it discovers before authoring anything:

```bash
python scripts/inspect_dataset.py data/raw/<experiment_id>
```

It's **read-only**. Per session it prints the behavioral CSV's columns and row
count, and ends with the animals and session count it discovered from the folder
names. (The "you must author" checklist it prints is photometry-flavored —
ignore the channel/sync lines; for behavioral you only author conditions and
groups, covered next.)

---

## Step 1 — Author the catalog

Copy the **behavioral** template and fill it in:

```bash
cp catalogs/_template.yaml catalogs/<experiment_id>.yaml
```

The fastest path is `/onboard <experiment_id>` in Claude Code — the assistant
interviews you and writes a correct catalog. To author by hand, the fields that
matter most:

```yaml
id: <experiment_id>            # must equal the filename stem

groups:                        # how animals group for analysis
  all:                         # within-subject? one group named `all`
    description: "All animals"
    animals: [P3316, P3317, P3318]

conditions:                    # what varies across sessions — this is the core of it
  what_varies: "Drug treatment administered on each session day."
  values:
    clon:
      description: "Clonidine injection day"
      dates: ["2024-05-16", "2024-05-19"]   # sessions on these dates → condition `clon`
    none:
      description: "No drug (baseline / washout)"
      dates: ["2024-05-13", "2024-05-14", "2024-05-17", "2024-05-20"]
  # Sessions on dates not listed under ANY condition are excluded from analysis.

data:
  path: "data/raw/<experiment_id>"   # the raw dir above
  format: csv

analysis:                      # sensible starting points; tune in the notebook later
  min_trials_per_session: 80
  wsls_variant: NoMultWellResp # all | NoMultWellResp | BasedOnOutOfTrialResp
  # ... trial/time bins and ITI regression params — see the template comments
```

The single most common mistake is **omitting `conditions`** — every session is
assigned a condition from `conditions.values`, so the build needs at least one.
Also set the recipe-level fields the template marks with `<PLACEHOLDER>`: `name`,
`year`, `pi`, `description`, `research_question`. See
[`catalogs/clonidine_pilot.yaml`](../../catalogs/clonidine_pilot.yaml) for a
complete, working behavioral example, and [`catalogs/README.md`](../../catalogs/README.md)
for the full field reference.

Validate the catalog before building — the same gate `/onboard` and the
catalog-format rule use. It checks ARGUS's data-contract rules (`id` must match the
filename stem, ISO dates, at least one condition, …) and prints a friendly summary
or a numbered list of problems with no traceback:

```bash
python scripts/validate_catalog.py catalogs/<experiment_id>.yaml
```

---

## Step 2 — Build the dataset

```bash
python scripts/build_dataset.py
```

This sequences the canonical ingest for **all** catalogs (yours included): it
reads each behavioral CSV, builds the canonical tables, **bakes the standard
behavioral features** (`win_stay` + `lose_switch` + the session-level metrics
`session_performance` / `session_entropy` / `session_prob_*`, variant from your
`analysis.wsls_variant`), materializes the trials view, records one provenance
row per step, and self-validates. After this, the standard analysis works
directly — `ds.aggregate(metric="lose_switch")` and `ds.features(...)` resolve
with no extra step. Re-run it after *any* catalog change — until you do, the
analysis commands have nothing new to read.

If a session can't be ingested (e.g. a CSV file stem that doesn't parse, or a CSV
that fails schema validation), the build reports exactly which one and why — fix
it and re-run.

---

## Step 2b (optional) — Materialize the per-animal ITI-mediation features

Only if you'll look at the **ITI-mediation** analysis (per-animal AUC, the
mediation decomposition, AUC percent-change between conditions):

```bash
python scripts/bake_features.py --catalog catalogs/<experiment_id>.yaml
```

This is a separate, provenanced analysis run because the `subject_iti_*` family
is a per-experiment modeled output (it needs your `conditions` and
`analysis.iti` parameters), not a universal feature. The standard behavioral
figures (trial-binned WSLS, the drug-effect comparison, the ITI 4-panel) need
**only** Step 2, so skip this unless you want the durable per-animal mediation
table. (Re-run it after Step 2 whenever you rebuild.)

---

## Step 3 — Analyze through ARGUS

Make your own working notebook, open it in Marimo, and ask away:

```bash
# in Claude Code
/notebook <experiment_id>
# in a second terminal
marimo edit notebooks/<experiment_id>_argus.py --watch
```

Then ask in plain language ("show me how win-stay compares between conditions
across trials") or run `/analyze <experiment_id>`. For the full analysis
walkthrough — the trials view, selections, aggregation across the
trial→session→animal hierarchy, ITI regression, and the audit/provenance surface
you get for free — see
[`HOW_TO_ANALYZE_VIA_ARGUS.md`](HOW_TO_ANALYZE_VIA_ARGUS.md).

---

## A few behavioral-specific things worth knowing

- **Conditions are date-driven.** ARGUS labels each session by matching its date
  against `conditions.values[*].dates`. The folder's trailing label is ignored.
  A session whose date is under no condition is excluded — that's how you keep
  remote-monitoring or off-protocol days out of the analysis.
- **Exclusions are reversible, with a reason.** Drop a test animal or a bad
  session in the catalog's `exclusions:` block (with a `reason:`), not by deleting
  files. The reason helps the AI judge whether the exclusion still applies if you
  change parameters later.
- **Same-day sessions.** If an animal has two recordings on one date, ARGUS treats
  them as separate sessions by default. If they're really one session that was
  paused/resumed (e.g. a hardware reset), declare a `merge` override in the
  catalog's `sessions:` block — see the template and `clonidine_pilot.yaml` for
  the shape.
- **Degenerate sessions are auto-rejected, not crash-the-build.** A recording
  that's empty, missing the columns the ingest needs, or has a non-monotonic
  clock (two clock segments saved into one file) cannot be canonicalized — the
  build **rejects** it with a clear warning and builds no trials for it, instead
  of crashing or needing a manual quarantine. The raw file stays in
  `data/raw/`; document it in the catalog's `exclusions` if you want the
  exclusion spelled out for readers. (This is a true rejection — the data can't
  be canonicalized — distinct from a reversible flag-policy exclusion.)
- **Never hardcode parameters in analysis.** Trial minimums, bin sizes, the WSLS
  variant, ITI regression settings — all live in the catalog's `analysis:`
  section and are read from there. Change them in the catalog, not in notebook
  cells.
- **A new task needs a schema.** The template sets `task: matching_pennies`. If
  your experiment uses a different task, the build will ask for
  `catalogs/task_schemas/<task_id>.yaml` — authoring an event-role schema needs
  domain knowledge of the task's events; bring it to a maintainer rather than
  guessing.

---

## The one-screen version

```bash
# 0. get raw data into data/raw/<id>/ in the canonical layout:
#    /stage-data <source_path> <experiment_id>   (skip if it's already in the layout)
#    (optional) confirm ARGUS parses it: python scripts/inspect_dataset.py data/raw/<experiment_id>
# 1. author the recipe (or use /onboard <experiment_id>)
cp catalogs/_template.yaml catalogs/<experiment_id>.yaml   # then edit conditions + groups
python scripts/validate_catalog.py catalogs/<experiment_id>.yaml
# 2. build  (bakes win_stay + lose_switch + session features)
python scripts/build_dataset.py
# 2b. (optional) materialize per-animal ITI-mediation features
python scripts/bake_features.py --catalog catalogs/<experiment_id>.yaml
# 3. analyze
#   /notebook <experiment_id>   then   marimo edit notebooks/<experiment_id>_argus.py --watch
```
