"""
ARGUS-pipeline parity tests against the frozen Stage 0 baselines.

This file is the **Phase 4 acceptance gate** for B2, per ROADMAP §5 line 239:

    > B2 (clonidine trial-binned WSLS) reproduces from ``ds.view('trials')``
    > instead of ``mp_analysis.io.load_experiment(...)``, within tolerance.

It now also hosts the B1 / B5 behavioral and B3 / B4 photometry ARGUS-path parity
tests (Phase 7+ migrated them through the ARGUS pipeline), plus the bit-for-bit
ITI / sampled_both_wells formula checks — alongside the original B2 acceptance gate.

The runner under test is ``freeze_baseline.run_B2_clonidine_trial_binned_wsls``,
which (as of Pass 6, 2026-05-13) sources trials from ``ds.view('trials')``.
The frozen baseline was re-cut at the same time to capture the post-ADR-026 /
ADR-028 / ADR-029 reality of the canonical pipeline. See the 2026-05-13 journal
entry in docs/dev/migration_horizon1/ARGUS_v0.35_PROGRESS.md for the cell-by-cell diff and the
attribution of each change to its responsible ADR.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from freeze_baseline import BASELINES, BASELINES_DIR


# Same tolerance as test_baselines.py — bit-exact within Parquet round-trip.
_TOL = 1e-6


# Input-presence guard (G-1): the data-dependent parity tests below read the
# built canonical layer (data/tables + data/views), which is gitignored and
# absent on a fresh clone. Without this they ERROR (FileNotFoundError) instead
# of skipping cleanly. The bit-for-bit *formula* tests at the end use
# hand-crafted DataFrames and are intentionally NOT guarded, so they still run
# on a clean clone.
_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_VIEWS_BUILT = (_PROJECT_ROOT / "data" / "views" / "trials.parquet").is_file()
_requires_built_views = pytest.mark.skipif(
    not _VIEWS_BUILT,
    reason="canonical views not built — run `python scripts/build_dataset.py`",
)


def _baseline_dir(baseline_id: str) -> Path:
    spec = BASELINES[baseline_id]
    return BASELINES_DIR / f"{spec.id}_{spec.name}"


# SPEC: docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md §5 Phase 4 acceptance gate (line 239)
# SPEC: docs/dev/ARGUS_v0.35_DECISIONS.md §ADR-026 (P3319 same-day-double merge)
# SPEC: docs/dev/ARGUS_v0.35_DECISIONS.md §ADR-028 (condition on sessions.parquet)
# SPEC: docs/dev/ARGUS_v0.35_DECISIONS.md §ADR-029 (well_off → sampled_both_wells)
@_requires_built_views
def test_B2_via_argus_matches_frozen_baseline():
    """Phase 4 acceptance gate: B2 binned WSLS via ``ds.view('trials')``
    reproduces the frozen baseline within ``1e-6``.

    The runner pulls trials from the ARGUS canonical pipeline (no
    ``load_experiment`` anywhere on the read path) and applies the
    legacy-equivalent filters that will become flag-policy exclusions in
    Phase 5/6 (warmup-trial drop, empty-choice drop, catalog-active animals).
    The math layer (``mp_analysis.metrics.add_wsls`` +
    ``compute_trial_bin_means``) is untouched — hard rule #1 holds.
    """
    spec = BASELINES["B2"]
    baseline_dir = _baseline_dir("B2")
    if not (baseline_dir / "binned_win_stay.parquet").exists():
        pytest.skip("B2 baseline not yet frozen")

    result = spec.runner()
    expected = pd.read_parquet(baseline_dir / "binned_win_stay.parquet")
    actual = result.tables["binned_win_stay"]

    assert actual.shape == expected.shape, (
        f"shape mismatch: actual {actual.shape} vs expected {expected.shape}"
    )
    assert list(actual.columns) == list(expected.columns), (
        f"column mismatch: {list(actual.columns)} vs {list(expected.columns)}"
    )
    for col in actual.columns:
        a, e = actual[col], expected[col]
        if pd.api.types.is_numeric_dtype(e):
            np.testing.assert_allclose(
                a.values.astype(float), e.values.astype(float),
                atol=_TOL, rtol=_TOL, equal_nan=True,
                err_msg=f"column {col!r} mismatch beyond tol={_TOL}",
            )
        else:
            assert (a.values == e.values).all(), (
                f"column {col!r} mismatch (non-numeric)"
            )


# SPEC: docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md §5 Phase 4 Required Tests (line 235):
#   "Row count matches `mp_analysis.io.load_experiment(...)` row count
#    (Phase 0 baseline)."
# SPEC: docs/dev/ARGUS_v0.35_DECISIONS.md §ADR-018(B) — the post-policy match is
#   "within tolerance defined by ADR-016's recovered P3319 trials" (ADR-026
#   superseded ADR-016 but the same carve-out applies).
@_requires_built_views
def test_policy_resolved_trials_match_legacy_row_count_within_adr026_tolerance():
    """Phase 4 Required Test (re-interpreted per ADR-018(B)):
    ``ds.view('trials', flag_policy='default_view_v1')`` (restricted to
    clonidine-catalog animals) has the **same row count as
    ``mp_analysis.io.load_experiment(...)`` on the ``none`` condition
    (exact match expected) and within an ADR-026 P3319 carve-out on the
    ``clon`` condition.**

    Both code paths drop the warmup, no-response, and low-trial-count
    sessions — legacy via inline filters in ``load_experiment``, ARGUS via
    ``entity_flags`` + ``default_view_v1`` policy resolver (ADR-018).

    On the ``none`` condition the two paths see the same trial set
    (no same-day doubles on baseline days) → **exact match required**.

    On the ``clon`` condition ADR-026 merges P3319's same-day double,
    recovering ~100-200 trials that legacy splits across two
    pseudo-sessions → **ARGUS ≥ legacy by 0-200 trials** is allowed.
    Outside that bound the test fails and the divergence requires either
    an ADR amendment or a real bug.
    """
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        from mp_analysis.catalog import load_catalog
        from mp_analysis.io import load_experiment
        from argus.dataset import Dataset

        project_root = Path(__file__).resolve().parents[2]
        catalog = load_catalog(project_root / "catalogs/clonidine_pilot.yaml")
        legacy = load_experiment(project_root / "data/raw/clonidine_pilot", catalog)

        ds = Dataset(project_root / "data")
        argus = ds.view("trials", assert_fresh=False, flag_policy="default_view_v1")
        # Restrict to catalog-active animals (the dataset root also holds
        # the photometry catalog; that's a separate experiment).
        enrolled = {
            a for g in catalog["groups"].values() for a in g.get("animals", [])
        }
        argus = argus[argus["animal_id"].isin(enrolled)]
        argus = argus[argus["condition"].notna()]

    # legacy applies condition.notna() implicitly via its own catalog filter
    legacy_match = legacy[legacy["condition"].notna()]

    # `none` condition: no same-day doubles → exact match expected.
    legacy_none = (legacy_match["condition"] == "none").sum()
    argus_none = (argus["condition"] == "none").sum()
    assert legacy_none == argus_none, (
        f"`none` condition row count mismatch: legacy={legacy_none}, "
        f"argus={argus_none}. No same-day doubles on baseline days; should "
        f"match exactly."
    )

    # `clon` condition: P3319 same-day double is merged in ARGUS (ADR-026),
    # so ARGUS recovers some trials legacy split across two pseudo-sessions.
    # Difference should be small and positive (ARGUS >= legacy).
    legacy_clon = (legacy_match["condition"] == "clon").sum()
    argus_clon = (argus["condition"] == "clon").sum()
    diff = argus_clon - legacy_clon
    assert 0 <= diff <= 200, (
        f"`clon` row-count diff out of expected range: legacy={legacy_clon}, "
        f"argus={argus_clon}, diff={diff}. Expected ARGUS ≥ legacy by 0-200 trials "
        f"(ADR-026 P3319 same-day-double merge)."
    )


# SPEC: docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md §5 Phase 5 acceptance gate (line 270):
#   "B2 (Phase 4 acceptance gate) re-runs cleanly through ds.aggregate(...)
#    instead of compute_trial_bin_means(...)."
# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Dataset" line 136 — Dataset.aggregate
# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"AggregatedMeasure" lines 184-203
@_requires_built_views
def test_B2_via_ds_aggregate_matches_frozen_baseline():
    """**Phase 5 acceptance gate (second flagship case).**

    B2's binned WSLS reproduces from the ARGUS Selection / Grouping /
    aggregate pipeline at ``1e-6`` tolerance, replacing
    ``compute_trial_bin_means`` with ``ds.aggregate(buckets,
    metric=win_stay_series, by=['condition'],
    hierarchy=['trial','session','animal'])``.

    The math layer is unchanged: ``aggregate`` delegates the
    hierarchical averaging to ``mp_analysis.metrics._hierarchical_means``
    (the same path ``compute_trial_bin_means`` uses), so this test
    confirms the ARGUS glue translates Selection/Grouping into the
    right DataFrame shape, not that the math itself is right (which is
    pinned by the Phase 0 baseline).

    The pipeline:

    1. ``ds.view('trials', flag_policy='default_view_v1')`` — same input
       table as ``test_B2_via_argus_matches_frozen_baseline``.
    2. Apply the catalog-scope filter + condition.notna() + max_trial
       cap (identical filters to the existing B2 runner).
    3. Compute ``win_stay`` via the legacy ``add_wsls`` (Phase 6 will
       move this into ``entity_features.parquet`` via an AnalysisRun).
    4. Build a Selection over the surviving trials.
    5. ``bucket_consecutive(size=20, within='session',
       order_by='trial_number_in_session')`` → 9 buckets.
    6. ``ds.aggregate(buckets, metric=win_stay_series, by=['condition'],
       hierarchy=['trial','session','animal'])`` → AggregatedMeasure.
    7. Flatten via ``to_dataframe(include_counts=True)``, rename
       ``n_animals`` → ``count``, parse ``bucket_N`` → integer
       ``trial_bin``, reorder columns to match B2 baseline shape.
    """
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        from mp_analysis.catalog import get_analysis_defaults, load_catalog
        from mp_analysis.metrics import add_wsls

        from argus import Dataset

    spec = BASELINES["B2"]
    baseline_dir = _baseline_dir("B2")
    if not (baseline_dir / "binned_win_stay.parquet").exists():
        pytest.skip("B2 baseline not yet frozen")

    project_root = Path(__file__).resolve().parents[2]
    catalog = load_catalog(project_root / "catalogs/clonidine_pilot.yaml")
    params = get_analysis_defaults(catalog)

    ds = Dataset(project_root / "data")
    enrolled = sorted({
        a for g in catalog["groups"].values() for a in g.get("animals", [])
    })
    max_trial = int(params["max_trial_in_session"])
    bin_size = int(params["trial_bin_size"])

    # ---- Enrolled-animal Selection through the user-facing API.
    # SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 123 — Dataset.trials.
    enrolled_sel = ds.trials(
        where=f"animal_id in {enrolled!r}",
        flag_policy="default_view_v1",
    )

    # ---- Pre-Phase-6 win_stay derivation via the math layer.
    # win_stay lands in entity_features.parquet in Phase 6; until then,
    # add_wsls operates on a DataFrame snapshot of the enrolled trials.
    # Filter order matches the legacy B2 path exactly: add_wsls first
    # (so trial N's win_stay sees trial N-1 regardless of condition or
    # trial-cap eligibility), then condition.notna + trial_number cap.
    df = enrolled_sel.table()
    df["well_id"] = df["choice"]
    df["error_flg"] = (~df["reward_delivered"].astype(bool)).astype(int)
    df["trial_number"] = df["trial_number_in_session"]
    df = add_wsls(df, variant=params["wsls_variant"])
    df = df[df["condition"].notna()].copy()
    df = df[df["trial_number"] < max_trial].copy()

    # ---- Rebuild the Selection over post-filter trial IDs.
    # SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 121.
    trial_sel = ds.selection_from_ids(
        "trial", df["trial_id"].to_numpy(), flag_policy="default_view_v1"
    )
    win_stay_series = pd.Series(
        df["win_stay"].astype(float).values,
        index=df["trial_id"].values,
        name="win_stay",
    )

    buckets = trial_sel.bucket_consecutive(
        size=bin_size,
        within="session",
        order_by="trial_number_in_session",
    )
    measure = ds.aggregate(
        buckets,
        metric=win_stay_series,
        by=["condition"],
        hierarchy=["trial", "session", "animal"],
    )

    # ---- Flatten + reshape to match B2 baseline column layout ----
    flat = measure.to_dataframe(include_counts=True)
    # 'group' values are 'bucket_1', 'bucket_2', ... → extract integer
    flat["trial_bin"] = flat["group"].str.extract(r"(\d+)").astype(int)
    flat = flat.rename(columns={"n_animals": "count"})
    actual = (
        flat[["condition", "trial_bin", "mean", "sem", "count"]]
        .sort_values(["condition", "trial_bin"], kind="stable")
        .reset_index(drop=True)
    )

    expected = (
        pd.read_parquet(baseline_dir / "binned_win_stay.parquet")
        .sort_values(["condition", "trial_bin"], kind="stable")
        .reset_index(drop=True)
    )

    assert actual.shape == expected.shape, (
        f"shape mismatch: actual {actual.shape} vs expected {expected.shape}"
    )
    assert list(actual.columns) == list(expected.columns), (
        f"column mismatch: {list(actual.columns)} vs {list(expected.columns)}"
    )
    for col in actual.columns:
        a, e = actual[col], expected[col]
        if pd.api.types.is_numeric_dtype(e):
            np.testing.assert_allclose(
                a.values.astype(float),
                e.values.astype(float),
                atol=_TOL,
                rtol=_TOL,
                equal_nan=True,
                err_msg=f"column {col!r} mismatch beyond tol={_TOL}",
            )
        else:
            assert (a.values == e.values).all(), (
                f"column {col!r} mismatch (non-numeric)"
            )


# SPEC: docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md §5 Phase 7 line 311 (Goal):
#   "Re-prove B1, B2, B5 entirely through `Dataset` + `Selection` +
#    registered functions. The lab can use ARGUS for behavior analysis
#    after this phase."
# SPEC: docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md §5 Phase 7 line 315:
#   "Port `compute_trial_bin_means` semantics into `ds.aggregate(grouping,
#    hierarchy=['trial','session','animal'])`."
# SPEC: docs/dev/ARGUS_v0.35_DECISIONS.md §ADR-031 (math-layer feature names
#   win; spec divergences recorded in registry descriptions).
@_requires_built_views
def test_B2_via_registered_compute_win_stay_matches_frozen_baseline(tmp_path):
    """**Phase 7 partial acceptance gate (B2 portion).**

    B2's binned WSLS reproduces from the ARGUS stack *entirely through
    registered functions* — no inline ``mp_analysis.metrics.add_wsls``.
    The pipeline:

      1. ``ds.trials(...)`` → enrolled-animal Selection.
      2. ``compute_win_stay(ds, sel, run=run, variant=catalog_variant)``
         bakes ``win_stay`` into ``entity_features.parquet`` via an
         AnalysisRun (Phase 6 infrastructure).
      3. Catalog filters → ``selection_from_ids(...)`` on post-filter IDs.
      4. ``bucket_consecutive(size=20, within='session')`` → Grouping.
      5. ``ds.aggregate(buckets, metric='win_stay', by=['condition'],
         hierarchy=['trial','session','animal'])`` — the string
         ``'win_stay'`` resolves through the feature registry path that
         landed in Phase 7 (aggregate.py metric-resolution block).
      6. Flatten + reshape → matches B2 baseline at 1e-6.

    This complements ``test_B2_via_ds_aggregate_matches_frozen_baseline``
    (Phase 5 gate, which uses ``metric=<pre-computed Series>``). The
    Phase 5 test proved the aggregate plumbing; this test proves the
    full registered-function path.

    Uses an isolated dataset root copied from ``data/`` so the bake
    doesn't pollute production ``entity_features`` partitions.
    """
    import shutil
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        from mp_analysis.catalog import get_analysis_defaults, load_catalog

        from argus import Dataset
        from argus.features import clear_registry, compute_win_stay

    spec = BASELINES["B2"]
    baseline_dir = _baseline_dir("B2")
    if not (baseline_dir / "binned_win_stay.parquet").exists():
        pytest.skip("B2 baseline not yet frozen")

    project_root = Path(__file__).resolve().parents[2]
    catalog = load_catalog(project_root / "catalogs/clonidine_pilot.yaml")
    params = get_analysis_defaults(catalog)
    variant = params["wsls_variant"]
    bin_size = int(params["trial_bin_size"])
    max_trial = int(params["max_trial_in_session"])

    # ---- Iso root: copy tables + trials view; wipe feature_versions_json
    # on the trials manifest so view-freshness checks don't fail on the
    # iso root's empty entity_features/ directory (same pattern as
    # test_compute_lose_switch's real-data parity test).
    iso_root = tmp_path / "iso"
    iso_root.mkdir()
    (iso_root / "tables").mkdir()
    (iso_root / "views").mkdir()
    for p in (project_root / "data" / "tables").iterdir():
        if p.is_file():
            shutil.copy(p, iso_root / "tables" / p.name)
    shutil.copy(
        project_root / "data" / "views" / "trials.parquet",
        iso_root / "views" / "trials.parquet",
    )

    _vm_path = iso_root / "tables" / "view_manifest.parquet"
    _vm = pd.read_parquet(_vm_path)
    _trials_mask = _vm["view_name"] == "trials"
    _vm = pd.concat(
        [
            _vm[~_trials_mask],
            _vm[_trials_mask].iloc[[-1]].assign(
                view_build_id="VIEW_test_iso_B2_phase7",
                feature_versions_json=None,
            ),
        ],
        ignore_index=True,
    )
    _vm.to_parquet(_vm_path, index=False)

    # Physically drop the ``win_stay`` column from the iso trials view
    # so the aggregate's metric-resolution path is *forced* through the
    # feature registry (Dataset.features → entity_features.parquet)
    # rather than the source-column shortcut. Production keeps win_stay
    # baked on the view via the ADR-030 case-1 mechanism; this test
    # exists precisely to verify that the post-Phase-7 registered-
    # function path also reproduces B2, so it must avoid the column
    # shortcut. The iso root has its own trials.parquet so dropping
    # this column does not affect production.
    _trials_path = iso_root / "views" / "trials.parquet"
    _trials = pd.read_parquet(_trials_path)
    if "win_stay" in _trials.columns:
        _trials = _trials.drop(columns=["win_stay"])
        _trials.to_parquet(_trials_path, index=False)

    clear_registry()
    try:
        ds = Dataset(iso_root)

        enrolled = sorted({
            a for g in catalog["groups"].values() for a in g.get("animals", [])
        })

        # Step 1: enrolled-animal Selection, policy-resolved.
        enrolled_sel = ds.trials(
            where=f"animal_id in {enrolled!r}",
            flag_policy="default_view_v1",
        )

        # Step 2: bake win_stay on the full enrolled set so each trial's
        # win_stay sees its true session-N-1 neighbor regardless of the
        # catalog filters applied next.
        run = ds.begin_run(
            name="B2_phase7_via_registered_win_stay",
            parameters={"variant": variant},
        )
        compute_win_stay(ds, enrolled_sel, run=run, variant=variant)
        run.finish()

        # Step 3: apply catalog filters; rebuild Selection on the survivors.
        df = enrolled_sel.table()
        df = df[df["condition"].notna()].copy()
        df = df[df["trial_number_in_session"] < max_trial].copy()
        filtered_sel = ds.selection_from_ids(
            "trial",
            df["trial_id"].to_numpy(),
            flag_policy="default_view_v1",
        )

        # Step 4: bucket and aggregate by registered-feature name.
        buckets = filtered_sel.bucket_consecutive(
            size=bin_size,
            within="session",
            order_by="trial_number_in_session",
        )
        measure = ds.aggregate(
            buckets,
            metric="win_stay",
            by=["condition"],
            hierarchy=["trial", "session", "animal"],
        )

        # The Phase 7 path's signature: provenance reports metric_kind=
        # 'feature' (not 'series' as the Phase 5 test reports), and
        # records the resolved variant-in-version per the Blocker-1
        # contract.
        assert measure.provenance["metric_kind"] == "feature", (
            f"expected metric_kind='feature' for registered-path aggregate; "
            f"got {measure.provenance['metric_kind']!r}"
        )
        resolved_version = measure.provenance["feature_versions"]["win_stay"]
        assert resolved_version == f"v1+{variant}", (
            f"expected resolved feature_version 'v1+{variant}' "
            f"(Blocker-1 variant-in-version contract); got "
            f"{resolved_version!r}"
        )

        # Step 5: reshape to B2 baseline layout and compare row-for-row.
        flat = measure.to_dataframe(include_counts=True)
        flat["trial_bin"] = flat["group"].str.extract(r"(\d+)").astype(int)
        flat = flat.rename(columns={"n_animals": "count"})
        actual = (
            flat[["condition", "trial_bin", "mean", "sem", "count"]]
            .sort_values(["condition", "trial_bin"], kind="stable")
            .reset_index(drop=True)
        )

        expected = (
            pd.read_parquet(baseline_dir / "binned_win_stay.parquet")
            .sort_values(["condition", "trial_bin"], kind="stable")
            .reset_index(drop=True)
        )

        assert actual.shape == expected.shape, (
            f"shape mismatch: actual {actual.shape} vs expected {expected.shape}"
        )
        assert list(actual.columns) == list(expected.columns), (
            f"column mismatch: {list(actual.columns)} vs {list(expected.columns)}"
        )
        for col in actual.columns:
            a, e = actual[col], expected[col]
            if pd.api.types.is_numeric_dtype(e):
                np.testing.assert_allclose(
                    a.values.astype(float),
                    e.values.astype(float),
                    atol=_TOL,
                    rtol=_TOL,
                    equal_nan=True,
                    err_msg=f"column {col!r} mismatch beyond tol={_TOL}",
                )
            else:
                assert (a.values == e.values).all(), (
                    f"column {col!r} mismatch (non-numeric)"
                )
    finally:
        clear_registry()


# ---------------------------------------------------------------------------
# B1 — Phase 7 partial gate via compute_subject_iti_auc
# ---------------------------------------------------------------------------
# SPEC: docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md §5 Phase 7 line 311 — "Re-prove B1 ...
#       entirely through Dataset + Selection + registered functions"
# SPEC: docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md §5 Phase 7 line 316 — ITI-binning analysis
#       ported as a registered function
# SPEC: docs/dev/ARGUS_v0.35_DECISIONS.md §ADR-032 — trials view iti_s / log_iti_s
# SPEC: src/mp_analysis/iti_analysis/_comparison.py:78-150 — compute_subject_auc
#       math being mirrored
# Frozen reference: tests/regression_v035/_baselines/B1_clonidine_iti_mediation/subject_auc.parquet
@_requires_built_views
def test_B1_subject_auc_via_compute_subject_iti_auc_matches_legacy(tmp_path):
    """**B1-through-ARGUS acceptance gate (subject_auc slice).**

    The full pipeline reproduces B1's frozen ``subject_auc.parquet``
    baseline through registered ARGUS functions, no inline
    ``mp_analysis.iti_analysis.auc_comparison``:

      1. ``ds.trials(flag_policy='default_view_v1')`` → enrolled-animal
         Selection on the iso root.
      2. ``compute_lose_switch(...)`` bakes ``lose_switch`` into
         ``entity_features.parquet``.
      3. ``ds.rebuild_view('trials')`` folds ``lose_switch`` into the
         trials view as a column.
      4. ``compute_subject_iti_auc(..., condition='none' | 'clon')``
         writes per-animal AUC features.
      5. ``ds.features(animals_sel, 'subject_iti_auc', version=...)``
         reads them back; compared to the frozen B1 baseline at
         ``atol < 1e-9`` (NaN-aware).

    This test closes the B1-through-ARGUS acceptance gate per
    ROADMAP §5 Phase 7 line 311. Bit-for-bit parity is possible because
    Q-iti-2 (Aaron 2026-05-22) ruled that ``iti_s`` should skip
    flagged trials at consumption time — implemented as the
    post-policy recompute in
    :meth:`Dataset._recompute_iti_post_policy`. Before that ruling, the
    ARGUS canonical iti differed from legacy by ~43 ms mean per animal;
    after, the iti values match legacy bit-for-bit on the same trial set,
    and AUC parity drops to atol < 1e-9.

    Uses an isolated dataset root copied from ``data/`` so the bake
    doesn't pollute production partitions.
    """
    import shutil
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        from mp_analysis.catalog import get_analysis_defaults, load_catalog

        from argus import Dataset, Selection
        from argus.features import (
            clear_registry,
            compute_lose_switch,
            compute_subject_iti_auc,
        )

    baseline_dir = _baseline_dir("B1")
    if not (baseline_dir / "subject_auc.parquet").exists():
        pytest.skip("B1 baseline not yet frozen")

    project_root = Path(__file__).resolve().parents[2]
    catalog = load_catalog(project_root / "catalogs/clonidine_pilot.yaml")
    params = get_analysis_defaults(catalog)
    variant = params["wsls_variant"]
    iti_params = params["iti"]["lose_switch"]

    # ---- Iso root: copy tables + trials view; wipe feature_versions_json
    # on the trials manifest so view-freshness checks don't fail on the
    # iso root's empty entity_features/ directory.
    iso_root = tmp_path / "iso"
    iso_root.mkdir()
    (iso_root / "tables").mkdir()
    (iso_root / "views").mkdir()
    for p in (project_root / "data" / "tables").iterdir():
        if p.is_file():
            shutil.copy(p, iso_root / "tables" / p.name)
    shutil.copy(
        project_root / "data" / "views" / "trials.parquet",
        iso_root / "views" / "trials.parquet",
    )

    _vm_path = iso_root / "tables" / "view_manifest.parquet"
    _vm = pd.read_parquet(_vm_path)
    _trials_mask = _vm["view_name"] == "trials"
    _vm = pd.concat(
        [
            _vm[~_trials_mask],
            _vm[_trials_mask].iloc[[-1]].assign(
                view_build_id="VIEW_test_iso_B1_phase7",
                feature_versions_json=None,
            ),
        ],
        ignore_index=True,
    )
    _vm.to_parquet(_vm_path, index=False)

    clear_registry()
    try:
        ds = Dataset(iso_root)

        enrolled = sorted({
            a for g in catalog["groups"].values() for a in g.get("animals", [])
        })
        enrolled_sel = ds.trials(
            where=f"animal_id in {enrolled!r}",
            flag_policy="default_view_v1",
        )

        # Step 2: bake lose_switch via the registered function.
        run = ds.begin_run(
            name="B1_phase7_subject_iti_auc",
            parameters={"variant": variant},
        )
        compute_lose_switch(ds, enrolled_sel, run=run, variant=variant)

        # Step 3: rebuild the trials view so the freshly-baked lose_switch
        # is folded in as a column (compute_subject_iti_auc reads it as a
        # column on the view, not as a per-trial feature lookup).
        ds.rebuild_view("trials")

        # Re-select after the rebuild so the Selection's underlying
        # trial_ids point at the rebuilt view.
        enrolled_sel = ds.trials(
            where=f"animal_id in {enrolled!r}",
            flag_policy="default_view_v1",
        )

        # Step 4: compute per-animal AUC for each condition.
        v_none = compute_subject_iti_auc(
            ds, enrolled_sel, run=run,
            metric="lose_switch", condition="none", iti_params=iti_params,
        )
        v_clon = compute_subject_iti_auc(
            ds, enrolled_sel, run=run,
            metric="lose_switch", condition="clon", iti_params=iti_params,
        )
        run.finish()

        # Step 5: read AUCs per condition via Dataset.features.
        expected = pd.read_parquet(baseline_dir / "subject_auc.parquet")
        enrolled_animals = sorted(expected["animal_id"].unique())
        animals_sel = Selection(
            kind="animal",
            ids=np.array(enrolled_animals),
            label="B1_enrolled_animals",
            _dataset=ds,
        )
        auc_none = ds.features(
            animals_sel, "subject_iti_auc", version=v_none
        ).rename(columns={"subject_iti_auc": "auc", "entity_id": "animal_id"})
        auc_none["condition"] = "none"
        auc_clon = ds.features(
            animals_sel, "subject_iti_auc", version=v_clon
        ).rename(columns={"subject_iti_auc": "auc", "entity_id": "animal_id"})
        auc_clon["condition"] = "clon"
        actual = pd.concat([auc_clon, auc_none], ignore_index=True)
        actual["auc"] = pd.to_numeric(actual["auc"], errors="coerce")

        # B1's frozen subject_auc table reports only (animal, condition)
        # pairs that legacy compute_subject_auc emitted a row for.
        # Left-join on the baseline tuples; assert AUCs match within atol.
        merged = expected.merge(
            actual,
            on=["animal_id", "condition"],
            how="left",
            suffixes=("_expected", "_actual"),
        )
        assert len(merged) == len(expected), "left-join lost rows"

        np.testing.assert_allclose(
            merged["auc_actual"].values.astype(float),
            merged["auc_expected"].values.astype(float),
            atol=1e-9,
            rtol=1e-9,
            equal_nan=True,
            err_msg=(
                "subject_iti_auc parity break vs B1 frozen baseline. "
                "If this fires after a clean Q-iti-2 implementation, the "
                "post-policy iti recompute is not reaching the AUC path; "
                "check that compute_subject_iti_auc reads the view with "
                "the selection's flag_policy (not None)."
            ),
        )
    finally:
        clear_registry()


# ---------------------------------------------------------------------------
# B1 — Phase 7 partial gate via compute_subject_iti_mediation
# ---------------------------------------------------------------------------
# SPEC: docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md §5 Phase 7 line 311 — "Re-prove B1 ...
#       entirely through Dataset + Selection + registered functions"
# SPEC: src/mp_analysis/iti_analysis/_comparison.py:236-361 —
#       iti_mediated_effect math being mirrored.
# SPEC: docs/dev/ARGUS_Design_v0.35_MD/DATA_ARCHITECTURE_v0.35.md:489 — feature_class
#       controlled vocabulary {observed, derived, model}; this test is the
#       first parity gate that reads back a feature_class='model' value
#       (subject_iti_predicted).
# Frozen reference: tests/regression_v035/_baselines/B1_clonidine_iti_mediation/mediation_subject_data.parquet
@_requires_built_views
def test_B1_mediation_subject_data_via_compute_subject_iti_mediation_matches_legacy(tmp_path):
    """**B1-through-ARGUS acceptance gate (mediation_subject_data slice).**

    The full pipeline reproduces B1's frozen ``mediation_subject_data.parquet``
    baseline through registered ARGUS functions:

      1. ``ds.trials(flag_policy='default_view_v1')`` → enrolled-animal
         Selection on the iso root.
      2. ``compute_lose_switch(...)`` bakes ``lose_switch`` into
         ``entity_features.parquet``.
      3. ``ds.rebuild_view('trials')`` folds ``lose_switch`` into the
         trials view as a column.
      4. ``compute_subject_iti_mediation(..., baseline_condition='none',
         treatment_condition='clon')`` writes four per-animal feature slots
         (``subject_iti_observed`` × 2 versions,
         ``subject_iti_predicted`` ``feature_class='model'``,
         ``subject_iti_direct_effect``).
      5. ``ds.features(...)`` reads them back; reshaped into a five-row
         DataFrame matching the legacy ``mediation_subject_data`` schema
         and compared to the frozen baseline at ``atol < 1e-9``.

    Per argus-migration.md hard rule #1, the math is delegated to
    ``mp_analysis.iti_analysis._comparison.iti_mediated_effect`` — no
    math rewrite. Per ADR-007, the canonical Stage-11 / Phase-10 home
    for this analysis (``ResidualModelSpec`` / ``fit_residual_model``)
    is deferred; this Phase-7 form bakes the legacy four-column shape.
    """
    import shutil
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        from mp_analysis.catalog import get_analysis_defaults, load_catalog

        from argus import Dataset, Selection
        from argus.features import (
            clear_registry,
            compute_lose_switch,
            compute_subject_iti_mediation,
        )

    baseline_dir = _baseline_dir("B1")
    if not (baseline_dir / "mediation_subject_data.parquet").exists():
        pytest.skip("B1 mediation_subject_data baseline not yet frozen")

    project_root = Path(__file__).resolve().parents[2]
    catalog = load_catalog(project_root / "catalogs/clonidine_pilot.yaml")
    params = get_analysis_defaults(catalog)
    variant = params["wsls_variant"]
    iti_params = params["iti"]["lose_switch"]

    # ---- Iso root: copy tables + trials view; wipe feature_versions_json
    # on the trials manifest so view-freshness checks don't fail on the
    # iso root's empty entity_features/ directory. Mirrors the subject_auc
    # parity test scaffold (lines 579-604 above).
    iso_root = tmp_path / "iso"
    iso_root.mkdir()
    (iso_root / "tables").mkdir()
    (iso_root / "views").mkdir()
    for p in (project_root / "data" / "tables").iterdir():
        if p.is_file():
            shutil.copy(p, iso_root / "tables" / p.name)
    shutil.copy(
        project_root / "data" / "views" / "trials.parquet",
        iso_root / "views" / "trials.parquet",
    )

    _vm_path = iso_root / "tables" / "view_manifest.parquet"
    _vm = pd.read_parquet(_vm_path)
    _trials_mask = _vm["view_name"] == "trials"
    _vm = pd.concat(
        [
            _vm[~_trials_mask],
            _vm[_trials_mask].iloc[[-1]].assign(
                view_build_id="VIEW_test_iso_B1_phase7_mediation",
                feature_versions_json=None,
            ),
        ],
        ignore_index=True,
    )
    _vm.to_parquet(_vm_path, index=False)

    clear_registry()
    try:
        ds = Dataset(iso_root)

        enrolled = sorted({
            a for g in catalog["groups"].values() for a in g.get("animals", [])
        })
        enrolled_sel = ds.trials(
            where=f"animal_id in {enrolled!r}",
            flag_policy="default_view_v1",
        )

        run = ds.begin_run(
            name="B1_phase7_subject_iti_mediation",
            parameters={"variant": variant},
        )
        compute_lose_switch(ds, enrolled_sel, run=run, variant=variant)

        # Rebuild the trials view so lose_switch is folded in as a column.
        ds.rebuild_view("trials")
        enrolled_sel = ds.trials(
            where=f"animal_id in {enrolled!r}",
            flag_policy="default_view_v1",
        )

        versions = compute_subject_iti_mediation(
            ds, enrolled_sel, run=run,
            metric="lose_switch",
            baseline_condition="none",
            treatment_condition="clon",
            iti_params=iti_params,
        )
        run.finish()

        # Read each slot back and reshape into the legacy four-column layout.
        expected = pd.read_parquet(baseline_dir / "mediation_subject_data.parquet")
        enrolled_animals = sorted(expected["animal_id"].unique())
        animals_sel = Selection(
            kind="animal",
            ids=np.array(enrolled_animals),
            label="B1_enrolled_animals",
            _dataset=ds,
        )

        def _read_slot(feature_name: str, version: str, col: str) -> pd.DataFrame:
            df = ds.features(animals_sel, feature_name, version=version).rename(
                columns={feature_name: col, "entity_id": "animal_id"}
            )
            df[col] = pd.to_numeric(df[col], errors="coerce")
            return df[["animal_id", col]]

        base_obs = _read_slot(
            "subject_iti_observed",
            versions["subject_iti_observed_baseline"],
            "baseline_observed",
        )
        treat_obs = _read_slot(
            "subject_iti_observed",
            versions["subject_iti_observed_treatment"],
            "treatment_observed",
        )
        treat_pred = _read_slot(
            "subject_iti_predicted",
            versions["subject_iti_predicted"],
            "treatment_predicted",
        )
        direct = _read_slot(
            "subject_iti_direct_effect",
            versions["subject_iti_direct_effect"],
            "direct_effect",
        )

        actual = (
            base_obs.merge(treat_obs, on="animal_id", how="outer")
                    .merge(treat_pred, on="animal_id", how="outer")
                    .merge(direct, on="animal_id", how="outer")
                    .sort_values("animal_id")
                    .reset_index(drop=True)
        )
        expected_sorted = expected.sort_values("animal_id").reset_index(drop=True)

        # Same row set (P3316..P3332).
        assert list(actual["animal_id"]) == list(expected_sorted["animal_id"]), (
            f"animal_id sets differ: argus={list(actual['animal_id'])} "
            f"legacy={list(expected_sorted['animal_id'])}"
        )

        # Bit-for-bit parity on each of the four numeric columns.
        for col in (
            "baseline_observed", "treatment_observed",
            "treatment_predicted", "direct_effect",
        ):
            np.testing.assert_allclose(
                actual[col].values.astype(float),
                expected_sorted[col].values.astype(float),
                atol=1e-9, rtol=1e-9, equal_nan=True,
                err_msg=(
                    f"mediation_subject_data column {col!r} parity break "
                    f"vs B1 frozen baseline. If this fires, check (a) the "
                    f"post-policy iti recompute is reaching the regression "
                    f"path (compute_subject_iti_mediation reads the view "
                    f"with selection.flag_policy), (b) iti_s → ms rounding "
                    f"matches compute_subject_iti_auc (np.round to integer "
                    f"ms), and (c) the baseline_condition / treatment_"
                    f"condition kwargs are 'none' / 'clon' (not swapped)."
                ),
            )
    finally:
        clear_registry()


# ---------------------------------------------------------------------------
# B1 — Phase 7 partial gate via compute_subject_iti_auc_pct_change
# ---------------------------------------------------------------------------
# SPEC: docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md §5 Phase 7 line 311 — "Re-prove B1 ...
#       entirely through Dataset + Selection + registered functions"
# SPEC: src/mp_analysis/iti_analysis/_comparison.py:152-228 —
#       auc_comparison math being mirrored.
# Frozen reference: tests/regression_v035/_baselines/B1_clonidine_iti_mediation/pct_change.parquet
@_requires_built_views
def test_B1_pct_change_via_compute_subject_iti_auc_pct_change_matches_legacy(tmp_path):
    """**B1-through-ARGUS acceptance gate (pct_change slice).**

    Pipeline:
      1. ``ds.trials(flag_policy='default_view_v1')`` enrolled selection.
      2. ``compute_lose_switch(...)`` bakes the metric column.
      3. ``ds.rebuild_view('trials')`` folds it in.
      4. ``compute_subject_iti_auc_pct_change(..., none → clon)`` writes
         per-animal pct_change for animals defined in both conditions.
      5. ``ds.features(...)`` reads them back; compared to B1's frozen
         ``pct_change.parquet`` (1 row, P3318) at ``atol < 1e-9``.

    Math is delegated to
    ``mp_analysis.iti_analysis._comparison.auc_comparison`` (hard rule #1).
    """
    import shutil
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        from mp_analysis.catalog import get_analysis_defaults, load_catalog

        from argus import Dataset, Selection
        from argus.features import (
            clear_registry,
            compute_lose_switch,
            compute_subject_iti_auc_pct_change,
        )

    baseline_dir = _baseline_dir("B1")
    if not (baseline_dir / "pct_change.parquet").exists():
        pytest.skip("B1 pct_change baseline not yet frozen")

    project_root = Path(__file__).resolve().parents[2]
    catalog = load_catalog(project_root / "catalogs/clonidine_pilot.yaml")
    params = get_analysis_defaults(catalog)
    variant = params["wsls_variant"]
    iti_params = params["iti"]["lose_switch"]

    iso_root = tmp_path / "iso"
    iso_root.mkdir()
    (iso_root / "tables").mkdir()
    (iso_root / "views").mkdir()
    for p in (project_root / "data" / "tables").iterdir():
        if p.is_file():
            shutil.copy(p, iso_root / "tables" / p.name)
    shutil.copy(
        project_root / "data" / "views" / "trials.parquet",
        iso_root / "views" / "trials.parquet",
    )

    _vm_path = iso_root / "tables" / "view_manifest.parquet"
    _vm = pd.read_parquet(_vm_path)
    _trials_mask = _vm["view_name"] == "trials"
    _vm = pd.concat(
        [
            _vm[~_trials_mask],
            _vm[_trials_mask].iloc[[-1]].assign(
                view_build_id="VIEW_test_iso_B1_phase7_pct_change",
                feature_versions_json=None,
            ),
        ],
        ignore_index=True,
    )
    _vm.to_parquet(_vm_path, index=False)

    clear_registry()
    try:
        ds = Dataset(iso_root)

        enrolled = sorted({
            a for g in catalog["groups"].values() for a in g.get("animals", [])
        })
        enrolled_sel = ds.trials(
            where=f"animal_id in {enrolled!r}",
            flag_policy="default_view_v1",
        )

        run = ds.begin_run(
            name="B1_phase7_pct_change",
            parameters={"variant": variant},
        )
        compute_lose_switch(ds, enrolled_sel, run=run, variant=variant)

        ds.rebuild_view("trials")
        enrolled_sel = ds.trials(
            where=f"animal_id in {enrolled!r}",
            flag_policy="default_view_v1",
        )

        v_pct = compute_subject_iti_auc_pct_change(
            ds, enrolled_sel, run=run,
            metric="lose_switch",
            baseline_condition="none",
            treatment_condition="clon",
            iti_params=iti_params,
        )
        run.finish()

        expected = pd.read_parquet(baseline_dir / "pct_change.parquet")
        enrolled_animals = sorted(
            {a for g in catalog["groups"].values() for a in g.get("animals", [])}
        )
        animals_sel = Selection(
            kind="animal",
            ids=np.array(enrolled_animals),
            label="B1_enrolled_animals",
            _dataset=ds,
        )
        actual = ds.features(
            animals_sel, "subject_iti_auc_pct_change", version=v_pct
        ).rename(
            columns={"subject_iti_auc_pct_change": "pct_change",
                     "entity_id": "animal_id"}
        )
        actual["pct_change"] = pd.to_numeric(actual["pct_change"], errors="coerce")
        # Drop NaN rows — match the math layer's "defined in both conditions"
        # filter; expected baseline only has rows for defined animals.
        actual_defined = (
            actual.dropna(subset=["pct_change"])
            .sort_values("animal_id")
            .reset_index(drop=True)
        )
        expected_sorted = expected.sort_values("animal_id").reset_index(drop=True)

        assert list(actual_defined["animal_id"]) == list(expected_sorted["animal_id"]), (
            f"animal_id sets differ: argus={list(actual_defined['animal_id'])} "
            f"legacy={list(expected_sorted['animal_id'])}"
        )

        np.testing.assert_allclose(
            actual_defined["pct_change"].values.astype(float),
            expected_sorted["pct_change"].values.astype(float),
            atol=1e-9, rtol=1e-9, equal_nan=True,
            err_msg=(
                "subject_iti_auc_pct_change parity break vs B1 frozen "
                "baseline. Check (a) post-policy iti recompute reaches "
                "the regression path; (b) iti_s→ms rounding matches "
                "compute_subject_iti_auc; (c) baseline/treatment kwargs "
                "are 'none' / 'clon' (not swapped — sign flips)."
            ),
        )
    finally:
        clear_registry()


# ---------------------------------------------------------------------------
# B1 — Phase 7 partial gate via compute_condition_iti_binned
# ---------------------------------------------------------------------------
# SPEC: docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md §5 Phase 7 line 316 — "an AnalysisArtifact
#       placeholder for the binned table (full artifact support comes in
#       Phase 10)". This test exercises the Phase 7 placeholder mechanism:
#       compute_condition_iti_binned writes a Parquet under
#       data/draft_artifacts/<run_id>/ via AnalysisRunHandle.save_table, with
#       MANIFEST.json recording function_id + parameters for Phase 10 retrofit.
# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md:205, 227 — save_table.
# SPEC: src/mp_analysis/iti_analysis/_binning.py:81-200 — iti_binned_summary
#       (frozen math).
# Frozen reference:
#       tests/regression_v035/_baselines/B1_clonidine_iti_mediation/condition_iti_binned.parquet
@_requires_built_views
def test_B1_condition_iti_binned_via_compute_condition_iti_binned_matches_legacy(tmp_path):
    """**B1-through-ARGUS acceptance gate (condition_iti_binned slice).**

    Pipeline:
      1. ``ds.trials(flag_policy='default_view_v1')`` enrolled selection.
      2. ``compute_lose_switch(...)`` bakes ``lose_switch``.
      3. ``ds.rebuild_view('trials')`` folds it in.
      4. ``compute_condition_iti_binned(..., condition='none')`` then
         ``(..., condition='clon')`` each write a per-condition Parquet
         via ``run.save_table(...)`` under
         ``<iso_root>/draft_artifacts/<run_id>/``.
      5. Concatenate the two placeholder tables in (none, clon) order and
         compare to B1's frozen ``condition_iti_binned.parquet`` at
         ``atol < 1e-9``.

    Per argus-migration.md hard rule #1, math is delegated to
    ``mp_analysis.iti_analysis._binning.iti_binned_summary`` — no rewrite.
    """
    import shutil
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        from mp_analysis.catalog import get_analysis_defaults, load_catalog

        from argus import Dataset
        from argus.features import (
            clear_registry,
            compute_condition_iti_binned,
            compute_lose_switch,
        )

    baseline_dir = _baseline_dir("B1")
    expected_path = baseline_dir / "condition_iti_binned.parquet"
    if not expected_path.exists():
        pytest.skip("B1 condition_iti_binned baseline not yet frozen")

    project_root = Path(__file__).resolve().parents[2]
    catalog = load_catalog(project_root / "catalogs/clonidine_pilot.yaml")
    params = get_analysis_defaults(catalog)
    variant = params["wsls_variant"]
    iti_params = params["iti"]["lose_switch"]

    iso_root = tmp_path / "iso"
    iso_root.mkdir()
    (iso_root / "tables").mkdir()
    (iso_root / "views").mkdir()
    for p in (project_root / "data" / "tables").iterdir():
        if p.is_file():
            shutil.copy(p, iso_root / "tables" / p.name)
    shutil.copy(
        project_root / "data" / "views" / "trials.parquet",
        iso_root / "views" / "trials.parquet",
    )

    _vm_path = iso_root / "tables" / "view_manifest.parquet"
    _vm = pd.read_parquet(_vm_path)
    _trials_mask = _vm["view_name"] == "trials"
    _vm = pd.concat(
        [
            _vm[~_trials_mask],
            _vm[_trials_mask].iloc[[-1]].assign(
                view_build_id="VIEW_test_iso_B1_phase7_condition_iti_binned",
                feature_versions_json=None,
            ),
        ],
        ignore_index=True,
    )
    _vm.to_parquet(_vm_path, index=False)

    clear_registry()
    try:
        ds = Dataset(iso_root)
        enrolled = sorted({
            a for g in catalog["groups"].values() for a in g.get("animals", [])
        })
        enrolled_sel = ds.trials(
            where=f"animal_id in {enrolled!r}",
            flag_policy="default_view_v1",
        )
        run = ds.begin_run(
            name="B1_phase7_condition_iti_binned",
            parameters={"variant": variant},
        )
        compute_lose_switch(ds, enrolled_sel, run=run, variant=variant)
        ds.rebuild_view("trials")
        enrolled_sel = ds.trials(
            where=f"animal_id in {enrolled!r}",
            flag_policy="default_view_v1",
        )

        out_none = compute_condition_iti_binned(
            ds, enrolled_sel, run=run,
            metric="lose_switch", condition="none",
            iti_params=iti_params,
        )
        out_clon = compute_condition_iti_binned(
            ds, enrolled_sel, run=run,
            metric="lose_switch", condition="clon",
            iti_params=iti_params,
        )
        run.finish()

        actual = pd.concat(
            [pd.read_parquet(out_none), pd.read_parquet(out_clon)],
            ignore_index=True,
        )
        expected = pd.read_parquet(expected_path)

        assert list(actual.columns) == list(expected.columns), (
            f"column order mismatch: argus={list(actual.columns)} "
            f"legacy={list(expected.columns)}"
        )
        assert actual.shape == expected.shape, (
            f"row/col count mismatch: argus={actual.shape} legacy={expected.shape}"
        )
        # Exact string match on condition.
        assert actual["condition"].tolist() == expected["condition"].tolist()
        # Bit-for-bit numeric parity.
        for col in ("bin_idx", "right_edge_ms", "x", "mean", "sem", "count", "n_total"):
            np.testing.assert_allclose(
                actual[col].to_numpy(dtype=float),
                expected[col].to_numpy(dtype=float),
                atol=1e-9, rtol=1e-9, equal_nan=True,
                err_msg=(
                    f"condition_iti_binned column {col!r} parity break vs "
                    f"B1 frozen baseline."
                ),
            )

        # Manifest must record both writes with function_id and parameters.
        manifest = (
            iso_root / "draft_artifacts" / run.run_id / "MANIFEST.json"
        )
        assert manifest.exists(), (
            "compute_condition_iti_binned did not emit a MANIFEST.json — "
            "Phase 10 retrofit will have nothing to enumerate."
        )
        import json as _json
        body = _json.loads(manifest.read_text())
        function_ids = [e["function_id"] for e in body["saved_tables"]]
        assert function_ids.count("compute_condition_iti_binned") == 2
    finally:
        clear_registry()


# ---------------------------------------------------------------------------
# B1 — Phase 7 partial gate via compute_condition_iti_regression
# ---------------------------------------------------------------------------
# SPEC: docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md §5 Phase 7 line 316 — same placeholder
#       mechanism as condition_iti_binned above.
# SPEC: src/mp_analysis/iti_analysis/_regression.py:20-180 — iti_regression
#       (frozen math).
# Frozen reference:
#       tests/regression_v035/_baselines/B1_clonidine_iti_mediation/condition_iti_regression.parquet
@_requires_built_views
def test_B1_condition_iti_regression_via_compute_condition_iti_regression_matches_legacy(tmp_path):
    """**B1-through-ARGUS acceptance gate (condition_iti_regression slice).**

    Pipeline mirrors the binned-slice test above, except step (4) is
    ``compute_condition_iti_regression(..., conditions=('none', 'clon'))``
    which writes a single Parquet with one row per condition. Per-condition
    ``slope`` / ``intercept`` / ``r2`` / ``r2_adj`` / ``n_bins`` are compared
    to B1's frozen ``condition_iti_regression.parquet`` at ``atol < 1e-9``.

    Math delegates to
    ``mp_analysis.iti_analysis._regression.iti_regression``.
    """
    import shutil
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        from mp_analysis.catalog import get_analysis_defaults, load_catalog

        from argus import Dataset
        from argus.features import (
            clear_registry,
            compute_condition_iti_regression,
            compute_lose_switch,
        )

    baseline_dir = _baseline_dir("B1")
    expected_path = baseline_dir / "condition_iti_regression.parquet"
    if not expected_path.exists():
        pytest.skip("B1 condition_iti_regression baseline not yet frozen")

    project_root = Path(__file__).resolve().parents[2]
    catalog = load_catalog(project_root / "catalogs/clonidine_pilot.yaml")
    params = get_analysis_defaults(catalog)
    variant = params["wsls_variant"]
    iti_params = params["iti"]["lose_switch"]

    iso_root = tmp_path / "iso"
    iso_root.mkdir()
    (iso_root / "tables").mkdir()
    (iso_root / "views").mkdir()
    for p in (project_root / "data" / "tables").iterdir():
        if p.is_file():
            shutil.copy(p, iso_root / "tables" / p.name)
    shutil.copy(
        project_root / "data" / "views" / "trials.parquet",
        iso_root / "views" / "trials.parquet",
    )

    _vm_path = iso_root / "tables" / "view_manifest.parquet"
    _vm = pd.read_parquet(_vm_path)
    _trials_mask = _vm["view_name"] == "trials"
    _vm = pd.concat(
        [
            _vm[~_trials_mask],
            _vm[_trials_mask].iloc[[-1]].assign(
                view_build_id="VIEW_test_iso_B1_phase7_condition_iti_regression",
                feature_versions_json=None,
            ),
        ],
        ignore_index=True,
    )
    _vm.to_parquet(_vm_path, index=False)

    clear_registry()
    try:
        ds = Dataset(iso_root)
        enrolled = sorted({
            a for g in catalog["groups"].values() for a in g.get("animals", [])
        })
        enrolled_sel = ds.trials(
            where=f"animal_id in {enrolled!r}",
            flag_policy="default_view_v1",
        )
        run = ds.begin_run(
            name="B1_phase7_condition_iti_regression",
            parameters={"variant": variant},
        )
        compute_lose_switch(ds, enrolled_sel, run=run, variant=variant)
        ds.rebuild_view("trials")
        enrolled_sel = ds.trials(
            where=f"animal_id in {enrolled!r}",
            flag_policy="default_view_v1",
        )

        out = compute_condition_iti_regression(
            ds, enrolled_sel, run=run,
            metric="lose_switch",
            conditions=("none", "clon"),
            iti_params=iti_params,
        )
        run.finish()

        actual = pd.read_parquet(out)
        expected = pd.read_parquet(expected_path)

        assert list(actual.columns) == list(expected.columns), (
            f"column order mismatch: argus={list(actual.columns)} "
            f"legacy={list(expected.columns)}"
        )
        assert actual.shape == expected.shape, (
            f"row/col count mismatch: argus={actual.shape} legacy={expected.shape}"
        )
        assert actual["condition"].tolist() == expected["condition"].tolist()
        for col in ("slope", "intercept", "r2", "r2_adj", "n_bins"):
            np.testing.assert_allclose(
                actual[col].to_numpy(dtype=float),
                expected[col].to_numpy(dtype=float),
                atol=1e-9, rtol=1e-9, equal_nan=True,
                err_msg=(
                    f"condition_iti_regression column {col!r} parity break "
                    f"vs B1 frozen baseline. Per-condition (none/clon) "
                    f"slope+intercept come from the legacy linear OLS "
                    f"(poly_order=1, weighted=False) on the binned table; "
                    f"if this fires, the binned-table slice will likely "
                    f"also fail."
                ),
            )

        manifest = (
            iso_root / "draft_artifacts" / run.run_id / "MANIFEST.json"
        )
        assert manifest.exists()
        import json as _json
        body = _json.loads(manifest.read_text())
        function_ids = [e["function_id"] for e in body["saved_tables"]]
        assert function_ids.count("compute_condition_iti_regression") == 1
    finally:
        clear_registry()


# ---------------------------------------------------------------------------
# B5 — Phase 7 acceptance gate via compute_subject_iti_mediation (poly_order=0)
# ---------------------------------------------------------------------------
# SPEC: docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md §5 Phase 7 line 318 — "test_argus_parity.py
#       re-runs B1, B2, B5 through the ARGUS stack"
# SPEC: docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md §5 Phase 7 line 322 — Phase 7 acceptance
#       gate: test_baselines.py AND test_argus_parity.py both green; Stage 0
#       baselines reproduced by both code paths.
# SPEC: tests/regression_v035/freeze_baseline.py:521-526 — B5 anchors the
#       poly_order=0 regression code path (unweighted OLS via np.linalg.lstsq)
#       while B1 anchors poly_order=1 (weighted np.polyfit). Two baselines,
#       two regression branches, same data.
# Frozen reference:
#       tests/regression_v035/_baselines/B5_matlab_crossval_reference/python_output.parquet
#       tests/regression_v035/_baselines/B5_matlab_crossval_reference/matlab_reference.parquet
@_requires_built_views
def test_B5_matlab_crossval_via_compute_subject_iti_mediation_matches_legacy(tmp_path):
    """**B5-through-ARGUS acceptance gate — Phase 7's final unclosed slice.**

    Runs the same per-animal mediation analysis as
    ``test_B1_mediation_subject_data_*`` but with ``poly_order=0``
    (unweighted OLS, ``np.linalg.lstsq``) instead of ``poly_order=1``
    (weighted ``np.polyfit``). B5 is the Matlab cross-validation baseline:
    its frozen ``python_output.parquet`` is the result of running the
    legacy ``mp_analysis.iti_analysis.iti_mediated_effect`` at the
    Matlab-matching regression order, and its frozen
    ``matlab_reference.parquet`` is the Matlab CSV the original
    cross-validation test was anchored to.

    Two assertions:

    1. ``actual`` matches ``python_output.parquet`` bit-for-bit at
       ``atol=1e-9`` (proof that ARGUS tracks the legacy Python pipeline).
    2. ``actual`` matches ``matlab_reference.parquet`` at ``atol=1e-6``
       (the original cross-val tolerance from
       ``tests/mp_analysis/test_matlab_crossval_*.py``). This is the
       cross-validation guarantee: ARGUS produces values that agree with
       Matlab to within floating-point round-trip precision.

    Per argus-migration.md hard rule #1, math is delegated to
    ``mp_analysis.iti_analysis._comparison.iti_mediated_effect`` —
    ARGUS's ``compute_subject_iti_mediation`` is a registered-function
    wrapper around it (shipped 2026-05-22).
    """
    import shutil
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        from mp_analysis.catalog import get_analysis_defaults, load_catalog

        from argus import Dataset, Selection
        from argus.features import (
            clear_registry,
            compute_lose_switch,
            compute_subject_iti_mediation,
        )

    baseline_dir = _baseline_dir("B5")
    python_output_path = baseline_dir / "python_output.parquet"
    matlab_reference_path = baseline_dir / "matlab_reference.parquet"
    if not python_output_path.exists() or not matlab_reference_path.exists():
        pytest.skip("B5 baseline not yet frozen")

    project_root = Path(__file__).resolve().parents[2]
    catalog = load_catalog(project_root / "catalogs/clonidine_pilot.yaml")
    params = get_analysis_defaults(catalog)
    variant = params["wsls_variant"]
    # B5 anchors the poly_order=0 regression branch — different from B1's
    # poly_order=1. Match freeze_baseline.py:526 verbatim.
    iti_params = {**params["iti"]["lose_switch"], "poly_order": 0}

    iso_root = tmp_path / "iso"
    iso_root.mkdir()
    (iso_root / "tables").mkdir()
    (iso_root / "views").mkdir()
    for p in (project_root / "data" / "tables").iterdir():
        if p.is_file():
            shutil.copy(p, iso_root / "tables" / p.name)
    shutil.copy(
        project_root / "data" / "views" / "trials.parquet",
        iso_root / "views" / "trials.parquet",
    )

    _vm_path = iso_root / "tables" / "view_manifest.parquet"
    _vm = pd.read_parquet(_vm_path)
    _trials_mask = _vm["view_name"] == "trials"
    _vm = pd.concat(
        [
            _vm[~_trials_mask],
            _vm[_trials_mask].iloc[[-1]].assign(
                view_build_id="VIEW_test_iso_B5_phase7_matlab_crossval",
                feature_versions_json=None,
            ),
        ],
        ignore_index=True,
    )
    _vm.to_parquet(_vm_path, index=False)

    clear_registry()
    try:
        ds = Dataset(iso_root)
        enrolled = sorted({
            a for g in catalog["groups"].values() for a in g.get("animals", [])
        })
        enrolled_sel = ds.trials(
            where=f"animal_id in {enrolled!r}",
            flag_policy="default_view_v1",
        )

        run = ds.begin_run(
            name="B5_phase7_matlab_crossval",
            parameters={"variant": variant, "poly_order": 0},
        )
        compute_lose_switch(ds, enrolled_sel, run=run, variant=variant)
        ds.rebuild_view("trials")
        enrolled_sel = ds.trials(
            where=f"animal_id in {enrolled!r}",
            flag_policy="default_view_v1",
        )

        versions = compute_subject_iti_mediation(
            ds, enrolled_sel, run=run,
            metric="lose_switch",
            baseline_condition="none",
            treatment_condition="clon",
            iti_params=iti_params,
        )
        run.finish()

        # Reshape per-feature EntityFeatures into the 4-column layout used
        # by both python_output.parquet and matlab_reference.parquet.
        expected_py = pd.read_parquet(python_output_path)
        expected_ml = pd.read_parquet(matlab_reference_path)
        enrolled_animals = sorted(expected_py["animal_id"].unique())
        animals_sel = Selection(
            kind="animal",
            ids=np.array(enrolled_animals),
            label="B5_enrolled_animals",
            _dataset=ds,
        )

        def _read_slot(feature_name: str, version: str, col: str) -> pd.DataFrame:
            df = ds.features(animals_sel, feature_name, version=version).rename(
                columns={feature_name: col, "entity_id": "animal_id"}
            )
            df[col] = pd.to_numeric(df[col], errors="coerce")
            return df[["animal_id", col]]

        base_obs = _read_slot(
            "subject_iti_observed",
            versions["subject_iti_observed_baseline"],
            "baseline_observed",
        )
        treat_obs = _read_slot(
            "subject_iti_observed",
            versions["subject_iti_observed_treatment"],
            "treatment_observed",
        )
        treat_pred = _read_slot(
            "subject_iti_predicted",
            versions["subject_iti_predicted"],
            "treatment_predicted",
        )
        direct = _read_slot(
            "subject_iti_direct_effect",
            versions["subject_iti_direct_effect"],
            "direct_effect",
        )

        actual = (
            base_obs.merge(treat_obs, on="animal_id", how="outer")
                    .merge(treat_pred, on="animal_id", how="outer")
                    .merge(direct, on="animal_id", how="outer")
                    .sort_values("animal_id")
                    .reset_index(drop=True)
        )

        # Assertion 1: bit-for-bit parity vs B5's frozen python_output.parquet.
        expected_py_sorted = expected_py.sort_values("animal_id").reset_index(drop=True)
        assert list(actual["animal_id"]) == list(expected_py_sorted["animal_id"]), (
            f"animal_id sets differ from B5 python_output: "
            f"argus={list(actual['animal_id'])} "
            f"legacy={list(expected_py_sorted['animal_id'])}"
        )
        for col in (
            "baseline_observed", "treatment_observed",
            "treatment_predicted", "direct_effect",
        ):
            np.testing.assert_allclose(
                actual[col].to_numpy(dtype=float),
                expected_py_sorted[col].to_numpy(dtype=float),
                atol=1e-9, rtol=1e-9, equal_nan=True,
                err_msg=(
                    f"B5 python_output column {col!r} parity break vs frozen "
                    f"baseline. The most likely cause is poly_order: B5 uses "
                    f"poly_order=0 (unweighted OLS) whereas the catalog "
                    f"default is poly_order=1. Confirm iti_params override "
                    f"is reaching compute_subject_iti_mediation."
                ),
            )

        # Assertion 2: cross-validation vs B5's frozen matlab_reference.parquet
        # at the original test's tolerance. NaNs in Matlab reference (animals
        # with insufficient data on either condition) are propagated; we
        # compare only finite cells.
        expected_ml_sorted = expected_ml.sort_values("animal_id").reset_index(drop=True)
        assert list(actual["animal_id"]) == list(expected_ml_sorted["animal_id"]), (
            f"animal_id sets differ from B5 matlab_reference: "
            f"argus={list(actual['animal_id'])} "
            f"matlab={list(expected_ml_sorted['animal_id'])}"
        )
        _MATLAB_CROSSVAL_TOL = 1e-6  # matches meta.json:tolerance_in_existing_test
        for col in (
            "baseline_observed", "treatment_observed",
            "treatment_predicted", "direct_effect",
        ):
            actual_vals = actual[col].to_numpy(dtype=float)
            matlab_vals = expected_ml_sorted[col].to_numpy(dtype=float)
            both_finite = np.isfinite(actual_vals) & np.isfinite(matlab_vals)
            np.testing.assert_allclose(
                actual_vals[both_finite],
                matlab_vals[both_finite],
                atol=_MATLAB_CROSSVAL_TOL, rtol=_MATLAB_CROSSVAL_TOL,
                err_msg=(
                    f"B5 matlab_reference column {col!r} cross-validation "
                    f"failure: ARGUS output disagrees with Matlab by more "
                    f"than {_MATLAB_CROSSVAL_TOL}. This is the regression "
                    f"that says the Python pipeline still tracks the "
                    f"original Matlab implementation."
                ),
            )
    finally:
        clear_registry()


# ---------------------------------------------------------------------------
# B1 — Phase 7 (β) closeout: mediation cohort t-test scalars via ARGUS
# ---------------------------------------------------------------------------
# SPEC: docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md §5 Phase 7 line 317 — "Port
#       iti_mediated_effect as a registered function returning subject_data +
#       observed_ttest + direct_effect_ttest." The two t-tests are persisted
#       via the Phase 7 placeholder mechanism (run.save_table) shipped
#       2026-05-23; Phase 10 will lift them to analysis_artifacts.parquet.
# SPEC: tests/regression_v035/_baselines/B1_clonidine_iti_mediation/meta.json
#       key_statistics — mediation_observed_t/p, mediation_direct_effect_t/p
#       are the scalar values to match.
@_requires_built_views
def test_B1_mediation_ttests_via_compute_subject_iti_mediation_matches_legacy(tmp_path):
    """**B1-through-ARGUS acceptance gate — cohort t-test scalars.**

    `compute_subject_iti_mediation` saves two 1-row tables via
    `run.save_table`: the paired observed t-test (treat_obs vs base_obs)
    and the one-sample direct-effect t-test (direct vs 0). This parity
    test reads both back from `data/draft_artifacts/<run_id>/` and
    asserts t_stat / p_value match B1's frozen `meta.json:key_statistics`
    at `atol=1e-9`.
    """
    import json as _json
    import shutil
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        from mp_analysis.catalog import get_analysis_defaults, load_catalog

        from argus import Dataset
        from argus.features import (
            clear_registry,
            compute_lose_switch,
            compute_subject_iti_mediation,
        )

    baseline_dir = _baseline_dir("B1")
    meta_path = baseline_dir / "meta.json"
    if not meta_path.exists():
        pytest.skip("B1 baseline not yet frozen")
    meta = _json.loads(meta_path.read_text())
    key_stats = meta["key_statistics"]

    project_root = Path(__file__).resolve().parents[2]
    catalog = load_catalog(project_root / "catalogs/clonidine_pilot.yaml")
    params = get_analysis_defaults(catalog)
    variant = params["wsls_variant"]
    iti_params = params["iti"]["lose_switch"]

    iso_root = tmp_path / "iso"
    iso_root.mkdir()
    (iso_root / "tables").mkdir()
    (iso_root / "views").mkdir()
    for p in (project_root / "data" / "tables").iterdir():
        if p.is_file():
            shutil.copy(p, iso_root / "tables" / p.name)
    shutil.copy(
        project_root / "data" / "views" / "trials.parquet",
        iso_root / "views" / "trials.parquet",
    )

    _vm_path = iso_root / "tables" / "view_manifest.parquet"
    _vm = pd.read_parquet(_vm_path)
    _trials_mask = _vm["view_name"] == "trials"
    _vm = pd.concat(
        [
            _vm[~_trials_mask],
            _vm[_trials_mask].iloc[[-1]].assign(
                view_build_id="VIEW_test_iso_B1_phase7_mediation_ttests",
                feature_versions_json=None,
            ),
        ],
        ignore_index=True,
    )
    _vm.to_parquet(_vm_path, index=False)

    clear_registry()
    try:
        ds = Dataset(iso_root)
        enrolled = sorted({
            a for g in catalog["groups"].values() for a in g.get("animals", [])
        })
        enrolled_sel = ds.trials(
            where=f"animal_id in {enrolled!r}",
            flag_policy="default_view_v1",
        )
        run = ds.begin_run(
            name="B1_phase7_mediation_ttests",
            parameters={"variant": variant},
        )
        compute_lose_switch(ds, enrolled_sel, run=run, variant=variant)
        ds.rebuild_view("trials")
        enrolled_sel = ds.trials(
            where=f"animal_id in {enrolled!r}",
            flag_policy="default_view_v1",
        )

        result = compute_subject_iti_mediation(
            ds, enrolled_sel, run=run,
            metric="lose_switch",
            baseline_condition="none",
            treatment_condition="clon",
            iti_params=iti_params,
        )
        run.finish()

        # Read both saved t-test tables from the run's draft_artifacts dir.
        observed_path = result["observed_ttest_path"]
        direct_effect_path = result["direct_effect_ttest_path"]
        assert observed_path is not None and Path(observed_path).exists()
        assert direct_effect_path is not None and Path(direct_effect_path).exists()
        observed_df = pd.read_parquet(observed_path)
        direct_effect_df = pd.read_parquet(direct_effect_path)
        assert len(observed_df) == 1
        assert len(direct_effect_df) == 1

        # Assertion: B1 meta.json scalars reproduce at atol=1e-9.
        np.testing.assert_allclose(
            float(observed_df["t_stat"].iloc[0]),
            float(key_stats["mediation_observed_t"]),
            atol=1e-9, rtol=1e-9,
            err_msg="mediation_observed_t mismatch vs B1 meta.json",
        )
        np.testing.assert_allclose(
            float(observed_df["p_value"].iloc[0]),
            float(key_stats["mediation_observed_p"]),
            atol=1e-9, rtol=1e-9,
            err_msg="mediation_observed_p mismatch vs B1 meta.json",
        )
        np.testing.assert_allclose(
            float(direct_effect_df["t_stat"].iloc[0]),
            float(key_stats["mediation_direct_effect_t"]),
            atol=1e-9, rtol=1e-9,
            err_msg="mediation_direct_effect_t mismatch vs B1 meta.json",
        )
        np.testing.assert_allclose(
            float(direct_effect_df["p_value"].iloc[0]),
            float(key_stats["mediation_direct_effect_p"]),
            atol=1e-9, rtol=1e-9,
            err_msg="mediation_direct_effect_p mismatch vs B1 meta.json",
        )

        # MANIFEST.json must record both t-test saves with their function_id
        # and ttest_kind parameter.
        manifest = iso_root / "draft_artifacts" / run.run_id / "MANIFEST.json"
        body = _json.loads(manifest.read_text())
        ttest_kinds = sorted(
            e["parameters"].get("ttest_kind", "")
            for e in body["saved_tables"]
            if e["parameters"].get("ttest_kind")
        )
        assert ttest_kinds == ["direct_effect_one_sample", "observed_paired"], (
            f"manifest's ttest_kind set doesn't include both kinds: {ttest_kinds}"
        )
    finally:
        clear_registry()


# ---------------------------------------------------------------------------
# B1 — Phase 7 (β) closeout: pct_change cohort scalars (auc_mean_pct_change +
# auc_ttest_t/p) reproduce through ARGUS
# ---------------------------------------------------------------------------
# SPEC: ROADMAP §5 Phase 7 line 322 — "Stage 0 baselines are reproduced by
#       both code paths." B1's meta.json key_statistics includes
#       auc_mean_pct_change + auc_ttest_t + auc_ttest_p; these are pure
#       functions of pct_change.parquet which we reproduce bit-for-bit, so
#       we verify them on-the-fly without adding new persistence (line 317
#       only names the *mediation* t-tests as registered outputs).
@_requires_built_views
def test_B1_pct_change_cohort_scalars_match_legacy(tmp_path):
    """B1-through-ARGUS acceptance gate — pct_change cohort scalars.

    Reads back per-animal `subject_iti_auc_pct_change` EntityFeatures,
    computes `mean(values)` (= `auc_mean_pct_change`) and
    `one_sample_ttest(values, popmean=0)` (= `auc_ttest_t` / `auc_ttest_p`)
    on the fly, and asserts they match B1's `meta.json:key_statistics`
    at `atol=1e-9`. NaN-equal for `auc_ttest_t/p` (insufficient data in B1
    yields NaN by design).
    """
    import json as _json
    import shutil
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        from mp_analysis.catalog import get_analysis_defaults, load_catalog
        from mp_analysis.stats import one_sample_ttest

        from argus import Dataset, Selection
        from argus.features import (
            clear_registry,
            compute_lose_switch,
            compute_subject_iti_auc_pct_change,
        )

    baseline_dir = _baseline_dir("B1")
    meta_path = baseline_dir / "meta.json"
    if not meta_path.exists():
        pytest.skip("B1 baseline not yet frozen")
    meta = _json.loads(meta_path.read_text())
    key_stats = meta["key_statistics"]

    project_root = Path(__file__).resolve().parents[2]
    catalog = load_catalog(project_root / "catalogs/clonidine_pilot.yaml")
    params = get_analysis_defaults(catalog)
    variant = params["wsls_variant"]
    iti_params = params["iti"]["lose_switch"]

    iso_root = tmp_path / "iso"
    iso_root.mkdir()
    (iso_root / "tables").mkdir()
    (iso_root / "views").mkdir()
    for p in (project_root / "data" / "tables").iterdir():
        if p.is_file():
            shutil.copy(p, iso_root / "tables" / p.name)
    shutil.copy(
        project_root / "data" / "views" / "trials.parquet",
        iso_root / "views" / "trials.parquet",
    )

    _vm_path = iso_root / "tables" / "view_manifest.parquet"
    _vm = pd.read_parquet(_vm_path)
    _trials_mask = _vm["view_name"] == "trials"
    _vm = pd.concat(
        [
            _vm[~_trials_mask],
            _vm[_trials_mask].iloc[[-1]].assign(
                view_build_id="VIEW_test_iso_B1_phase7_pct_change_scalars",
                feature_versions_json=None,
            ),
        ],
        ignore_index=True,
    )
    _vm.to_parquet(_vm_path, index=False)

    clear_registry()
    try:
        ds = Dataset(iso_root)
        enrolled = sorted({
            a for g in catalog["groups"].values() for a in g.get("animals", [])
        })
        enrolled_sel = ds.trials(
            where=f"animal_id in {enrolled!r}",
            flag_policy="default_view_v1",
        )
        run = ds.begin_run(
            name="B1_phase7_pct_change_scalars",
            parameters={"variant": variant},
        )
        compute_lose_switch(ds, enrolled_sel, run=run, variant=variant)
        ds.rebuild_view("trials")
        enrolled_sel = ds.trials(
            where=f"animal_id in {enrolled!r}",
            flag_policy="default_view_v1",
        )

        version = compute_subject_iti_auc_pct_change(
            ds, enrolled_sel, run=run,
            metric="lose_switch",
            baseline_condition="none",
            treatment_condition="clon",
            iti_params=iti_params,
        )
        run.finish()

        # Read per-animal pct_change values back from entity_features.
        all_animal_ids = sorted({a for a in enrolled})
        animals_sel = Selection(
            kind="animal",
            ids=np.array(all_animal_ids),
            label="B1_pct_change_cohort",
            _dataset=ds,
        )
        df = ds.features(
            animals_sel, "subject_iti_auc_pct_change", version=version,
        )
        values = pd.to_numeric(df["subject_iti_auc_pct_change"], errors="coerce").to_numpy()

        # auc_mean_pct_change: nanmean of per-animal values. B1 mp_analysis
        # uses pct_change.mean() on the filtered (defined-only) Series; here
        # ds.features returns NaN for undefined animals, so nanmean is the
        # correct reduction.
        actual_mean = float(np.nanmean(values))
        np.testing.assert_allclose(
            actual_mean, float(key_stats["auc_mean_pct_change"]),
            atol=1e-9, rtol=1e-9,
            err_msg="auc_mean_pct_change mismatch vs B1 meta.json",
        )

        # auc_ttest: one-sample t-test on the *defined* per-animal values
        # against 0 (mp_analysis.iti_analysis._comparison auc_comparison).
        # B1 has only 1 defined animal so the t-test is NaN — preserve that.
        defined = values[~np.isnan(values)]
        legacy_t = one_sample_ttest(defined, popmean=0.0)
        # Compare both to each other (sanity) and to B1's meta.
        np.testing.assert_allclose(
            float(legacy_t["t_stat"]),
            float(key_stats["auc_ttest_t"]),
            atol=1e-9, rtol=1e-9, equal_nan=True,
            err_msg="auc_ttest_t mismatch vs B1 meta.json (NaN-equal)",
        )
        np.testing.assert_allclose(
            float(legacy_t["p_value"]),
            float(key_stats["auc_ttest_p"]),
            atol=1e-9, rtol=1e-9, equal_nan=True,
            err_msg="auc_ttest_p mismatch vs B1 meta.json (NaN-equal)",
        )
    finally:
        clear_registry()


# ---------------------------------------------------------------------------
# B3 — Phase 9 acceptance gate: photometry PETH parity through ds.snippets
# ---------------------------------------------------------------------------
# SPEC: docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md §5 Phase 9 — photometry parity acceptance
#       gate (Horizon-1 exit per ADR-007).
# SPEC: docs/dev/ARGUS_Design_v0.35_MD/MIGRATION_PLAN_v0.35.md:222 (Stage 9) —
#       "current behavior + photometry workflows match within predefined
#       tolerance" (parity is to a *predefined* tolerance, not bit-for-bit;
#       the clock round-trip itself is "within tolerance",
#       IMPLEMENTATION_CONTRACT_v0.35.md:340).
# SPEC: docs/dev/ARGUS_Design_v0.35_MD/FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md:132 —
#       snippets(selection, streams, *, anchor='self', window=(-1, 1), ...).
# SPEC: docs/dev/ARGUS_Design_v0.35_MD/CODE_EXAMPLES_v0.35.md:233,896,924 — a SnippetBatch
#       is reduced by operating on `batch.data` directly. The canonical spec
#       has NO `ds.aggregate(snippet_batch)` PETH path (aggregate.py:133 takes a
#       Selection + scalar metric), so the PETH is a reduction over `.data`; the
#       hierarchical trial->session->across-session mean+SEM is delegated to the
#       frozen `photometry_analysis.epochs.group_mean` math (hard rule #1).
# SPEC: docs/dev/ARGUS_Design_v0.35_MD/ANALYSIS_OPERATIONS_v0.35.md:756 — a named grid
#       "must return fixed length for every entity".
# Frozen reference: tests/regression_v035/_baselines/B3_photometry_peth_one_rat/peth.parquet
#
# The frozen B3 baseline (freeze_baseline.py:286-410) is a *tone-aligned*,
# *green*-channel, isosbestic_dff PETH over P7763's two pilot sessions, with
# per-epoch baseline normalization over [-5, -1] and a session-hierarchical SEM
# (group_mean(group_col="session_id"), n=2 sessions). The canonical anchor is
# the `cue` event, which argus.ingest.annotations builds *directly* from the
# behavioral CSV's `tone_on_ts` column (annotations.py:797, "cue - tone_on_ts")
# — i.e. the catalog's default_event=tone_on_s. The `cue` count for P7763 is
# exactly 249 == B3 n_trials.
#
# Pipeline under test (ADR-035 grid path, ADR-036 dF/F conditioning, ADR-038
# on-demand materialization via the module fixture):
#   1. ds.snippets(cue_events, streams=['green_dff'],
#                  grid='tone_photometry_100hz_v1') -> (n, 1, 1500).   <- ARGUS
#   2. drop windows that fall partly out of bounds (valid_mask) to match
#      extract_epochs' whole-epoch drop -> 249 rows.
#   3. per-epoch baseline-normalize over [-5,-1] (mirrors epochs.py:115-122 —
#      the single extract_epochs step snippets does not do).
#   4. group_mean(group_col="session_id") -> per-timepoint mean+SEM.   <- frozen
#   5. assert reproduces the frozen B3 peth.parquet within predefined tolerance.

_B3_GRID = "tone_photometry_100hz_v1"
_B3_DFF_STREAM = "green_dff"
_B3_ANIMAL = "P7763"
_B3_N_TRIALS = 249  # B3 meta.json key_statistics.n_trials
# The frozen B3 PETH golden covers P7763's two ORIGINAL pilot sessions only
# (03-20 = S001 + 03-21 = S002 = 249 trials). P7763 later grew to 4 sessions
# (03-27 = S003, 03-28 = S004 added 2026-06-22); scope to the golden's sessions
# so the parity holds against the committed baseline.
_B3_SESSIONS = ("P7763_S001", "P7763_S002")
_B3_PREREQ_TABLES = (
    "sessions", "raw_files", "session_source_files", "events", "source_record_map",
)
# Predefined parity tolerance (MIGRATION_PLAN §Stage 9). This is the *target*
# once the clock-alignment discrepancy below is reconciled; the behavioral
# baselines B1/B2 reproduce at 1e-6, and the green_dff signal arrays are
# bit-identical to the validated path (see 2026-06-01 journal), so 1e-6 is the
# right target for the PETH too.
_B3_TOL = 1e-6

# B3 reproduces the frozen baseline to ~1e-12 (well within _B3_TOL) after two
# fixes landed 2026-06-01 (see journal + open-Q #3, now resolved):
#   1. ADR-039 — `Dataset.snippets` now composes the native->session clock
#      transform (device_s = scale*session_s + offset_s) and `session_alignment`
#      persists `scale`. Previously snippets sliced device-local samples against
#      session-time anchors, ignoring the transform entirely. The S002
#      bit-for-bit guard below pins this fix independently.
#   2. TTL min_edges parity — `ingest_clock_alignment` now passes
#      `min_edges = 2 if fs_digital >= 1000 else 1` to detect_trial_events,
#      matching the validated extraction (photometry_analysis.io.extract:98-99).
#      Without it the 10 kHz-digital session (P7763_S001) detected a spurious
#      extra trial and stored a wrong fit (scale ~0.9956 vs ~1.00061).


@pytest.fixture(scope="module")
def b3_conditioned_root(tmp_path_factory):
    """A conditioned tmp root built end-to-end from real pilot data (ADR-038).

    Mirrors the Phase-8 gate fixture (test_phase8_acceptance_gate.py:gate_root):
    copy the prereq canonical tables, then run the full Phase-8 ingest +
    conditioning chain so the ``green_dff`` streams and the
    ``tone_photometry_100hz_v1`` grid exist. Skips when raw data / catalog /
    prereq tables are absent (e.g. CI without the gitignored ``data/`` root).
    """
    import shutil

    project_root = Path(__file__).resolve().parents[2]
    raw_dir = project_root / "data" / "raw" / "photometry_mp_pilot"
    catalog = project_root / "catalogs" / "photometry_mp_pilot.yaml"
    canonical = project_root / "data" / "tables"
    if not raw_dir.is_dir() or not catalog.is_file():
        pytest.skip("Raw photometry_mp_pilot data / catalog not present")
    for name in _B3_PREREQ_TABLES:
        if not (canonical / f"{name}.parquet").is_file():
            pytest.skip(f"Canonical {name}.parquet not present (run earlier-phase ingest first)")

    from argus.dataset import Dataset
    from argus.grids import register_default_grids
    from argus.ingest.clock_alignment import ingest_clock_alignment
    from argus.ingest.conditioning import condition_photometry
    from argus.ingest.photometry import ingest_photometry
    from argus.ingest.streams import ingest_streams
    from argus.tables import read_table

    root = tmp_path_factory.mktemp("b3_parity_root")
    (root / "tables").mkdir(parents=True)
    for name in _B3_PREREQ_TABLES:
        shutil.copy2(canonical / f"{name}.parquet", root / "tables" / f"{name}.parquet")

    # ADR-043: raw resolves under the data root, so expose the repo's raw under
    # this tmp data root via a symlink (no copy of the heavy .doric). The legacy
    # photometry_sessions/ extract store was retired (2026-06-22); B3/B4 build
    # entirely from the raw .doric.
    (root / "raw").symlink_to(project_root / "data" / "raw")

    ds = Dataset(root)
    ingest_clock_alignment(catalog, root, project_root=project_root, ds=ds)
    ingest_streams(catalog, root, project_root=project_root)
    ingest_photometry(catalog, root, project_root=project_root)
    condition_photometry(catalog, root)
    register_default_grids(ds)

    # ``ingest_photometry`` extracts the ARGUS session store from the raw
    # ``.doric`` files. B3/B4 target P7763_S001 (the Medium 10 kHz session,
    # ``P7763_20260320``), whose ~861 MB ``.doric`` is intentionally NOT
    # committed. On a committed-only checkout (e.g. CI without the heavy raw)
    # that session's ``green_dff`` stream cannot be built, so skip rather than
    # fail — the conditioning math is unchanged; only the heavy input is absent.
    # (When the .doric is present, as in the full working tree, this is a no-op
    # and the test runs as before.)
    built = read_table(root, "streams")
    have_dff = set(built.loc[built["stream_name"] == _B3_DFF_STREAM, "session_id"])
    if "P7763_S001" not in have_dff:
        pytest.skip(
            "Raw photometry .doric for P7763_S001 (Medium session, ~861 MB) "
            "not present; ingest_photometry cannot build its green_dff stream."
        )
    return root


def test_B3_peth_via_argus_snippets_matches_frozen_baseline(b3_conditioned_root):
    """**Phase 9 acceptance gate (B3 slice).**

    The tone-aligned ``green_dff`` PETH reproduces B3's frozen
    ``peth.parquet`` through ``ds.snippets`` (the ARGUS canonical extraction)
    plus the frozen ``group_mean`` hierarchical math, within the predefined
    tolerance ``_B3_TOL`` (MIGRATION_PLAN §Stage 9).

    Per argus-migration.md hard rule #1 the math is delegated:
    ``photometry_analysis.epochs.group_mean`` does the trial -> session ->
    across-session mean+SEM. The only inline step is the per-epoch baseline
    subtraction, which mirrors ``extract_epochs`` (epochs.py:115-122) — the
    single extraction step ``ds.snippets`` does not perform.
    """
    from argus.dataset import Dataset
    from argus.tables import read_table
    from photometry_analysis.epochs import EpochData, group_mean

    baseline_dir = _baseline_dir("B3")
    peth_path = baseline_dir / "peth.parquet"
    if not peth_path.exists():
        pytest.skip("B3 baseline not yet frozen")
    expected = pd.read_parquet(peth_path)

    ds = Dataset(b3_conditioned_root)

    # Canonical anchor: `cue` events == behavioral `tone_on_ts`
    # (annotations.py:797), scoped to the B3 animal (P7763).
    events = read_table(b3_conditioned_root, "events")
    cue = events[
        (events["event_type"] == "cue")
        & (events["animal_id"] == _B3_ANIMAL)
        & (events["session_id"].isin(_B3_SESSIONS))
    ]
    cue_ids = cue["event_id"].to_numpy()
    assert len(cue_ids) == _B3_N_TRIALS, (
        f"expected {_B3_N_TRIALS} cue anchors for {_B3_ANIMAL} (B3 n_trials); "
        f"got {len(cue_ids)}"
    )

    sel = ds.selection_from_ids("event", cue_ids)
    batch = ds.snippets(
        sel,
        streams=[_B3_DFF_STREAM],
        grid=_B3_GRID,
        alignment_policy="allow_provisional",
    )

    # Fixed shape on the 100 Hz grid: window [-5, 10] s -> 1500 samples
    # (ADR-035 exclusive-end / extract_epochs convention).
    assert batch.grid_id == _B3_GRID
    assert batch.data.shape == (len(cue_ids), 1, 1500)
    assert batch.time_axis_s[0] == pytest.approx(-5.0)
    assert batch.time_axis_s[-1] == pytest.approx(10.0 - 1.0 / 100.0)
    # Grid time axis must equal the frozen B3 time_s bit-for-bit.
    np.testing.assert_allclose(
        batch.time_axis_s, expected["time_s"].to_numpy(),
        atol=1e-9, rtol=0,
        err_msg="grid time axis disagrees with frozen B3 time_s",
    )

    # extract_epochs drops a trial if ANY window sample is out of bounds; the
    # ds.snippets equivalent is "every sample in the row is valid".
    fully_valid = batch.valid_mask[:, 0, :].all(axis=1)
    n_valid = int(fully_valid.sum())
    epochs = batch.data[fully_valid, 0, :].copy()
    session_ids = batch.session_ids[fully_valid]

    # Per-epoch baseline normalization over [-5, -1] — mirrors
    # photometry_analysis.epochs.extract_epochs lines 115-122 (the single
    # extract_epochs step snippets does not perform). NOT a rewrite of the
    # validated WSLS/ITI math (hard rule #1); a deterministic mean subtraction.
    pre_s, fs = -5.0, 100.0
    bl_start_s, bl_end_s = -5.0, -1.0
    bl_start = max(0, int(round((bl_start_s - pre_s) * fs)))            # 0
    bl_end = min(epochs.shape[1], int(round((bl_end_s - pre_s) * fs)))  # 400
    epochs -= np.nanmean(epochs[:, bl_start:bl_end], axis=1, keepdims=True)

    # Session-hierarchical mean+SEM via the frozen group_mean math.
    trial_info = pd.DataFrame({"session_id": session_ids, "animal_id": _B3_ANIMAL})
    ed = EpochData(epochs=epochs, time=batch.time_axis_s, trial_info=trial_info)
    gm = group_mean(ed, group_col="session_id")

    # Parity report — surfaces the achievable tolerance (Block 4 / journal).
    d_mean = np.abs(gm["mean"] - expected["mean"].to_numpy())
    d_sem = np.abs(gm["sem"] - expected["sem"].to_numpy())
    print(
        f"\n[B3 parity] n_valid={n_valid}/{len(cue_ids)} n_sessions={gm['n']} "
        f"max|d_mean|={d_mean.max():.3e} max|d_sem|={d_sem.max():.3e}"
    )

    assert gm["mean"].shape == (1500,)
    np.testing.assert_allclose(
        gm["mean"], expected["mean"].to_numpy(),
        atol=_B3_TOL, rtol=0, equal_nan=True,
        err_msg="B3 PETH mean parity break vs frozen baseline",
    )
    np.testing.assert_allclose(
        gm["sem"], expected["sem"].to_numpy(),
        atol=_B3_TOL, rtol=0, equal_nan=True,
        err_msg="B3 PETH sem parity break vs frozen baseline",
    )


def test_B3_via_aggregate_trace_matches_frozen_baseline(b3_conditioned_root):
    """**Phase 9.5 S4 (gap G2):** B3 PETH reproduces through the *public*
    ``ds.aggregate_trace`` surface, not just the inline ``group_mean`` call.

    Same ``ds.snippets`` extraction + same per-epoch [-5,-1] baseline pre-step as
    ``test_B3_peth_via_argus_snippets_matches_frozen_baseline``, but the reduction
    now flows through ``Dataset.aggregate_trace(batch, by='session')`` -> the S3
    adapter -> the frozen ``group_mean`` (hard rule #1). Locks that the canonical
    ARGUS trace-reduction primitive reproduces the frozen baseline within
    ``_B3_TOL``. The baseline subtraction stays a caller pre-step because
    ``aggregate_trace`` is baseline-free (spec signature has no baseline param;
    ``CODE_EXAMPLES_v0.35.md:233``).

    # SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 1042 (aggregate_trace).
    # SPEC: docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md §5 line 82 (group_mean -> ds.aggregate trace).
    """
    import dataclasses

    from argus.dataset import Dataset
    from argus.tables import read_table

    baseline_dir = _baseline_dir("B3")
    peth_path = baseline_dir / "peth.parquet"
    if not peth_path.exists():
        pytest.skip("B3 baseline not yet frozen")
    expected = pd.read_parquet(peth_path)

    ds = Dataset(b3_conditioned_root)
    events = read_table(b3_conditioned_root, "events")
    cue = events[
        (events["event_type"] == "cue")
        & (events["animal_id"] == _B3_ANIMAL)
        & (events["session_id"].isin(_B3_SESSIONS))
    ]
    sel = ds.selection_from_ids("event", cue["event_id"].to_numpy())
    batch = ds.snippets(
        sel,
        streams=[_B3_DFF_STREAM],
        grid=_B3_GRID,
        alignment_policy="allow_provisional",
    )

    # Baseline-free contract: apply the per-epoch [-5,-1] baseline (samples
    # 0:400 on the 100 Hz grid) as the documented pre-step, then reduce through
    # the public aggregate_trace surface. dataclasses.replace because
    # SnippetBatch is frozen; aggregate_trace's drop_entity then matches the
    # inline test's fully-valid drop.
    data_bl = batch.data.copy()
    bl = np.nanmean(data_bl[:, :, 0:400], axis=2, keepdims=True)
    batch_bl = dataclasses.replace(batch, data=data_bl - bl)

    res = ds.aggregate_trace(batch_bl, by="session", reducer="group_mean")

    assert list(res.data.columns) == ["time_s", "mean", "sem"]
    assert len(res.data) == 1500
    np.testing.assert_allclose(
        res.data["mean"].to_numpy(), expected["mean"].to_numpy(),
        atol=_B3_TOL, rtol=0, equal_nan=True,
        err_msg="B3 PETH mean parity break via aggregate_trace",
    )
    np.testing.assert_allclose(
        res.data["sem"].to_numpy(), expected["sem"].to_numpy(),
        atol=_B3_TOL, rtol=0, equal_nan=True,
        err_msg="B3 PETH sem parity break via aggregate_trace",
    )


# ADR-039 positive regression guard. The B3 test above is xfail on the
# 2-session average because ingest_clock_alignment mis-fits P7763_S001. This
# test pins the *proven* half: for the good-fit session (P7763_S002), the
# ADR-039 snippets clock composition makes ds.snippets reproduce
# photometry_analysis.extract_epochs *bit-for-bit*. It locks in the fix so a
# regression of the snippets transform composition fails loudly (rather than
# silently turning the B3 xfail into a different xfail).
# SPEC: docs/dev/ARGUS_Design_v0.35_MD/DATA_ARCHITECTURE_v0.35.md:15 (one validated
#       session clock for streams + events + snippets).
# SPEC: docs/dev/ARGUS_v0.35_DECISIONS.md §ADR-039.
_B3_GOOD_FIT_SESSION = "P7763_S002"
# Frozen reference: extract_epochs(load_session(P7763_20260321.h5)) session-mean
# + trial count, captured 2026-06-22 when the legacy photometry_sessions/ store
# was retired (s002_extract_epochs_mean.parquet under the B3 baseline dir).
# ds.snippets must still reproduce these bit-for-bit (the ADR-039 guarantee).
_B3_BITFORBIT_N_TRIALS = 109


def test_B3_S002_snippets_reproduce_extract_epochs_bit_for_bit(b3_conditioned_root):
    """ADR-039 guard: on the good-fit session, ds.snippets == extract_epochs.

    Same green_dff stream, same cue=tone_on_ts anchors, same [-5,10]@100Hz
    window + [-5,-1] baseline. With the clock transform now composed
    (ADR-039), the ARGUS snippet epochs' session-mean must equal
    photometry_analysis.extract_epochs' session-mean to ``atol=1e-9``. The
    mean is order-invariant, so no trial-order matching is needed.
    """
    from argus.dataset import Dataset
    from argus.tables import read_table

    ds = Dataset(b3_conditioned_root)
    events = read_table(b3_conditioned_root, "events")
    cue = events[
        (events["event_type"] == "cue")
        & (events["session_id"] == _B3_GOOD_FIT_SESSION)
    ]
    sel = ds.selection_from_ids("event", cue["event_id"].to_numpy())
    batch = ds.snippets(
        sel, streams=[_B3_DFF_STREAM], grid=_B3_GRID,
        alignment_policy="allow_provisional",
    )

    # ARGUS side: keep fully-in-bounds rows; baseline-normalize over [-5,-1].
    fully_valid = batch.valid_mask[:, 0, :].all(axis=1)
    argus = batch.data[fully_valid, 0, :].copy()
    argus -= np.nanmean(argus[:, 0:400], axis=1, keepdims=True)
    argus_mean = np.nanmean(argus, axis=0)

    # Reference: photometry_analysis.extract_epochs on the legacy extracted
    # session, frozen into a committed golden (2026-06-22) when the legacy
    # photometry_sessions/ store was retired. ds.snippets must still reproduce
    # it bit-for-bit — a drift means the snippets clock-transform composition
    # regressed.
    ref = pd.read_parquet(
        _baseline_dir("B3") / "s002_extract_epochs_mean.parquet"
    )
    ref_mean = ref["green_dff_session_mean"].to_numpy()

    assert argus.shape[0] == _B3_BITFORBIT_N_TRIALS, (
        f"trial count differs: argus={argus.shape[0]} "
        f"frozen={_B3_BITFORBIT_N_TRIALS}"
    )
    np.testing.assert_allclose(
        argus_mean, ref_mean, atol=1e-9, rtol=0,
        err_msg=(
            "ADR-039 regression: ds.snippets no longer reproduces the frozen "
            "extract_epochs reference on the good-fit session. The "
            "native->session clock transform composition in loaders.py is "
            "likely broken."
        ),
    )


# ---------------------------------------------------------------------------
# B4 — Phase 9 acceptance gate: photometry epoch-summary parity through
#      ds.snippets (per-trial metrics, single 10 kHz session)
# ---------------------------------------------------------------------------
# SPEC: docs/dev/ARGUS_Design_v0.35_MD/MIGRATION_PLAN_v0.35.md:221-224 (Stage 9
#       acceptance criteria) — "current behavior + photometry workflows match
#       within predefined tolerance; ... all photometry snippets are loaded
#       through Dataset.snippets()."
# SPEC: docs/dev/ARGUS_Design_v0.35_MD/FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md:132 —
#       snippets(selection, streams, *, anchor='self', window=(-1, 1), ...).
# SPEC: tests/regression_v035/freeze_baseline.py:416-488 (run_B4) +
#       photometry_analysis.epochs.epoch_summary — the frozen B4 per-trial
#       schema (peak_amplitude, peak_latency, mean_in_window, auc).
# Frozen reference:
#       tests/regression_v035/_baselines/B4_photometry_epoch_summary/epoch_summary.parquet
#
# B4 is the per-trial counterpart to B3's session-averaged PETH: same animal
# (P7763), same tone-aligned green_dff isosbestic_dff pipeline, but a single
# 10 kHz-digital session (P7763_S001 == P7763_20260320.h5, 140 trials) and a
# per-trial epoch_summary instead of group_mean. It isolates the per-session
# math from B3's concat + group_mean (freeze_baseline.py:439-442).
#
# Pipeline under test (same ARGUS extraction as B3; epoch_summary replaces
# group_mean):
#   1. ds.snippets(cue_events[S001], streams=['green_dff'],
#      grid='tone_photometry_100hz_v1') -> (140, 1, 1500).            <- ARGUS
#   2. drop windows partly out of bounds (valid_mask) -> 140 rows.
#   3. per-epoch baseline-normalize over [-5,-1] (samples 0:400).
#   4. epoch_summary(ed)  (window=None -> entire epoch).              <- frozen
#   5. align rows by trial number; assert the 4 numeric metric columns
#      reproduce the frozen B4 epoch_summary within predefined tolerance.
#
# The ID columns are NOT value-compared: the frozen baseline's session_id is
# the photometry session name (P7763_2026-03-20_151759) while ARGUS's is the
# canonical P7763_S001 — they intentionally won't string-match. Rows are
# aligned 1:1 on trial number (ARGUS trial_number_in_session == baseline
# trial_number; both 1..140 in trial order, both from the same BEH.csv), the
# same scoping choice the B3 test makes (it compares only mean/sem, not IDs).

_B4_GRID = "tone_photometry_100hz_v1"
_B4_DFF_STREAM = "green_dff"
_B4_SESSION = "P7763_S001"          # == data/photometry_sessions/P7763_20260320.h5
_B4_ANIMAL = "P7763"
_B4_N_TRIALS = 140                  # B4 meta.json key_statistics.n_trials
_B4_METRIC_COLS = ("peak_amplitude", "peak_latency", "mean_in_window", "auc")
# Predefined parity tolerance (MIGRATION_PLAN §Stage 9), same target as B3.
# S001's clock fit is correct after the 2026-06-01 TTL min_edges fix, so the
# achievable parity is ~1e-9 (see the printed report below).
_B4_TOL = 1e-6


def test_B4_epoch_summary_via_argus_snippets_matches_frozen_baseline(b3_conditioned_root):
    """**Phase 9 acceptance gate (B4 slice).**

    The tone-aligned ``green_dff`` per-trial epoch summary for the single
    10 kHz session P7763_S001 reproduces B4's frozen
    ``epoch_summary.parquet`` through ``ds.snippets`` (the ARGUS canonical
    extraction) plus the frozen ``epoch_summary`` math, within the
    predefined tolerance ``_B4_TOL`` (MIGRATION_PLAN §Stage 9).

    Per argus-migration.md hard rule #1 the metric math is delegated:
    ``photometry_analysis.epochs.epoch_summary`` computes
    peak_amplitude / peak_latency / mean_in_window / auc. The only inline
    step is the per-epoch baseline subtraction over [-5,-1], which mirrors
    ``extract_epochs`` (epochs.py:115-123) — the single extraction step
    ``ds.snippets`` does not perform.
    """
    from argus.dataset import Dataset
    from argus.tables import read_table
    from photometry_analysis.epochs import EpochData, epoch_summary

    baseline_dir = _baseline_dir("B4")
    es_path = baseline_dir / "epoch_summary.parquet"
    if not es_path.exists():
        pytest.skip("B4 baseline not yet frozen")
    expected = pd.read_parquet(es_path)

    ds = Dataset(b3_conditioned_root)

    # Canonical anchor: `cue` events == behavioral `tone_on_ts`
    # (annotations.py:797), scoped to B4's single session P7763_S001.
    events = read_table(b3_conditioned_root, "events")
    cue = events[
        (events["event_type"] == "cue") & (events["session_id"] == _B4_SESSION)
    ]
    cue_ids = cue["event_id"].to_numpy()
    assert len(cue_ids) == _B4_N_TRIALS, (
        f"expected {_B4_N_TRIALS} cue anchors for {_B4_SESSION} (B4 n_trials); "
        f"got {len(cue_ids)}"
    )
    # event_id -> trial_number map (robust to any internal snippet reordering).
    trial_no_by_event = dict(
        zip(cue["event_id"], cue["trial_number_in_session"])
    )

    sel = ds.selection_from_ids("event", cue_ids)
    batch = ds.snippets(
        sel,
        streams=[_B4_DFF_STREAM],
        grid=_B4_GRID,
        alignment_policy="allow_provisional",
    )

    # Fixed shape on the 100 Hz grid: window [-5, 10] s -> 1500 samples.
    assert batch.grid_id == _B4_GRID
    assert batch.data.shape == (len(cue_ids), 1, 1500)
    assert batch.time_axis_s[0] == pytest.approx(-5.0)
    assert batch.time_axis_s[-1] == pytest.approx(10.0 - 1.0 / 100.0)

    # extract_epochs drops a trial if ANY window sample is out of bounds; the
    # ds.snippets equivalent is "every sample in the row is valid".
    fully_valid = batch.valid_mask[:, 0, :].all(axis=1)
    n_valid = int(fully_valid.sum())
    epochs = batch.data[fully_valid, 0, :].copy()
    valid_event_ids = batch.entity_ids[fully_valid]
    trial_numbers = np.array(
        [trial_no_by_event[eid] for eid in valid_event_ids]
    )

    # Per-epoch baseline normalization over [-5, -1] — mirrors
    # photometry_analysis.epochs.extract_epochs lines 115-123 (the single
    # extract_epochs step snippets does not perform).
    pre_s, fs = -5.0, 100.0
    bl_start_s, bl_end_s = -5.0, -1.0
    bl_start = max(0, int(round((bl_start_s - pre_s) * fs)))            # 0
    bl_end = min(epochs.shape[1], int(round((bl_end_s - pre_s) * fs)))  # 400
    epochs -= np.nanmean(epochs[:, bl_start:bl_end], axis=1, keepdims=True)

    # Per-trial metrics via the frozen epoch_summary math (window=None ->
    # entire epoch, matching freeze_baseline.py:457).
    trial_info = pd.DataFrame(
        {
            "trial_number": trial_numbers,
            "animal_id": _B4_ANIMAL,
            "session_id": _B4_SESSION,
        }
    )
    ed = EpochData(epochs=epochs, time=batch.time_axis_s, trial_info=trial_info)
    summary = epoch_summary(ed)

    # Align rows to the frozen baseline by trial number (IDs are not
    # value-compared — see the module-level note above).
    actual_metrics = summary[["trial_number", *_B4_METRIC_COLS]]
    merged = expected.merge(
        actual_metrics, on="trial_number", how="left",
        suffixes=("_expected", "_actual"),
    )
    assert len(merged) == len(expected) == _B4_N_TRIALS, (
        f"row alignment lost trials: merged={len(merged)} "
        f"expected={len(expected)} (n_valid={n_valid}/{len(cue_ids)})"
    )

    # Parity report — surfaces the achievable tolerance (Block 4 / journal).
    deltas = {
        col: float(
            np.nanmax(
                np.abs(
                    merged[f"{col}_actual"].to_numpy(dtype=float)
                    - merged[f"{col}_expected"].to_numpy(dtype=float)
                )
            )
        )
        for col in _B4_METRIC_COLS
    }
    print(
        f"\n[B4 parity] n_valid={n_valid}/{len(cue_ids)} "
        + " ".join(f"max|d_{c}|={deltas[c]:.3e}" for c in _B4_METRIC_COLS)
    )

    for col in _B4_METRIC_COLS:
        np.testing.assert_allclose(
            merged[f"{col}_actual"].to_numpy(dtype=float),
            merged[f"{col}_expected"].to_numpy(dtype=float),
            atol=_B4_TOL, rtol=0, equal_nan=True,
            err_msg=(
                f"B4 epoch_summary column {col!r} parity break vs frozen "
                f"baseline. If this fires only on peak_latency, suspect an "
                f"argmax near-tie (epochs match but the global-max sample "
                f"index differs); check the other three columns first."
            ),
        )


def test_B4_via_summarize_epochs_matches_frozen_baseline(b3_conditioned_root):
    """**Phase 9.5 S4b:** B4 per-trial epoch summary reproduces through the
    *public* ``argus.summarize_epochs`` surface (the scalar counterpart to
    ``aggregate_trace``), not just an inline ``epoch_summary`` call.

    Same ``ds.snippets`` extraction + same per-epoch [-5,-1] baseline pre-step as
    ``test_B4_epoch_summary_via_argus_snippets_matches_frozen_baseline``; the
    per-trial metric math now flows through ``summarize_epochs`` -> the S3
    adapter -> the frozen ``epoch_summary`` (hard rule #1). Rows are aligned to
    the frozen baseline by ``trial_number`` via the event_id->trial_number map
    (``summarize_epochs`` preserves ``entity_id``). Baseline stays a caller
    pre-step because the ARGUS reduction surface is baseline-free.

    # SPEC: docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md §5 line 80 (epoch_summary -> scalar aggregate).
    """
    import dataclasses

    import argus
    from argus.dataset import Dataset
    from argus.tables import read_table

    baseline_dir = _baseline_dir("B4")
    es_path = baseline_dir / "epoch_summary.parquet"
    if not es_path.exists():
        pytest.skip("B4 baseline not yet frozen")
    expected = pd.read_parquet(es_path)

    ds = Dataset(b3_conditioned_root)
    events = read_table(b3_conditioned_root, "events")
    cue = events[
        (events["event_type"] == "cue") & (events["session_id"] == _B4_SESSION)
    ]
    trial_no_by_event = dict(zip(cue["event_id"], cue["trial_number_in_session"]))
    sel = ds.selection_from_ids("event", cue["event_id"].to_numpy())
    batch = ds.snippets(
        sel,
        streams=[_B4_DFF_STREAM],
        grid=_B4_GRID,
        alignment_policy="allow_provisional",
    )

    # Baseline-free contract: apply the per-epoch [-5,-1] baseline (samples
    # 0:400 on the 100 Hz grid) as the documented pre-step, then reduce through
    # the public summarize_epochs surface.
    data_bl = batch.data.copy()
    bl = np.nanmean(data_bl[:, :, 0:400], axis=2, keepdims=True)
    batch_bl = dataclasses.replace(batch, data=data_bl - bl)

    summary = argus.summarize_epochs(batch_bl)
    summary["trial_number"] = summary["entity_id"].map(trial_no_by_event)
    actual_metrics = summary[["trial_number", *_B4_METRIC_COLS]]
    merged = expected.merge(
        actual_metrics, on="trial_number", how="left",
        suffixes=("_expected", "_actual"),
    )
    assert len(merged) == _B4_N_TRIALS, (
        f"row alignment lost trials: merged={len(merged)} expected={_B4_N_TRIALS}"
    )

    for col in _B4_METRIC_COLS:
        np.testing.assert_allclose(
            merged[f"{col}_actual"].to_numpy(dtype=float),
            merged[f"{col}_expected"].to_numpy(dtype=float),
            atol=_B4_TOL, rtol=0, equal_nan=True,
            err_msg=f"B4 {col} parity break via summarize_epochs",
        )


# ---------------------------------------------------------------------------
# ITI formula parity — ARGUS canonical-view ITI vs the Matlab-validated leaf
# ---------------------------------------------------------------------------
# SPEC: docs/ARGUS_SYSTEM_DESIGN.md §6.3/§8-A. The reinforcement / iti_s /
#   log_iti_s formula is *intentionally* reimplemented in argus/views/trials.py on
#   the canonical ``*_time_s`` columns (seconds) rather than delegated to the
#   legacy ``mp_analysis.io._derived._compute_iti`` (legacy ``*_ts`` columns, ms).
#   Clean delegation is not possible: the two take different inputs/units, and
#   ARGUS additionally materializes ``reinforcement_time_s`` for the read-time,
#   flag-policy-aware recompute (Q-iti-2) — which the leaf cannot do — and
#   delegating would force an adapter that touches frozen leaf math (hard rule
#   #1 / B5 parity). This test is the drift guard the design backlog calls for:
#   it pins the two *formulas* to each other bit-for-bit on identical anchors so
#   the ARGUS copy can never silently diverge from the validated source.


def test_argus_iti_formula_matches_leaf_compute_iti_bit_for_bit():
    """ARGUS's ``iti_s`` formula reproduces the Matlab-validated leaf
    ``mp_analysis.io._derived._compute_iti`` bit-for-bit (modulo ms<->s) on
    identical anchor inputs.

    Both compute, within a session in trial order::

        reinforcement[k] = max(house_light_on[k], L_reward[k], R_reward[k])
                           (NaN / 0 treated as -inf)
        iti[k]           = poke[k] - reinforcement[k-1]
                           (first-in-session = NaN; non-positive = NaN)

    The leaf works on legacy ``*_ts`` columns in **ms**; ARGUS on canonical
    ``*_time_s`` columns in **seconds** and additionally exposes
    ``reinforcement_time_s``.

    One **documented, intentional** divergence is asserted separately: when a
    trial's previous trial has *zero* reinforcement (all anchors NaN/0 — which
    never occurs on real data), the leaf yields ``+inf`` (the ``>0`` clamp lets
    it survive) while ARGUS cleans ``-inf -> NaN`` first and yields ``NaN``
    (argus/views/trials.py:814-817).
    """
    import numpy as np
    import pandas as pd

    from argus.views.trials import _compute_iti_columns
    from mp_analysis.io._derived import _compute_iti

    # (session, trial, poke_ms, house_light_ms, L_reward_ms, R_reward_ms),
    # already in (session, trial) order. Covers first-of-session (NaN),
    # house-light-wins, R-reward-wins, L-reward-wins, non-positive ITI (NaN),
    # and a previous-trial-no-reinforcement case (the intentional divergence).
    rows = [
        ("S1", 1,  1000.0,  1500.0,     0.0,  1800.0),  # first -> NaN
        ("S1", 2,  5000.0,  5500.0,  5200.0,     0.0),  # prev reinf 1800 -> 3200
        ("S1", 3,  9000.0,     0.0,     0.0,  9300.0),  # prev reinf 5500 -> 3500
        ("S1", 4,  9100.0, 12000.0,     0.0,     0.0),  # prev reinf 9300 -> -200 -> NaN
        ("S1", 5, 20000.0,     0.0,     0.0,     0.0),  # prev reinf 12000 -> 8000
        ("S2", 1,  2000.0,     0.0,  2500.0,     0.0),  # first -> NaN
        ("S2", 2,  6000.0,     0.0,     0.0,     0.0),  # prev reinf 2500 -> 3500
        ("S2", 3, 10000.0,     0.0,     0.0, 10500.0),  # prev (S2t2) zero reinf -> DIVERGENCE
    ]
    base = pd.DataFrame(
        rows, columns=["session_id", "trial_number_in_session", "poke", "hl", "L", "R"]
    )

    # Leaf input: legacy *_ts columns in milliseconds.
    leaf_df = pd.DataFrame({
        "session_id": base["session_id"],
        "trial_number_in_session": base["trial_number_in_session"],
        "odor_port_on_ts": base["poke"],
        "house_light_on_ts": base["hl"],
        "L_reward_ts": base["L"],
        "R_reward_ts": base["R"],
    })
    leaf_iti_ms = _compute_iti(leaf_df).to_numpy(dtype=float)

    # ARGUS input: canonical *_time_s columns in seconds (same anchors / 1000).
    argus_df = pd.DataFrame({
        "session_id": base["session_id"],
        "trial_number_in_session": base["trial_number_in_session"],
        "nose_poke_time_s": base["poke"] / 1000.0,
        "house_light_on_time_s": base["hl"] / 1000.0,
        "L_reward_time_s": base["L"] / 1000.0,
        "R_reward_time_s": base["R"] / 1000.0,
    })
    argus_out = _compute_iti_columns(argus_df)

    # Align by the typed (session, trial) key — never by row position.
    merged = argus_out.merge(
        leaf_df.assign(leaf_iti_ms=leaf_iti_ms)[
            ["session_id", "trial_number_in_session", "leaf_iti_ms"]
        ],
        on=["session_id", "trial_number_in_session"],
        how="inner",
    )
    assert len(merged) == len(base)

    argus_iti_ms = merged["iti_s"].to_numpy(dtype=float) * 1000.0
    leaf_ms = merged["leaf_iti_ms"].to_numpy(dtype=float)

    # The one engineered divergence row: leaf -> +inf, ARGUS -> NaN.
    divergent = ~np.isfinite(leaf_ms) & ~np.isnan(leaf_ms)
    assert divergent.sum() == 1, "expected exactly one engineered divergence row"
    assert np.isposinf(leaf_ms[divergent]).all(), "leaf divergence should be +inf"
    assert np.isnan(argus_iti_ms[divergent]).all(), (
        "ARGUS must clean a no-previous-reinforcement trial to NaN, not +inf "
        "(argus/views/trials.py:814-817)"
    )

    # Everywhere else: bit-for-bit agreement (NaNs in the same places).
    agree = ~divergent
    np.testing.assert_allclose(
        argus_iti_ms[agree], leaf_ms[agree],
        atol=1e-9, rtol=0, equal_nan=True,
        err_msg=(
            "ARGUS iti_s has drifted from the Matlab-validated leaf _compute_iti. "
            "The reimplementation in argus/views/trials.py must match the leaf "
            "formula bit-for-bit (ARGUS_SYSTEM_DESIGN §6.3/§8-A)."
        ),
    )

    # log_iti_s is exactly log10(iti_s) where iti_s is positive.
    iti_s = merged["iti_s"].to_numpy(dtype=float)
    pos = iti_s > 0
    np.testing.assert_allclose(
        merged["log_iti_s"].to_numpy(dtype=float)[pos], np.log10(iti_s[pos]),
        atol=1e-12, rtol=0, err_msg="log_iti_s must equal log10(iti_s)",
    )


def test_argus_sampled_both_wells_matches_leaf_compute_bit_for_bit():
    """ARGUS's ``sampled_both_wells`` (from canonical ``well_off`` events)
    reproduces the Matlab-validated leaf
    ``mp_analysis.io._derived._compute_sampled_both_wells`` (from legacy
    timestamp-list columns) one-for-one — the drift guard for the intentional
    reimplementation in ``argus/views/trials.py`` (ARGUS_SYSTEM_DESIGN §8-B.8).

    Both implement Matlab ``Trial.m::computeWSLS`` (lines 965-975): trial *k*
    (k>=2 in session) is ``1`` iff the union of {well exits in trial *k* before
    its nose poke} and {well exits in trial *k-1* after *its* nose poke}
    contains both an L and an R exit; the first trial of each session is
    ``NaN``; a trial with a missing nose poke is ``NaN``. The leaf reads
    space-separated ``*_ts`` list strings (ms); ARGUS reads ``well_off`` events
    (``time_s``, ``label``). Identical well-exploration data is fed to both and
    pinned to known answers.
    """
    import numpy as np
    import pandas as pd

    from argus.views.trials import _compute_sampled_both_wells as argus_sbw
    from mp_analysis.io._derived import _compute_sampled_both_wells as leaf_sbw

    # (session, trial, nose_poke_ms or None, [(side, exit_time_ms), ...]).
    # Covers: first-of-session (NaN); both-wells via pre-poke + post-previous;
    # one well only; the strict-`<` boundary (exit exactly at poke excluded);
    # and a missing-nose-poke trial (NaN).
    trials = [
        ("S1", 1,  1000.0, [("R", 1500.0)]),                  # first -> NaN
        ("S1", 2,  5000.0, [("L", 4000.0)]),                  # L pre + R post-prev -> 1
        ("S1", 3,  9000.0, [("L", 8000.0), ("L", 9500.0)]),   # L only -> 0
        ("S1", 4, 12000.0, [("R", 11000.0)]),                 # R pre + L post-prev -> 1
        ("S1", 5, 20000.0, []),                               # nothing in window -> 0
        ("S2", 1,  2000.0, [("L", 2500.0)]),                  # first -> NaN
        ("S2", 2,  6000.0, [("R", 6000.0)]),                  # R@poke excluded (strict <); L post-prev only -> 0
        ("S2", 3,    None, [("L",  100.0)]),                  # missing poke -> NaN
    ]
    expected = {
        ("S1", 1): np.nan, ("S1", 2): 1.0, ("S1", 3): 0.0,
        ("S1", 4): 1.0, ("S1", 5): 0.0,
        ("S2", 1): np.nan, ("S2", 2): 0.0, ("S2", 3): np.nan,
    }

    # Leaf representation: per-trial space-separated *_ts list strings (ms).
    leaf_df = pd.DataFrame([
        {
            "session_id": sid,
            "trial_number_in_session": k,
            "odor_port_on_ts": np.nan if poke is None else poke,
            "L_well_all_off_ts": " ".join(str(t) for s, t in evs if s == "L"),
            "R_well_all_off_ts": " ".join(str(t) for s, t in evs if s == "R"),
        }
        for sid, k, poke, evs in trials
    ])
    leaf_res = leaf_sbw(leaf_df)

    # ARGUS representation: trials view + a canonical well_off events table (s).
    argus_out = pd.DataFrame([
        {"session_id": sid, "trial_number_in_session": k,
         "nose_poke_time_s": np.nan if poke is None else poke / 1000.0}
        for sid, k, poke, _ in trials
    ])
    events = pd.DataFrame([
        {"session_id": sid, "trial_number_in_session": k,
         "event_type": "well_off", "time_s": t / 1000.0, "label": side}
        for sid, k, _poke, evs in trials for side, t in evs
    ])
    argus_res = argus_sbw(argus_out, events)

    # Compare both against the known answers AND each other, keyed by the typed
    # (session, trial) pair — never by row position.
    leaf_by_key = {
        (sid, k): v for sid, k, v in zip(
            leaf_df["session_id"], leaf_df["trial_number_in_session"], leaf_res)
    }
    argus_by_key = {
        (sid, k): v for sid, k, v in zip(
            argus_out["session_id"], argus_out["trial_number_in_session"], argus_res)
    }
    for key, exp in expected.items():
        lv, gv = leaf_by_key[key], argus_by_key[key]
        if np.isnan(exp):
            assert np.isnan(lv), f"leaf {key}: expected NaN, got {lv}"
            assert np.isnan(gv), f"ARGUS {key}: expected NaN, got {gv}"
        else:
            assert lv == exp, f"leaf {key}: expected {exp}, got {lv}"
            assert gv == exp, (
                f"ARGUS sampled_both_wells {key} drifted: expected {exp}, got {gv}. "
                f"argus/views/trials.py must mirror the leaf "
                f"_compute_sampled_both_wells bit-for-bit (ARGUS_SYSTEM_DESIGN §8-B.8)."
            )
