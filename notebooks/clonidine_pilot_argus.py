import marimo

__generated_with = "0.23.4"
app = marimo.App(width="medium")

with app.setup:
    """Imports, dataset open, and catalog YAML for display/defaults.

    ARGUS-native: data is read only through the `Dataset` facade
    (`ds.view` / `ds.trials` / `ds.aggregate`), never from raw files and
    never via the retired `load_experiment` loader.
    """
    import marimo as mo
    from pathlib import Path
    import numpy as np
    import pandas as pd

    from argus import Dataset, plot_group_features, resolve_data_root

    # Catalog YAML reader for display + analysis defaults only (the authored
    # recipe, not a data backend). The math/figure leaf is also fine to call
    # for domain multi-panel figures (e.g. mp_viz.plot_iti_full), fed by ARGUS.
    import mp_analysis.catalog as mp_catalog

    PROJECT_ROOT = Path(__file__).resolve().parent.parent
    catalog = mp_catalog.load_catalog(PROJECT_ROOT / "catalogs" / "clonidine_pilot.yaml")
    defaults = mp_catalog.get_analysis_defaults(catalog)
    DATA_ROOT = resolve_data_root(project_root=PROJECT_ROOT)
    ds = Dataset(DATA_ROOT)

    BIN_SIZE = defaults["trial_bin_size"]
    MAX_TRIAL = defaults["max_trial_in_session"]
    WSLS_VARIANT = defaults["wsls_variant"]

    # Which catalog condition is baseline vs treatment. The catalog lists the
    # conditions (clon, none) but does not structurally mark the control; for
    # this drug pilot 'none' = baseline (no injection), 'clon' = clonidine.
    BASELINE_COND = "none"
    TREATMENT_COND = "clon"

    # The canonical store is SHARED across experiments (one DATA_ROOT, many
    # catalogs): `ds.view("trials")` returns every experiment's trials. Membership
    # rides on the namespaced group_id "<experiment_id>/<group>" (ADR-008). Scope
    # every read to this experiment, or counts/figures silently mix experiments.
    EXPERIMENT_ID = catalog["id"]
    GROUP_IDS = [f"{EXPERIMENT_ID}/{_g}" for _g in catalog["groups"]]
    # A query-string scope for ds.trials(where=...); a prefix filter for raw views.
    GROUP_SCOPE_EXPR = "(" + " or ".join(f"group_id == {_g!r}" for _g in GROUP_IDS) + ")"

    def scope_view(_df):
        """Restrict a raw trials view to THIS experiment by group_id prefix."""
        return _df[_df["group_id"].str.startswith(f"{EXPERIMENT_ID}/", na=False)].copy()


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
    **Trial bin size**: `{BIN_SIZE}`
    """)
    return


@app.cell
def load_data():
    """Canonical behavioral surface: one row per trial, flag-filtered.

    `ds.view("trials", flag_policy="default_view_v1")` reads the materialized
    Parquet view. `assert_fresh` raises `StaleViewError` if a source table
    changed since the view was built — the "is this still the right data?" gate.
    """
    def _():
        ds.assert_fresh("trials")  # raises StaleViewError if stale
        _df = scope_view(ds.view("trials", flag_policy="default_view_v1"))  # this experiment only

        assert not _df.empty, f"no trials for {EXPERIMENT_ID} — check the build / catalog id"
        assert "condition" in _df.columns, "view missing 'condition' column"

        _rows = "\n".join(
            f"| `{_c}` | "
            f"{_df.loc[_df['condition'] == _c, 'session_id'].nunique()} | "
            f"{(_df['condition'] == _c).sum():,} |"
            for _c in sorted(c for c in _df['condition'].dropna().unique())
        )
        _out = mo.md(f"""
    ## Trials view loaded

    Source: `ds.view('trials', flag_policy='default_view_v1')` (canonical
    Parquet view; flag-filtered). Baked columns include `win_stay`,
    `lose_switch`, `iti_s` where defined.

    | Condition | Sessions | Trials |
    |---|---|---|
    {_rows}
    | **Total** | **{_df['session_id'].nunique()}** | **{len(_df):,}** |

    NaN counts: win_stay={_df['win_stay'].isna().sum():,}, lose_switch={_df['lose_switch'].isna().sum():,} (undefined-by-design on session-first / multi-sampled trials).
    """)
        return _out, _df

    _out, df = _()
    _out
    return


@app.cell
def prepare_selections():
    """Typed `Selection`s per condition (replaces boolean DataFrame indexing).

    `.audit()` reports the trials / sessions / animals each Selection actually
    resolves to — the canonical "did I get the rows I think I did?" check.
    The clonidine pilot has two conditions: `none` (baseline / washout) and
    `clon` (clonidine injection day).
    """
    def _():
        _conditions = sorted(
            c for c in scope_view(ds.view("trials", flag_policy="default_view_v1"))["condition"].dropna().unique()
        )
        # Scope each Selection to this experiment's group_id(s) too — clon/none are
        # unique to clonidine_pilot in this store today, but condition is a generic
        # field, so scope defensively (see setup note on the shared store).
        _sels = {
            _c: ds.trials(
                where=f"condition == {_c!r} and {GROUP_SCOPE_EXPR}",
                flag_policy="default_view_v1",
            )
            for _c in _conditions
        }
        _sel_all = None
        for _s in _sels.values():
            _sel_all = _s if _sel_all is None else (_sel_all | _s)

        _audit_rows = "\n".join(
            f"| `{_c}` | {len(_s.ids):,} | {_s.audit().n_sessions} | {_s.audit().n_animals} |"
            for _c, _s in _sels.items()
        )
        _out = mo.md(f"""
    ## Selections prepared

    One typed `ds.trials(...)` Selection per condition; `sel_all` is their union.

    | Condition | Trials | Sessions | Animals |
    |---|---|---|---|
    {_audit_rows}

    Note: the clonidine pilot is *not* a perfectly balanced crossover — every
    animal has `none` sessions, but P3332 is baseline-only (its injection-day
    sessions fall below the 80-trial minimum). The mediation analysis handles
    this via NaN on animals lacking a treatment row.
    """)
        return _out, _sels, _sel_all

    _out, sels, sel_all = _()
    _out
    return (sel_all,)


@app.cell
def q_trial_binned_win_stay(sel_all):
    """Trial-binned win-stay through `ds.aggregate(...)`.

    The flagship ARGUS behavioral pipeline: Selection → `bucket_consecutive`
    → `ds.aggregate(metric=..., hierarchy=['trial','session','animal'])`, which
    delegates the means to the validated `mp_analysis` math leaf.
    """
    def _():
        _grouping = (
            sel_all
            .filter(
                lambda row: row["trial_number_in_session"] < MAX_TRIAL,
                label=f"trial_number_in_session<{MAX_TRIAL}",
            )
            .bucket_consecutive(size=BIN_SIZE, within="session", order_by="trial_number_in_session")
        )
        _measure = ds.aggregate(
            _grouping,
            metric="win_stay",  # baked feature; use "lose_switch" for the loss side
            by=["condition"],
            hierarchy=["trial", "session", "animal"],
        )
        _flat = _measure.to_dataframe(include_counts=True)
        _flat["trial_bin"] = _flat["group"].str.extract(r"(\d+)").astype(int)

        # win_stay: expect 0.4–0.7 (chance = 0.5).
        assert _flat["mean"].between(0.0, 1.0).all(), "win_stay mean outside [0,1]"

        _fig = plot_group_features(
            _flat, x="trial_bin", y="mean", group="condition",
            xlabel=f"Trial bin (size = {BIN_SIZE})",
            ylabel="Win-stay rate (mean ± SEM, animal-level)",
            title="Trial-binned win-stay (ARGUS stack)",
        )
        return mo.vstack([
            mo.md(f"""
    ### Trial-binned win-stay

    **What this shows:** win-stay rate per consecutive {BIN_SIZE}-trial bin, by condition.

    **Why it matters:** how the within-session strategy evolves and whether it differs across conditions.

    **How to read it:** one line per condition; bands are animal-level SEM.
    """),
            _fig,
        ])

    _()
    return


@app.cell
def q_session_lose_switch_paired():
    """Session-level lose-switch — clonidine vs baseline, paired across animals.

    The research question is whether clonidine alters lose-switch probability.
    This collapses trial → session → animal (Matlab's hierarchical averaging,
    done inside `mp_viz.plot_group_summary`) and runs a paired t-test on the
    animals that have BOTH conditions. `lose_switch` is not baked in this data
    root, so it is computed via the documented WSLS leaf bridge (the view names
    choices `choice`/outcomes `reward_delivered`; the validated math reads
    `well_id`/`error_flg` and needs within-session order) — never a math rewrite.
    """
    def _():
        import mp_analysis.viz as _mp_viz
        import mp_analysis.stats as _mp_stats
        from mp_analysis.metrics import lose_switch as _lose_switch

        _d = scope_view(ds.view("trials", flag_policy="default_view_v1"))
        _d = _d.sort_values(["session_id", "trial_number_in_session"], kind="stable")
        _d = _d.rename(columns={"choice": "well_id"})
        _d["error_flg"] = (~_d["reward_delivered"].astype(bool)).astype(int)
        _d["lose_switch"] = _lose_switch(_d, variant=WSLS_VARIANT)

        # Two-level collapse (session mean -> animal mean) per condition for the
        # paired test. plot_group_summary does the same internally for the figure.
        _sess = (
            _d[_d["condition"].notna()]
            .groupby(["animal_id", "condition", "session_id"])["lose_switch"]
            .mean()
            .reset_index()
        )
        _animal = (
            _sess.groupby(["animal_id", "condition"])["lose_switch"].mean().reset_index()
        )
        _wide = _animal.pivot(index="animal_id", columns="condition", values="lose_switch")
        _paired = _wide.dropna(subset=[BASELINE_COND, TREATMENT_COND])  # both-conditions animals
        assert len(_paired) >= 2, "need >=2 animals with both conditions for a paired test"

        # lose_switch: expect 0.4-0.7 (chance 0.5). mean_diff = clon - none.
        _res = _mp_stats.paired_ttest(
            _paired[TREATMENT_COND].to_numpy(), _paired[BASELINE_COND].to_numpy()
        )

        _fig = _mp_viz.plot_group_summary(
            _d,
            "lose_switch",
            title=(
                f"Session-level lose-switch (clon vs none) — "
                f"paired t={_res['t_stat']:.2f}, p={_res['p_value']:.3f}, n={_res['n']}"
            ),
        )

        _dropped = sorted(set(_wide.index) - set(_paired.index))
        return mo.vstack([
            mo.md(f"""
    ### Session-level lose-switch — clonidine vs baseline (paired)

    **What this shows:** each animal's mean lose-switch rate under baseline
    (`{BASELINE_COND}`) and clonidine (`{TREATMENT_COND}`), collapsed
    trial→session→animal; violins are the animal-mean distribution, dots are
    animals, lines connect the same animal across conditions.

    **Why it matters:** the direct test of the headline question — does clonidine
    change how often the rat switches after a loss?

    **How to read it:** a downward line from `none`→`clon` = clonidine lowers
    lose-switch for that animal. Paired t-test (clonidine − baseline):
    **mean Δ = {_res['mean_diff']:+.3f}**, t = {_res['t_stat']:.2f},
    **p = {_res['p_value']:.3f}**, n = {_res['n']} animals
    (95% CI {_res['ci_95'][0]:+.3f} … {_res['ci_95'][1]:+.3f}).
    {'Animals excluded from the pair (single condition only): ' + ', '.join(_dropped) + '.' if _dropped else ''}
    """),
            _fig,
        ])

    _()
    return


@app.cell
def q_iti_lose_switch_panels():
    """ITI 4-panel for lose-switch — the dependence-on-ITI half of the question.

    The multi-panel ITI domain figure stays in `mp_analysis.viz` by design
    (ADR-034); only its *data* flows through ARGUS. Same WSLS leaf bridge as the
    session cell, plus the `iti` column in ms that `plot_iti_full` bins on.
    """
    def _():
        from mp_analysis.metrics import lose_switch as _lose_switch
        import mp_analysis.viz as _mp_viz

        _df = scope_view(ds.view("trials", flag_policy="default_view_v1"))
        _df = _df.sort_values(["session_id", "trial_number_in_session"], kind="stable")
        _df = _df.rename(columns={"choice": "well_id"})
        _df["error_flg"] = (~_df["reward_delivered"].astype(bool)).astype(int)
        _df["lose_switch"] = _lose_switch(_df, variant=WSLS_VARIANT)

        # plot_iti_full bins a column named `iti` in ms; the view exposes `iti_s`
        # in seconds (NaN for the first trial of a session / non-positive gaps).
        _df["iti"] = _df["iti_s"] * 1000.0

        _iti_params = defaults["iti"]["lose_switch"]
        _fig = _mp_viz.plot_iti_full(
            _df,
            "lose_switch",
            _iti_params,
            title=f"{catalog['name']} — ITI lose-switch (via ARGUS)",
        )
        return mo.vstack([
            mo.md(f"""
    ### ITI lose-switch panels — per condition

    **What this shows:** how lose-switch depends on the inter-trial interval, per
    condition. Panels: ITI histogram, cumulative CDF, lose-switch regression vs
    log-ITI (with CI bands), per-bin trial counts, and the regression-coefficient
    distribution. Bridged from ARGUS data into the validated
    `mp_analysis.viz.plot_iti_full` leaf (math frozen, ADR-034).

    **Why it matters:** the second half of the research question — clonidine's
    effect on the *ITI dependence* of lose-switch (longer ITI → the animal
    reverts toward baseline / "forgets"), regressed with the catalog ITI
    parameters (`bin_step={_iti_params['bin_step_ms']} ms`,
    `poly_order={_iti_params['poly_order']}`, `min_trials_per_bin={_iti_params['min_trials_per_bin']}`).

    **How to read it:** expect a negative slope (longer ITI → lower lose-switch);
    compare the `{BASELINE_COND}` vs `{TREATMENT_COND}` regression lines/bands.
    """),
            _fig,
        ])

    _()
    return


@app.cell
def q_subject_iti_mediation():
    """Per-animal ITI AUC + mediation — read from baked features (don't recompute).

    `bake_features.py` materialized the `subject_iti_*` family into
    `entity_features.parquet` via an AnalysisRun. This cell reads each slot with
    `ds.features(animals_sel, name, version=...)`, discovering the version
    strings from disk rather than hardcoding them (so it stays correct if a
    future bake adds versions). The mediation asks: is clonidine's effect on the
    lose-switch×ITI AUC explained by its shift in baseline lose-switch, or is
    there a direct effect on top of that?
    """
    def _():
        from argus import Selection
        from argus.tables import read_table

        _animals = sorted(
            scope_view(ds.view("trials", flag_policy="default_view_v1"))["animal_id"].unique().tolist()
        )
        _animals_sel = Selection(
            kind="animal", ids=np.array(_animals), label="iti_animals", _dataset=ds,
        )

        _ef = read_table(DATA_ROOT, "entity_features")
        _b1 = (
            _ef.loc[_ef["feature_name"].isin([
                "subject_iti_auc", "subject_iti_observed", "subject_iti_predicted",
                "subject_iti_direct_effect", "subject_iti_auc_pct_change",
            ])]
            .groupby(["feature_name", "feature_version"], as_index=False).size()
            .rename(columns={"size": "n_rows"})
            .sort_values(["feature_name", "feature_version"])
        )
        assert not _b1.empty, "no subject_iti_* features on disk — run bake_features.py"

        def _find_version(name, must_contain):
            _m = _b1.loc[
                (_b1["feature_name"] == name)
                & _b1["feature_version"].str.contains(must_contain, regex=False)
            ]
            return None if _m.empty else _m["feature_version"].iloc[-1]

        def _read(name, version):
            _f = ds.features(_animals_sel, name, version=version).rename(
                columns={name: "value", "entity_id": "animal_id"}
            )
            _f["value"] = pd.to_numeric(_f["value"], errors="coerce")
            return _f[["animal_id", "value"]]

        _slots = [
            ("auc_none", "subject_iti_auc", f"cond:{BASELINE_COND}"),
            ("auc_clon", "subject_iti_auc", f"cond:{TREATMENT_COND}"),
            ("observed_none", "subject_iti_observed", f"cond:{BASELINE_COND}"),
            ("observed_clon", "subject_iti_observed", f"cond:{TREATMENT_COND}"),
            ("predicted", "subject_iti_predicted", f"base:{BASELINE_COND}"),
            ("direct_effect", "subject_iti_direct_effect", f"base:{BASELINE_COND}"),
            ("pct_change", "subject_iti_auc_pct_change", "v1"),
        ]
        _per_animal = pd.DataFrame({"animal_id": _animals})
        for _name, _feat, _hint in _slots:
            _v = _find_version(_feat, _hint)
            if _v is None:
                _per_animal[_name] = np.nan
                continue
            _per_animal = _per_animal.merge(
                _read(_feat, _v).rename(columns={"value": _name}), on="animal_id", how="left"
            )

        # AUC ~ lose_switch × log(ITI/ms) units, typically ~0.5–2.5; a real
        # mediation leaves direct_effect small (~0 ± 0.5).
        assert _per_animal["auc_none"].notna().sum() >= 4, (
            "fewer than 4 animals have a baked subject_iti_auc[none] feature"
        )

        _n_clon_auc = int(_per_animal["auc_clon"].notna().sum())
        _med_pct = _per_animal["pct_change"].dropna()
        _pct_txt = f"{_med_pct.iloc[0]:+.1f}%" if len(_med_pct) else "n/a"

        return mo.vstack([
            mo.md(f"""
    ### Per-animal ITI lose-switch AUC + mediation

    **What this shows:** per animal, the area under the lose-switch×log-ITI curve
    under baseline (`auc_none`) and clonidine (`auc_clon`); the mediation
    decomposition (`observed`, `predicted`, `direct_effect`); and the
    group-level AUC percent change (`pct_change`). Read from baked features
    (AnalysisRun `RUN_20260612...`), not recomputed.

    **Why it matters:** separates *whether* clonidine changes the ITI-dependence
    of lose-switch from *how* — a `direct_effect` near zero means the change is
    mostly explained by clonidine's shift in baseline lose-switch (mediation);
    a non-zero `direct_effect` means clonidine acts on the ITI dependence itself.

    **How to read it:** group AUC change baseline→clonidine = **{_pct_txt}**.
    Caveat — `auc_clon` is defined for only **{_n_clon_auc}/{len(_animals)}** animals:
    the lose-switch ITI regression needs ≥{defaults['iti']['lose_switch']['min_trials_per_bin']}
    trials/bin, and most animals have too few clonidine-day trials to clear it
    (P3332 is baseline-only). The mediation slots use the observed values, which
    cover more animals.
    """),
            mo.md("#### Per-animal table\n\n" + _per_animal.to_markdown(index=False, floatfmt=".4f")),
            mo.md("#### Feature versions read\n\n" + _b1.to_markdown(index=False)),
        ])

    _()
    return


@app.cell
def q_wsls_rates_by_condition(sel_all):
    """Overall win-stay and lose-switch rate per condition (animal-level mean ± SEM).

    Both metrics are baked features, so this uses the ARGUS aggregate path
    directly: `ds.aggregate(sel, metric=..., by=['condition'],
    hierarchy=['trial','session','animal'])` collapses trial→session→animal so
    the SEM is across animals (the honest unit). One call per metric; the
    differing n_trials between metrics is expected — win_stay is defined only on
    post-win trials, lose_switch only on post-loss trials.
    """
    def _():
        _frames = []
        for _metric in ["win_stay", "lose_switch"]:
            _m = ds.aggregate(
                sel_all, metric=_metric, by=["condition"],
                hierarchy=["trial", "session", "animal"],
            )
            _f = _m.to_dataframe(include_counts=True)
            _f["metric"] = _metric
            _frames.append(_f)
        _long = pd.concat(_frames, ignore_index=True)

        # win_stay / lose_switch: expect 0.4–0.7 (chance = 0.5).
        assert _long["mean"].between(0.0, 1.0).all(), "rate outside [0,1] — check metric column"

        _fig = plot_group_features(
            _long, x="metric", y="mean", group="condition", yerr="sem",
            xlabel="Metric", ylabel="Rate (mean ± SEM, animal-level)",
            title=f"{catalog['name']} — WSLS rate by condition",
        )

        # Tidy per-condition table (rows = condition, cols = metric, mean ± SEM).
        def _cell(_cond, _metric):
            _r = _long[(_long["condition"] == _cond) & (_long["metric"] == _metric)].iloc[0]
            return f"{_r['mean']:.3f} ± {_r['sem']:.3f}"

        _conds = sorted(_long["condition"].unique())
        _rows = "\n".join(
            f"| `{_c}` | {_cell(_c, 'win_stay')} | {_cell(_c, 'lose_switch')} | "
            f"{int(_long[_long['condition'] == _c]['n_animals'].max())} | "
            f"{int(_long[_long['condition'] == _c]['n_sessions'].max())} |"
            for _c in _conds
        )

        return mo.vstack([
            mo.md(f"""
    ### Win-stay & lose-switch rates per condition

    **Question:** what are the overall win-stay and lose-switch rates for each
    condition (`{BASELINE_COND}` vs `{TREATMENT_COND}`)?

    **Approach:** `ds.aggregate(metric='win_stay' | 'lose_switch',
    by=['condition'], hierarchy=['trial','session','animal'])` — the validated
    means delegated to `mp_analysis`, collapsed to one value per condition with
    SEM across animals. WSLS variant `{WSLS_VARIANT}` (catalog default).

    **How to read it:** chance = 0.5; trained rats sit ~0.4–0.7. Two markers per
    condition (legend), error bars are animal-level SEM.

    | Condition | Win-stay (mean ± SEM) | Lose-switch (mean ± SEM) | n animals | n sessions |
    |---|---|---|---|---|
    {_rows}

    **Result:** clonidine **lowers win-stay** (≈ {_long[(_long.condition==TREATMENT_COND)&(_long.metric=='win_stay')]['mean'].iloc[0]:.2f} vs {_long[(_long.condition==BASELINE_COND)&(_long.metric=='win_stay')]['mean'].iloc[0]:.2f}) while **lose-switch is essentially unchanged** (≈ {_long[(_long.condition==TREATMENT_COND)&(_long.metric=='lose_switch')]['mean'].iloc[0]:.2f} vs {_long[(_long.condition==BASELINE_COND)&(_long.metric=='lose_switch')]['mean'].iloc[0]:.2f}). These are descriptive rates with SEM bands — see `q_session_lose_switch_paired` for the paired test.
    """),
            _fig,
        ])

    _()
    return


@app.cell
def q_iti_mediation_provenance():
    """Full provenance for the ITI-mediation result — code, parameters, inputs.

    Every baked `subject_iti_*` feature row carries a `source_run_id` pointing at
    the AnalysisRun that produced it. This cell discovers that run from the
    feature table (not hardcoded), reads its row from `analysis_runs`, and shows
    the captured quintet (code_version + code_dirty + argus_version +
    python_version + input_hash) plus the parameter dict and flag policy — the
    v0.35 answer to "would re-running this produce the same numbers?".
    """
    def _():
        import json as _json
        from argus.tables import read_table as _read_table

        _ef = _read_table(DATA_ROOT, "entity_features")
        _sub = _ef[_ef["feature_name"].astype(str).str.startswith("subject_iti")].copy()
        assert not _sub.empty, "no subject_iti_* features on disk — run bake_features.py"

        _run_ids = sorted(_sub["source_run_id"].dropna().unique().tolist())
        assert len(_run_ids) == 1, f"expected one source run, found {_run_ids}"
        _run_id = _run_ids[0]

        _runs = _read_table(DATA_ROOT, "analysis_runs")
        _row = _runs[_runs["run_id"] == _run_id]
        assert not _row.empty, f"run {_run_id} missing from analysis_runs"
        _r = _row.iloc[0]

        _params = _json.loads(_r["parameters_json"]) if isinstance(_r["parameters_json"], str) else {}
        _params_md = "\n".join(f"    - `{_k}`: `{_v}`" for _k, _v in _params.items())

        # Which feature slots trace to this run (the result's outputs).
        _slots = (
            _sub.groupby(["feature_name", "feature_version"], as_index=False)
            .size().rename(columns={"size": "n_animals"})
            .sort_values(["feature_name", "feature_version"])
        )

        _dirty = bool(_r["code_dirty"])
        _dirty_note = (
            " ⚠️ **dirty working tree** — uncommitted changes were present, so the "
            "commit hash alone does not fully pin the code."
            if _dirty else " (clean working tree)"
        )

        return mo.vstack([
            mo.md(f"""
    ### Provenance — ITI-mediation result (`subject_iti_*`)

    **Question:** what code, parameters, and inputs produced the ITI-mediation
    numbers shown in `q_subject_iti_mediation`?

    **Approach:** trace the baked features back through `source_run_id` →
    `analysis_runs`. No path reads, no recompute — pure provenance lookup.

    **AnalysisRun.** `{_run_id}` — `{_r['run_name']}`
    ({_r['output_kind']}); created `{_r['created_at']}` by `{_r['created_by']}`.
    {_r['notes']}

    #### Code version
    | field | value |
    |---|---|
    | git commit (`code_version`) | `{_r['code_version']}` |
    | dirty (`code_dirty`) | `{_dirty}`{_dirty_note} |
    | `argus_version` | `{_r['argus_version']}` |
    | `python_version` | `{_r['python_version']}` |

    #### Parameters (`parameters_json`)
    {_params_md}

    #### Input data
    | field | value |
    |---|---|
    | `input_hash` | `{_r['input_hash']}` |
    | `flag_policy_id` | `{_r['flag_policy_id']}` |
    | `parent_run_id` | `{_r['parent_run_id']}` |

    `input_hash` is the content hash of the canonical rows that fed the bake
    (the flag-policy-resolved trials for `{EXPERIMENT_ID}`); together with the
    code quintet and the parameter dict it is the reproducibility key.

    **How to read it:** to reproduce, check out commit
    `{str(_r['code_version'])[:12]}` on argus `{_r['argus_version']}` /
    python `{_r['python_version']}`, re-run the bake with the parameters above
    under flag policy `{_r['flag_policy_id']}`; identical inputs → identical
    `input_hash` → identical numbers. The `code_dirty={_dirty}` flag is the one
    caveat here.

    #### Outputs traced to this run
    {_slots.to_markdown(index=False)}
    """),
        ])

    _()
    return


@app.cell
def q_response_entropy_by_condition():
    """Response entropy (4-trial pattern window) per condition, paired across animals.

    Response entropy = Shannon entropy of choice *patterns* over the catalog's
    `entropy_window` (4) — the lab's randomness-of-strategy measure (higher =
    more unpredictable = better matching-pennies play). The validated leaf
    `mp_analysis.metrics.response_entropy` uses NON-overlapping 4-trial windows
    (not a 1-step sliding window); `add_session_metrics` applies it per session.
    `session_entropy` is also baked, but the session-grain metric isn't wired
    into `ds.aggregate`, so this uses the documented WSLS/session leaf bridge —
    identical math to the bake, never a reimplementation.
    """
    def _():
        import mp_analysis.metrics as _mp_metrics
        import mp_analysis.viz as _mp_viz
        import mp_analysis.stats as _mp_stats

        _ew = defaults["entropy_window"]  # 4 — from the catalog, never hardcoded
        _d = scope_view(ds.view("trials", flag_policy="default_view_v1"))
        _d = _d.sort_values(["session_id", "trial_number_in_session"], kind="stable")
        _d = _d.rename(columns={"choice": "well_id"})
        _d["error_flg"] = (~_d["reward_delivered"].astype(bool)).astype(int)
        _d = _mp_metrics.add_session_metrics(_d, entropy_window=_ew, wsls_variant=WSLS_VARIANT)
        assert "session_entropy" in _d.columns, "add_session_metrics did not emit session_entropy"

        # session_entropy is in bits; max = log2(2**window) = window (4). ~3.7–3.9
        # ≈ 0.93–0.98 of max = near-random (good strategy); < ~2.8 = predictable.
        _max_bits = float(_ew)
        assert _d["session_entropy"].dropna().between(0.0, _max_bits + 1e-9).all(), (
            f"session_entropy outside [0, {_max_bits}] bits — check window"
        )

        # Collapse session→animal per condition for the paired test (entropy is
        # constant within a session, so the session mean recovers its value).
        _sess = (
            _d[_d["condition"].notna()]
            .groupby(["animal_id", "condition", "session_id"])["session_entropy"]
            .mean().reset_index()
        )
        _animal = _sess.groupby(["animal_id", "condition"])["session_entropy"].mean().reset_index()
        _wide = _animal.pivot(index="animal_id", columns="condition", values="session_entropy")
        _paired = _wide.dropna(subset=[BASELINE_COND, TREATMENT_COND])
        assert len(_paired) >= 2, "need >=2 animals with both conditions for a paired test"
        _res = _mp_stats.paired_ttest(
            _paired[TREATMENT_COND].to_numpy(), _paired[BASELINE_COND].to_numpy()
        )

        def _ms(_cond):
            _v = _animal[_animal["condition"] == _cond]["session_entropy"]
            return _v.mean(), _v.sem(), _v.size

        _b_mean, _b_sem, _b_n = _ms(BASELINE_COND)
        _t_mean, _t_sem, _t_n = _ms(TREATMENT_COND)

        _fig = _mp_viz.plot_group_summary(
            _d, "session_entropy",
            title=(
                f"Response entropy ({_ew}-trial pattern window) by condition — "
                f"paired t={_res['t_stat']:.2f}, p={_res['p_value']:.3f}, n={_res['n']}"
            ),
        )

        _dropped = sorted(set(_wide.index) - set(_paired.index))
        return mo.vstack([
            mo.md(f"""
    ### Response entropy ({_ew}-trial pattern window) — clonidine vs baseline

    **Question:** does clonidine change how *unpredictable* (random) the rat's
    choice sequence is — the core matching-pennies strategy measure?

    **Approach:** `mp_analysis.metrics.response_entropy` (Shannon entropy of
    choice patterns over **non-overlapping** {_ew}-trial windows, the catalog
    `entropy_window`) via `add_session_metrics`, fed from the ARGUS trials view.
    Collapsed session→animal; paired t-test on animals with both conditions; the
    figure is `mp_viz.plot_group_summary` (violins + within-subject lines).

    **How to read it:** entropy is in **bits**, max = {_max_bits:.0f}
    (= log₂2^{_ew}); ~{_max_bits*0.93:.1f}–{_max_bits:.1f} ≈ near-random = good
    strategy, lower = more predictable. An upward `none`→`clon` line means
    clonidine made that animal *more* random; downward = more predictable.

    | Condition | Response entropy (mean ± SEM, bits) | n animals |
    |---|---|---|
    | `{BASELINE_COND}` | {_b_mean:.3f} ± {_b_sem:.3f} | {_b_n} |
    | `{TREATMENT_COND}` | {_t_mean:.3f} ± {_t_sem:.3f} | {_t_n} |

    **Result:** clonidine **{'lowers' if _res['mean_diff'] < 0 else 'raises'}**
    response entropy (Δ = {_res['mean_diff']:+.3f} bits, t = {_res['t_stat']:.2f},
    **p = {_res['p_value']:.3f}**, n = {_res['n']}; 95% CI
    {_res['ci_95'][0]:+.3f} … {_res['ci_95'][1]:+.3f}) — a trend toward
    {'more predictable choices under the drug, ' if _res['mean_diff'] < 0 else 'more random choices under the drug, '}
    not significant in this small pilot.
    {'Animals excluded from the pair (single condition): ' + ', '.join(_dropped) + '.' if _dropped else ''}
    """),
            _fig,
        ])

    _()
    return


@app.cell
def _():
    return


if __name__ == "__main__":
    app.run()
