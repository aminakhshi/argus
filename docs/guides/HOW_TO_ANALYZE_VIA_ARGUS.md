# How to analyze a behavioral experiment through ARGUS

A practical guide for the day-to-day analyst. Reads the canonical data layer (`Dataset` → `Selection` → `Grouping` → `aggregate` / `features`), demonstrates the matched-filter eyeball pattern for comparing against legacy `mp_analysis` output, and points at the audit / provenance surface that comes for free.

Reference notebook: [`notebooks/examples/clonidine_pilot_argus.py`](../../notebooks/examples/clonidine_pilot_argus.py). Every code snippet below is copy-pasted from a cell of that notebook and was verified end-to-end against `data/` on 2026-05-26.

For a new behavioral analysis: start here, then look at the registered `compute_*` functions in [`context/behavioral/FUNCTION_REGISTRY.md`](../../context/behavioral/FUNCTION_REGISTRY.md). For photometry, the full analysis surface (`aggregate_trace`, `summarize_epochs`, `plot_group_snippets`, a scientist photometry notebook, and `/analyze`) is shipped — see [`HOW_TO_ANALYZE_PHOTOMETRY_VIA_ARGUS.md`](HOW_TO_ANALYZE_PHOTOMETRY_VIA_ARGUS.md) and, for onboarding, [`HOW_TO_ADD_A_PHOTOMETRY_EXPERIMENT.md`](HOW_TO_ADD_A_PHOTOMETRY_EXPERIMENT.md).

---

## 1. The shape

```text
Dataset("data")
   │
   │ .view('trials', flag_policy='default_view_v1')    →  pd.DataFrame (the trials view)
   │ .trials(where=..., flag_policy=...)               →  Selection(kind='trial', ids=...)
   │ .features(sel, name, version=...)                 →  pd.DataFrame  (per-entity values)
   │ .aggregate(grouping, metric=..., by=..., hierarchy=...)  →  AggregatedMeasure
   │
Selection
   │ .where(col=val, ...)        →  Selection (filter by equality on source-table column or feature)
   │ .filter(lambda row: ...)    →  Selection (per-row callable; slower but flexible)
   │ .order(by=...)              →  Selection (mark as ordered)
   │ .bucket_consecutive(size, within, order_by) →  Grouping
   │ .nth_within(parent, n, order_by)            →  Selection
   │ .table(columns=...)         →  pd.DataFrame (source rows in selection order)
   │ .audit()                    →  AuditReport (counts, flag policy, view_build_id)
   │ &  |  -                     →  set operations on same-kind Selections
```

Error classes to expect (and grep for if something fires): `StaleViewError`, `GrainMismatchError`, `OrderedSelectionRequiredError`, `ProvenanceError`, `FeatureVersionError`, `FlagPolicyError`. The hard rule: never use `df.merge(other, on='trial_number')` — go through `ds.relate(...)` instead.

---

## 2. The minimum example — B2 trial-binned win-stay

```python
from pathlib import Path
import mp_analysis.catalog as mp_catalog
from argus import Dataset, plot_group_features

catalog = mp_catalog.load_catalog(Path("catalogs/clonidine_pilot.yaml"))
defaults = mp_catalog.get_analysis_defaults(catalog)

ds = Dataset("data")
ds.assert_fresh("trials")                                            # raises StaleViewError if the view is out of date

sel = (
    ds.trials(where="condition in ('none', 'clon')",
              flag_policy="default_view_v1")
      .filter(lambda r: r["trial_number_in_session"] < defaults["max_trial_in_session"])
)

grouping = sel.bucket_consecutive(
    size=defaults["trial_bin_size"],
    within="session",
    order_by="trial_number_in_session",
)

measure = ds.aggregate(
    grouping,
    metric="win_stay",                                               # registered feature OR view column — see §3
    by=["condition"],
    hierarchy=["trial", "session", "animal"],                        # animal-level means, not trial-level
)

summary = measure.to_dataframe(include_counts=True)
summary["trial_bin"] = summary["group"].str.extract(r"(\d+)").astype(int)

fig = plot_group_features(
    summary, x="trial_bin", y="mean", group="condition",             # yerr defaults to 'sem'
    xlabel="Trial bin", ylabel="Win-stay rate (mean ± SEM)",
)
```

The plot call follows the canonical spec signature ([FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md:1045](../dev/ARGUS_Design_v0.35_MD/FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md#L1045)): `plot_group_features(result, x, y, group=None)`. It's the single ARGUS behavior plot — domain-specific multi-panel figures (ITI 4-panel, session overview, metric grid) stay in `mp_analysis.viz` and are called directly from notebooks when needed. See [ADR-034](../dev/ARGUS_v0.35_DECISIONS.md) for the anti-wrapper rule.

**Feeding a domain figure from ARGUS data (the ITI 4-panel).** The multi-panel figure stays in the math package, but its *data* comes from ARGUS (audit gap G7) — not `mp_io.load_experiment`. The recipe (worked example: cell `q_b1_iti_four_panel_via_argus` in [`notebooks/examples/clonidine_pilot_argus.py`](../../notebooks/examples/clonidine_pilot_argus.py)):

```python
import mp_analysis.viz as mp_viz
from mp_analysis.metrics import lose_switch

df = ds.view("trials", flag_policy="default_view_v1").copy()
# Canonical WSLS bridge — the same adapter argus.compute_lose_switch applies
# internally (src/argus/features.py:667-674): the view names choices `choice`
# and outcomes `reward_delivered`; the validated WSLS math reads `well_id` +
# `error_flg`, and the shift-based logic needs within-session trial order.
df = df.sort_values(["session_id", "trial_number_in_session"], kind="stable")
df = df.rename(columns={"choice": "well_id"})
df["error_flg"] = (~df["reward_delivered"].astype(bool)).astype(int)
df["lose_switch"] = lose_switch(df, variant=defaults["wsls_variant"])
df["iti"] = df["iti_s"] * 1000.0          # figure bins ms; the view stores seconds

fig = mp_viz.plot_iti_full(df, "lose_switch", defaults["iti"]["lose_switch"])
```

The bridge is a documented column/order *adapter*, not a math reimplementation (the WSLS math is the unchanged validated leaf). Expect a small (~0.2%) divergence from the legacy figure (ADR-026 same-day handling); `run_iti_analysis` is identical and pinned by the B1 baseline.

**Three sharp edges this example hides**, each non-obvious:

- **You still need `mp_analysis.catalog` to read the YAML.** No `argus.catalog.load_yaml(...)` exists yet (tracked, no trigger to build it yet). The canonical Parquet under `data/tables/` is built *from* the catalog by the ingest pipeline; the YAML stays the authoring source for human-readable parameters.
- **`Selection.audit()` returns counts (`n_animals=4`), not IDs.** If you need the actual animal IDs the trials belong to, use `sel.table()["animal_id"].unique()`. `ds.relate(trial_sel, target_kind='animal', relation='parent_of')` does *not* transit (trial's direct parent is session) and returns empty.
- **`flag_policy='default_view_v1'` is almost always what you want** — it drops trials/sessions with `exclude` or `artifact` flags per [DATA_ARCHITECTURE_v0.35.md:596-604](../dev/ARGUS_Design_v0.35_MD/DATA_ARCHITECTURE_v0.35.md#L596). Pass `flag_policy=None` only if you're auditing what the policy filtered out, never for inferential analysis.

---

## 3. Reading baked features

Phase 7 materialized 12 behavior features into `data/tables/entity_features/`. Read them with `ds.features(sel, name, version=...)`. When a feature has multiple variants (e.g. `subject_iti_auc` baked once per condition), discover available versions from disk rather than hardcoding:

```python
import numpy as np
from argus import Selection
from argus.tables import read_table

animals = sorted(sel.table()["animal_id"].unique().tolist())
animals_sel = Selection(kind="animal", ids=np.array(animals),
                        label="my_cohort", _dataset=ds)

ef = read_table(Path("data"), "entity_features")
auc_versions = (
    ef.loc[ef["feature_name"] == "subject_iti_auc",
           ["feature_version", "entity_id"]]
      .drop_duplicates("feature_version")
)
# subject_iti_auc carries versions like  v1+m:lose_switch+cond:none
#                                        v1+m:lose_switch+cond:clon
v_baseline = auc_versions["feature_version"].str.contains("cond:none").idxmax()
v_baseline = auc_versions.loc[v_baseline, "feature_version"]

auc = ds.features(animals_sel, "subject_iti_auc", version=v_baseline)
```

**Dual-path metric resolution** — important. When a feature is baked into the trials view *as a column* (the Phase 7 default for `win_stay` and `lose_switch`), `ds.aggregate(metric='win_stay')` short-circuits through the **column** path. The resolved feature_version then lives on `view_manifest.feature_versions_json`, not on `AggregatedMeasure.provenance['feature_versions']` (which will be empty in that case). To see which variant of `win_stay` you actually aggregated:

```python
vm = read_table(Path("data"), "view_manifest")
print(vm.sort_values("view_build_id").iloc[-1]["feature_versions_json"])
# → {"win_stay": "v1+NoMultWellResp"}
```

For features that are *not* baked into the view (the per-animal `subject_iti_*` family), `aggregate(metric='subject_iti_auc')` falls through to `entity_features.parquet` and `AggregatedMeasure.provenance['feature_versions']` records the resolved version normally.

---

## 4. The matched-filter eyeball pattern

**Lead-billed warning.** A naive comparison between `mp_analysis.io.load_experiment(...)` and `Dataset("data").view('trials')` will diverge ~35% in row count and produce a ~14% max-mean difference on `compute_trial_bin_means`. This is **not** the ~0.2% drift ADR-026 describes. The legacy `load_experiment`:

- does not apply `entity_flags` exclusions (Phase 6 quality flags),
- does not apply the same-day-acquisition policy from [ADR-026](../dev/ARGUS_v0.35_DECISIONS.md),
- does not honor `flag_policy='default_view_v1'` row drops,
- does not skip flagged-as-`exclude` sessions like `P3316_S003`.

ARGUS's `ds.view(...)` applies all four. The parity tests in [`tests/regression_v035/test_argus_parity.py`](../../tests/regression_v035/test_argus_parity.py) apply matched filters on both sides to mask this; a notebook eyeball doesn't, so the gap is honestly visible.

**The pattern** for an approximate apples-to-apples eyeball:

```python
import mp_analysis.io as mp_io
import mp_analysis.metrics as mp_metrics

df_legacy = mp_io.load_experiment(Path("data/raw/clonidine_pilot"), catalog)

# Step 1 — filter to catalog-enrolled animals (defensive; load_experiment
# usually pre-filters via the catalog, but make it explicit).
enrolled = sorted({
    a for g in catalog["groups"].values() for a in g.get("animals", [])
})
df_legacy = df_legacy[df_legacy["animal_id"].isin(enrolled)].copy()

# Step 2 — same trial cap ARGUS uses (matches the .filter(...) line in §2).
df_legacy = df_legacy[df_legacy["trial_number"] < defaults["max_trial_in_session"]].copy()

# Step 3 — same WSLS variant (catalog-driven).
df_legacy = mp_metrics.add_wsls(df_legacy, variant=defaults["wsls_variant"])

legacy_binned = mp_metrics.compute_trial_bin_means(
    df_legacy, metric_col="win_stay",
    bin_size=defaults["trial_bin_size"],
    group_cols=["condition", "trial_bin"],
)
```

After these three filters, expect the diff vs `summary` from §2 to be:

- **`< 0.005` on conditions where ARGUS and legacy keep the same sessions** (clonidine_pilot baseline: all 5 enrolled animals × all baseline sessions land on both sides). On the clonidine_pilot dataset that's all 9 baseline bins.
- **Up to ~0.15 on conditions where ARGUS excludes same-day acquisitions or missing-CSV sessions** that legacy still includes (clonidine_pilot clon: ARGUS drops `P3332_S003`, `P3332_S005`, and `P3316_S003` per ADR-026 + entity_flags; legacy can't read the missing CSV but still happily includes the same-day duplicates).

**What's deliberately missing.** Exact session-level matching needs to translate legacy session_ids (`animal_date_time` format) to ARGUS session_ids (`animal_S###` format) via `session_source_files.parquet` → `raw_files.parquet`. The two namespaces don't intersect directly. Until a `argus.compat.matched_legacy_filter(df, ds, catalog)` helper exists (deferred; trigger = second caller needs it), eyeball comparisons for conditions that hit same-day-acquisition policy require either (a) accepting the ~10–15% residual diff as the policy's footprint, or (b) writing a one-off translation against `session_source_files.parquet` for the specific sessions you care about.

**When the parity tests claim `< 1e-9` and a notebook eyeball doesn't:** parity tests apply *fully* matched filters by constructing their legacy DataFrame against the exact ARGUS session set (via `selection_from_ids(trial_ids)` + `add_wsls` on the same `trial_id`-indexed slice). Notebooks usually don't. Be explicit which version of "matches" you're claiming.

---

## 5. Provenance + audit

Every analysis tells you what it ran on. Two interfaces.

`Selection.audit()` returns an `AuditReport`:

```python
report = sel.audit()
print(report.n_entities, report.n_animals, report.n_sessions, report.n_blocks)
print(report.flag_policy, report.view_build_id)
print(report.dropped_by_flags)        # None unless flag policy dropped rows
print(report.missing_required_anchor) # None unless the schema rejected rows
```

Reading the active `analysis_runs.parquet` table tells you which `compute_*` calls produced the features your selection is reading:

```python
runs = read_table(Path("data"), "analysis_runs").sort_values("created_at")
print(runs[[
    "run_id", "run_name", "created_at",
    "code_version", "code_dirty", "argus_version", "python_version",
    "input_hash", "flag_policy_id",
]].tail(5))
```

The on-disk schema: `run_id`, `run_name`, `created_at`, `created_by`, `code_version` (= git commit), `code_dirty` (= git dirty flag), `argus_version`, `python_version`, `input_hash` (sha256 of the input entity-id set), `flag_policy_id`, `parameters_json` (the parameters dict verbatim, JSON-encoded), `parent_run_id`, `output_kind`, `notes`. No separate `parameter_hash` or `environment_hash` columns — those quantities are computed and fold into `input_hash` + the version triple.

Together, `Selection.audit()` + `analysis_runs.parquet` answer: *would re-running this analysis on the same data produce the same numbers?* If `code_dirty=True`, the answer is "maybe" — commit before publishing.

---

## What this guide intentionally does not cover

- **Registering a new feature.** Trigger: first scientist asking how. The ceremony (registry entry + `compute_*` function + `AnalysisRunHandle` discipline) deserves its own walkthrough.
- **B1 mediation worked example.** §2 exercises every pipeline stage that mediation does; the extra layer of (baseline, treatment) version-string discovery adds noise without illustrating new concepts. See [`notebooks/examples/clonidine_pilot_argus.py`](../../notebooks/examples/clonidine_pilot_argus.py) cell 6 for the read pattern.
- **Visualization conventions.** Bridge `mp_analysis.viz.plot_*` to ARGUS-aggregated data by extracting `AggregatedMeasure.to_dataframe(include_counts=True)` and passing it where `compute_trial_bin_means(...)` would have gone. The canonical ARGUS behavior plot is `plot_group_features` (§2); the photometry analog `plot_group_snippets` is shipped (see [`HOW_TO_ANALYZE_PHOTOMETRY_VIA_ARGUS.md`](HOW_TO_ANALYZE_PHOTOMETRY_VIA_ARGUS.md)).
- **`Dataset.snippets` / signals / photometry.** This guide is behavior-only. The photometry analysis surface (ingest, `ds.snippets`, `aggregate_trace`, `summarize_epochs`, `plot_group_snippets`) is shipped — see [`HOW_TO_ANALYZE_PHOTOMETRY_VIA_ARGUS.md`](HOW_TO_ANALYZE_PHOTOMETRY_VIA_ARGUS.md).
