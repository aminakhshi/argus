"""Tests for the baked lick + poke aggregate features.

# SPEC: DATA_ARCHITECTURE_v0.35.md §"entity_features.parquet" — trial-grain
#       scalar features; MIGRATION_PLAN_v0.35.md line 144 — "many-event roles
#       such as licks require reduction or aggregate features".
# SPEC: src/argus/ingest/pipeline.py::_bake_lick_poke_features — reduces the RAW
#       per-trial arrays via the validated mp_analysis.io._derived leaf at
#       ingest, aligned to trial_id = format_interval_id(session, trial_number),
#       and writes entity_features (folded into the trials view).

These guard the two things that can silently break:
  1. the four feature records stay valid + registerable;
  2. the baked per-trial values stay FAITHFUL TO THE LEAF (the bake is exactly
     `_compute_lick_metrics` / `_compute_poke_metrics` on the same raw rows) and
     obey the leaf's structural invariants — checked against the production data
     root, recomputing the leaf from the raw CSVs (no MATLAB dependency).
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from argus.features import (
    LICKS_BEFORE_REWARD_REGISTRY_RECORD,
    LICKS_TOTAL_REGISTRY_RECORD,
    NUM_PRE_TRIAL_POKES_REGISTRY_RECORD,
    TOTAL_POKES_REGISTRY_RECORD,
    clear_registry,
    is_registered,
    register_feature,
)

PROJECT_ROOT = Path(__file__).parent.parent.parent
DATA_ROOT = PROJECT_ROOT / "data"
_REAL_DATA = pytest.mark.skipif(
    not (DATA_ROOT / "views" / "trials.parquet").is_file(),
    reason="trials view not present (run scripts/build_dataset.py first)",
)

_RECORDS = (
    LICKS_TOTAL_REGISTRY_RECORD,
    LICKS_BEFORE_REWARD_REGISTRY_RECORD,
    NUM_PRE_TRIAL_POKES_REGISTRY_RECORD,
    TOTAL_POKES_REGISTRY_RECORD,
)


def test_lick_poke_records_valid_and_registerable():
    """The four records are well-formed trial-grain observed int features."""
    clear_registry()
    try:
        for rec in _RECORDS:
            assert rec.entity_kind == "interval"
            assert rec.public_alias_kind == "trial"
            assert rec.feature_class == "observed"
            assert rec.dtype == "int"
            register_feature(rec)
            assert is_registered(rec.feature_name)
        names = {r.feature_name for r in _RECORDS}
        assert names == {
            "licks_total",
            "licks_before_reward",
            "num_pre_trial_pokes",
            "total_pokes",
        }
    finally:
        clear_registry()


@_REAL_DATA
def test_baked_lick_poke_invariants_on_real_data():
    """Baked values obey the leaf's structural invariants across the store."""
    from argus import Dataset

    ds = Dataset(DATA_ROOT)
    dv = ds.view("trials", flag_policy=None)
    needed = {"licks_total", "licks_before_reward", "num_pre_trial_pokes", "total_pokes"}
    if not needed.issubset(dv.columns):
        pytest.skip("no behavioral catalog with lick/poke arrays in this data root")

    lt = pd.to_numeric(dv["licks_total"], errors="coerce")
    lbr = pd.to_numeric(dv["licks_before_reward"], errors="coerce")
    npp = pd.to_numeric(dv["num_pre_trial_pokes"], errors="coerce")
    tp = pd.to_numeric(dv["total_pokes"], errors="coerce")

    assert lt.notna().any(), "no licks_total baked at all"
    # licks-before-reward never exceeds total licks (leaf invariant).
    both = lt.notna() & lbr.notna()
    assert (lbr[both] <= lt[both]).all(), "licks_before_reward > licks_total"
    assert (lbr[both] >= 0).all() and (lt[lt.notna()] >= 0).all()
    # pre-trial pokes never exceed total pokes; total pokes >= 1 where defined.
    bothp = npp.notna() & tp.notna()
    assert (npp[bothp] <= tp[bothp]).all(), "num_pre_trial_pokes > total_pokes"
    assert (tp[tp.notna()] >= 1).all(), "total_pokes < 1 where defined"


@_REAL_DATA
def test_baked_licks_are_faithful_to_the_leaf():
    """A baked session's licks_total/licks_before_reward equal the leaf
    recomputed from that session's raw CSV (the bake is exactly the leaf)."""
    from argus import Dataset
    from argus.ids import format_interval_id
    from argus.ingest.annotations import (
        _find_beh_csvs,
        _load_trials_for_session,
        _resolve_merged_beh_sources,
    )
    from mp_analysis.io._derived import _compute_lick_metrics

    ds = Dataset(DATA_ROOT)
    dv = ds.view("trials", flag_policy=None)
    if "licks_total" not in dv.columns or not pd.to_numeric(
        dv["licks_total"], errors="coerce"
    ).notna().any():
        pytest.skip("no baked licks in this data root")

    tables = DATA_ROOT / "tables"
    sessions = pd.read_parquet(tables / "sessions.parquet")
    raw_files = pd.read_parquet(tables / "raw_files.parquet")
    ssf = pd.read_parquet(tables / "session_source_files.parquet")
    beh_single = _find_beh_csvs(ssf, raw_files, DATA_ROOT)
    beh_merged = _resolve_merged_beh_sources(ssf, raw_files, DATA_ROOT)

    # Pick the first session that actually has baked lick values.
    dv = dv.assign(_lt=pd.to_numeric(dv["licks_total"], errors="coerce"))
    cand = (
        dv[dv["_lt"].notna()]
        .groupby("session_id")["_lt"].count().sort_values(ascending=False).index
    )
    checked = 0
    for session_id in cand:
        loaded = _load_trials_for_session(str(session_id), beh_single, beh_merged)
        if loaded is None:
            continue
        df, _ = loaded
        if df is None or len(df) == 0:
            continue
        leaf = _compute_lick_metrics(df, cap_outliers=False)
        baked = dv[dv["session_id"] == session_id].set_index("trial_id")
        n_cmp = 0
        for i, trial_num in enumerate(df["trial_number"].to_numpy()):
            tid = format_interval_id(str(session_id), int(trial_num))
            if tid not in baked.index:
                continue
            for col in ("licks_total", "licks_before_reward"):
                leaf_v = leaf[col].to_numpy()[i]
                baked_v = pd.to_numeric(pd.Series([baked.at[tid, col]]), errors="coerce").iloc[0]
                if pd.isna(leaf_v):
                    assert pd.isna(baked_v), f"{tid} {col}: leaf NaN but baked {baked_v}"
                else:
                    assert baked_v == int(round(float(leaf_v))), (
                        f"{tid} {col}: baked {baked_v} != leaf {leaf_v}"
                    )
                    n_cmp += 1
        if n_cmp:
            checked += 1
            break  # one fully-faithful session is sufficient regression coverage
    if checked == 0:
        pytest.skip("could not resolve a raw session to compare against")
