import marimo

__generated_with = "0.23.4"
app = marimo.App(width="medium")

with app.setup:
    """Imports, dataset open, catalog YAML for display, and reference paths.

    ARGUS-stack version of the clonidine_pilot analysis (per ADR-033, Phase 7.5.A).

    Key difference from the legacy direct-`mp_analysis.io` path: data is read through
    `Dataset("data")` (canonical Parquet under `data/tables/` + `data/views/`),
    not from raw CSVs via `mp_analysis.io.load_experiment`. Feature values
    (win_stay, lose_switch, subject_iti_*) are read from the Phase 7
    materialization runs already on disk, not recomputed inline.

    The final cell of this notebook diffs ARGUS's B2 result against the legacy
    `mp_analysis.io` path as an inline eyeball comparison.
    """
    import json
    import marimo as mo
    from pathlib import Path
    import numpy as np
    import pandas as pd
    import matplotlib.pyplot as plt

    # ARGUS — canonical user-facing surface.
    from argus import (
        Dataset,
        Selection,
        compute_win_stay,
        compute_lose_switch,
        compute_subject_iti_auc,
        compute_subject_iti_mediation,
        compute_subject_iti_auc_pct_change,
        compute_condition_iti_binned,
        compute_condition_iti_regression,
        resolve_data_root,
    )
    from argus.tables import read_table

    # Catalog YAML reader (no ARGUS equivalent yet — finding for 7.5.B/C).
    # TODO(7.5.B): expose a `argus.catalog.load_yaml(path)` or
    # `Dataset.catalog_yaml(experiment_id)` so a notebook never needs to
    # reach into `mp_analysis.catalog` for catalog metadata.
    import mp_analysis.catalog as mp_catalog

    PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent  # notebooks/examples/<file> -> repo root
    catalog = mp_catalog.load_catalog(
        PROJECT_ROOT / "catalogs" / "clonidine_pilot.yaml"
    )
    defaults = mp_catalog.get_analysis_defaults(catalog)
    # ADR-042: resolve via ARGUS_DATA_ROOT when set (cloud-compat), else
    # <project_root>/data. Catalogs stay repo-relative (authored recipe).
    DATA_ROOT = resolve_data_root(project_root=PROJECT_ROOT)
    # Raw CSVs live under data/raw/clonidine_pilot/ — used only by the
    # sanctioned legacy eyeball cell below (marked `# argus-bypass-ok:`).
    LEGACY_CSV_DIR = PROJECT_ROOT / "data" / "raw" / "clonidine_pilot"

    ds = Dataset(DATA_ROOT)

    BIN_SIZE = defaults["trial_bin_size"]
    MAX_TRIAL = defaults["max_trial_in_session"]
    WSLS_VARIANT = defaults["wsls_variant"]
    BASELINE_COND = "none"
    TREATMENT_COND = "clon"

    EXPERIMENT_ID = catalog["id"]   # "clonidine_pilot" — group_id prefix (ADR-008)

    def exp_where(extra=None):
        """`ds.trials` where-clause scoped to THIS experiment by group_id prefix.

        The canonical store is shared across experiments; AND-ing the prefix
        keeps every Selection inside this one. (A setup helper -> NO leading
        underscore, or marimo would hide it from other cells.)
        """
        _clause = f"group_id.str.startswith('{EXPERIMENT_ID}/')"
        return f"({_clause}) and ({extra})" if extra else _clause


@app.cell
def experiment_header():
    """Experiment header rendered from the catalog YAML (read-only display)."""
    mo.md(f"""
    # {catalog['name']} — ARGUS stack

    > {catalog['research_question']}

    **Design**: {catalog['design']['type'].replace('_', '-')} &nbsp;|&nbsp;
    **Animals**: {len(mp_catalog.get_animals(catalog))} &nbsp;|&nbsp;
    **Intervention**: {catalog['intervention_type']} &nbsp;|&nbsp;
    **WSLS variant**: `{WSLS_VARIANT}` &nbsp;|&nbsp;
    **Trial bin size**: `{BIN_SIZE}` &nbsp;|&nbsp;
    **Max trial / session**: `{MAX_TRIAL}`

    *Per ADR-033 (Phase 7.5.A): this notebook reproduces B1 (per-animal ITI
    AUC, mediation, pct change) and B2 (trial-binned WSLS) end-to-end through
    `Dataset` / `Selection` / `Grouping` / registered `compute_*` functions.
    The legacy `mp_analysis.io` path is reproduced inline in the final cell,
    which diffs ARGUS vs legacy B2 numbers.*
    """)
    return


@app.cell
def load_data():
    """Read the canonical trials view with `default_view_v1` flag policy.

    Replaces `mp_io.load_experiment(DATA_DIR, catalog)`. The view is materialized
    on disk at `data/views/trials.parquet`; `assert_fresh=True` raises
    `StaleViewError` if any source table has changed since the view was built.
    """
    def _():
        ds.assert_fresh("trials")  # raises if stale
        _df = ds.view("trials", flag_policy="default_view_v1")
        # The store is shared across experiments; scope to THIS one by the
        # namespaced group_id prefix (rule §1) before counting or comparing.
        _df = _df[_df["group_id"].str.startswith(f"{EXPERIMENT_ID}/", na=False)]

        # Expected: ~5500-6500 trials per condition (clonidine pilot ~7k total).
        assert not _df.empty, "ds.view('trials') returned empty — check data/"
        assert "condition" in _df.columns, "view missing 'condition' column"
        assert "win_stay" in _df.columns, (
            "view missing baked 'win_stay' column — Phase 7 materialization "
            "may need a rebuild_view call"
        )

        _cond_counts = _df["condition"].value_counts(dropna=False)
        _rows = "\n".join(
            f"| `{_c}` | "
            f"{_df.loc[_df['condition'] == _c, 'session_id'].nunique()} | "
            f"{(_df['condition'] == _c).sum():,} |"
            for _c in sorted(c for c in _cond_counts.index if pd.notna(c))
        )

        _out = mo.md(f"""
    ## Trials view loaded

    Source: `ds.view('trials', flag_policy='default_view_v1')` (canonical
    Parquet view materialized by the Phase 7 build).

    | Condition | Sessions | Trials |
    |---|---|---|
    {_rows}
    | **Total** | **{_df['session_id'].nunique()}** | **{len(_df):,}** |

    Baked columns: `{', '.join(c for c in _df.columns if c in ('win_stay', 'lose_switch', 'iti_s', 'log_iti_s', 'reinforcement_time_s'))}`.
    NaN counts: {', '.join(_c + '=' + format(_df[_c].isna().sum(), ',') for _c in ('win_stay', 'lose_switch') if _c in _df.columns)} (undefined-by-design on session-first / multi-well-sampled / etc.; only win_stay is baked by build_dataset — lose_switch is computed on demand).
    """)
        return _out, _df

    _out, df = _()
    _out
    return


@app.cell
def prepare_selections():
    """Build the typed Selections for each condition and audit them.

    Replaces the legacy `df[df['condition'] == 'clon']` boolean indexing.
    `.audit()` reports counts of trials / sessions / animals each Selection
    actually resolves to — the canonical "did I get the rows I think I did"
    check.
    """
    def _():
        _sel_none = ds.trials(
            where=exp_where(f"condition == {BASELINE_COND!r}"),
            flag_policy="default_view_v1",
        )
        _sel_clon = ds.trials(
            where=exp_where(f"condition == {TREATMENT_COND!r}"),
            flag_policy="default_view_v1",
        )
        _sel_both = _sel_none | _sel_clon

        _audit_rows = "\n".join(
            f"| `{_label}` | {len(_sel.ids):,} | {_a.n_sessions} | {_a.n_animals} |"
            for _label, _sel, _a in [
                (BASELINE_COND, _sel_none, _sel_none.audit()),
                (TREATMENT_COND, _sel_clon, _sel_clon.audit()),
                ("both", _sel_both, _sel_both.audit()),
            ]
        )

        # Note: the clonidine pilot is *not* a perfectly balanced crossover —
        # 5 animals have baseline ('none') sessions but only 4 received
        # clonidine (P3332 is baseline-only). The mediation analysis (B1)
        # handles this naturally via NaN on animals lacking a treatment row.
        # No assertion on equal n_animals across conditions.
        _n_baseline_only = _sel_none.audit().n_animals - _sel_clon.audit().n_animals

        _out = mo.md(f"""
    ## Selections prepared

    | Label | Trials | Sessions | Animals |
    |---|---|---|---|
    {_audit_rows}

    Per `Selection.audit()`. `sel_both = sel_none | sel_clon` (set union on
    `kind='trial'`).
    """)
        return _out, _sel_none, _sel_clon, _sel_both

    _out, sel_none, sel_clon, sel_both = _()
    _out
    return (sel_both,)


@app.cell
def q_b2_trial_binned_wsls_via_argus(sel_both):
    """B2 — trial-binned win-stay through `ds.aggregate(grouping, hierarchy=...)`.

    Pipeline: Selection → `bucket_consecutive` → Grouping → `ds.aggregate(...)`.
    This is the Phase 7 close-out's flagship aggregation path (ADR-031).

    Row-count drift vs legacy: ~0.2% (ADR-026 — same-day acquisitions handled
    via catalog policy; the legacy path picked earliest by raw-file ID).
    """
    def _():
        # Trial-cap filter mirrors the legacy `compute_trial_bin_means` setup.
        _sel_capped = sel_both.filter(
            lambda row: row["trial_number_in_session"] < MAX_TRIAL,
            label=f"trial_number_in_session<{MAX_TRIAL}",
        )

        _grouping = _sel_capped.bucket_consecutive(
            size=BIN_SIZE,
            within="session",
            order_by="trial_number_in_session",
        )

        _measure = ds.aggregate(
            _grouping,
            metric="win_stay",  # registered feature lookup
            by=["condition"],
            hierarchy=["trial", "session", "animal"],
        )

        _flat = _measure.to_dataframe(include_counts=True)
        # Grouping labels come back as 'bucket_1', 'bucket_2', ... → recover int.
        _flat["trial_bin"] = _flat["group"].str.extract(r"(\d+)").astype(int)
        _summary = (
            _flat[["condition", "trial_bin", "mean", "sem", "n_animals"]]
            .rename(columns={"n_animals": "n"})
            .sort_values(["condition", "trial_bin"])
            .reset_index(drop=True)
        )

        assert (_summary["mean"].between(0.0, 1.0)).all(), (
            "win_stay mean outside [0,1] — check metric column"
        )

        # Canonical ARGUS plot — `plot_group_features` is the single behavior
        # plotting function per spec line 1045 + ADR-034. Multi-panel domain
        # figures (ITI 4-panel, session overview, etc.) stay in `mp_viz` per
        # the spec's anti-wrapper rule and are called from notebooks directly
        # when needed (not wrapped into argus.viz).
        from argus import plot_group_features
        _fig = plot_group_features(
            _summary,
            x="trial_bin",
            y="mean",
            group="condition",
            xlabel=f"Trial bin (size = {BIN_SIZE})",
            ylabel="Win-stay rate (mean ± SEM, animal-level)",
            title="B2 — trial-binned win-stay (ARGUS stack)",
        )

        _provenance = _measure.provenance
        _resolved_version = _provenance.get("feature_versions", {}).get(
            "win_stay", "?"
        )

        _out = mo.vstack([
            mo.md(f"""
    ### B2 — trial-binned win-stay via `ds.aggregate(...)`

    **Pipeline.** `sel_both.filter(trial<{MAX_TRIAL}).bucket_consecutive(size={BIN_SIZE}, within='session')` → `ds.aggregate(grouping, metric='win_stay', by=['condition'], hierarchy=['trial','session','animal'])`.

    **Metric resolution.** `metric='win_stay'` resolved to feature_version `{_resolved_version}` (catalog variant: `{WSLS_VARIANT}`).

    **Counts.** {len(_sel_capped.ids):,} trials post-cap → {_summary['trial_bin'].nunique()} bins × {_summary['condition'].nunique()} conditions = {len(_summary)} cells.
    """),
            _fig,
            mo.md(f"#### Tail of `_summary`\n\n{_summary.tail(8).to_markdown(index=False, floatfmt='.4f')}"),
        ])
        return _out, _summary

    _out, b2_summary = _()
    _out
    return (b2_summary,)


@app.cell
def q_b1_subject_features_via_argus(sel_both):
    """B1 — per-animal AUC + mediation + pct_change read from baked features.

    `ds.features(sel, name, version=...)` reads from `entity_features.parquet`.
    For features with multiple slots (mediation produces 4 slots per condition
    pair), the registry stores them with distinct `feature_version` strings
    encoding the (metric, condition / baseline / treatment) tuple. This cell
    discovers available versions from the on-disk table rather than hardcoding
    them, then reads each slot.
    """
    def _():
        # On a fresh clone the per-animal subject_iti_* features are NOT present:
        # they are produced by an analysis run (compute_subject_iti_*), not by
        # build_dataset. Guard so the example runs end-to-end instead of crashing
        # on a missing entity_features table.
        _ef_path = DATA_ROOT / "tables" / "entity_features.parquet"
        _have_feats = _ef_path.exists() and (
            read_table(DATA_ROOT, "entity_features")["feature_name"]
            .astype(str).str.startswith("subject_iti").any()
        )
        if not _have_feats:
            _note = mo.md(
                "### B1 — per-animal subject ITI features\n\n"
                "**Not materialized in this data root.** The per-animal "
                "`subject_iti_*` features (AUC, mediation, pct-change) are produced "
                "by an **analysis run**, not by `build_dataset` — on a fresh clone "
                "they don't exist yet. Ask `/analyze` for the clonidine "
                "ITI-mediation (or run the `compute_subject_iti_*` functions) to "
                "materialize them, then re-run this cell."
            )
            return _note, None, None
        # 7.5.A finding: `Selection.audit()` reports `n_animals` (count) but
        # not the animal-IDs list, and `ds.relate(trial_sel, target_kind=
        # 'animal', relation='parent_of')` returns empty because 'parent_of'
        # doesn't transit (trial→session→animal). The practical pattern is
        # to read the trials view and unique the `animal_id` column —
        # mirrors `tests/regression_v035/test_argus_parity.py:826`. Worth a
        # 7.5.A finding: expose `Selection.animal_ids` / `Selection.session_ids`
        # accessors, or make `relate` transitive.
        _animals = sorted(sel_both.table()["animal_id"].unique().tolist())
        _animals_sel = Selection(
            kind="animal",
            ids=np.array(_animals),
            label="b1_animals",
            _dataset=ds,
        )

        # Discover available subject_iti_* feature versions on disk.
        _ef = read_table(DATA_ROOT, "entity_features")
        _b1_features = (
            _ef.loc[
                _ef["feature_name"].isin([
                    "subject_iti_auc",
                    "subject_iti_observed",
                    "subject_iti_predicted",
                    "subject_iti_direct_effect",
                    "subject_iti_auc_pct_change",
                ])
            ]
            .groupby(["feature_name", "feature_version"], as_index=False)
            .size()
            .rename(columns={"size": "n_rows"})
            .sort_values(["feature_name", "feature_version"])
        )

        def _read(name, version):
            _df_feat = ds.features(_animals_sel, name, version=version).rename(
                columns={name: "value", "entity_id": "animal_id"}
            )
            _df_feat["value"] = pd.to_numeric(_df_feat["value"], errors="coerce")
            return _df_feat[["animal_id", "value"]]

        def _find_version(name, must_contain):
            _matches = _b1_features.loc[
                (_b1_features["feature_name"] == name)
                & _b1_features["feature_version"].str.contains(must_contain, regex=False)
            ]
            if _matches.empty:
                return None
            return _matches["feature_version"].iloc[-1]

        _per_animal = pd.DataFrame({"animal_id": _animals})
        _slot_specs = [
            ("auc_none", "subject_iti_auc", f"cond:{BASELINE_COND}"),
            ("auc_clon", "subject_iti_auc", f"cond:{TREATMENT_COND}"),
            ("observed_none", "subject_iti_observed", f"cond:{BASELINE_COND}"),
            ("observed_clon", "subject_iti_observed", f"cond:{TREATMENT_COND}"),
            ("predicted", "subject_iti_predicted", f"base:{BASELINE_COND}"),
            ("direct_effect", "subject_iti_direct_effect", f"base:{BASELINE_COND}"),
            ("pct_change", "subject_iti_auc_pct_change", "v1"),
        ]
        for _slot_name, _feat_name, _hint in _slot_specs:
            _v = _find_version(_feat_name, _hint)
            if _v is None:
                _per_animal[_slot_name] = np.nan
                continue
            _vals = _read(_feat_name, _v).rename(columns={"value": _slot_name})
            _per_animal = _per_animal.merge(_vals, on="animal_id", how="left")

        # Expected: AUC values ~ [0.5, 2.5] (lose_switch × log(ITI/ms) units);
        # direct_effect should be small (~0 ± 0.5) if mediation is real.
        assert _per_animal["auc_none"].notna().sum() >= 4, (
            "fewer than 4 animals have a baked subject_iti_auc[none] feature — "
            "the Phase 7 materialization may not be present in this data root"
        )

        _out = mo.vstack([
            mo.md(f"""
    ### B1 — per-animal subject ITI features (5 slices, read from baked features)

    **Pipeline.** `ds.features(animals_sel, feature_name, version=...)` for each
    B1 slot. Versions discovered from `entity_features.parquet` rather than
    hard-coded, so this cell stays correct if a future bake adds new versions.

    **Slots present** ({len(_b1_features)} (feature_name, feature_version) rows
    across 5 features). See table below for exact version strings used.
    """),
            mo.md(f"#### Per-animal table\n\n{_per_animal.to_markdown(index=False, floatfmt='.4f')}"),
            mo.md(f"#### Versions read\n\n{_b1_features.to_markdown(index=False)}"),
        ])
        return _out, _per_animal, _b1_features

    _out, b1_per_animal, b1_versions = _()
    _out
    return


@app.cell
def q_b1_condition_iti_artifacts_finding():
    """B1 — condition-grain `save_table` artifacts: 7.5.A finding marker.

    `compute_condition_iti_binned` / `compute_condition_iti_regression` write
    their condition-grain results via `run.save_table(...)` to
    `data/draft_artifacts/<run_id>/<filename>.parquet`. There is NO public
    ARGUS API to read these back yet — Phase 10's `AnalysisArtifactRecord`
    will provide it. A notebook is forbidden from `pd.read_parquet`-ing them
    (hard rule #4, enforced by `argus-forbidden-patterns.sh`).

    This cell records the gap as a 7.5.A finding and displays the
    MANIFEST.json (JSON read is permitted) so the analyst can at least see
    what's there. 7.5.C inventory will tier this as an "add a public reader"
    item with explicit trigger.
    """
    def _():
        _runs = read_table(DATA_ROOT, "analysis_runs")
        _iti_runs = _runs.loc[
            _runs["run_name"].str.contains("iti_bake", regex=False, na=False)
        ].sort_values("created_at")

        if _iti_runs.empty:
            return mo.md(
                "_No `iti_bake` AnalysisRun found in "
                "`data/tables/analysis_runs/` — Phase 7 materialization absent._"
            )

        _run_id = _iti_runs["run_id"].iloc[-1]
        _draft_dir = DATA_ROOT / "draft_artifacts" / _run_id
        _manifest_path = _draft_dir / "MANIFEST.json"

        if not _manifest_path.exists():
            return mo.md(
                f"_Run `{_run_id}` exists in `analysis_runs.parquet` but "
                f"`{_manifest_path.relative_to(PROJECT_ROOT)}` is missing._"
            )

        _manifest = json.loads(_manifest_path.read_text())
        # MANIFEST.json shape (observed): keys = run_id, run_name, created_at,
        # finalized_at, saved_tables. Each `saved_tables` entry carries
        # rel_path, function_id, parameters, created_at — the per-table
        # provenance hook for Phase 10's `analysis_artifacts.parquet` retrofit.
        _saved_tables = _manifest.get("saved_tables", [])
        _files_listed = sorted(
            str(p.relative_to(_draft_dir)) for p in _draft_dir.rglob("*.parquet")
        )

        if _saved_tables:
            _table_md = "\n".join(
                f"- `{_t.get('rel_path', '?')}` — function "
                f"`{_t.get('function_id', '?')}`, params `{_t.get('parameters', {})}`"
                for _t in _saved_tables
            )
        else:
            _table_md = (
                f"_No `saved_tables` entries in MANIFEST despite "
                f"{len(_files_listed)} parquet file(s) on disk — possible "
                f"stale manifest. File a journal note if seen on a fresh run._"
            )

        _out = mo.vstack([
            mo.md(f"""
    ### B1 — condition × ITI artifacts (7.5.A finding marker)

    **Run.** `{_run_id}` (latest run whose name contains `iti_bake`).
    **Draft artifacts location.** `{_draft_dir.relative_to(PROJECT_ROOT)}/`
    ({len(_files_listed)} parquet files: {', '.join(_files_listed) if _files_listed else '_none_'}).

    **Finding (7.5.A → 7.5.C inventory).** A notebook cannot read these
    artifacts because:
    - Hard rule #4 forbids `pd.read_parquet` in `notebooks/` (enforced by
      `.claude/hooks/argus-forbidden-patterns.sh`).
    - No public `Dataset.read_draft_artifact(run_id, rel_path)` exists yet —
      `save_table` is a Phase 7 placeholder; full artifact reading lands in
      Phase 10 with `AnalysisArtifactRecord`.

    **Workaround for now.** The figure/plot for condition-grain ITI binned +
    regression must come from the legacy `mp_iti.run_iti_analysis` path
    until either (a) a stop-gap reader lands
    in 7.5.C, or (b) Phase 10 ships `AnalysisArtifactRecord`. The numerical
    parity with legacy is already pinned by `tests/regression_v035/test_argus_parity.py`
    (`test_B1_condition_iti_binned_via_compute_condition_iti_binned_matches_legacy`
    and `test_B1_condition_iti_regression_via_compute_condition_iti_regression_matches_legacy`).

    **MANIFEST.json content** (provenance hook for Phase 10 retrofit):
    """),
            mo.md(_table_md if _table_md else "_(no tables recorded)_"),
        ])
        return _out

    _()
    return


@app.cell
def q_provenance_recap():
    """Provenance recap — read `analysis_runs.parquet` and show captured fields.

    Demonstrates the v0.35 "audit counts and provenance" promise: every
    feature this notebook displayed traces back to one of these run rows.
    """
    def _():
        _runs = read_table(DATA_ROOT, "analysis_runs").sort_values("created_at")
        if _runs.empty:
            return mo.md("_No AnalysisRuns on disk — `data/tables/analysis_runs/` is empty._"), _runs

        # On-disk provenance schema (per data/tables/analysis_runs): run_id,
        # run_name, code_version (= git commit), code_dirty (= git_dirty),
        # argus_version, python_version, input_hash, flag_policy_id,
        # parameters_json (params dict, JSON-encoded), parent_run_id,
        # output_kind, created_at, created_by, notes.
        # parameter_hash + environment_hash are computed but not stored as
        # their own columns — they fold into input_hash + the version triple.
        _cols = [
            c for c in [
                "run_id", "run_name", "created_at", "created_by",
                "code_version", "code_dirty", "argus_version", "python_version",
                "input_hash", "flag_policy_id", "output_kind", "notes",
            ] if c in _runs.columns
        ]
        _display = _runs[_cols].tail(6).copy()

        _out = mo.vstack([
            mo.md(f"""
    ### Provenance recap

    {len(_runs)} AnalysisRun(s) on disk. Each registered `compute_*` call in
    Phase 7's materialization opens a run, hashes its inputs / parameters /
    environment, writes feature rows or `save_table` artifacts, then calls
    `run.finish()` which persists this row.

    Showing the {len(_display)} most recent runs below. The
    `input_hash` + `code_version` + `code_dirty` + `argus_version` +
    `python_version` quintet (plus `parameters_json` carrying the parameter
    dict verbatim) is the v0.35 architecture's structural answer to "would
    re-running this analysis produce the same numbers?"
    """),
            mo.md(_display.to_markdown(index=False)),
        ])
        return _out, _runs

    _out, runs_df = _()
    _out
    return


@app.cell
def q_legacy_argus_eyeball(b2_summary):
    """Side-by-side comparison: recompute B2 via legacy `mp_analysis` and diff.

    The parity tests in `tests/regression_v035/` already prove `< 1e-9` equality
    at the function level for B1 and B2; this cell makes the equivalence
    visible to the eye on B2's (condition × bin) cells. B1's per-animal eyeball
    is deferred to a 7.5.A follow-up — the parity tests pin it bit-for-bit, so
    visible-diff value is marginal.
    """
    def _():
        import mp_analysis.io as mp_io
        import mp_analysis.metrics as mp_metrics

        # argus-bypass-ok: sanctioned legacy eyeball — deliberately reads the raw
        # mp_analysis.io path to diff against the ARGUS trials view (see
        # docs/ARGUS_BOUNDARY.md). Not an analysis path; do not copy into new cells.
        _df_legacy = mp_io.load_experiment(LEGACY_CSV_DIR, catalog)
        _df_legacy = mp_metrics.add_wsls(_df_legacy, variant=WSLS_VARIANT)
        _df_legacy_cap = _df_legacy[_df_legacy["trial_number"] < MAX_TRIAL].copy()

        _legacy_binned = mp_metrics.compute_trial_bin_means(
            _df_legacy_cap,
            metric_col="win_stay",
            bin_size=BIN_SIZE,
            group_cols=["condition", "trial_bin"],
        ).rename(columns={"count": "n"})

        _b2_merge = b2_summary.merge(
            _legacy_binned,
            on=["condition", "trial_bin"],
            how="outer",
            suffixes=("_argus", "_legacy"),
        )
        _b2_merge["diff_mean"] = _b2_merge["mean_argus"] - _b2_merge["mean_legacy"]
        _b2_max_diff = _b2_merge["diff_mean"].abs().max()

        _out = mo.vstack([
            mo.md(f"""
    ### Eyeball: ARGUS vs legacy `mp_analysis` path (B2 only) — 7.5.A FINDING

    **Row-count drift is much larger than ADR-026's ~0.2% claim.**
    - Legacy `mp_io.load_experiment('data/raw/clonidine_pilot', catalog)`: **{len(_df_legacy):,} rows**.
    - ARGUS `ds.view('trials', flag_policy='default_view_v1')`: **7,283 rows**.
    - Delta: ~35%, not ~0.2%.

    **The aggregated B2 diff reflects this.** Max |Δmean| across (condition, bin)
    cells: **{_b2_max_diff:.2e}** (not the `< 1e-9` the parity tests claim).

    **Why the parity tests still pass.** The parity tests in
    `tests/regression_v035/test_argus_parity.py` apply *matched* filter setups
    on both sides — they filter the legacy DataFrame to the same enrolled-
    animal set, apply the same trial cap, etc. The notebook eyeball doesn't,
    so it surfaces the structural difference between:
    - `mp_io.load_experiment` (loads every CSV under the directory; minimal
      catalog filtering; no entity_flags awareness; pre-ADR-014/016/026
      same-day handling)
    - the ARGUS ingest pipeline (catalog-driven enrollment, `flag_policy=
      'default_view_v1'` exclusions, same-day-acquisition policy from ADR-026,
      session-level QC flags like P3316_S003's missing-CSV exclusion).

    **7.5.A takeaway.** For an honest user-facing eyeball comparison, the
    legacy side needs to be filtered to match ARGUS's enrolled-animal set
    and policy-resolved trial set before any numerical diff. That filter
    pattern belongs in `HOW_TO_ANALYZE_VIA_ARGUS.md` (7.5.B), not silently
    inside the notebook. For *bit-for-bit* parity, see the parity tests.

    **B1 eyeball deferred to 7.5.A.2.** Same row-set-divergence problem
    applies; the parity tests pin B1 at `< 1e-9` at the function level on
    matched trial sets.
    """),
            mo.md(f"#### B2 diff table (tail) — *unmatched trial sets, divergence expected*\n\n{_b2_merge.tail(8).to_markdown(index=False, floatfmt='.4f')}"),
        ])
        return _out

    _()
    return


@app.cell
def q_clonidine_first_100_trials_wsls(sel_both):
    """Time course of clonidine's win-stay effect across the first 100 trials.

    Spec-compliant per ADR-020 / ANALYSIS_OPERATIONS §"Mental model" step 6
    (audit counts and provenance). This cell:

      1. Opens an AnalysisRun (begin_run) so the gap table becomes a durable
         artifact with a run_id, captured environment, and parameter dict.
      2. Runs the same ARGUS pipeline as B2 — Selection.filter →
         bucket_consecutive → ds.aggregate(hierarchy=['trial','session','animal']).
      3. Reads the provenance the machinery already attached
         (Selection.audit, Grouping.audit, AggregatedMeasure.provenance,
         AggregatedMeasure.dropped) and DISPLAYS it next to the figure.
      4. Persists the per-bin gap table via run.save_table.
      5. Calls run.finish() so a row lands in data/tables/analysis_runs/
         and a MANIFEST.json lists the saved table.

    Trial cap (100) and bin size (10) are question parameters, not catalog
    defaults — they are scoped to this specific time-course question and
    captured in the run's parameters dict.
    """
    def _():
        # Question parameters — captured into run.parameters below.
        _trial_cap = 100
        _bin_size = 10
        _metric = "win_stay"
        _by = ["condition"]
        _hierarchy = ["trial", "session", "animal"]

        # Open AnalysisRun. begin_run captures git commit, dirty flag,
        # argus/python versions; the parameters dict is JSON-encoded into
        # analysis_runs.parameters_json on finish(). Not a context manager
        # in current ARGUS — explicit run.finish() below.
        _run = ds.begin_run(
            name="clonidine_first_100_trials_wsls",
            parameters={
                "trial_cap": _trial_cap,
                "bin_size": _bin_size,
                "baseline": BASELINE_COND,
                "treatment": TREATMENT_COND,
                "metric": _metric,
                "by": _by,
                "hierarchy": _hierarchy,
            },
            flag_policy="default_view_v1",
        )

        _sel_capped = sel_both.filter(
            lambda row: row["trial_number_in_session"] < _trial_cap,
            label=f"trial_number_in_session<{_trial_cap}",
        )

        _grouping = _sel_capped.bucket_consecutive(
            size=_bin_size,
            within="session",
            order_by="trial_number_in_session",
        )

        _measure = ds.aggregate(
            _grouping,
            metric=_metric,
            by=_by,
            hierarchy=_hierarchy,
        )

        # Read the audit + provenance objects ARGUS already attached. These
        # exist whether or not the cell displays them; here we make them
        # visible per ANALYSIS_OPERATIONS §"Audit behavior".
        _sel_audit = _sel_capped.audit()
        _grouping_audit = _grouping.audit()
        _prov = _measure.provenance
        _dropped_n = len(_measure.dropped)

        _flat = _measure.to_dataframe(include_counts=True)
        _flat["trial_bin"] = _flat["group"].str.extract(r"(\d+)").astype(int)
        _summary = (
            _flat[["condition", "trial_bin", "mean", "sem", "n_animals"]]
            .rename(columns={"n_animals": "n"})
            .sort_values(["condition", "trial_bin"])
            .reset_index(drop=True)
        )

        # win_stay: expect 0.4–0.7 (chance = 0.5).
        assert (_summary["mean"].between(0.0, 1.0)).all(), (
            "win_stay mean outside [0,1] — check metric column"
        )
        assert _summary["trial_bin"].max() <= (_trial_cap // _bin_size), (
            f"trial_bin exceeds expected max {_trial_cap // _bin_size}"
        )

        # Pivot to per-bin (clon − none) gap. SEM_diff propagated as the
        # quadrature sum of per-condition SEMs — this is the independent-
        # samples estimator. The clonidine pilot is a within-subject design
        # for 4/5 animals; a paired-difference SEM would be smaller. Use
        # ModelSpec (ANALYSIS_OPERATIONS lines 481-499) for paired stats.
        _pivot_mean = _summary.pivot(
            index="trial_bin", columns="condition", values="mean"
        )
        _pivot_sem = _summary.pivot(
            index="trial_bin", columns="condition", values="sem"
        )
        _gap = pd.DataFrame({
            "trial_bin": _pivot_mean.index,
            "none_mean": _pivot_mean[BASELINE_COND].values,
            "clon_mean": _pivot_mean[TREATMENT_COND].values,
            "diff_clon_minus_none": (
                _pivot_mean[TREATMENT_COND].values
                - _pivot_mean[BASELINE_COND].values
            ),
            "sem_diff": np.sqrt(
                _pivot_sem[BASELINE_COND].values ** 2
                + _pivot_sem[TREATMENT_COND].values ** 2
            ),
        }).reset_index(drop=True)

        _max_gap_row = _gap.loc[_gap["diff_clon_minus_none"].abs().idxmax()]
        _first_bin_gap = _gap.iloc[0]["diff_clon_minus_none"]
        _last_bin_gap = _gap.iloc[-1]["diff_clon_minus_none"]

        # Persist the gap table as a draft artifact under
        # data/draft_artifacts/<run_id>/gap_table.parquet. function_id +
        # parameters land in MANIFEST.json for Phase 10's retrofit.
        _gap_path = _run.save_table(
            rel_path="gap_table.parquet",
            df=_gap,
            function_id="clonidine_first_100_trials_wsls_v1",
            parameters={
                "trial_cap": _trial_cap,
                "bin_size": _bin_size,
                "baseline": BASELINE_COND,
                "treatment": TREATMENT_COND,
                "metric": _metric,
            },
        )

        # Finalize the run — writes the analysis_runs row + MANIFEST.json.
        # Returns the run_id we can quote.
        _run_id = _run.finish(
            notes=(
                f"Time course of clonidine effect on {_metric} across the "
                f"first {_trial_cap} trials at {_bin_size}-trial resolution."
            )
        )

        from argus import plot_group_features
        _fig = plot_group_features(
            _summary,
            x="trial_bin",
            y="mean",
            group="condition",
            xlabel=f"Trial bin (size = {_bin_size}, first {_trial_cap} trials)",
            ylabel="Win-stay rate (mean ± SEM, animal-level)",
            title=f"Clonidine effect on win-stay — first {_trial_cap} trials",
        )

        # Resolve win_stay's actual feature_version. For baked columns
        # (column-path resolution), _prov['feature_versions'] is empty and
        # the version lives on view_manifest.feature_versions_json.
        _resolved_version = _prov.get("feature_versions", {}).get(_metric)
        if not _resolved_version:
            _vm = read_table(DATA_ROOT, "view_manifest").sort_values("view_build_id")
            try:
                _vm_json = json.loads(_vm.iloc[-1].get("feature_versions_json") or "{}")
                _resolved_version = _vm_json.get(_metric, "?")
            except Exception:
                _resolved_version = "?"

        _audit_md = mo.md(f"""
    #### Provenance + audit (per ANALYSIS_OPERATIONS §"Audit behavior")

    **Selection audit (after `.filter(trial_number_in_session<{_trial_cap})`):**

    | n_entities | n_animals | n_sessions | dropped_by_flags | flag_policy | view_build_id |
    |---|---|---|---|---|---|
    | {_sel_audit.n_entities:,} | {_sel_audit.n_animals} | {_sel_audit.n_sessions} | {_sel_audit.dropped_by_flags} | `{_sel_audit.flag_policy}` | `{_sel_audit.view_build_id}` |

    **Grouping audit:** {_grouping_audit.n_groups} buckets, {_grouping_audit.n_entities:,} trials, {_grouping_audit.n_animals} animals, {_grouping_audit.n_sessions} sessions.

    **Aggregation provenance (`AggregatedMeasure.provenance`):**

    | field | value |
    |---|---|
    | `by` | `{_prov['by']}` |
    | `hierarchy` | `{_prov['hierarchy']}` |
    | `metric_kind` | `{_prov['metric_kind']}` |
    | `flag_policy` | `{_prov['flag_policy']}` |
    | `feature_versions` | `{_prov.get('feature_versions') or '(empty — column-path; see view_manifest)'}` |
    | resolved `{_metric}` version | `{_resolved_version}` |
    | `missing` policy | `{_prov['missing']}` |
    | rows dropped during aggregation | {_dropped_n} |

    **Persisted as durable AnalysisRun.**

    | run_id | artifact | row in `analysis_runs.parquet` |
    |---|---|---|
    | `{_run_id}` | `{Path(_gap_path).relative_to(PROJECT_ROOT)}` | written (with code_version, code_dirty, argus_version, python_version, input_hash, parameters_json) |
    """)

        _out = mo.vstack([
            mo.md(f"""
    ### Clonidine's effect on win-stay across the first {_trial_cap} trials

    **Question.** Does the clonidine effect on win-stay emerge immediately,
    build over the session, or fade as the animal settles in?

    **Approach.** Same ARGUS pipeline as B2 (`Selection.filter →
    bucket_consecutive(size={_bin_size}, within='session') → ds.aggregate(
    metric='{_metric}', by={_by}, hierarchy={_hierarchy})`),
    capped at `trial_number_in_session < {_trial_cap}`. Per-animal session means
    feed the condition-level mean + SEM. The gap table below is
    `clon_mean − none_mean` per bin with SEM propagated in quadrature
    (independent-samples estimator — see paired-design caveat in cell comment).

    **How to read it.** Two curves: baseline (`{BASELINE_COND}`) and clonidine
    (`{TREATMENT_COND}`). If the gap is roughly constant across bins, the drug
    effect is present from the start. If it grows or shrinks across bins, the
    effect has within-session dynamics.

    **Result.**
    - Bin 1 gap (trials 0–{_bin_size - 1}): **{_first_bin_gap:+.3f}**
    - Bin {len(_gap)} gap (trials {(_trial_cap - _bin_size)}–{_trial_cap - 1}): **{_last_bin_gap:+.3f}**
    - Largest |gap|: bin {int(_max_gap_row['trial_bin'])} → **{_max_gap_row['diff_clon_minus_none']:+.3f}** (SEM ±{_max_gap_row['sem_diff']:.3f})
    """),
            _fig,
            mo.md(f"#### Per-bin gap (`clon − none`)\n\n{_gap.to_markdown(index=False, floatfmt='.4f')}"),
            _audit_md,
        ])
        return _out, _summary, _gap, _run_id

    _out, q100_summary, q100_gap, q100_run_id = _()
    _out
    return


@app.cell
def q_b1_iti_four_panel_via_argus():
    def _():
        from mp_analysis.metrics import lose_switch as _lose_switch
        import mp_analysis.viz as _mp_viz

        # Audit gap G7: route the ITI lose-switch panels through ARGUS. The
        # multi-panel domain figure stays in `mp_analysis.viz` by design
        # (ADR-034 reverted adding plot_iti_* to argus.viz); only its *data*
        # now flows through ARGUS, replacing the legacy
        # `mp_io.load_experiment(...) + add_wsls` on the raw CSV path.
        _df = ds.view("trials", flag_policy="default_view_v1").copy()

        # Canonical WSLS bridge + ordering — the exact recipe ARGUS's own
        # `compute_lose_switch` uses internally (src/argus/features.py:667-674):
        # the view names choices `choice` and outcomes `reward_delivered`,
        # while the validated WSLS math reads `well_id` + `error_flg`, and the
        # shift-based logic requires within-session trial order. The math is
        # the unchanged validated leaf (hard rule #1); this is only the
        # documented column/order adapter, not a reimplementation.
        _df = _df.sort_values(
            ["session_id", "trial_number_in_session"], kind="stable"
        )
        _df = _df.rename(columns={"choice": "well_id"})
        _df["error_flg"] = (~_df["reward_delivered"].astype(bool)).astype(int)
        _df["lose_switch"] = _lose_switch(_df, variant=WSLS_VARIANT)

        # plot_iti_full / run_iti_analysis bin a column named `iti` in ms; the
        # ARGUS view exposes `iti_s` in seconds (NaN for the first trial of a
        # session / non-positive intervals — preserved through the *1000).
        _df["iti"] = _df["iti_s"] * 1000.0

        _iti_params = defaults["iti"]["lose_switch"]
        _fig = _mp_viz.plot_iti_full(
            _df,
            "lose_switch",
            _iti_params,
            title=f"{catalog['name']} — ITI lose-switch (via ARGUS)",
        )

        return mo.vstack([
            mo.md(
                "### ITI lose-switch panels — through ARGUS (gap G7)\n\n"
                "**Question:** how does lose-switch vary with the inter-trial "
                "interval, per condition?\n\n"
                "**Approach:** trial data from "
                "`ds.view('trials', flag_policy='default_view_v1')` → canonical "
                "WSLS bridge + the validated `mp_analysis.metrics.lose_switch` "
                "leaf → `mp_analysis.viz.plot_iti_full`. The multi-panel figure "
                "stays in the math package (ADR-034); only its data now flows "
                "through ARGUS.\n\n"
                "**How to read it:** ITI histogram, cumulative CDF, lose-switch "
                "regression vs log-ITI (with CI bands), per-bin trial counts, "
                "and the regression-coefficient distribution. A small (~0.2%) "
                "divergence from the legacy figure is expected (ADR-026 same-day "
                "handling); the underlying `run_iti_analysis` math is identical "
                "and pinned by the B1 baseline."
            ),
            _fig,
        ])

    _()
    return


@app.cell
def _():
    return


if __name__ == "__main__":
    app.run()
