# `scripts/`

Three supported command-line tools. Two frozen pre-ARGUS parity anchors live in
[`_legacy/`](_legacy/) and must never be run.

| Script | Status | What it does |
|---|---|---|
| `build_dataset.py` | ✅ **Supported** | Builds the canonical layer (`data/tables/`, `data/views/`, and the photometry `data/session_store/`) from `catalogs/*.yaml` + `data/raw/`. Run it after onboarding and after any catalog change. Reads raw `.doric` directly — there is no separate extraction step. |
| `inspect_dataset.py` | ✅ **Supported** | Read-only onboarding "step 0": point it at a raw experiment, session folder, or `.doric` (`python scripts/inspect_dataset.py data/raw/<id>`) to see channels, sync lines, sampling rates, and CSV columns before you author a catalog. Never writes anything. |
| `validate_catalog.py` | ✅ **Supported** | Check a catalog before building: `python scripts/validate_catalog.py catalogs/<id>.yaml`. Prints a friendly summary, or a numbered list of problems with no traceback (works for both modalities). The `/onboard` skill runs it for you. |

As a lab member, the only commands you run here are **`build_dataset.py`** and
**`inspect_dataset.py`** — and the `/onboard` skill invokes them for you.

## `_legacy/` — frozen parity anchors (do not run)

Two pre-ARGUS scripts are preserved in [`_legacy/`](_legacy/) **only** as frozen
B1–B5 regression/parity references (`tests/regression_v035/freeze_baseline.py`
cites their call sequences). They are **not** part of any workflow:

| File | What it was |
|---|---|
| `_legacy/setup_photometry_data.py` | Pre-ARGUS photometry extractor that wrote the old `data/photometry_sessions/` store; superseded by `build_dataset.py`. |
| `_legacy/clonidine_pilot_analysis.py` | Pre-ARGUS behavioral one-off that bypasses ARGUS (and no longer runs). Use `notebooks/examples/clonidine_pilot_argus.py` instead. |

See [`docs/guides/DATA_MANAGEMENT.md`](../docs/guides/DATA_MANAGEMENT.md) and the
HOW-TO guides in [`docs/guides/`](../docs/guides/) for the full onboarding flow.
