"""Materialize the per-experiment ITI-mediation features (``subject_iti_*``).

The **standard** behavioral features — ``win_stay`` + ``lose_switch`` + the
session-grain bundle (``session_performance`` / ``session_entropy`` /
``session_prob_r`` / ``session_prob_win_stay`` / ``session_prob_lose_switch``) —
are baked by ``build_dataset`` itself, so they're present after a build. This
script materializes the **per-animal ``subject_iti_*`` ITI-mediation family**
(AUC per condition, mediation observed/predicted/direct-effect slots, AUC
pct-change) for an ITI-mediated metric (default ``lose_switch``).

This family is a *per-analysis, condition-pair-specific* modeled output — it is
not part of the build and is materialized on demand here, through **one
``AnalysisRun`` per catalog**, recording full provenance. If the standard
features happen to be missing (e.g. a data root built before they were folded
into ``build_dataset``), this script bakes them first as a safety net.

Usage
-----
    python scripts/bake_features.py                                  # all catalogs
    python scripts/bake_features.py --catalog catalogs/clonidine_pilot.yaml
    python scripts/bake_features.py --catalog ... --baseline none --treatment clon
    python scripts/bake_features.py --catalog ... --no-subject       # only (re)bake the standard set
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

import mp_analysis.catalog as mp_catalog
from argus import (
    Dataset,
    Selection,
    compute_lose_switch,
    compute_session_entropy,
    compute_session_performance,
    compute_session_prob_lose_switch,
    compute_session_prob_r,
    compute_session_prob_win_stay,
    compute_subject_iti_auc,
    compute_subject_iti_auc_pct_change,
    compute_subject_iti_mediation,
    resolve_data_root,
)
from argus.ingest import discover_catalogs
from argus.tables import read_table

PROJECT_ROOT = Path(__file__).resolve().parents[1]

# Condition names that, when present, are treated as the control/baseline arm
# unless the caller overrides with --baseline.
_CONTROL_NAMES = {
    "none", "control", "baseline", "saline", "veh", "vehicle", "sham",
    "ctrl", "pre", "no_drug", "nodrug",
}


def _pick_baseline_treatments(conditions, baseline_arg, treatment_arg):
    """Resolve (baseline, [treatments]) from CLI args or a control-name heuristic.

    Returns ``(None, [])`` when no sensible baseline/treatment split exists
    (e.g. a single condition), signalling that mediation/pct-change is skipped.
    """
    conds = list(conditions)
    if baseline_arg is not None:
        baseline = baseline_arg
        treatments = (
            [treatment_arg] if treatment_arg is not None
            else [c for c in conds if c != baseline]
        )
        return baseline, treatments
    baseline = next((c for c in conds if c.lower() in _CONTROL_NAMES), None)
    if baseline is None or len(conds) < 2:
        return None, []
    return baseline, [c for c in conds if c != baseline]


def bake_catalog(
    catalog_path: Path,
    data_root: Path,
    *,
    do_subject: bool = True,
    metric: str = "lose_switch",
    baseline_arg: str | None = None,
    treatment_arg: str | None = None,
) -> None:
    """Materialize the standard behavioral features for one catalog's experiment."""
    catalog = mp_catalog.load_catalog(catalog_path)
    defaults = mp_catalog.get_analysis_defaults(catalog)
    variant = defaults["wsls_variant"]
    entropy_window = defaults["entropy_window"]
    enrolled = sorted(mp_catalog.get_animals(catalog))
    conditions = sorted((catalog.get("conditions") or {}).get("values", {}).keys())

    if not enrolled:
        print(f"  [skip] {catalog_path.name}: no enrolled animals")
        return

    ds = Dataset(data_root)
    sel = ds.trials(
        where=f"animal_id in {enrolled!r}", flag_policy="default_view_v1"
    )
    n_trials = len(sel.ids)
    print(
        f"  catalog={catalog['id']!r}  animals={len(enrolled)}  "
        f"trials={n_trials:,}  variant={variant!r}  conditions={conditions}"
    )
    if n_trials == 0:
        print("  [skip] no trials resolved for enrolled animals (build the dataset first?)")
        return

    # Session-grain selection (the compute_session_* functions require
    # kind='session') = the enrolled experiment's sessions.
    session_ids = sorted(str(s) for s in sel.table()["session_id"].unique())
    sess_sel = Selection(
        kind="session", ids=np.array(session_ids),
        label="bake_sessions", _dataset=ds,
    )

    # Is the standard Tier-1 set already baked? (build_dataset normally bakes
    # win_stay + lose_switch + the session bundle.)
    _standard = {"lose_switch", "session_performance", "session_entropy",
                 "session_prob_r", "session_prob_win_stay", "session_prob_lose_switch"}
    try:
        _registered = set(read_table(data_root, "feature_registry")["feature_name"].astype(str))
    except Exception:
        _registered = set()
    _have_standard = _standard <= _registered

    run = ds.begin_run(
        name="bake_features",
        parameters={
            "catalog": str(catalog_path),
            "variant": variant,
            "entropy_window": entropy_window,
            "metric": metric,
            "tier": "1" if not do_subject else "2(+1 if missing)",
        },
    )

    # ---- Tier 1: standard behavioral features ----------------------------
    # build_dataset already bakes these; (re)bake only when they're missing, or
    # when --no-subject asks for a standalone standard refresh.
    baked_standard = False
    if not do_subject or not _have_standard:
        baked = [
            ("lose_switch", compute_lose_switch(ds, sel, run=run, variant=variant)),
            ("session_performance", compute_session_performance(ds, sess_sel, run=run)),
            ("session_entropy", compute_session_entropy(ds, sess_sel, run=run, entropy_window=entropy_window)),
            ("session_prob_r", compute_session_prob_r(ds, sess_sel, run=run)),
            ("session_prob_win_stay", compute_session_prob_win_stay(ds, sess_sel, run=run)),
            ("session_prob_lose_switch", compute_session_prob_lose_switch(ds, sess_sel, run=run)),
        ]
        for name, ver in baked:
            print(f"    [standard] {name:26s} -> {ver}")
        baked_standard = True
    else:
        print("    [standard] already baked by build_dataset — skipping")

    if not do_subject:
        run_id = run.finish(notes=f"Standard behavioral feature (re)bake for {catalog['id']}.")
        print(f"  done -> AnalysisRun {run_id}")
        return

    # ---- Tier 2: per-animal subject_iti_* (the script's primary job) -------
    baseline, treatments = _pick_baseline_treatments(conditions, baseline_arg, treatment_arg)
    iti_block = (defaults.get("iti") or {}).get(metric)
    if iti_block and conditions:
        # subject_iti reads lose_switch as a view column. If we just (re)baked it,
        # rebuild the view to fold it in (the B1 recipe) and re-select; otherwise
        # build_dataset already folded it.
        if baked_standard:
            ds.rebuild_view("trials")
            sel = ds.trials(
                where=f"animal_id in {enrolled!r}", flag_policy="default_view_v1"
            )

        for cond in conditions:
            ver = compute_subject_iti_auc(
                ds, sel, run=run, metric=metric, condition=cond, iti_params=iti_block
            )
            print(f"    [subject_iti] subject_iti_auc[{cond}]     -> {ver}")

        if baseline and treatments:
            for treat in treatments:
                med = compute_subject_iti_mediation(
                    ds, sel, run=run, metric=metric,
                    baseline_condition=baseline, treatment_condition=treat,
                    iti_params=iti_block,
                )
                pct = compute_subject_iti_auc_pct_change(
                    ds, sel, run=run, metric=metric,
                    baseline_condition=baseline, treatment_condition=treat,
                    iti_params=iti_block,
                )
                print(
                    f"    [subject_iti] mediation/pct_change ({baseline}->{treat}) "
                    f"-> {len(med) if hasattr(med, '__len__') else med} slots; pct {pct}"
                )
        else:
            print(
                "    [subject_iti] mediation/pct_change skipped — no baseline/treatment "
                "split (pass --baseline/--treatment to force)"
            )
    else:
        print(
            "    [subject_iti] skipped — catalog has no conditions or no "
            f"analysis.iti[{metric!r}] params"
        )

    run_id = run.finish(notes=f"subject_iti ITI-mediation bake for {catalog['id']}.")
    print(f"  done -> AnalysisRun {run_id}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--catalog", action="append", dest="catalogs",
        help="Catalog YAML to bake. Repeatable. Defaults to all catalogs under catalogs/.",
    )
    parser.add_argument(
        "--root", default=str(resolve_data_root(project_root=PROJECT_ROOT)),
        help="Dataset root (default: $ARGUS_DATA_ROOT, else <project_root>/data).",
    )
    parser.add_argument("--metric", default="lose_switch",
                        help="ITI-mediated metric for Tier 2 (default: lose_switch).")
    parser.add_argument("--baseline", default=None,
                        help="Baseline condition for mediation/pct-change (else heuristic).")
    parser.add_argument("--treatment", default=None,
                        help="Treatment condition for mediation/pct-change (else all non-baseline).")
    parser.add_argument("--no-subject", action="store_true",
                        help="Only (re)bake the standard behavioral features; skip subject_iti_*.")
    args = parser.parse_args()

    catalogs = args.catalogs
    if catalogs is None:
        catalogs = [str(p) for p in discover_catalogs(PROJECT_ROOT / "catalogs")]
    data_root = Path(args.root)

    print(f"Baking features into {data_root} for {len(catalogs)} catalog(s):")
    failures = []
    for c in catalogs:
        cat_path = Path(c)
        if not cat_path.is_absolute():
            cat_path = PROJECT_ROOT / cat_path
        try:
            bake_catalog(
                cat_path, data_root,
                do_subject=not args.no_subject,
                metric=args.metric,
                baseline_arg=args.baseline,
                treatment_arg=args.treatment,
            )
        except Exception as exc:  # noqa: BLE001 — report per-catalog, keep going
            print(f"  [FAIL] {cat_path.name}: {type(exc).__name__}: {exc}")
            failures.append((cat_path.name, exc))

    if failures:
        print(f"\n{len(failures)} catalog(s) failed: {[f[0] for f in failures]}")
        return 1
    print("\nAll feature bakes complete.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
