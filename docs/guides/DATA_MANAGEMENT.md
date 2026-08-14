# ARGUS Data Management

How data lives in the ARGUS repository, and how to add a new dataset without
hurting the system's health. This is the human-readable contract behind the
`.gitignore` data section and `scripts/build_dataset.py`.

> **Anchored to the spec.** `ARGUS_Design_v0.35_MD/DATA_ARCHITECTURE_v0.35.md`
> defines the layer model (Raw → Session store → Canonical tables → Views →
> Outputs), states that **views are disposable** and rebuilt (principle #9),
> and that **raw files are immutable, content-hashed records** (`raw_files`).
> This doc is the operational policy on top of that model.

---

## The three classes of data

| Class | Examples | In git? | How it's produced |
|---|---|---|---|
| **Authored inputs** | `catalogs/*.yaml`, `catalogs/task_schemas/*.yaml`, behavioral `*.csv`, arena/metadata `*.json` | ✅ **tracked** | written by a scientist |
| **Heavy raw acquisition** | photometry `*.doric`, video `*.mp4`/`*.avi`, raw `*.mat` | ❌ **ignored by default** | recorded by the rig; lives in the lab data store |
| **Derived layer** | `data/tables/`, `data/views/`, `data/session_store/`, `data/dataset_manifest.json`, `data/results/`, `data/artifacts/` | ❌ **never committed** | rebuilt by `scripts/build_dataset.py` |

**Why this split:** the authored inputs are small and *are* the science; the
derived layer is reproducible from them, so committing it would only invite
drift (a stale table git can't detect) and bloat; heavy raw is too large for
git and would bloat history irreversibly.

The `.gitignore` enforces this **default-deny for heavy binaries**: `*.doric`,
`*.mp4`, `*.avi`, … can only enter git via an explicit `git add -f`. That
friction is intentional — it makes you stop and ask "should this GB go into
history forever?" (Answer: almost always no.)

---

## Rebuilding the dataset

The derived layer is never committed, so on a fresh checkout (or in CI) you
rebuild it:

```bash
python scripts/build_dataset.py          # all catalogs, clean rebuild
```

This sequences the canonical ingest in spec order
(`ingest_catalog → compile_task_schemas → ingest_raw_files → [photometry:
clock/streams/photometry/conditioning] → annotations/events/relations/flags →
rebuild_view('trials') → bake win_stay → rebuild_view('trials')`), records one
`ingest_runs` row per step, and self-validates. Feature computation precedes
the materialized view per the spec pipeline (`DATA_ARCHITECTURE_v0.35.md`
lines 52-62), so the trials view carries the catalog's standard behavioral
feature (`win_stay`, variant from `analysis.wsls_variant`). The trials view
**rebuilds deterministically** from the canonical tables (the Stage-A
acceptance gate, `MIGRATION_PLAN_v0.35.md`).

`build_dataset` **does** build the canonical `session_store/` from raw `.doric`
— the `ingest_photometry` step opens each `.doric` (wrapping
`photometry_analysis.io.doric.load_doric`) and writes
`session_store/{animal}/{session}.h5`. A photometry build therefore needs the
heavy raw present. The legacy `scripts/_legacy/setup_photometry_data.py` →
`data/photometry_sessions/` extraction is a *separate* old workflow kept only as
a frozen B3/B4 parity anchor; ARGUS ingest currently still reads those legacy
extracts for session *discovery* (DEFERRED #31/#32, being closed), not for
signal data.

---

## Where the data lives — `ARGUS_DATA_ROOT` (ADR-042)

The dataset root is **not hardcoded to the repo**. It is resolved with this
precedence:

1. an **explicit** root passed in code (`Dataset(root)`, `build_dataset(root=…)`) — wins;
2. the **`ARGUS_DATA_ROOT`** environment variable (a transient shell override);
3. a project **`.env`** file (`ARGUS_DATA_ROOT=…`) — the *fixed, in-project* place;
4. **`<repo>/data`** (the default).

**Set it once in `.env`** (the recommended way — no per-shell exports to forget):

```bash
cp .env.example .env        # then edit .env:
# ARGUS_DATA_ROOT=/Users/you/Lab-store/ARGUS/data    # synced cloud folder
# ARGUS_DATA_ROOT=/mnt/argus-bucket                  # later: mounted object store
```

`.env` is **gitignored** (the path is machine-specific); the committed
`.env.example` is the template. ARGUS reads `.env` automatically
(`argus.config.resolve_data_root`, anchored at the nearest `pyproject.toml`).
Leave it blank to use the in-repo default.

This is the **cloud-compat keystone**: `Dataset()`, `build_dataset`,
`scripts/build_dataset.py`, and the canonical notebook all resolve through it,
so moving the data to a shared store or the cloud is a **config change, not a
code change**. The canonical *layout* (the table above) and the `raw_files`
content hashes are the other invariants — together they mean only the root
moves when the store moves.

> Catalogs and task schemas are **recipe**, not data — they stay in the repo
> and are never governed by `ARGUS_DATA_ROOT`.

---

## Adding a new dataset (experiment)

> For the full step-by-step walkthrough, use the guide that matches your
> experiment: [`HOW_TO_ADD_A_BEHAVIORAL_EXPERIMENT.md`](HOW_TO_ADD_A_BEHAVIORAL_EXPERIMENT.md)
> (CSV only) or [`HOW_TO_ADD_A_PHOTOMETRY_EXPERIMENT.md`](HOW_TO_ADD_A_PHOTOMETRY_EXPERIMENT.md)
> (`.doric` + CSV). The summary below is the data-management view of the same flow.

1. **Author the catalog.** Use the `/onboard` skill (or copy
   `catalogs/_template.yaml` for behavioral / `catalogs/_photometry_template.yaml`
   for photometry) → `catalogs/<experiment_id>.yaml`. If the task is new, add
   `catalogs/task_schemas/<task_id>.yaml`.
2. **Place the raw data** under `data/raw/<experiment_id>/…` in the standard
   per-session layout.
3. **Build:** `python scripts/build_dataset.py` — the new experiment is
   ingested into the canonical tables; the run self-validates. Fix any
   validation error before committing.
4. **Commit the light inputs only:**
   ```bash
   git add catalogs/<experiment_id>.yaml catalogs/task_schemas/<task_id>.yaml \
           data/raw/<experiment_id>/**/*.csv data/raw/<experiment_id>/**/*.json
   ```
   The heavy `.doric`/video are ignored by default and stay out of git — they
   go to the lab data store (and are hashed into `raw_files.parquet` by
   `ingest_raw_files`, so their identity is recorded even when the bytes live
   elsewhere).
5. **CI** (when enabled) reruns `build_dataset` + the regression gate on the
   PR, proving the new experiment ingests cleanly before it merges.

What keeps this healthy: the `.gitignore` guards step 4 (no accidental GB
commit), and `build_dataset` + CI guard steps 3/5 (the dataset is always
reproducible and schema-valid).

---

## Open decision (pending Aaron)

**Where does heavy raw live, and how much of it (if any) is committed as a
fixture?** Today **no** raw `.doric` is committed: the small Long-session
fixtures that once let photometry run from a plain `git clone` have been
**intentionally un-tracked** (`.gitignore` matches `*.doric`), so no raw
photometry signal lives in git. All `.doric` — including the ~849/861 MB
"Medium" files and the videos — live in the lab store only. **Consequence:** a
plain `git clone` reproduces the **behavioral** analysis for every experiment,
but photometry rebuilds only on a machine that has the raw `.doric` locally
(point `ARGUS_DATA_ROOT` at the lab store); `build_dataset` warns for any
photometry session whose `.doric` is absent. The longer-term question — a shared
lab store (NAS / institutional / cloud) with a hash-verified `fetch`, vs.
re-committing a small photometry fixture so photometry runs from a clone / in CI
— is being decided with Aaron. Until then:

- The `.gitignore` is **default-deny** for heavy binaries and un-tracks **all**
  `.doric`; nothing carries raw photometry signal into git.
- The legacy `data/photometry_sessions/*.h5` extract store was **retired**
  (2026-06-22): ARGUS ingest now builds the canonical `data/session_store/`
  straight from the raw `.doric`, and the session viewer reads that store. The
  frozen B3/B4 baselines were re-anchored to committed golden artifacts under
  `tests/regression_v035/_baselines/`, so they no longer depend on a tracked
  extract store.
