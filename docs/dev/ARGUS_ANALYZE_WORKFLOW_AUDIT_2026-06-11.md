# ARGUS `/analyze` Workflow Audit — `clonidine_pilot`

**Date:** 2026-06-11
**Auditor:** Claude (Opus 4.8), multi-agent adversarial audit + first-hand verification
**Subject:** The `/analyze clonidine_pilot` run that produced [notebooks/clonidine_pilot_argus.py](../../notebooks/clonidine_pilot_argus.py)
**Question asked:** Does this workflow follow the v0.35 design + goals? Is the "Not yet materialized" message correct? Is provenance working, and how do I check it?
**Status:** Audited, then **resolved the same day** — see the Resolution section below. Both high-severity issues (A, B) and the minor doc items are fixed and test-covered.

---

## 0. Resolution (2026-06-11)

Both issues were implemented and verified after the audit. Full test suite green: **1160 passed / 1 skipped** (`tests/argus`) + **22 passed / 5 skipped** (`tests/regression_v035`, the B1–B5 parity contract).

**Issue A — provenance reader bug → FIXED.**
- Writer: `AnalysisRunHandle.finish` now emits the nullable string columns (`parent_run_id`, `notes`, `created_by`, `flag_policy_id`) with the pandas `string` dtype, so a run partition never serializes an all-`None` column as Arrow `null` ([runs.py:524-546](../../src/argus/runs.py#L524-L546)).
- Reader: `_read_run_partitioned` coerces any inferred Arrow `null` field to `string` before materializing, so **legacy partitions written before the fix still read** (no rebuild/re-stamp needed) ([tables.py:46-60](../../src/argus/tables.py#L46-L60)).
- Regression test: `test_analysis_runs_read_table_roundtrips_with_null_string_columns` ([tests/argus/test_runs.py](../../tests/argus/test_runs.py)).
- Verified: `read_table('analysis_runs')` now reads the 6 pre-existing partitions on the real data root.

**Issue B — feature-bake gap → FIXED (opt-in script, per the chosen design).**
- New [scripts/bake_features.py](../../scripts/bake_features.py): one `AnalysisRun` per catalog → Tier 1 (`lose_switch` + the 5 session features) and Tier 2 (`subject_iti_*` AUC/mediation/pct-change, with the `rebuild_view` step). Closes open item 7.5.D(ii).
- Ran it on `clonidine_pilot`: `entity_features` now carries all **12 behavioral features** (6,600 rows); `feature_registry` lists all 12; `ds.aggregate(metric="lose_switch")` resolves; `lose_switch` is now a baked trials-view column; `validate_canonical_tables` ok.
- Notebook re-pointed at the baked path: `q_lose_switch_drug_effect` reads baked session features via `ds.features`; `q_iti_lose_switch_panels` uses the baked `lose_switch` column (no leaf bridge); added `q_subject_iti_mediation` (durable per-animal features) and audit-count lines. All cells pass `verify_cell`.

**Minor items:** audit-count lines added to figure cells (C); [.claude/skills/analyze/SKILL.md](../../.claude/skills/analyze/SKILL.md) "baked cols" comment corrected + a baked-vs-on-demand note added (E). The spec-wording clarification (item 6) is left as a doc suggestion for the design owner.

*The sections below are the original audit, preserved as written.*

---

## 1. Scope & method

This audits the *flagship* path of the system — a lab member asking to analyze a real experiment — against the v0.35 design contract (`docs/dev/ARGUS_Design_v0.35_MD/`), the as-built references (`docs/ARGUS_SYSTEM_DESIGN.md`, `docs/ARGUS_BOUNDARY.md`), and the ADR log (`docs/dev/ARGUS_v0.35_DECISIONS.md`).

Method: a background **Workflow** ran 25 sub-agents in four phases — 9 design/code extractors → 4 dimension auditors → 1 consolidator → adversarial verification of each finding (22 raw findings → 11 consolidated; **0 refuted**, 5 confirmed, 4 partially confirmed). Every load-bearing claim below was then **re-verified first-hand** against the files and the live data root. Where the agents and I diverge, the document states my verified position.

---

## 2. Executive summary

**The workflow is correct on every safety-critical invariant.** It reads only through `Dataset` with a flag policy on every read, uses typed Selections (not boolean indexing), buckets within-session so WSLS never crosses a session boundary, aggregates with an explicit `hierarchy=["trial","session","animal"]`, never joins on `trial_number`, and correctly scopes the analysis to this experiment inside a shared canonical store. No wrong scientific number was produced. The "Not yet materialized" message is **honest and correct.**

The audit found **two real issues**, both already foreshadowed as open seams in the decision log, now concretely pinned:

| # | Issue | Type | Severity |
|---|---|---|---|
| **A** | `read_table("analysis_runs")` **crashes** (`ArrowNotImplementedError`) because `parent_run_id` is all-null across partitions. Analysis-run provenance is *written* but *not readable* through the canonical reader; the example notebook's `q_provenance_recap` cell would crash on this data root. | **Bug** | **High** |
| **B** | `build_dataset` registers/bakes **only `win_stay`**; the other 11 Phase-7 `compute_*` features (`lose_switch`, session metrics, `subject_iti_*`) are **not materialized** on a rebuilt data root, and there is **no standard entry point** to materialize them. This is what forced our notebook onto the inline leaf bridge for `lose_switch`. | **Operational gap** (= open item 7.5.D(ii)) | **High** |

Plus three minor conformance items (C, D, E) in §7.

---

## 3. Correction to an earlier statement

During the live session I reported that "`analysis_runs.parquet` is entirely absent — zero analysis runs have ever been persisted." **That was wrong, and it matters.** I checked for a single-file path (`data/tables/analysis_runs.parquet`). ARGUS uses **run-partitioned, hive-style writes** — the table lives at `data/tables/analysis_runs/run_id=…/part-000.parquet` (DATA_ARCHITECTURE_v0.35.md:1269; [tables.py:46-60](../../src/argus/tables.py#L46-L60)). The directory exists with **6 run partitions**. Provenance *is* being written. The adversarial verifier (finding F9) caught the bad premise I had seeded — which is the point of the adversarial pass — and this document supersedes the live statement.

---

## 4. Ground-truth system state (verified 2026-06-11)

Data root: `data/` (shared canonical store — holds `clonidine_pilot` **and** the photometry experiment with animals P7757/P7761/P7763).

| Table | On disk | Notes |
|---|---|---|
| `ingest_runs.parquet` | 25 rows | Ingest provenance — **works** (readable). |
| `view_manifest.parquet` | 2 rows | View provenance — **works**. `feature_versions_json = {"win_stay": "v1+NoMultWellResp"}`. |
| `analysis_runs/` (partitioned) | **6 run partitions** | All written by `build_dataset` (2026-06-11): `ingest_photometry_session_store_v1` ×2, `compute_clock_transform_v1` ×2, `condition_photometry_dff_v1` ×1, **`build_dataset_win_stay`** ×1. Each captures `code_version` (git `bdf9054`), `code_dirty=False`, `argus_version`, `python_version`, `input_hash` (sha256), `flag_policy_id`, `parameters_json`, `output_kind=feature`. **Written correctly, but NOT readable via `read_table` — see Issue A.** |
| `entity_features/` (partitioned) | **3,362 rows, all `win_stay`** | One partition (the `build_dataset_win_stay` run). No `lose_switch` / session / subject features. |
| `feature_registry.parquet` | **1 row: `win_stay`** | Only `win_stay` is registered on this data root. |
| `trials` view | win_stay baked column present; **no `lose_switch` column** | Matches `view_manifest`. |

Key consequence: `ds.aggregate(metric="lose_switch")` raises *"not a column … AND not registered as a feature. Registered features: ['win_stay']."* — the **expected** result given the registry/entity_features state above, not a defect in `aggregate`.

---

## 5. Q1 — Materialization: is "Not yet materialized" correct? (verdict: **correct by design + a real operational gap**)

### 5.1 The contract (why the message is correct)

Modeled/derived scalar features are produced **by an `AnalysisRun`**, written to run-partitioned `entity_features.parquet` — they are **not** a `build_dataset` output:

- IMPLEMENTATION_CONTRACT_v0.35.md:21 — "write scalar features and high-dimensional artifacts through `AnalysisRun`."
- IMPLEMENTATION_CONTRACT_v0.35.md:59-61 — "Scalar features use `EntityFeature`. … **Modeled features require `AnalysisRun`.**"
- IMPLEMENTATION_CONTRACT_v0.35.md:882-900 — feature writers write to `run_id=…` partitions; the worked example feature is literally `lose_shift_residual_iti_corrected` (the ITI-mediation family).
- ADR-031 (DECISIONS:1016-1052) — Phase 7 registered `lose_switch`, `session_performance`, `session_entropy`, `session_prob_*` under math-layer names **into `entity_features`**, not the view.
- SYSTEM_DESIGN:127,181 — "durable scalar writes through `begin_run → write_features` into run-partitioned `entity_features.parquet`."

So on a data root where no feature-bake run has executed, the per-animal `subject_iti_*`, session metrics, and `lose_switch` legitimately do not exist. The example notebook's guard ([examples/clonidine_pilot_argus.py:301-310](../../notebooks/examples/clonidine_pilot_argus.py#L301-L310)) and our notebook's note are **accurate**.

### 5.2 The `win_stay` / `lose_switch` asymmetry is intentional

`win_stay` is the **one** feature special-cased into the view at build time, via [`_bake_win_stay`](../../src/argus/ingest/pipeline.py#L139-L163), which opens an `AnalysisRun` named `build_dataset_win_stay` and calls `compute_win_stay` ([pipeline.py:158-162](../../src/argus/ingest/pipeline.py#L158-L162); registered as a build step at [pipeline.py:330](../../src/argus/ingest/pipeline.py#L330)). `lose_switch` has a registry record defined in code (`LOSE_SWITCH_REGISTRY_RECORD`, [features.py:57](../../src/argus/features.py#L57)) and a `compute_lose_switch` function, but **`build_dataset` never bakes it.** This asymmetry is by design (Phase 6 gate proved the view-feature mechanism with one feature). The sanctioned way to obtain `lose_switch` at query time is the documented leaf bridge — which our notebook used correctly (verified, finding F6).

### 5.3 The real gap (Issue B)

The architecture is sound, but the **operational story for a rebuilt data root is incomplete**:

1. `build_dataset` registers/bakes **only `win_stay`** (confirmed: `feature_registry` has 1 row; `entity_features` has only `win_stay`).
2. The other **11 Phase-7 `compute_*` features are never re-materialized** by any automated step. There is **no `scripts/bake_features.py`** — `scripts/` contains only `build_dataset.py`, `validate_catalog.py`, `inspect_dataset.py`.
3. This is **exactly the open cleanup item 7.5.D(ii)** (DECISIONS:1126): *"Bake behavior features … by registering one `AnalysisRun` invocation of the 12 Phase-7 functions on their sessions."* — explicitly listed as **not yet done**.

Net effect: every `build_dataset` rebuild silently drops `lose_switch`/session/subject features until someone manually re-runs the bakes, so `ds.aggregate(metric="lose_switch")` / `ds.features(...)` fail and analyses fall back to the inline leaf. The 12 `compute_*` functions all exist and are exported from `argus` (`compute_lose_switch`, `compute_session_*`, `compute_subject_iti_*`, `compute_condition_iti_*`), each taking `(ds, selection, *, run: AnalysisRunHandle, …)` — so a single run that calls them would materialize the features **and** capture provenance in one step. The missing piece is the **entry point**, not the math.

**What needs to be done (B):** add a standard materialization step — either a `scripts/bake_features.py` (one `AnalysisRun` → the 12 `compute_*` functions, scoped per experiment) or an `/analyze` pre-step that bakes on demand if `entity_features` lacks the needed feature. Then re-point the notebook's `lose_switch`/ITI/session cells at the baked path (`ds.aggregate(metric="lose_switch")` / `ds.features`). The "Not yet materialized" *message* stays; what changes is that there is finally a one-command way to *make it materialized*.

---

## 6. Q2 — Provenance: is it working, and how do I check it? (verdict: **working & richly captured, but currently unreadable — Issue A**)

### 6.1 It is working

Three provenance layers are populated with git commit + input hashes + environment:
- **Ingest:** `ingest_runs.parquet` (25 rows). Readable.
- **View:** `view_manifest.parquet` — source-table hashes, `feature_versions_json`, flag policy, build ID. Readable.
- **Analysis runs:** 6 partitions under `analysis_runs/`, each with `code_version=bdf9054` (matches `git HEAD`), `code_dirty=False`, `argus_version`, `python_version`, `input_hash`, `flag_policy_id`, `parameters_json`. **Written correctly.**

Our `/analyze` notebook itself opened **no new run** — and that is **correct**: ANALYSIS_OPERATIONS_v0.35.md:904 — *"Exploration may be loose, but only inside a draft … without turning final provenance into theater."* A figure-only exploratory analysis is not required to open a run; the contract attaches runs to **persisted/modeled** outputs (IMPLEMENTATION_CONTRACT:21,59-61). (Verified findings F2, F9.)

### 6.2 The bug (Issue A) — provenance is written but not readable

`read_table(DATA_ROOT, "analysis_runs")` **raises `ArrowNotImplementedError: Unsupported cast from string to null`.**

**Root cause.** Every one of the 6 runs has `parent_run_id = None` (the known "`parent_run_id` permanently None" seam, SYSTEM_DESIGN:129). The reader [`_read_run_partitioned`](../../src/argus/tables.py#L46-L60) calls `pyarrow.dataset(...).to_table()` to unify the 6 partition files ([tables.py:56-57](../../src/argus/tables.py#L56-L57)). With `parent_run_id` all-null in every file, pyarrow types it as Arrow `null`, and unifying/casting it to the schema's declared `parent_run_id: Series[str]` ([schemas.py:960](../../src/argus/schemas.py#L960)) is unsupported — the read fails **before** pandera validation is ever reached ([tables.py:121](../../src/argus/tables.py#L121)).

**Consequences.**
- The user cannot inspect analysis-run provenance through the canonical reader.
- The example notebook's `q_provenance_recap` cell ([examples/clonidine_pilot_argus.py:511](../../notebooks/examples/clonidine_pilot_argus.py#L511)) calls `read_table(DATA_ROOT, "analysis_runs")` and would **crash** on this data root.
- It is silent until someone tries to read the table — `validate_canonical_tables` reported `ok=True` because it does not exercise this path.

**What needs to be done (A).** Any one of:
1. **Writer fix (preferred):** have `AnalysisRunHandle._write_partition` write `parent_run_id` as an explicit Arrow *string* column even when all values are null (so each partition file carries a string-typed null column, not a `null`-typed one). Robust and local to the writer.
2. **Reader fix:** pass an explicit unified `schema=` (derived from the pandera schema) to `pyarrow.dataset(...)` in `_read_run_partitioned`, so all-null columns read back as string. Fixes the symptom for any future all-null nullable column, not just `parent_run_id`.
3. **Backfill:** re-stamp existing partitions' `parent_run_id` as typed-null string. Needed for already-written data regardless of (1)/(2).

Add a regression test that writes ≥2 runs with `parent_run_id=None` and asserts `read_table("analysis_runs")` round-trips. (This bug is structural: it will recur for *any* nullable string column that happens to be all-null across partitions — `notes`, `parameters_json` in a future table, etc.)

### 6.3 How to check provenance (corrected recipe)

| Goal | How (today) |
|---|---|
| Ingest steps | `read_table(DATA_ROOT, "ingest_runs")` ✓ |
| View freshness + which feature versions are baked | `read_table(DATA_ROOT, "view_manifest")` → `feature_versions_json`, `source_table_hashes_json`, `flag_policy_id` ✓ |
| Baked feature values + versions | `read_table(DATA_ROOT, "entity_features")` ✓ (3,362 `win_stay` rows) |
| Analysis-run records (git/env/input_hash) | **Intended:** `read_table(DATA_ROOT, "analysis_runs")` ✗ (Issue A). **Workaround until fixed:** read `data/tables/analysis_runs/run_id=*/part-000.parquet` directly with pandas. |
| Trace a baked feature → the run that made it | `view_manifest.feature_versions_json` gives the version; the `entity_features` partition's `run_id` ties rows to a run row. |

---

## 7. Q3 — Overall conformance (verdict: **strong, with 3 minor divergences**)

### Confirmed correct (verified)
- **Load through ARGUS + shared-store scoping** — `assert_fresh` + `ds.view(flag_policy=…)`, scoped by condition, no `trial_number` join (finding F11). [clonidine_pilot_argus.py:78-117](../../notebooks/clonidine_pilot_argus.py#L78-L117)
- **Typed Selections + audit** — `prepare_selections` calls `.audit()` per condition and displays counts (finding F8, called exemplary). [clonidine_pilot_argus.py:138-165](../../notebooks/clonidine_pilot_argus.py#L138-L165)
- **Baked aggregation path** — `q_trial_binned_win_stay` uses `ds.aggregate(metric="win_stay", by=["condition"], hierarchy=["trial","session","animal"])` — the flagship pattern.
- **Sanctioned leaf bridge** — `q_iti_lose_switch_panels` uses the documented `choice→well_id` / `error_flg` adapter and keeps the 4-panel figure in `mp_analysis.viz` (ADR-034). (finding F6)

### Minor divergences (improvements, not violations)
- **C — Audit counts not surfaced in two figure cells (medium).** `q_trial_binned_win_stay` and `q_iti_lose_switch_panels` render figures without an explicit counts line, where the canonical example shows one ([examples/clonidine_pilot_argus.py:268](../../notebooks/examples/clonidine_pilot_argus.py#L268)). ANALYSIS_OPERATIONS_v0.35.md:18 — "Every serious output should explain what it used and what it dropped." (findings F5 confirmed, F7 partial — F7 is a leaf-viz path where the obligation is weaker). *Fix:* add a one-line counts/`audit` summary before each figure.
- **D — `lose_switch` via inline leaf bridge for a core metric (low).** Sanctioned for *novel* metrics; `lose_switch` is a core metric. Acceptable here, but it is a **symptom of Issue B** (the feature isn't baked), not a free choice. Resolving B removes the need. (finding F1, downgraded from the agent's "violation" — the per-animal collapse + `mp_stats.paired_ttest` is literally the `/analyze` Pattern 2 shape; the only deviation is sourcing the session metric from the leaf instead of `ds.features`, again because it isn't baked.)
- **E — Doc wording (low).** [.claude/skills/analyze/SKILL.md:41](../../.claude/skills/analyze/SKILL.md#L41) comments "baked cols: win_stay, lose_switch, iti_s" — misleading; only `win_stay` is baked. *Fix:* distinguish "baked at build (win_stay)" from "computed on demand (lose_switch, iti_s)". (finding F3 confirmed)

---

## 8. Backlog — what's missing / what needs to be done

Ordered by value. All independent; none implemented.

| Pri | Item | What & where | Why it matters | Effort |
|---|---|---|---|---|
| **1** | **Fix analysis-run provenance reader (Issue A)** | Writer or reader fix for all-null `parent_run_id` ([tables.py:46-60](../../src/argus/tables.py#L46-L60), `AnalysisRunHandle._write_partition`, [schemas.py:960](../../src/argus/schemas.py#L960)) + backfill existing partitions + regression test. | Provenance is the system's core promise; right now it's written but unreadable and crashes the example's provenance cell. Structural — recurs for any all-null nullable column. | S–M |
| **2** | **Standard feature-bake entry point (Issue B)** | `scripts/bake_features.py` (or `/analyze` on-demand bake): one `AnalysisRun` → the 12 `compute_*` functions, scoped per experiment. Closes 7.5.D(ii). | Makes `ds.aggregate(metric="lose_switch")`/`ds.features` work after any rebuild; removes the leaf-bridge fallback; captures analysis provenance. | M |
| 3 | **Re-point notebook cells at baked path** (after #2) | Once features are baked, change `q_lose_switch_drug_effect` / ITI / session cells to `ds.aggregate`/`ds.features`. | Brings the workflow fully onto the provenanced ARGUS path. | S |
| 4 | **Surface audit counts in figure cells (C)** | Add counts lines to `q_trial_binned_win_stay`, `q_iti_lose_switch_panels`. | Satisfies the "explain what it used" obligation per figure. | S |
| 5 | **Fix SKILL.md:41 wording (E)** | Distinguish baked vs computed-on-demand. | Stops the skill from teaching the wrong mental model. | XS |
| 6 | **Clarify the spec wording** (optional) | IMPLEMENTATION_CONTRACT:259 "saved figures and tables" is ambiguous; note that in-memory exploratory figures are exempt and only persisted artifacts need a run (matches the canonical example + ANALYSIS_OPERATIONS:904). | Removes the only genuine ambiguity the audit hit. | XS |

**Not a defect (no action):** the "Not yet materialized" message; the win_stay/lose_switch view asymmetry; the notebook opening no `AnalysisRun` for exploratory figures; keeping domain figures in the leaves. All correct by design.

---

## 9. Appendix — methodology & reproduction

**Audit harness:** 25 agents, 4 phases (extract → audit → consolidate → adversarially verify), 22→11 findings, 0 refuted. Findings F1-F11 with verifier verdicts are in the run transcript (`workflows/wf_f5de6b29-818`). Every load-bearing claim re-verified first-hand.

**Reproduce the two issues:**
```python
# Issue A — provenance reader crash
from argus.tables import read_table; from pathlib import Path
read_table(Path("data"), "analysis_runs")   # ArrowNotImplementedError: Unsupported cast from string to null

# Issue B — only win_stay registered/baked
import pandas as pd
pd.read_parquet("data/tables/feature_registry.parquet")["feature_name"].unique()   # -> ['win_stay']
read_table(Path("data"), "entity_features")["feature_name"].unique()               # -> ['win_stay']
```
```bash
# Provenance IS written (6 runs) — read partitions directly until Issue A is fixed
find data/tables/analysis_runs -name part-000.parquet     # 6 files
```

**Primary citations:** IMPLEMENTATION_CONTRACT_v0.35.md:21,59-61,882-900 · ANALYSIS_OPERATIONS_v0.35.md:18,904 · ADR-031 (DECISIONS:1016-1052) · 7.5.D (DECISIONS:1126) · SYSTEM_DESIGN:96,127,129,181 · src/argus/ingest/pipeline.py:139-163,330 · src/argus/tables.py:46-60 · src/argus/schemas.py:960 · src/argus/features.py:55-63.
