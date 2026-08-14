"""Tests for compute_lose_switch — second registered analysis function.

# SPEC: ROADMAP §5 Phase 7 line 314 — "Port remaining behavior metrics as
#       registered functions writing EntityFeature rows: lose_switch,
#       session_performance, session_entropy, session_prob_*, etc."
# SPEC: PROGRESS.md 2026-05-20 round-2 entry — Blocker 1 contract that
#       registered behavior functions must require `variant=` and bake it
#       into feature_version as f"v1+{variant}".
# SPEC: src/mp_analysis/metrics.py:83-137 — lose_switch math (frozen).
# Naming: canonical docs/dev/ARGUS_Design_v0.35_MD/ spec uses `lose_shift`; this
# implementation tracks the math layer's `lose_switch`. Decision logged
# in the 2026-05-20 PROGRESS.md journal entry.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from argus import Dataset, Selection
from argus.features import (
    LOSE_SWITCH_REGISTRY_RECORD,
    clear_registry,
    compute_lose_switch,
    is_registered,
)
from mp_analysis.metrics import add_wsls

# Reuse the synthetic dataset builder from the win_stay test module — the
# trial sequence is the same, only the column we're testing differs.
from tests.argus.test_compute_win_stay import _make_synthetic_dataset


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _clean_registry():
    clear_registry()
    yield
    clear_registry()


def _expected_lose_switch(trials_df: pd.DataFrame, variant: str = "all") -> pd.Series:
    """Reference: legacy add_wsls path on synthetic trials, return lose_switch."""
    df = trials_df.copy().sort_values(["session_id", "trial_number_in_session"])
    df["well_id"] = df["choice"]
    df["error_flg"] = (~df["reward_delivered"].astype(bool)).astype(int)
    df = add_wsls(df, variant=variant)
    return df.set_index("trial_id")["lose_switch"]


# ---------------------------------------------------------------------------
# Blocker-1 contract mirrors — variant required + variant-in-version
# ---------------------------------------------------------------------------


def test_compute_lose_switch_requires_explicit_variant(tmp_path: Path):
    """Blocker 1 mirror: calling compute_lose_switch without ``variant=``
    must fail loudly. Silent defaults were the silent-wrong-answer mode
    the migration exists to prevent.
    """
    ds = _make_synthetic_dataset(tmp_path)
    sel = Selection(
        kind="trial",
        ids=np.array([f"T{i:02d}" for i in range(1, 13)]),
        label="all",
        _dataset=ds,
    )
    run = ds.begin_run(name="ls_test", parameters={})
    with pytest.raises(TypeError, match="'variant' is a required keyword"):
        compute_lose_switch(ds, sel, run=run)  # type: ignore[call-arg]


def test_compute_lose_switch_encodes_variant_in_feature_version(tmp_path: Path):
    """Blocker 1 mirror: variant baked into ``feature_version`` as
    ``f"v1+{variant}"``. Two bakes with different variants coexist in
    ``entity_features.parquet`` rather than overwriting each other.
    """
    ds = _make_synthetic_dataset(tmp_path)
    sel = Selection(
        kind="trial",
        ids=np.array([f"T{i:02d}" for i in range(1, 13)]),
        label="all",
        _dataset=ds,
    )

    run_a = ds.begin_run(name="ls_all", parameters={"variant": "all"})
    v_a = compute_lose_switch(ds, sel, run=run_a, variant="all")
    run_a.finish()
    run_b = ds.begin_run(name="ls_nmwr", parameters={"variant": "NoMultWellResp"})
    v_b = compute_lose_switch(ds, sel, run=run_b, variant="NoMultWellResp")
    run_b.finish()

    assert v_a == "v1+all"
    assert v_b == "v1+NoMultWellResp"

    from argus.tables import read_table
    ef = read_table(ds.root, "entity_features")
    versions = set(
        ef[ef["feature_name"] == "lose_switch"]["feature_version"].astype(str)
    )
    assert versions == {"v1+all", "v1+NoMultWellResp"}


# ---------------------------------------------------------------------------
# compute_lose_switch — math correctness
# ---------------------------------------------------------------------------


def test_compute_lose_switch_registers_feature(tmp_path: Path):
    ds = _make_synthetic_dataset(tmp_path)
    sel = Selection(
        kind="trial",
        ids=np.array([f"T{i:02d}" for i in range(1, 13)]),
        label="all",
        _dataset=ds,
    )
    run = ds.begin_run(name="ls_test", parameters={})
    compute_lose_switch(ds, sel, run=run, variant="all")
    assert is_registered("lose_switch")
    from argus.features import get_feature

    rec = get_feature("lose_switch")
    assert rec == LOSE_SWITCH_REGISTRY_RECORD


def test_compute_lose_switch_writes_only_defined_trials(tmp_path: Path):
    """Trials with prev-win or first-of-session should not get rows.

    Synthetic fixture: the only trials with a defined lose_switch (i.e.
    previous trial was a loss) are T04 (prev=T03 loss, switched L→R→L
    confusion: T03 chose R, T04 chose L → switched=True) and T10
    (prev=T09 loss, T09 chose L, T10 chose R → switched=True).
    """
    ds = _make_synthetic_dataset(tmp_path)
    sel = Selection(
        kind="trial",
        ids=np.array([f"T{i:02d}" for i in range(1, 13)]),
        label="all",
        _dataset=ds,
    )
    run = ds.begin_run(name="ls_test", parameters={})
    compute_lose_switch(ds, sel, run=run, variant="all")
    run.finish()

    part = (
        tmp_path
        / "tables"
        / "entity_features"
        / f"run_id={run.run_id}"
        / "part-000.parquet"
    )
    rows = pd.read_parquet(part)
    written_ids = set(rows["entity_id"].astype(str).tolist())
    # Cross-check against the reference path: only the trials whose
    # previous-in-session trial is a loss have defined lose_switch.
    trials_df = ds.view("trials", assert_fresh=False, flag_policy=None)
    expected_defined = set(
        _expected_lose_switch(trials_df).dropna().index.astype(str).tolist()
    )
    assert written_ids == expected_defined
    # First-of-session and prev-win trials must not appear.
    assert "T01" not in written_ids  # first of S001
    assert "T07" not in written_ids  # first of S002
    assert "T02" not in written_ids  # prev win
    assert "T08" not in written_ids  # prev win


def test_compute_lose_switch_values_match_add_wsls_reference(tmp_path: Path):
    """Acceptance-gate-style equality: written values match add_wsls path.

    Reads via ``ds.features()`` (the features-API path). The
    view-baked-column path is exercised in the real-data test.
    """
    ds = _make_synthetic_dataset(tmp_path)
    trials_df = ds.view("trials", assert_fresh=False, flag_policy=None)
    expected = _expected_lose_switch(trials_df, variant="all").dropna().astype(bool)

    sel = Selection(
        kind="trial",
        ids=np.array([f"T{i:02d}" for i in range(1, 13)]),
        label="all",
        _dataset=ds,
    )
    run = ds.begin_run(name="ls_test", parameters={})
    compute_lose_switch(ds, sel, run=run, variant="all")
    run.finish()

    argus_df = ds.features(sel, "lose_switch")
    argus_series = argus_df.set_index("entity_id")["lose_switch"]
    defined = argus_series.dropna().astype(bool)

    assert defined.equals(expected.reindex(defined.index))
    assert set(defined.index) == set(expected.index)


def test_compute_lose_switch_canonicalizes_to_interval_entity_kind(tmp_path: Path):
    """Trials are stored as entity_kind='interval' in entity_features."""
    ds = _make_synthetic_dataset(tmp_path)
    sel = Selection(
        kind="trial",
        ids=np.array([f"T{i:02d}" for i in range(1, 13)]),
        label="all",
        _dataset=ds,
    )
    run = ds.begin_run(name="ls_test", parameters={})
    compute_lose_switch(ds, sel, run=run, variant="all")
    run.finish()

    part = pd.read_parquet(
        tmp_path / "tables" / "entity_features" / f"run_id={run.run_id}" / "part-000.parquet"
    )
    assert set(part["entity_kind"].unique()) == {"interval"}


def test_compute_lose_switch_rejects_non_trial_kind(tmp_path: Path):
    ds = _make_synthetic_dataset(tmp_path)
    sel = Selection(kind="event", ids=np.array(["E1"]), _dataset=ds)
    run = ds.begin_run(name="ls_test", parameters={})
    with pytest.raises(ValueError, match="kind='trial'"):
        compute_lose_switch(ds, sel, run=run, variant="all")


def test_compute_lose_switch_rejects_unknown_variant(tmp_path: Path):
    ds = _make_synthetic_dataset(tmp_path)
    sel = Selection(kind="trial", ids=np.array(["T01"]), _dataset=ds)
    run = ds.begin_run(name="ls_test", parameters={})
    with pytest.raises(ValueError, match="variant="):
        compute_lose_switch(ds, sel, run=run, variant="alchemical")


def test_compute_lose_switch_accepts_all_three_canonical_variants(tmp_path: Path):
    """All three Matlab Trial.computeWSLS variants are accepted."""
    ds = _make_synthetic_dataset(tmp_path)
    sel = Selection(
        kind="trial",
        ids=np.array([f"T{i:02d}" for i in range(1, 13)]),
        label="all",
        _dataset=ds,
    )
    for variant in ("all", "NoMultWellResp", "BasedOnOutOfTrialResp"):
        run = ds.begin_run(name=f"ls_{variant}", parameters={"variant": variant})
        compute_lose_switch(ds, sel, run=run, variant=variant)
        run.finish()


# ---------------------------------------------------------------------------
# Real-data parity check (skipped without trials view)
# ---------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).parent.parent.parent
DATA_ROOT = PROJECT_ROOT / "data"
_REAL_DATA = pytest.mark.skipif(
    not (DATA_ROOT / "views" / "trials.parquet").is_file(),
    reason="trials view not present (run build_trials_view first)",
)


@_REAL_DATA
def test_compute_lose_switch_uses_catalog_variant_on_real_data(tmp_path: Path):
    """Real-data parity: written lose_switch matches add_wsls under the
    catalog variant.

    Direct mirror of ``test_baked_win_stay_uses_catalog_variant_on_real_data``:
    the test that would have caught the Blocker-1 silent-default miss
    for win_stay. Same role for lose_switch — locks the Blocker-1
    contract against the production catalog.

    Reads through the features API (``ds.features``) rather than the
    baked view column, because lose_switch is not yet baked into
    ``data/views/trials.parquet`` (that's a separate Phase 7 sub-task).
    The features-API path is what the parity test will use.

    Uses an isolated dataset root copied from DATA_ROOT so we don't
    pollute ``data/tables`` with a transient run partition.
    """
    import shutil
    import yaml

    iso_root = tmp_path / "iso"
    iso_root.mkdir()
    (iso_root / "tables").mkdir()
    (iso_root / "views").mkdir()
    for p in (DATA_ROOT / "tables").iterdir():
        if p.is_file():
            shutil.copy(p, iso_root / "tables" / p.name)
    shutil.copy(
        DATA_ROOT / "views" / "trials.parquet",
        iso_root / "views" / "trials.parquet",
    )

    # Wipe feature_versions_json on the iso trials manifest row: the
    # production manifest records win_stay's baked version, but we did
    # not copy the entity_features/ partition directory in (its
    # production partitions could collide with the run we're about to
    # write). Without this wipe, ds.trials() raises StaleViewError
    # because the recorded baked feature is "missing" in the iso root.
    # Same pattern as test_adr030_case1_against_real_clonidine_pilot.
    _vm_path = iso_root / "tables" / "view_manifest.parquet"
    _vm = pd.read_parquet(_vm_path)
    _trials_mask = _vm["view_name"] == "trials"
    _vm = pd.concat(
        [
            _vm[~_trials_mask],
            _vm[_trials_mask].iloc[[-1]].assign(
                view_build_id="VIEW_test_iso_lose_switch",
                feature_versions_json=None,
            ),
        ],
        ignore_index=True,
    )
    _vm.to_parquet(_vm_path, index=False)

    catalog = yaml.safe_load(
        (PROJECT_ROOT / "catalogs" / "clonidine_pilot.yaml").read_text()
    )
    catalog_variant = catalog["analysis"]["wsls_variant"]
    assert catalog_variant == "NoMultWellResp", (
        f"clonidine_pilot catalog should declare wsls_variant='NoMultWellResp'; "
        f"got {catalog_variant!r}. This test is hard-anchored to that variant "
        f"because that's the variant the Blocker-1 audit pinned."
    )

    ds = Dataset(iso_root)
    sel = ds.trials(task="matching_pennies")
    if len(sel) == 0:
        pytest.skip("No matching_pennies trials in real trials view.")

    run = ds.begin_run(
        name="ls_real_data",
        parameters={"task": "matching_pennies", "variant": catalog_variant},
    )
    v = compute_lose_switch(ds, sel, run=run, variant=catalog_variant)
    run.finish()
    assert v == f"v1+{catalog_variant}"

    argus_df = ds.features(sel, "lose_switch")
    argus_series = argus_df.set_index("entity_id")["lose_switch"]

    # Legacy reference path on the same input set the bake saw —
    # default_view_v1 flag policy applies, so running add_wsls on the
    # unfiltered view would shift the "previous trial" lookup at every
    # flag-drop boundary and produce false disagreements.
    view = ds.view("trials", assert_fresh=False, flag_policy=None)
    bake_input_ids = {str(i) for i in sel.ids}
    leg = view[view["trial_id"].astype(str).isin(bake_input_ids)].copy()
    leg = leg.sort_values(
        ["session_id", "trial_number_in_session"], kind="stable"
    ).reset_index(drop=True)
    leg["well_id"] = leg["choice"]
    leg["error_flg"] = (~leg["reward_delivered"].astype(bool)).astype(int)
    leg = add_wsls(leg, variant=catalog_variant)
    legacy = leg.set_index("trial_id")["lose_switch"]

    # Align rows by trial_id; compare with NaN-tolerant equality.
    common = argus_series.index.intersection(legacy.index)
    argus_c = argus_series.loc[common]
    legacy_c = legacy.loc[common]

    argus_float = argus_c.astype("object").map(
        lambda x: float(x) if pd.notna(x) else float("nan")
    )
    mask_both_nan = argus_float.isna() & legacy_c.isna()
    mask_both_defined = argus_float.notna() & legacy_c.notna()
    matches_value = (
        mask_both_defined & (argus_float == legacy_c)
    ) | mask_both_nan
    n_disagree = int((~matches_value).sum())
    assert n_disagree == 0, (
        f"ARGUS compute_lose_switch disagrees with "
        f"add_wsls(variant={catalog_variant!r}) on {n_disagree} of "
        f"{len(common)} trials."
    )

    # NoMultWellResp defining assertion: sampled_both_wells trials must
    # have no defined lose_switch (this is what NoMultWellResp means).
    sel_view = view[view["trial_id"].astype(str).isin(bake_input_ids)]
    both_wells = sel_view[sel_view["sampled_both_wells"] == 1.0]
    assert not both_wells.empty, (
        "Real data has no sampled_both_wells==1 trials; this test cannot "
        "discriminate variants on this dataset."
    )
    both_wells_ids = set(both_wells["trial_id"].astype(str).tolist())
    both_wells_in_argus = argus_series.loc[
        argus_series.index.intersection(both_wells_ids)
    ]
    n_defined_on_multi = int(both_wells_in_argus.notna().sum())
    assert n_defined_on_multi == 0, (
        f"NoMultWellResp must leave lose_switch undefined on all "
        f"sampled_both_wells==1 trials; got {n_defined_on_multi} of "
        f"{len(both_wells_in_argus)} defined."
    )
