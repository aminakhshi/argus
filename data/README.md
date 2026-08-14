# `data/` — the ARGUS data layer

This is the **default** data root. You don't have to keep your data here — point
ARGUS at any folder (a lab NAS, a synced drive, an external disk) by setting
`ARGUS_DATA_ROOT` in a `.env` file at the repo root. See
[`docs/guides/DATA_MANAGEMENT.md`](../docs/guides/DATA_MANAGEMENT.md).

**You never commit your data to GitHub.** Authored *inputs* (behavioral CSVs,
catalogs) are small and version-controlled; everything heavy or derived is
gitignored or rebuilt. Do **not** `git add -f` a `.doric`, a video, or a real
dataset — heavy raw belongs in your `ARGUS_DATA_ROOT` store, not in git.

## What's in here

| Path | Role | Git status | Produced by |
|---|---|---|---|
| `raw/<experiment_id>/` | **Authored inputs** — one folder per session (`RatID_YYYY_MM_DD_HH_MM_SS_S0N_Condition/`) holding the behavioral `*.csv` and, for photometry, the raw `.doric`. | Behavioral CSVs + small fixture `.doric` are committed; heavy `.doric`/video are gitignored by default | you (acquisition) |
| `tables/` | Canonical Parquet tables (animals, sessions, events, intervals, entity_flags, …). | **gitignored — rebuilt** | `build_dataset.py` |
| `views/` | Materialized views (e.g. `trials.parquet`), the one-row-per-trial analysis surface. | **gitignored — rebuilt** | `build_dataset.py` |
| `session_store/<animal>/<session>.h5` | Canonical **photometry** store, read by `Dataset.snippets`. | **gitignored — rebuilt** | `build_dataset.py` (reads raw `.doric`) |
| `dataset_manifest.json` | Registry of what has been built. | **gitignored — rebuilt** | `build_dataset.py` |
| `photometry_sessions/*.h5` | **Frozen legacy store** — a B3/B4 regression parity anchor. NOT read by the current analysis path. **Do not edit or delete.** | committed (intentional anchor) | legacy `_legacy/setup_photometry_data.py` |
| `draft_artifacts/` | Derived outputs from `AnalysisRun.save_table` (a stop-gap location). | **gitignored — rebuilt** | analysis runs |

> **Two similar names, opposite roles:** `session_store/` is the *live* photometry
> store ARGUS builds and reads; `photometry_sessions/` is a *frozen legacy* store
> kept only as a test anchor. Build writes the former; never touch the latter.

## Rule of thumb

- **Inputs in, derived out, rebuilt anytime.** You can delete `tables/`, `views/`,
  `session_store/`, and `dataset_manifest.json` and reconstruct all of them from
  `raw/` + `catalogs/` with `python scripts/build_dataset.py`.
- `photometry_sessions/` is the one committed `.h5` directory that is *not*
  rebuilt — it is a frozen regression anchor. Leave it alone.
