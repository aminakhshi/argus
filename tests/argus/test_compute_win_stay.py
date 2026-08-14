"""Tests for compute_win_stay + Dataset.features + where(...) fall-through.

# SPEC: ROADMAP §5 Phase 6 line 290 — "compute_win_stay(ds, selection) →
#       entity_features.parquet rows" as first registered analysis function
# SPEC: ROADMAP §5 Phase 6 line 305 (Acceptance gate) — compute_win_stay
#       writes via AnalysisRunHandle; reading back through trials view
#       reproduces win_stay column from Phase 0 baseline
# SPEC: ANALYSIS_OPERATIONS_v0.35.md §"Features" lines 436-454
# SPEC: ANALYSIS_OPERATIONS_v0.35.md lines 238-243 — "Third win-stay trial
#       in each block" (the ADR-030 case-1 chain)
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from argus import Dataset, Selection
from argus.features import (
    WIN_STAY_REGISTRY_RECORD,
    clear_registry,
    compute_win_stay,
    is_registered,
)
from mp_analysis.metrics import add_wsls


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _clean_registry():
    clear_registry()
    yield
    clear_registry()


def _make_synthetic_dataset(tmp_path: Path) -> Dataset:
    """Build a tmp_path Dataset with a synthetic trials view + manifest.

    Two sessions, three blocks, ~12 trials with known choice/outcome so
    we can hand-verify the win_stay column. Covers session boundaries
    (first trial NaN), wins, losses, stays, switches.
    """
    tables = tmp_path / "tables"
    views = tmp_path / "views"
    tables.mkdir()
    views.mkdir()

    # animals + minimal stub
    pd.DataFrame(
        {
            "animal_id": ["P3316"],
            "group_id": ["test_exp/clon"],
            "species": ["rat"],
            "sex": ["male"],
            "date_of_birth": ["2023-06-01"],
            "age_at_start_days": [180.0],
            "weight_at_start_g": [320.0],
            "genotype": [None],
            "surgery_date": [None],
            "notes": [None],
        }
    ).to_parquet(tables / "animals.parquet", index=False)

    # Synthetic trials. Two sessions × 6 trials. Three blocks: 2 in S001, 1 in S002.
    # Hand-picked choices and outcomes to give a varied win_stay pattern.
    trials = pd.DataFrame(
        [
            # session S001, block B1: 3 trials
            {"trial_id": "T01", "session_id": "S001", "block_id": "B1",
             "trial_number_in_session": 1, "trial_number_in_block": 1,
             "choice": "L", "reward_delivered": True},
            {"trial_id": "T02", "session_id": "S001", "block_id": "B1",
             "trial_number_in_session": 2, "trial_number_in_block": 2,
             "choice": "L", "reward_delivered": True},   # prev win, stayed → ws=True
            {"trial_id": "T03", "session_id": "S001", "block_id": "B1",
             "trial_number_in_session": 3, "trial_number_in_block": 3,
             "choice": "R", "reward_delivered": False},  # prev win, switched → ws=False
            # session S001, block B2: 3 trials
            {"trial_id": "T04", "session_id": "S001", "block_id": "B2",
             "trial_number_in_session": 4, "trial_number_in_block": 1,
             "choice": "L", "reward_delivered": True},   # prev loss → ws=NaN (no row)
            {"trial_id": "T05", "session_id": "S001", "block_id": "B2",
             "trial_number_in_session": 5, "trial_number_in_block": 2,
             "choice": "L", "reward_delivered": True},   # prev win, stayed → ws=True
            {"trial_id": "T06", "session_id": "S001", "block_id": "B2",
             "trial_number_in_session": 6, "trial_number_in_block": 3,
             "choice": "L", "reward_delivered": True},   # prev win, stayed → ws=True
            # session S002, block B3: 6 trials
            {"trial_id": "T07", "session_id": "S002", "block_id": "B3",
             "trial_number_in_session": 1, "trial_number_in_block": 1,
             "choice": "R", "reward_delivered": True},   # first of session → ws=NaN
            {"trial_id": "T08", "session_id": "S002", "block_id": "B3",
             "trial_number_in_session": 2, "trial_number_in_block": 2,
             "choice": "R", "reward_delivered": True},   # prev win, stayed → ws=True
            {"trial_id": "T09", "session_id": "S002", "block_id": "B3",
             "trial_number_in_session": 3, "trial_number_in_block": 3,
             "choice": "L", "reward_delivered": False},  # prev win, switched → ws=False
            {"trial_id": "T10", "session_id": "S002", "block_id": "B3",
             "trial_number_in_session": 4, "trial_number_in_block": 4,
             "choice": "R", "reward_delivered": True},   # prev loss → ws=NaN
            {"trial_id": "T11", "session_id": "S002", "block_id": "B3",
             "trial_number_in_session": 5, "trial_number_in_block": 5,
             "choice": "R", "reward_delivered": True},   # prev win, stayed → ws=True
            {"trial_id": "T12", "session_id": "S002", "block_id": "B3",
             "trial_number_in_session": 6, "trial_number_in_block": 6,
             "choice": "L", "reward_delivered": True},   # prev win, switched → ws=False
        ]
    )
    # Add the rest of TrialsViewSchema's required columns with sane defaults.
    trials["animal_id"] = "P3316"
    trials["group_id"] = "test_exp/clon"
    trials["task_id"] = "matching_pennies"
    trials["condition"] = "clon"
    trials["trial_number_in_animal"] = trials["trial_number_in_session"]  # one session each is fine
    trials["session_number_in_animal"] = trials["session_id"].map({"S001": 1, "S002": 2})
    trials["block_number_in_session"] = (
        trials.groupby("session_id")["block_id"]
        .transform(lambda s: s.astype("category").cat.codes + 1)
        .astype("int64")
    )
    trials["trial_number_in_session"] = trials["trial_number_in_session"].astype("int64")
    trials["trial_number_in_block"] = trials["trial_number_in_block"].astype("int64")
    trials["trial_number_in_animal"] = trials["trial_number_in_animal"].astype("int64")
    trials["session_number_in_animal"] = trials["session_number_in_animal"].astype("int64")
    trials["trials_since_block_start"] = (
        trials["trial_number_in_block"] - 1
    ).astype("int64")
    trials["session_elapsed_time_s"] = trials["trial_number_in_session"].astype(float) * 5.0
    trials["reinforcement_time_s"] = trials["session_elapsed_time_s"] + 2.0
    trials["iti_s"] = 5.0
    trials["log_iti_s"] = float(np.log(5.0))
    trials["np_delay_time_s"] = 0.5
    trials["reward_delay_time_s"] = 0.3
    trials["response_time_s"] = 1.0
    trials["sampled_both_wells"] = 0.0
    trials["trial_flags"] = [tuple() for _ in range(len(trials))]

    trials.to_parquet(views / "trials.parquet", index=False)

    # Minimal view_manifest so Dataset.view() doesn't choke when other
    # tests probe it. assert_fresh=False is used by compute_win_stay.
    manifest = pd.DataFrame(
        {
            "view_name": ["trials"],
            "view_build_id": ["VIEW_test_001"],
            "schema_version": ["v0.35"],
            "source_table_hashes_json": ["{}"],
            "feature_versions_json": [None],
            "flag_policy_id": ["default_view_v1"],
            "built_at": ["2026-05-19T00:00:00Z"],
            "built_by": ["test"],
            "notes": [None],
        }
    )
    manifest.to_parquet(tables / "view_manifest.parquet", index=False)

    return Dataset(tmp_path)


def _expected_win_stay(trials_df: pd.DataFrame) -> pd.Series:
    """Reference implementation: legacy add_wsls path on synthetic trials."""
    df = trials_df.copy().sort_values(["session_id", "trial_number_in_session"])
    df["well_id"] = df["choice"]
    df["error_flg"] = (~df["reward_delivered"].astype(bool)).astype(int)
    df = add_wsls(df, variant="all")
    return df.set_index("trial_id")["win_stay"]


# ---------------------------------------------------------------------------
# Phase 6 close-out audit Blocker 1: variant identity in compute_win_stay
# ---------------------------------------------------------------------------


def test_compute_win_stay_requires_explicit_variant(tmp_path: Path):
    """Blocker 1: calling compute_win_stay without ``variant=`` must fail
    loudly. The previous silent default of ``variant='all'`` produced
    216 extra defined rows on sampled_both_wells trials for the
    clonidine_pilot catalog (which sets ``wsls_variant: NoMultWellResp``).
    """
    ds = _make_synthetic_dataset(tmp_path)
    sel = Selection(
        kind="trial",
        ids=np.array([f"T{i:02d}" for i in range(1, 13)]),
        label="all",
        _dataset=ds,
    )
    run = ds.begin_run(name="ws_test", parameters={})
    with pytest.raises(TypeError, match="'variant' is a required keyword"):
        compute_win_stay(ds, sel, run=run)  # type: ignore[call-arg]


def test_compute_win_stay_encodes_variant_in_feature_version(tmp_path: Path):
    """Blocker 1: variant is baked into ``feature_version`` as
    ``f"v1+{variant}"`` so the (entity_kind, entity_id, feature_name,
    feature_version) tuple uniquely identifies which Matlab variant
    produced each row. Two bakes with different variants therefore land
    in distinct rows rather than overwriting each other.
    """
    ds = _make_synthetic_dataset(tmp_path)
    sel = Selection(
        kind="trial",
        ids=np.array([f"T{i:02d}" for i in range(1, 13)]),
        label="all",
        _dataset=ds,
    )

    run_a = ds.begin_run(name="ws_all", parameters={"variant": "all"})
    v_a = compute_win_stay(ds, sel, run=run_a, variant="all")
    run_a.finish()
    run_b = ds.begin_run(name="ws_nmwr", parameters={"variant": "NoMultWellResp"})
    v_b = compute_win_stay(ds, sel, run=run_b, variant="NoMultWellResp")
    run_b.finish()

    assert v_a == "v1+all"
    assert v_b == "v1+NoMultWellResp"

    # Round-trip via canonical reader: both variants coexist on disk.
    from argus.tables import read_table
    ef = read_table(ds.root, "entity_features")
    versions = set(
        ef[ef["feature_name"] == "win_stay"]["feature_version"].astype(str)
    )
    assert versions == {"v1+all", "v1+NoMultWellResp"}


# ---------------------------------------------------------------------------
# compute_win_stay — math correctness
# ---------------------------------------------------------------------------


def test_compute_win_stay_registers_feature(tmp_path: Path):
    ds = _make_synthetic_dataset(tmp_path)
    sel = Selection(
        kind="trial",
        ids=np.array([f"T{i:02d}" for i in range(1, 13)]),
        label="all",
        _dataset=ds,
    )
    run = ds.begin_run(name="ws_test", parameters={})
    compute_win_stay(ds, sel, run=run, variant="all")
    assert is_registered("win_stay")
    from argus.features import get_feature

    rec = get_feature("win_stay")
    assert rec == WIN_STAY_REGISTRY_RECORD


def test_compute_win_stay_writes_only_defined_trials(tmp_path: Path):
    """Trials where prev was loss / first of session should not get rows."""
    ds = _make_synthetic_dataset(tmp_path)
    sel = Selection(
        kind="trial",
        ids=np.array([f"T{i:02d}" for i in range(1, 13)]),
        label="all",
        _dataset=ds,
    )
    run = ds.begin_run(name="ws_test", parameters={})
    compute_win_stay(ds, sel, run=run, variant="all")
    run.finish()

    part = (
        tmp_path
        / "tables"
        / "entity_features"
        / f"run_id={run.run_id}"
        / "part-000.parquet"
    )
    rows = pd.read_parquet(part)
    # T01 (first of S001), T04 (prev loss), T07 (first of S002), T10 (prev loss)
    # are undefined → no rows for these 4.
    written_ids = set(rows["entity_id"].astype(str).tolist())
    assert "T01" not in written_ids
    assert "T04" not in written_ids
    assert "T07" not in written_ids
    assert "T10" not in written_ids
    # The other 8 should all be present.
    assert written_ids == {"T02", "T03", "T05", "T06", "T08", "T09", "T11", "T12"}


def test_compute_win_stay_values_match_add_wsls_reference(tmp_path: Path):
    """Acceptance-gate-style equality check on synthetic data via FEATURES API.

    Per ROADMAP:305: compute_win_stay → write → read back must reproduce
    the legacy add_wsls path's win_stay column for the defined trials.
    This test reads via ``ds.features()`` (the features-API path).
    The view-baked path is tested separately by
    ``test_compute_win_stay_baked_into_view_after_rebuild``.
    """
    ds = _make_synthetic_dataset(tmp_path)
    trials_df = ds.view("trials", assert_fresh=False, flag_policy=None)
    expected = _expected_win_stay(trials_df).dropna().astype(bool)

    sel = Selection(
        kind="trial",
        ids=np.array([f"T{i:02d}" for i in range(1, 13)]),
        label="all",
        _dataset=ds,
    )
    run = ds.begin_run(name="ws_test", parameters={})
    compute_win_stay(ds, sel, run=run, variant="all")
    run.finish()

    argus_df = ds.features(sel, "win_stay")  # one row per selection.ids, NaN for undefined
    argus_series = argus_df.set_index("entity_id")["win_stay"]
    defined = argus_series.dropna().astype(bool)

    assert defined.equals(expected.reindex(defined.index))
    assert set(defined.index) == set(expected.index)


def test_assert_fresh_detects_features_written_after_view_build(tmp_path: Path):
    """After compute_win_stay writes feature rows, the existing view's
    manifest is stale because feature_versions_json doesn't mention the
    new feature. ``assert_fresh`` must catch this and direct the user
    to ``rebuild_view``.

    SPEC: ANALYSIS_OPERATIONS:593 — stale views raise rather than
    silently return old data.
    """
    from argus.errors import StaleViewError

    ds = _make_synthetic_dataset(tmp_path)
    # Synthetic fixture wrote a view_manifest row with feature_versions_json=null.
    # Before features are written, assert_fresh succeeds.
    ds.assert_fresh("trials")

    sel = Selection(
        kind="trial",
        ids=np.array([f"T{i:02d}" for i in range(1, 13)]),
        label="all",
        _dataset=ds,
    )
    run = ds.begin_run(name="ws_view_bake", parameters={})
    compute_win_stay(ds, sel, run=run, variant="all")
    run.finish()

    # Now win_stay is in entity_features but not in the view's
    # feature_versions_json → view is stale.
    with pytest.raises(StaleViewError, match="feature:win_stay"):
        ds.assert_fresh("trials")


def test_compute_win_stay_canonicalizes_to_interval_entity_kind(tmp_path: Path):
    """Trials are stored as entity_kind='interval' in entity_features."""
    ds = _make_synthetic_dataset(tmp_path)
    sel = Selection(
        kind="trial",
        ids=np.array(["T01", "T02"]),
        label="test",
        _dataset=ds,
    )
    run = ds.begin_run(name="ws_test", parameters={})
    compute_win_stay(ds, sel, run=run, variant="all")
    run.finish()

    part = pd.read_parquet(
        tmp_path / "tables" / "entity_features" / f"run_id={run.run_id}" / "part-000.parquet"
    )
    assert set(part["entity_kind"].unique()) == {"interval"}


def test_compute_win_stay_rejects_non_trial_kind(tmp_path: Path):
    ds = _make_synthetic_dataset(tmp_path)
    sel = Selection(kind="event", ids=np.array(["E1"]), _dataset=ds)
    run = ds.begin_run(name="ws_test", parameters={})
    with pytest.raises(ValueError, match="kind='trial'"):
        compute_win_stay(ds, sel, run=run, variant="all")


def test_compute_win_stay_rejects_unknown_variant(tmp_path: Path):
    ds = _make_synthetic_dataset(tmp_path)
    sel = Selection(kind="trial", ids=np.array(["T01"]), _dataset=ds)
    run = ds.begin_run(name="ws_test", parameters={})
    with pytest.raises(ValueError, match="variant="):
        compute_win_stay(ds, sel, run=run, variant="alchemical")


def test_compute_win_stay_accepts_all_three_canonical_variants(tmp_path: Path):
    """All three Matlab Trial.computeWSLS variants are accepted."""
    ds = _make_synthetic_dataset(tmp_path)
    sel = Selection(
        kind="trial",
        ids=np.array([f"T{i:02d}" for i in range(1, 13)]),
        label="all",
        _dataset=ds,
    )
    for variant in ("all", "NoMultWellResp", "BasedOnOutOfTrialResp"):
        run = ds.begin_run(name=f"ws_{variant}", parameters={"variant": variant})
        compute_win_stay(ds, sel, run=run, variant=variant)
        run.finish()


# ---------------------------------------------------------------------------
# Dataset.features — partition read + version resolution
# ---------------------------------------------------------------------------


def test_dataset_features_reads_back_written_partition(tmp_path: Path):
    ds = _make_synthetic_dataset(tmp_path)
    sel = Selection(
        kind="trial",
        ids=np.array([f"T{i:02d}" for i in range(1, 13)]),
        label="all",
        _dataset=ds,
    )
    run = ds.begin_run(name="ws_test", parameters={})
    compute_win_stay(ds, sel, run=run, variant="all")
    run.finish()

    df = ds.features(sel, "win_stay")
    assert list(df.columns) == ["entity_id", "win_stay"]
    assert len(df) == 12
    # Only 8 trials have win_stay defined; the rest are NaN.
    defined_count = df["win_stay"].notna().sum()
    assert defined_count == 8


def test_dataset_features_returns_nan_when_no_partitions(tmp_path: Path):
    from argus.features import WIN_STAY_REGISTRY_RECORD, register_feature

    register_feature(WIN_STAY_REGISTRY_RECORD)
    ds = _make_synthetic_dataset(tmp_path)
    sel = Selection(
        kind="trial", ids=np.array(["T01", "T02"]), label="t", _dataset=ds
    )
    df = ds.features(sel, "win_stay")
    assert len(df) == 2
    assert df["win_stay"].isna().all()


def test_dataset_features_resolves_latest_version_across_runs(tmp_path: Path):
    ds = _make_synthetic_dataset(tmp_path)
    sel = Selection(
        kind="trial",
        ids=np.array(["T02", "T03"]),
        label="test",
        _dataset=ds,
    )
    # First run: write v1 with one set of values
    run1 = ds.begin_run(name="v1", parameters={})
    compute_win_stay(ds, sel, run=run1, variant="all", version="v1")
    run1.finish()
    # Second run: write v2 with another (overlapping) set of trials
    run2 = ds.begin_run(name="v2", parameters={})
    compute_win_stay(ds, sel, run=run2, variant="all", version="v2")
    run2.finish()

    df_latest = ds.features(sel, "win_stay")  # version=None → latest
    df_pinned_v1 = ds.features(sel, "win_stay", version="v1")
    df_pinned_v2 = ds.features(sel, "win_stay", version="v2")

    # v1 and v2 should contain same values (deterministic math), so
    # round-trip identity is the cleanest check.
    assert df_latest["win_stay"].tolist() == df_pinned_v2["win_stay"].tolist()
    assert df_pinned_v1["win_stay"].tolist() == df_pinned_v2["win_stay"].tolist()


# ---------------------------------------------------------------------------
# where(...) features fall-through + ADR-030 case-1 chain
# ---------------------------------------------------------------------------


def test_where_falls_through_to_features_for_win_stay(tmp_path: Path):
    ds = _make_synthetic_dataset(tmp_path)
    all_sel = Selection(
        kind="trial",
        ids=np.array([f"T{i:02d}" for i in range(1, 13)]),
        label="all",
        _dataset=ds,
    )
    run = ds.begin_run(name="ws", parameters={})
    compute_win_stay(ds, all_sel, run=run, variant="all")
    run.finish()

    wins = all_sel.where(win_stay=True)
    # From the synthetic data: True trials are T02, T05, T06, T08, T11.
    assert set(wins.ids) == {"T02", "T05", "T06", "T08", "T11"}


def test_where_undefined_win_stay_drops_trial(tmp_path: Path):
    ds = _make_synthetic_dataset(tmp_path)
    all_sel = Selection(
        kind="trial",
        ids=np.array(["T01", "T02"]),  # T01 is NaN, T02 is True
        label="pair",
        _dataset=ds,
    )
    run = ds.begin_run(name="ws", parameters={})
    compute_win_stay(ds, all_sel, run=run, variant="all")
    run.finish()

    wins = all_sel.where(win_stay=True)
    assert list(wins.ids) == ["T02"]


def test_adr030_case1_third_win_stay_per_block(tmp_path: Path):
    """ADR-030 case-1: `ds.trials(...).where(win_stay=True).nth_within(...)`.

    The synthetic data has just one win_stay-True trial per block in B1
    (T02) and a chain in B2 (T05, T06), so n=2 is the cleanest discriminator:
    n=2 should return {T06}.
    """
    ds = _make_synthetic_dataset(tmp_path)
    all_sel = Selection(
        kind="trial",
        ids=np.array([f"T{i:02d}" for i in range(1, 13)]),
        label="all",
        _dataset=ds,
    )
    run = ds.begin_run(name="ws", parameters={})
    compute_win_stay(ds, all_sel, run=run, variant="all")
    run.finish()

    # Use trial_number_in_session for ordering since synthetic
    # trial_number_in_block already matches it 1:1 per block.
    second_ws = all_sel.where(win_stay=True).nth_within(
        parent="block", n=2, order_by="trial_number_in_block"
    )
    # Per block: B1 has only T02 win_stay=True (no 2nd); B2 has T05, T06
    # win_stay=True → 2nd is T06; B3 has T08, T11 win_stay=True → 2nd is T11.
    assert set(second_ws.ids) == {"T06", "T11"}


# ---------------------------------------------------------------------------
# Real-data ADR-030 case-1 acceptance check (skipped without trials view)
# ---------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).parent.parent.parent
DATA_ROOT = PROJECT_ROOT / "data"
_REAL_DATA = pytest.mark.skipif(
    not (DATA_ROOT / "views" / "trials.parquet").is_file(),
    reason="trials view not present (run build_trials_view first)",
)


@_REAL_DATA
def test_adr030_case1_against_real_clonidine_pilot(tmp_path: Path):
    """ADR-030 case-1 hard acceptance check on data/views/trials.parquet.

    Runs the canonical three-liner
    ``ds.trials(task='matching_pennies').where(win_stay=True)
       .nth_within(parent='block', n=3, order_by='trial_number_in_block')``
    against real data and asserts it matches the legacy
    ``add_wsls + filter + groupby(block).nth(2)`` path.

    Per PROGRESS.md RIGHT NOW (2026-05-15 entry) this is the carried-
    forward acceptance check from Phase 5's ADR-030 v2 partial-gate
    close-out.
    """
    # Build an isolated dataset root that points at the project's real
    # tables/views but uses a tmp_path subdir for entity_features so we
    # don't pollute data/tables.
    import shutil

    iso_root = tmp_path / "iso"
    iso_root.mkdir()
    (iso_root / "tables").mkdir()
    (iso_root / "views").mkdir()
    # Copy real canonical tables in. Skip the run-partitioned directories
    # (entity_features/, analysis_runs/) — this test demonstrates the
    # "no features baked → write → stale → rebuild → fresh" cycle, and
    # bringing along the production-baked features would short-circuit
    # the staleness assertion below. Also wipe feature_versions_json on
    # the trials view_manifest row so assert_fresh starts clean against
    # an empty entity_features set.
    for p in (DATA_ROOT / "tables").iterdir():
        if p.is_file():
            shutil.copy(p, iso_root / "tables" / p.name)
    shutil.copy(
        DATA_ROOT / "views" / "trials.parquet",
        iso_root / "views" / "trials.parquet",
    )
    # Simulate "view built, no features baked yet" — the state this
    # test was originally written against (pre-Phase-6-close-out F1,
    # when the real data root had no baked win_stay). Clear
    # feature_versions_json AND rewrite view_build_id so the
    # idempotency guard in _append_view_manifest_row does not skip the
    # post-rebuild manifest append (the real-root build_id collides
    # with the post-rebuild build_id since both derive from
    # feature_versions={"win_stay":"v1"}).
    _vm_path = iso_root / "tables" / "view_manifest.parquet"
    _vm = pd.read_parquet(_vm_path)
    _trials_mask = _vm["view_name"] == "trials"
    # Collapse to a single sentinel row so build_id stays unique.
    _vm = pd.concat(
        [
            _vm[~_trials_mask],
            _vm[_trials_mask].iloc[[-1]].assign(
                view_build_id="VIEW_test_iso_pre_bake",
                feature_versions_json=None,
            ),
        ],
        ignore_index=True,
    )
    _vm.to_parquet(_vm_path, index=False)

    ds = Dataset(iso_root)

    # Phase-6 close-out audit Blocker 1: variant must match the catalog
    # so the ARGUS-side three-liner (which reads the view's baked
    # win_stay column when present, via Selection.where) and the legacy
    # add_wsls path use the same variant. clonidine_pilot.yaml declares
    # wsls_variant=NoMultWellResp.
    import yaml as _yaml
    _cat = _yaml.safe_load(
        (PROJECT_ROOT / "catalogs" / "clonidine_pilot.yaml").read_text()
    )
    _variant = _cat["analysis"]["wsls_variant"]

    # ARGUS path — uses the default-flag-filtered Selection.
    sel = ds.trials(task="matching_pennies")
    if len(sel) == 0:
        pytest.skip("No matching_pennies trials in real trials view.")
    run = ds.begin_run(name="adr030_case1", parameters={"task": "matching_pennies", "variant": _variant})
    compute_win_stay(ds, sel, run=run, variant=_variant)
    run.finish()
    argus_third = sel.where(win_stay=True).nth_within(
        parent="block", n=3, order_by="trial_number_in_block"
    )
    argus_third_ids = set(str(x) for x in argus_third.ids)

    # Legacy reference path — given the SAME trial set ARGUS saw, so the
    # comparison isolates math+chain logic from flag-policy pre-filtering.
    trials_df = ds.view("trials", assert_fresh=False, flag_policy=None)
    leg = trials_df[trials_df["trial_id"].isin(set(str(i) for i in sel.ids))].copy()
    leg["well_id"] = leg["choice"]
    leg["error_flg"] = (~leg["reward_delivered"].astype(bool)).astype(int)
    leg = add_wsls(leg, variant=_variant)
    leg = leg.dropna(subset=["block_id", "trial_number_in_block"])
    leg_wins = leg[leg["win_stay"] == 1.0].sort_values(
        ["block_id", "trial_number_in_block"], kind="stable"
    )
    legacy_third = leg_wins.groupby("block_id", sort=False).nth(2)
    legacy_third_ids = set(legacy_third["trial_id"].tolist())

    assert argus_third_ids == legacy_third_ids, (
        f"ARGUS and legacy paths differ on real data. "
        f"ARGUS-only: {sorted(argus_third_ids - legacy_third_ids)[:5]}; "
        f"legacy-only: {sorted(legacy_third_ids - argus_third_ids)[:5]}."
    )

    # Phase 6 view-baked acceptance gate (DATA_ARCHITECTURE:731 step 4):
    # rebuild_view should bake win_stay into ds.view('trials') with values
    # matching the legacy add_wsls path. This is the canonical
    # scientist-facing read path.
    import json

    from argus.errors import StaleViewError

    # After compute_win_stay wrote features, the existing view is stale.
    with pytest.raises(StaleViewError, match="feature:win_stay"):
        ds.assert_fresh("trials")

    # Rebuild folds win_stay into the trials.parquet file.
    build_id = ds.rebuild_view("trials")
    assert build_id.startswith("VIEW_")
    ds.assert_fresh("trials")

    view_df = ds.view("trials", assert_fresh=False, flag_policy=None)
    assert "win_stay" in view_df.columns

    # Spot-check: view-baked win_stay matches the legacy reference for the
    # trials we already verified above (the case-1 third-win-stay set).
    baked = view_df.set_index("trial_id")["win_stay"]
    for trial_id in list(legacy_third_ids)[:10]:
        # Each of these trial_ids is a win_stay=True row in legacy.
        assert bool(baked.loc[trial_id]) is True, (
            f"View-baked win_stay disagrees with legacy at {trial_id!r}"
        )

    # view_manifest records the baked feature version. Phase-6 close-out
    # audit Blocker 1: variant is baked into feature_version as
    # f"v1+{variant}".
    manifest = pd.read_parquet(ds.tables_dir / "view_manifest.parquet")
    latest_trials = manifest[manifest["view_name"] == "trials"].iloc[-1]
    fv = json.loads(latest_trials["feature_versions_json"])
    assert fv == {"win_stay": f"v1+{_variant}"}


@_REAL_DATA
def test_baked_win_stay_uses_catalog_variant_on_real_data(tmp_path: Path):
    """Phase 6 close-out audit Blocker 1: bake matches catalog variant.

    The production data root (data/) has the canonical Phase 6 bake.
    This test asserts that the baked win_stay column matches
    ``mp_analysis.metrics.add_wsls(..., variant=catalog_variant)`` for
    the clonidine_pilot catalog, where ``catalog_variant`` is read
    directly from ``catalogs/clonidine_pilot.yaml``. It also asserts
    that trials with ``sampled_both_wells == 1`` have NaN win_stay
    under the NoMultWellResp variant (which is the whole point of the
    NoMultWellResp variant — exclude multi-well sampling trials).

    Regression for the silent-default-variant audit finding: the
    previous bake used ``variant='all'``, producing 216 extra defined
    values on sampled_both_wells trials that should have been NaN.
    """
    import json
    import yaml

    catalog = yaml.safe_load(
        (PROJECT_ROOT / "catalogs" / "clonidine_pilot.yaml").read_text()
    )
    catalog_variant = catalog["analysis"]["wsls_variant"]
    assert catalog_variant == "NoMultWellResp", (
        f"clonidine_pilot catalog should declare wsls_variant='NoMultWellResp'; "
        f"got {catalog_variant!r}. This test is hard-anchored to that variant "
        f"because that's what the audit blocker addresses."
    )

    ds = Dataset(DATA_ROOT)
    view = ds.view("trials", assert_fresh=False, flag_policy=None)
    assert "win_stay" in view.columns, (
        "Phase 6 bake is missing from data/views/trials.parquet — was the "
        "Blocker 1 re-bake run? See docs/dev/migration_horizon1/ARGUS_v0.35_PROGRESS.md."
    )

    # Manifest must record the catalog-variant version of win_stay.
    # Additional features (e.g. lose_switch) may also be baked from
    # Phase 7's full materialization — assert win_stay only, not exact-dict.
    manifest = pd.read_parquet(DATA_ROOT / "tables" / "view_manifest.parquet")
    latest = manifest[manifest["view_name"] == "trials"].iloc[-1]
    fv = json.loads(latest["feature_versions_json"])
    assert fv.get("win_stay") == f"v1+{catalog_variant}", (
        f"Trials view manifest's win_stay entry is {fv.get('win_stay')!r} "
        f"but the catalog variant is {catalog_variant!r}; re-bake with "
        f"the catalog variant. (Full feature_versions: {fv!r})"
    )

    # Build legacy reference using the same variant **on the same input
    # set the bake saw**. The Phase 6 bake used
    # ``ds.trials(task='matching_pennies')`` which applies the
    # default_view_v1 flag policy; running add_wsls on the unfiltered
    # view would shift the "previous trial" lookup at every flag-drop
    # boundary and produce false disagreements.
    sel = ds.trials(task="matching_pennies")
    bake_input_ids = {str(i) for i in sel.ids}
    leg = view[view["trial_id"].astype(str).isin(bake_input_ids)].copy()
    leg = leg.sort_values(
        ["session_id", "trial_number_in_session"], kind="stable"
    ).reset_index(drop=True)
    leg["well_id"] = leg["choice"]
    leg["error_flg"] = (~leg["reward_delivered"].astype(bool)).astype(int)
    leg = add_wsls(leg, variant=catalog_variant)

    # Align rows by trial_id (only the trials in the bake input set are
    # populated in `leg`; trials outside it have NaN baked win_stay so
    # we exclude them from the value-equality check below — they are
    # tested by the dropped-mask separately).
    baked = view.set_index("trial_id")["win_stay"]
    legacy = leg.set_index("trial_id")["win_stay"]

    common = baked.index.intersection(legacy.index)
    baked_c = baked.loc[common]
    legacy_c = legacy.loc[common]

    # Compare: baked is nullable bool; legacy is 0.0/1.0/NaN. Convert
    # baked to the same shape (1.0/0.0/NaN) for comparison.
    baked_float = baked_c.astype("object").map(
        lambda x: float(x) if pd.notna(x) else float("nan")
    )
    # NaN-tolerant equality
    mask_both_nan = baked_float.isna() & legacy_c.isna()
    mask_both_defined = baked_float.notna() & legacy_c.notna()
    matches_value = (
        mask_both_defined & (baked_float == legacy_c)
    ) | mask_both_nan
    n_disagree = int((~matches_value).sum())
    assert n_disagree == 0, (
        f"Baked win_stay disagrees with add_wsls(variant={catalog_variant!r}) "
        f"on {n_disagree} of {len(common)} trials."
    )

    # The defining test: under NoMultWellResp, sampled_both_wells trials
    # must be NaN (this is what NoMultWellResp means). Pre-fix, these
    # were silently 0/1 because variant='all' was baked.
    both_wells = view[view["sampled_both_wells"] == 1.0]
    assert not both_wells.empty, (
        "Real data has no sampled_both_wells==1 trials; this test cannot "
        "discriminate variants on this dataset."
    )
    nan_under_nmwr = both_wells["win_stay"].isna().sum()
    assert nan_under_nmwr == len(both_wells), (
        f"NoMultWellResp must leave win_stay NaN on all "
        f"{len(both_wells)} sampled_both_wells==1 trials; "
        f"got {len(both_wells) - nan_under_nmwr} defined."
    )


def test_adr030_case1_matches_legacy_add_wsls_path(tmp_path: Path):
    """The full ARGUS chain equals the legacy add_wsls + groupby path."""
    ds = _make_synthetic_dataset(tmp_path)
    trials_df = ds.view("trials", assert_fresh=False, flag_policy=None)

    # Legacy path
    leg = trials_df.copy()
    leg["well_id"] = leg["choice"]
    leg["error_flg"] = (~leg["reward_delivered"].astype(bool)).astype(int)
    leg = add_wsls(leg, variant="all")
    leg = leg[leg["win_stay"] == 1.0].sort_values(
        ["block_id", "trial_number_in_block"], kind="stable"
    )
    legacy_second = leg.groupby("block_id", sort=False).nth(1)["trial_id"].tolist()

    # ARGUS path
    all_sel = Selection(
        kind="trial",
        ids=trials_df["trial_id"].to_numpy(),
        label="all",
        _dataset=ds,
    )
    run = ds.begin_run(name="ws", parameters={})
    compute_win_stay(ds, all_sel, run=run, variant="all")
    run.finish()
    argus_second = all_sel.where(win_stay=True).nth_within(
        parent="block", n=2, order_by="trial_number_in_block"
    )

    assert set(argus_second.ids) == set(legacy_second)
