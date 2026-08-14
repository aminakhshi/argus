"""``build_dataset`` — rebuild the canonical dataset from catalogs + raw inputs.

This is the operational entrypoint that reconstructs ``data/tables`` and
``data/views`` from the authored catalogs and the (committed) raw inputs +
session store, in the **spec-prescribed pipeline order**:

    DATA_ARCHITECTURE_v0.35.md §"Recommended pipeline" (lines 52-62):
        raw -> ingestion + canonical IDs -> clock + alignment ->
        session store + stream registry -> event/interval extraction ->
        relation construction -> features -> materialized views

    MIGRATION_PLAN_v0.35.md §Stage A: the acceptance gate is
        "trial view rebuilds deterministically from intervals/events/features"

Design notes (why this is correct, not a new canonical concept):

* It **sequences the existing, validated per-modality ingest functions** —
  it does not reimplement any ingest math (hard rule #1). The spec's ingest
  surface is per-modality, run-scoped functions
  (FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md lines 1064-1067); this wraps the
  project's implemented ``ingest_*`` functions.
* It records **one ``ingest_runs`` row per orchestrated step** — "one row
  per import/build action" (DATA_ARCHITECTURE_v0.35.md §ingest_runs).
  ``ingest_raw_files`` already self-logs, so it is not double-recorded.
* It deliberately does **not** claim the reserved ``IngestRegistry`` name
  (FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 846) — that seat is reserved for
  future work so the system does not fork.

Boundary: ``build_dataset`` *does* build the canonical ``session_store/`` from
raw ``.doric`` — via ``ingest_photometry``, which wraps
``photometry_analysis.io.doric.load_doric`` (hard rule #1 leaf). Photometry
catalogs therefore need the heavy raw present. The legacy
``photometry_analysis.io.extract_all`` → ``data/photometry_sessions/`` workflow
is a *separate* old path, kept only as a frozen B3/B4 parity anchor; ARGUS ingest
currently still reads those legacy extracts for session *discovery* alone
(DEFERRED #31/#32), not for signal data.
"""

from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

import pandas as pd
import yaml

import numpy as np

from argus.config import resolve_data_root
from argus.dataset import Dataset
from argus.features import (
    LICKS_BEFORE_REWARD_REGISTRY_RECORD,
    LICKS_TOTAL_REGISTRY_RECORD,
    NUM_PRE_TRIAL_POKES_REGISTRY_RECORD,
    TOTAL_POKES_REGISTRY_RECORD,
    compute_lose_switch,
    compute_session_entropy,
    compute_session_performance,
    compute_session_prob_lose_switch,
    compute_session_prob_r,
    compute_session_prob_win_stay,
    compute_win_stay,
    register_feature,
)
from argus.ids import format_interval_id
from argus.selection import Selection
from argus.ingest.annotations import (
    _find_beh_csvs,
    _load_trials_for_session,
    _resolve_merged_beh_sources,
    ingest_annotations,
    ingest_block_intervals,
    ingest_entity_relations,
    ingest_events,
    ingest_source_record_map,
    reconcile_event_trial_numbers,
    update_manifest_table_hash,
)
from argus.ingest.clock_alignment import ingest_clock_alignment
from argus.ingest.conditioning import condition_photometry
from argus.ingest.flags import ingest_entity_flags
from argus.ingest.metadata import ingest_catalog
from argus.ingest.photometry import ingest_photometry
from argus.ingest.raw_files import _git_commit, ingest_raw_files
from argus.ingest.streams import ingest_streams
from argus.ingest.task_schema import compile_task_schemas
from argus.schemas import conform_to_schema
from argus.validation import validate_canonical_tables

__all__ = ["build_dataset", "discover_catalogs"]

_ARGUS_VERSION = "argus-0.35-phase-9.5"


def discover_catalogs(catalogs_dir: str | Path) -> list[Path]:
    """Return the non-template experiment catalogs in *catalogs_dir*.

    Template files (``_template.yaml``, ``_photometry_template.yaml``) and
    any other underscore-prefixed YAML are excluded.
    """
    return sorted(
        p
        for p in Path(catalogs_dir).glob("*.yaml")
        if not p.name.startswith("_")
    )


def _is_photometry(catalog_path: Path) -> bool:
    """True if the catalog declares a ``photometry`` section."""
    with open(catalog_path) as fh:
        data = yaml.safe_load(fh)
    return isinstance(data, dict) and "photometry" in data


def _record_ingest_run(
    root: Path,
    project_root: Path,
    *,
    ingest_function: str,
    parameters: dict,
    status: str,
    started: datetime,
    finished: datetime,
    notes: Optional[str] = None,
) -> None:
    """Append one conforming row to ``ingest_runs.parquet`` for a build step."""
    tables_dir = root / "tables"
    tables_dir.mkdir(parents=True, exist_ok=True)
    path = tables_dir / "ingest_runs.parquet"
    run_id = f"INGEST_{started.strftime('%Y%m%dT%H%M%S%f')}_{ingest_function}"
    row = pd.DataFrame(
        [
            {
                "ingest_run_id": run_id,
                "started_at": started.isoformat(),
                "finished_at": finished.isoformat(),
                "argus_version": _ARGUS_VERSION,
                "code_commit": _git_commit(project_root),
                "ingest_function": ingest_function,
                "parameters_json": json.dumps(parameters, default=str),
                "operator": "build_dataset",
                "status": status,
                "notes": notes,
            }
        ]
    )
    if path.exists():
        merged = pd.concat([pd.read_parquet(path), row], ignore_index=True)
    else:
        merged = row
    merged = conform_to_schema(merged, "ingest_runs")
    merged.to_parquet(path, index=False)
    update_manifest_table_hash(root, "ingest_runs")


def _bake_behavioral_features(root: Path, catalog_path: Path) -> None:
    """Bake the catalog's standard behavioral features in one ``AnalysisRun``.

    Materializes the **universal, experiment-agnostic** behavioral aggregates so
    a complete canonical dataset is analysis-ready straight out of
    ``build_dataset`` (no separate step a new user must remember):

    * trial-grain ``win_stay`` and ``lose_switch`` (folded into the trials view
      as columns by the subsequent ``rebuild_view``);
    * the session-grain bundle (``session_performance``, ``session_entropy``,
      ``session_prob_r`` / ``_win_stay`` / ``_lose_switch``).

    The per-animal ``subject_iti_*`` ITI-mediation family is **not** baked here —
    it is a per-analysis, condition-pair-specific modeled output materialized on
    demand by ``scripts/bake_features.py``.

    Spec pipeline (``DATA_ARCHITECTURE_v0.35.md`` lines 52-62): *feature and
    artifact computation → materialized views*. Catalog-driven — invoked only
    when ``analysis.wsls_variant`` is declared, and the variant comes from the
    catalog (no hardcoding).
    """
    with open(catalog_path) as fh:
        cat = yaml.safe_load(fh)
    variant = (cat.get("analysis") or {}).get("wsls_variant")
    entropy_window = int((cat.get("analysis") or {}).get("entropy_window", 4))
    task = cat.get("task")
    ds = Dataset(root)
    # Bake over the whole task's trial set (default flag policy) so each trial's
    # WSLS sees its true session neighbor — matching the production bake.
    sel = ds.trials(task=task)
    handle = ds.begin_run(
        name="build_dataset_behavioral_features",
        parameters={
            "variant": variant,
            "entropy_window": entropy_window,
            "task": task,
            "catalog": str(catalog_path),
        },
    )
    # Trial-grain WSLS (become view columns after the rebuild).
    compute_win_stay(ds, sel, run=handle, variant=variant)
    compute_lose_switch(ds, sel, run=handle, variant=variant)
    # Session-grain bundle (kind='session' selection over the task's sessions).
    _session_ids = sorted(str(s) for s in sel.table()["session_id"].unique())
    _sess = Selection(
        kind="session", ids=np.array(_session_ids),
        label="build_behavioral_sessions", _dataset=ds,
    )
    compute_session_performance(ds, _sess, run=handle)
    compute_session_entropy(ds, _sess, run=handle, entropy_window=entropy_window)
    compute_session_prob_r(ds, _sess, run=handle)
    compute_session_prob_win_stay(ds, _sess, run=handle)
    compute_session_prob_lose_switch(ds, _sess, run=handle)
    handle.finish()


def _bake_lick_poke_features(
    root: Path, catalog_path: Path, project_root: Path
) -> None:
    """Bake trial-grain lick + poke aggregate features from the RAW frames.

    Unlike the WSLS/session bundle (reductions of the canonical view), the four
    features here — ``licks_total``, ``licks_before_reward``,
    ``num_pre_trial_pokes``, ``total_pokes`` — reduce the RAW per-trial arrays
    (``L_lick_ts``/``R_lick_ts``/``odor_port_all_on_ts``) that exist only at
    ingest, then get exploded into events / dropped. Reconstructing them from
    the canonical ``events`` table diverges from Matlab (the event→trial
    reassignment is time-window based, not the leaf's per-row counting), so this
    reuses the EXACT ingest loaders (``_find_beh_csvs`` /
    ``_resolve_merged_beh_sources`` / ``_load_trials_for_session``) → identical
    rows → ``trial_id = format_interval_id(session_id, trial_number)``, runs the
    validated ``mp_analysis.io._derived`` leaf, and writes ``entity_features``.

    Design: ``DATA_ARCHITECTURE_v0.35.md`` §"entity_features.parquet";
    ``MIGRATION_PLAN_v0.35.md`` line 144 ("many-event roles such as licks require
    reduction or aggregate features"). Lick counts are stored RAW (no outlier
    cap) — Matlab's global mean+4*std cap is an aggregation-time policy applied
    by the reader. Pokes reproduce Matlab faithfully (debounce-dominated by the
    same definition). No-lick / no-poke trials get no row (``ds.features`` → NaN).
    """
    from mp_analysis.io._derived import (
        _compute_lick_metrics,
        _compute_poke_metrics,
    )

    with open(catalog_path) as fh:
        catalog = yaml.safe_load(fh)
    enrolled = {
        a for g in catalog["groups"].values() for a in g.get("animals", [])
    }

    tables_dir = root / "tables"
    sessions = pd.read_parquet(tables_dir / "sessions.parquet")
    raw_files = pd.read_parquet(tables_dir / "raw_files.parquet")
    ssf = pd.read_parquet(tables_dir / "session_source_files.parquet")
    beh_single = _find_beh_csvs(ssf, raw_files, root)
    beh_merged = _resolve_merged_beh_sources(ssf, raw_files, root)

    # Accumulate {feature_name: {trial_id: value}} across sessions.
    cols = ("licks_total", "licks_before_reward", "num_pre_trial_pokes", "total_pokes")
    acc: dict[str, dict[str, float]] = {c: {} for c in cols}
    for _, session_row in sessions.iterrows():
        animal_id = str(session_row["primary_animal_id"])
        if animal_id not in enrolled:
            continue
        session_id = str(session_row["session_id"])
        loaded = _load_trials_for_session(session_id, beh_single, beh_merged)
        if loaded is None:
            continue
        df, _sources = loaded
        if df is None or len(df) == 0:
            continue
        licks = _compute_lick_metrics(df, cap_outliers=False)  # RAW per-trial counts
        pokes = _compute_poke_metrics(df)
        vals = {
            "licks_total": licks["licks_total"].to_numpy(),
            "licks_before_reward": licks["licks_before_reward"].to_numpy(),
            "num_pre_trial_pokes": pokes["num_pre_trial_pokes"].to_numpy(),
            "total_pokes": pokes["total_pokes"].to_numpy(),
        }
        trial_nums = df["trial_number"].to_numpy()
        for i in range(len(df)):
            tid = format_interval_id(session_id, int(trial_nums[i]))
            for c in cols:
                v = vals[c][i]
                if v is not None and not pd.isna(v):
                    acc[c][tid] = float(v)

    if not any(acc[c] for c in cols):
        return  # catalog has no lick/poke arrays (e.g. minimal/synthetic) — no-op

    ds = Dataset(root)
    # Safety: only write features for trials that exist in the canonical store
    # (guards against any ingest-time row filtering not mirrored by the loaders).
    valid_ids = set(
        ds.view("trials", assert_fresh=False, flag_policy=None)["trial_id"].astype(str)
    )
    records = {
        "licks_total": LICKS_TOTAL_REGISTRY_RECORD,
        "licks_before_reward": LICKS_BEFORE_REWARD_REGISTRY_RECORD,
        "num_pre_trial_pokes": NUM_PRE_TRIAL_POKES_REGISTRY_RECORD,
        "total_pokes": TOTAL_POKES_REGISTRY_RECORD,
    }
    for rec in records.values():
        register_feature(rec)

    handle = ds.begin_run(
        name="build_dataset_lick_poke_features",
        parameters={
            "catalog": str(catalog_path),
            "source": "raw-frame reduction via mp_analysis.io._derived leaf",
            "cap_outliers": False,
        },
    )
    for name in cols:
        items = [(tid, v) for tid, v in acc[name].items() if tid in valid_ids]
        if not items:
            continue
        trial_ids = np.array([t for t, _ in items])
        values = [int(round(v)) for _, v in items]  # integer counts → value_num
        sel = Selection(
            kind="trial", ids=trial_ids, label=f"build_{name}", _dataset=ds
        )
        handle.write_features(sel, name, values, feature_class="observed", units="count")
    handle.finish()


def build_dataset(
    root: Optional[str | Path] = None,
    catalogs: Optional[list[str | Path]] = None,
    *,
    task_schema_dir: str | Path = "catalogs/task_schemas",
    project_root: Optional[str | Path] = None,
    clean: bool = True,
    run=None,
) -> dict:
    """Rebuild the canonical dataset under *root* from *catalogs* + raw inputs.

    Parameters
    ----------
    root
        Dataset root (the directory holding ``tables/``, ``views/``,
        ``raw/``, ``session_store``/``photometry_sessions``).
    catalogs
        Explicit list of catalog YAMLs. Defaults to all non-template
        catalogs discovered under ``<project_root>/catalogs``.
    task_schema_dir
        Directory of ``<task_id>.yaml`` task schemas, resolved relative to
        *project_root* when not absolute.
    project_root
        Base for resolving catalog-relative paths (``data/raw/...``).
        Defaults to ``root.parent``.
    clean
        When True (default), clear ``tables/`` and ``views/`` first so the
        build is reproducible from scratch (a single canonical partition set).
        ``raw/`` and the session store are never touched. When False, ingest
        re-runs into the existing ``tables/`` (full-table rewrites) and the
        win_stay bake appends a *fresh* ``entity_features`` run partition —
        append-only by design; the trials view keeps the latest by
        ``created_at``, so repeated ``clean=False`` builds accumulate
        superseded run partitions. Use ``clean=True`` for a canonical rebuild.
    run
        Optional ``AnalysisRun`` passed to ``rebuild_view('trials', run=...)``.

    Returns
    -------
    dict
        ``{"tables": [...], "views": [...], "steps": int,
        "validation": ValidationReport}``.

    Notes
    -----
    Implements the Stage-A acceptance gate: the trials view rebuilds
    deterministically from the canonical tables (MIGRATION_PLAN_v0.35.md).
    """
    # ADR-042: default the root via ARGUS_DATA_ROOT (or <project_root|cwd>/data)
    # when not given explicitly.
    if root is None:
        root = resolve_data_root(project_root=project_root)
    root = Path(root)
    project_root = Path(project_root) if project_root is not None else root.parent
    if catalogs is None:
        catalog_paths = discover_catalogs(project_root / "catalogs")
    else:
        catalog_paths = [Path(c) for c in catalogs]
    if not catalog_paths:
        raise ValueError(
            f"No catalogs to build from (looked in {project_root / 'catalogs'})."
        )

    schema_dir = Path(task_schema_dir)
    if not schema_dir.is_absolute():
        schema_dir = project_root / schema_dir

    photometry_paths = [c for c in catalog_paths if _is_photometry(c)]

    # --- clean: clear the derived layer only (never raw / session store) ---
    if clean:
        for sub in ("tables", "views"):
            target = root / sub
            if target.exists():
                shutil.rmtree(target)

    step_count = 0

    def step(label: str, fn: Callable[[], object], *, params: dict, record: bool = True) -> None:
        nonlocal step_count
        started = datetime.now(timezone.utc)
        status = "success"
        try:
            fn()
        except Exception:
            status = "failed"
            if record:
                _record_ingest_run(
                    root, project_root, ingest_function=label,
                    parameters=params, status=status,
                    started=started, finished=datetime.now(timezone.utc),
                )
            raise
        finished = datetime.now(timezone.utc)
        step_count += 1
        if record:
            _record_ingest_run(
                root, project_root, ingest_function=label,
                parameters=params, status=status,
                started=started, finished=finished,
            )

    # === Phase 1 — identity, task schemas, raw-file provenance ===
    for c in catalog_paths:
        step("ingest_catalog", (lambda c=c: ingest_catalog(c, root, project_root=project_root)),
             params={"catalog": str(c)})
    step("compile_task_schemas", lambda: compile_task_schemas(schema_dir, root),
         params={"schema_dir": str(schema_dir)})
    for c in catalog_paths:
        # ingest_raw_files self-logs an ingest_runs row; don't double-record.
        step("ingest_raw_files", (lambda c=c: ingest_raw_files(c, root, project_root=project_root)),
             params={"catalog": str(c)}, record=False)

    # === Phase 2 — clock / streams / photometry (photometry catalogs) ===
    ds = Dataset(root)
    for c in photometry_paths:
        step("ingest_clock_alignment",
             (lambda c=c: ingest_clock_alignment(c, root, project_root=project_root, ds=ds)),
             params={"catalog": str(c)})
        step("ingest_streams",
             (lambda c=c: ingest_streams(c, root, project_root=project_root)),
             params={"catalog": str(c)})
        step("ingest_photometry",
             (lambda c=c: ingest_photometry(c, root, project_root=project_root, ds=ds)),
             params={"catalog": str(c)})
        step("condition_photometry",
             (lambda c=c: condition_photometry(c, root)),
             params={"catalog": str(c)})

    # === Phase 3 — events, intervals, relations, flags, provenance map ===
    for c in catalog_paths:
        step("ingest_annotations",
             (lambda c=c: ingest_annotations(c, root, project_root=project_root)),
             params={"catalog": str(c)})
        step("ingest_block_intervals",
             (lambda c=c: ingest_block_intervals(c, root, project_root=project_root)),
             params={"catalog": str(c)})
        step("ingest_events",
             (lambda c=c: ingest_events(c, root, project_root=project_root)),
             params={"catalog": str(c)})
        step("ingest_entity_relations",
             (lambda c=c: ingest_entity_relations(c, root, project_root=project_root)),
             params={"catalog": str(c)})
        step("ingest_entity_flags",
             (lambda c=c: ingest_entity_flags(c, root, project_root=project_root)),
             params={"catalog": str(c)})
        step("ingest_source_record_map",
             (lambda c=c: ingest_source_record_map(c, root, project_root=project_root)),
             params={"catalog": str(c)})
    step("reconcile_event_trial_numbers", lambda: reconcile_event_trial_numbers(root),
         params={})

    # === Phase 4 — materialized views (feature computation → views) ===
    # Build the trials view, bake the catalog's standard behavioral features
    # (win_stay + lose_switch + the session bundle) per the spec pipeline
    # (DATA_ARCHITECTURE_v0.35.md lines 52-62), then rebuild so the view carries
    # the trial-grain ones. Catalog-driven: only catalogs that declare
    # analysis.wsls_variant are baked. The per-analysis subject_iti_* mediation
    # family is NOT baked here — it is materialized on demand by
    # scripts/bake_features.py.
    step("rebuild_view:trials", lambda: Dataset(root).rebuild_view("trials", run=run),
         params={"view": "trials"})
    for c in catalog_paths:
        with open(c) as _fh:
            _cat = yaml.safe_load(_fh)
        if not (_cat.get("analysis") or {}).get("wsls_variant"):
            continue
        step("bake_behavioral_features", (lambda c=c: _bake_behavioral_features(root, c)),
             params={"catalog": str(c)})
        # Lick + poke aggregate features (reductions of the RAW arrays, baked
        # from the ingest loaders — see _bake_lick_poke_features). Runs before
        # the rebuild so the single rebuild below folds in win_stay/lose_switch
        # AND these. Reads the view with assert_fresh=False, so the WSLS bake's
        # staleness above is not an issue. No-ops for catalogs lacking lick/poke
        # arrays.
        step("bake_lick_poke_features",
             (lambda c=c: _bake_lick_poke_features(root, c, project_root)),
             params={"catalog": str(c)})
        # Rebuild the trials view after EACH bake — not once after the loop.
        # _bake_behavioral_features reads ds.trials() (which asserts the view is
        # fresh), but a bake makes the view stale (entity_features changed). With
        # two or more wsls catalogs, the 2nd bake would otherwise hit
        # StaleViewError — so a full `build_dataset` crashed the moment a second
        # behavioral catalog existed. Rebuilding per-bake keeps the view fresh
        # for the next bake and folds the latest trial-grain features
        # (win_stay, lose_switch) in as columns.
        step("rebuild_view:trials+features",
             lambda: Dataset(root).rebuild_view("trials"),
             params={"view": "trials", "features": True})

    report = validate_canonical_tables(root, raise_on_error=True)

    tables = sorted(p.name for p in (root / "tables").glob("*.parquet"))
    views = sorted(p.name for p in (root / "views").glob("*.parquet")) if (root / "views").exists() else []
    return {"tables": tables, "views": views, "steps": step_count, "validation": report}
