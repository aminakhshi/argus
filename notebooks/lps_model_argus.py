import marimo

__generated_with = "0.23.4"
app = marimo.App(width="medium")

with app.setup:
    """Imports, dataset open, and catalog YAML for display/defaults.

    ARGUS-native: data is read only through the `Dataset` facade
    (`ds.view` / `ds.trials` / `ds.aggregate`), never from raw files and
    never via the retired `load_experiment` loader.

    NOTE — the canonical store is SHARED across experiments (one `DATA_ROOT`,
    many catalogs: here `clonidine_pilot`, `lps_model`, `photometry_mp_pilot`).
    A bare `ds.view('trials')` returns the WHOLE store, so every cell below
    scopes to THIS experiment by the namespaced `group_id` prefix
    (`lps_model/<group>`, ADR-008). `lps_model`'s conditions (`training`,
    `post_lps`) happen to be unique to it, but the prefix scope is explicit so
    the notebook can never silently mix in another experiment's rows.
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
    catalog = mp_catalog.load_catalog(PROJECT_ROOT / "catalogs" / "lps_model.yaml")
    defaults = mp_catalog.get_analysis_defaults(catalog)
    DATA_ROOT = resolve_data_root(project_root=PROJECT_ROOT)
    ds = Dataset(DATA_ROOT)

    EXPERIMENT_ID = catalog["id"]            # "lps_model" — group_id prefix for scoping
    BIN_SIZE = defaults["trial_bin_size"]
    MAX_TRIAL = defaults["max_trial_in_session"]
    WSLS_VARIANT = defaults["wsls_variant"]
    # The analyzed comparison (between-subject LPS vs control) lives on the
    # post-drug test day; training is pre-injection and learning-confounded.
    TEST_CONDITION = "post_lps"

    def exp_where(extra=None):
        """A `ds.trials` where-clause scoped to THIS experiment by group_id prefix.

        Defined in `app.setup` WITHOUT an underscore prefix so marimo exports it
        as a global the question cells can call (underscore-prefixed names are
        cell-private and would NameError downstream).

        Defense-in-depth: even though `lps_model`'s conditions are unique in the
        store, every Selection AND-s the `group_id` prefix so it can never leak
        another experiment's trials.
        """
        _clause = f"group_id.str.startswith('{EXPERIMENT_ID}/')"
        return _clause if extra is None else f"{_clause} and ({extra})"


@app.cell
def experiment_header():
    """Experiment header rendered from the catalog YAML (read-only display)."""
    def _():
        _all_animals = {a for g in catalog["groups"].values() for a in g["animals"]}
        _group_sizes = ", ".join(
            f"{_g} (n={len(_v['animals'])})" for _g, _v in catalog["groups"].items()
        )
        return mo.md(f"""
    # {catalog['name']} — ARGUS stack

    > {catalog['research_question']}

    **Design**: {catalog['design']['type'].replace('_', '-')} &nbsp;|&nbsp;
    **Between factor**: `{catalog['design'].get('between_factor')}` &nbsp;|&nbsp;
    **Animals**: {len(_all_animals)} — {_group_sizes} &nbsp;|&nbsp;
    **Intervention**: {catalog['intervention_type']} &nbsp;|&nbsp;
    **WSLS variant**: `{WSLS_VARIANT}` &nbsp;|&nbsp;
    **Trial bin size**: `{BIN_SIZE}` &nbsp;|&nbsp;
    **min trials/session**: `{defaults.get('min_trials_per_session')}`

    *The analyzed comparison is **LPS vs control on the post-drug test day**
    (`condition == '{TEST_CONDITION}'`). Training is retained as a labeled
    condition (pre-injection, learning-confounded) for novel questions.*
    """)

    _()
    return


@app.cell
def load_data():
    """Canonical behavioral surface: one row per trial, flag-filtered, scoped.

    `ds.view("trials", flag_policy="default_view_v1")` reads the materialized
    Parquet view (the WHOLE shared store); `assert_fresh` raises
    `StaleViewError` if a source table changed since the view was built — the
    "is this still the right data?" gate. We then scope to this experiment by
    the `group_id` prefix before counting anything.
    """
    def _():
        ds.assert_fresh("trials")  # raises StaleViewError if stale
        _df_all = ds.view("trials", flag_policy="default_view_v1")
        _df = _df_all[
            _df_all["group_id"].str.startswith(f"{EXPERIMENT_ID}/", na=False)
        ].copy()

        assert not _df.empty, f"no trials for {EXPERIMENT_ID} — check the build / catalog id"
        assert "condition" in _df.columns, "view missing 'condition' column"

        # Per-condition counts, computed from the same scoped view we describe.
        _rows = "\n".join(
            f"| `{_c}` | "
            f"{_df.loc[_df['condition'] == _c, 'session_id'].nunique()} | "
            f"{_df.loc[_df['condition'] == _c, 'animal_id'].nunique()} | "
            f"{(_df['condition'] == _c).sum():,} |"
            for _c in sorted(c for c in _df['condition'].dropna().unique())
        )
        _nan_cols = [c for c in ("win_stay", "lose_switch") if c in _df.columns]
        _nan_md = ", ".join(f"{_c}={_df[_c].isna().sum():,}" for _c in _nan_cols)
        _out = mo.md(f"""
    ## Trials view loaded (scoped to `{EXPERIMENT_ID}`)

    Source: `ds.view('trials', flag_policy='default_view_v1')` (canonical
    Parquet view; flag-filtered), then scoped by `group_id` prefix
    `{EXPERIMENT_ID}/`. Baked columns include `win_stay`, `lose_switch`,
    `iti_s` where defined.

    | Condition | Sessions | Animals | Trials |
    |---|---|---|---|
    {_rows}
    | **Total** | **{_df['session_id'].nunique()}** | **{_df['animal_id'].nunique()}** | **{len(_df):,}** |

    NaN counts: {_nan_md} (undefined-by-design on session-first /
    multi-well-sampled trials — not missing data; only `win_stay` is baked by
    `build_dataset`, `lose_switch` is computed on demand).
    """)
        return _out

    _out = _()
    _out
    return


@app.cell
def prepare_selections():
    """Typed `Selection`s per condition, scoped to this experiment.

    Replaces boolean DataFrame indexing. Each Selection AND-s the `group_id`
    prefix (`_exp_where`) so it stays inside `lps_model`. `.audit()` reports the
    trials / sessions / animals each Selection actually resolves to — the
    canonical "did I get the rows I think I did?" check.
    """
    def _():
        _sel_training = ds.trials(
            where=exp_where("condition == 'training'"),
            flag_policy="default_view_v1",
        )
        _sel_post_lps = ds.trials(
            where=exp_where(f"condition == {TEST_CONDITION!r}"),
            flag_policy="default_view_v1",
        )
        _sel_all = _sel_training | _sel_post_lps

        _audit_rows = "\n".join(
            f"| `{_label}` | {len(_s.ids):,} | {_a.n_sessions} | {_a.n_animals} |"
            for _label, _s, _a in [
                ("training", _sel_training, _sel_training.audit()),
                ("post_lps", _sel_post_lps, _sel_post_lps.audit()),
                ("all", _sel_all, _sel_all.audit()),
            ]
        )

        # Between-subject split on the analyzed test day (group_id = lps_model/<group>).
        _post = _sel_post_lps.table()
        _post_group = (
            _post.groupby(_post["group_id"].str.split("/").str[-1])
            .agg(animals=("animal_id", "nunique"), trials=("animal_id", "size"))
        )
        _group_rows = "\n".join(
            f"| `{_g}` | {int(_r.animals)} | {int(_r.trials):,} |"
            for _g, _r in _post_group.iterrows()
        )

        _out = mo.md(f"""
    ## Selections prepared

    One typed `ds.trials(...)` Selection per condition (each scoped by the
    `{EXPERIMENT_ID}/` prefix); `sel_all` is their union.

    | Condition | Trials | Sessions | Animals |
    |---|---|---|---|
    {_audit_rows}

    **Post-drug test day — between-group split (the analyzed comparison):**

    | Group | Animals | Trials |
    |---|---|---|
    {_group_rows}
    """)
        return _out, _sel_all, _sel_post_lps

    _out, sel_all, sel_post_lps = _()
    _out
    return (sel_post_lps,)


@app.cell
def q_post_lps_lps_vs_control_win_stay(sel_post_lps):
    """SAMPLE QUESTION — trial-binned win-stay, LPS vs control, post-drug day.

    The flagship ARGUS behavioral pipeline applied to this experiment's core
    question: Selection (post-drug test day) → `bucket_consecutive` →
    `ds.aggregate(metric='win_stay', by=['group_id'], hierarchy=['trial',
    'session','animal'])`, which delegates the means to the validated
    `mp_analysis` math leaf. The between-subject factor (LPS vs control) rides
    on the namespaced `group_id`. Replace this cell or append your own `q_*`
    cells below.
    """
    def _():
        _grouping = (
            sel_post_lps
            .filter(
                lambda row: row["trial_number_in_session"] < MAX_TRIAL,
                label=f"trial_number_in_session<{MAX_TRIAL}",
            )
            .bucket_consecutive(size=BIN_SIZE, within="session", order_by="trial_number_in_session")
        )
        _measure = ds.aggregate(
            _grouping,
            metric="win_stay",  # baked feature; use "lose_switch" for the loss side
            by=["group_id"],    # between-subject factor: lps_model/LPS vs lps_model/control
            hierarchy=["trial", "session", "animal"],
        )
        _flat = _measure.to_dataframe(include_counts=True)
        _flat["trial_bin"] = _flat["group"].str.extract(r"(\d+)").astype(int)
        # Short legend labels: lps_model/LPS -> LPS, lps_model/control -> control.
        _flat["treatment_group"] = _flat["group_id"].str.split("/").str[-1]

        # win_stay: expect 0.4–0.7 (chance = 0.5).
        assert _flat["mean"].between(0.0, 1.0).all(), "win_stay mean outside [0,1]"

        _fig = plot_group_features(
            _flat, x="trial_bin", y="mean", group="treatment_group",
            xlabel=f"Trial bin (size = {BIN_SIZE})",
            ylabel="Win-stay rate (mean ± SEM, animal-level)",
            title="Post-drug day: win-stay, LPS vs control (ARGUS stack)",
        )
        return mo.vstack([
            mo.md(f"""
    ### Trial-binned win-stay — LPS vs control (post-drug test day)

    **What this shows:** win-stay rate per consecutive {BIN_SIZE}-trial bin on
    the post-drug test day (`condition == '{TEST_CONDITION}'`), split by
    treatment group (LPS vs control).

    **Why it matters:** this is the experiment's primary comparison — does
    systemic LPS-induced neuroinflammation shift choice strategy relative to
    vehicle controls?

    **How to read it:** one line per group; bands are animal-level SEM. Win-stay
    runs 0.4–0.7 (chance = 0.5). The post-drug day has LPS 8/9 (P3920 dropped at
    the 140-trial threshold) and control 9/9.
    """),
            _fig,
        ])

    _()
    return


@app.cell
def q_post_lps_lose_switch_lps_vs_control(sel_post_lps):
    """P1 (loss side) — trial-binned lose-switch, LPS vs control, post-drug day.

    Sibling of the win-stay cell; same pipeline with metric='lose_switch'. NaN on
    session-first / multi-well-sampled trials is by design — ds.aggregate drops them.
    """
    def _():
        _grouping = (
            sel_post_lps
            .filter(
                lambda row: row["trial_number_in_session"] < MAX_TRIAL,
                label=f"trial_number_in_session<{MAX_TRIAL}",
            )
            .bucket_consecutive(size=BIN_SIZE, within="session", order_by="trial_number_in_session")
        )
        _measure = ds.aggregate(
            _grouping,
            metric="lose_switch",
            by=["group_id"],    # between-subject factor: lps_model/LPS vs lps_model/control
            hierarchy=["trial", "session", "animal"],
        )
        _flat = _measure.to_dataframe(include_counts=True)
        _flat["trial_bin"] = _flat["group"].str.extract(r"(\d+)").astype(int)
        _flat["treatment_group"] = _flat["group_id"].str.split("/").str[-1]
        # lose_switch: expect 0.4–0.7 (chance = 0.5)
        assert _flat["mean"].between(0.0, 1.0).all(), "lose_switch mean outside [0,1]"
        _fig = plot_group_features(
            _flat, x="trial_bin", y="mean", group="treatment_group",
            xlabel=f"Trial bin (size = {BIN_SIZE})",
            ylabel="Lose-switch rate (mean ± SEM, animal-level)",
            title="Post-drug day: lose-switch, LPS vs control (ARGUS stack)",
        )
        return mo.vstack([
            mo.md(f"""
    ### Trial-binned lose-switch — LPS vs control (post-drug test day)

    **What this shows:** lose-switch rate per consecutive {BIN_SIZE}-trial bin on the
    post-drug day, split by treatment group — the loss-side complement to the
    win-stay figure above.

    **Why it matters:** win-stay and lose-switch are the two halves of the WSLS
    strategy; LPS could shift one without the other.

    **How to read it:** one line per group; bands are animal-level SEM. Lose-switch
    runs 0.4–0.7 (chance = 0.5). Counts match the win-stay cell (LPS 8, control 9).
    """),
            _fig,
        ])

    _()
    return


@app.cell
def q_post_lps_session_metrics_lps_vs_control():
    """P2 — session-level performance + entropy on the post-drug day, LPS vs control.

    Session metrics aren't baked into this data root (no entity_features), so they
    are computed via the documented §8 leaf bridge (add_session_metrics on the ARGUS
    view) — not a math reimplementation. Between-subject design → an independent
    (Welch) test, since mp_analysis.stats ships only a paired test.
    """
    def _():
        import mp_analysis.metrics as _mp_metrics
        import mp_analysis.viz as _mp_viz
        from scipy import stats as _sp

        _d = ds.view("trials", flag_policy="default_view_v1").copy()
        _d = _d[_d["group_id"].str.startswith(f"{EXPERIMENT_ID}/", na=False)]
        _d = _d[_d["condition"] == TEST_CONDITION].copy()
        assert not _d.empty, "no post_lps trials"
        _d["group"] = _d["group_id"].str.split("/").str[-1]
        # §8 bridge: view names choices `choice`/outcomes `reward_delivered`; the
        # session-metric math reads well_id/error_flg and needs within-session order.
        _d = _d.sort_values(["session_id", "trial_number_in_session"], kind="stable")
        _d = _d.rename(columns={"choice": "well_id"})
        _d["error_flg"] = (~_d["reward_delivered"].astype(bool)).astype(int)
        _mp_metrics.add_wsls(_d, variant=WSLS_VARIANT)
        _d = _mp_metrics.add_session_metrics(
            _d, entropy_window=defaults["entropy_window"], wsls_variant=WSLS_VARIANT
        )

        # Per-animal session means (one post-drug session each).
        _per_animal = (_d.groupby(["group", "animal_id"])[["session_performance", "session_entropy"]]
                         .mean().reset_index())
        # Matching pennies: performance hovers near 0.5 (competitive opponent); entropy
        # is in bits (window=4 → max 4), ~3.7 = near-random / good strategy.
        assert _per_animal["session_performance"].between(0.0, 1.0).all(), "performance outside [0,1]"

        def _welch(_metric):
            _l = _per_animal.loc[_per_animal["group"] == "LPS", _metric].to_numpy()
            _c = _per_animal.loc[_per_animal["group"] == "control", _metric].to_numpy()
            _r = _sp.ttest_ind(_l, _c, equal_var=False)   # Welch; mp_stats has no between-subject test
            return _l.mean(), _c.mean(), float(_r.statistic), float(_r.pvalue)

        _perf = _welch("session_performance")
        _ent = _welch("session_entropy")

        # plot_group_summary groups by a `condition` column → set it to the group label.
        _d["condition"] = _d["group"]
        _fig = _mp_viz.plot_group_summary(
            _d, "session_performance", title="Post-drug performance — LPS vs control"
        )

        return mo.vstack([
            mo.md(f"""
    ### P2 — session-level performance & entropy (post-drug day, LPS vs control)

    **Question:** on the post-drug test day, do LPS animals differ from controls in
    overall performance (win rate) or response entropy (randomness of choice)?

    **Approach:** session metrics computed through the §8 leaf bridge
    (`add_session_metrics`, `entropy_window={defaults['entropy_window']}`, WSLS variant
    `{WSLS_VARIANT}`) on the ARGUS view — one value per animal's post-drug session —
    compared between groups with Welch's t-test (independent samples;
    `mp_analysis.stats` ships only a paired test, wrong for a between-subject design).

    **How to read it:** violin = distribution of per-animal means; dots = animals. In
    matching pennies, performance sits near 0.5 by design (a competitive opponent
    drives the animal toward unpredictability); entropy is in bits (max
    {defaults['entropy_window']}), ~3.7 ≈ near-random (good strategy).

    **Result.**
    - **Performance:** LPS {_perf[0]:.3f} vs control {_perf[1]:.3f} — Welch t = {_perf[2]:.2f}, p = {_perf[3]:.3f}.
    - **Entropy (bits):** LPS {_ent[0]:.3f} vs control {_ent[1]:.3f} — Welch t = {_ent[2]:.2f}, p = {_ent[3]:.3f}.

    | Group | Animal | Performance | Entropy |
    |---|---|---|---|
    {chr(10).join(f"| {_r.group} | {_r.animal_id} | {_r.session_performance:.3f} | {_r.session_entropy:.3f} |" for _r in _per_animal.itertuples())}
    """),
            _fig,
        ])

    _()
    return


@app.cell
def q_post_lps_iti_lose_switch_lps_vs_control():
    """P3 — ITI 4-panel (lose-switch vs log-ITI) on the post-drug day, LPS vs control.

    The multi-panel ITI figure stays in mp_analysis.viz (ADR-034); only its data
    flows through ARGUS via the §8 bridge. Between-subject split: the `condition`
    column is set to the treatment group so plot_iti_full overlays LPS vs control.
    """
    def _():
        import mp_analysis.viz as _mp_viz
        from mp_analysis.metrics import lose_switch as _lose_switch

        _d = ds.view("trials", flag_policy="default_view_v1").copy()
        _d = _d[_d["group_id"].str.startswith(f"{EXPERIMENT_ID}/", na=False)]
        _d = _d[_d["condition"] == TEST_CONDITION].copy()
        assert not _d.empty, "no post_lps trials"
        _d["group"] = _d["group_id"].str.split("/").str[-1]
        _d = _d.sort_values(["session_id", "trial_number_in_session"], kind="stable")
        _d = _d.rename(columns={"choice": "well_id"})
        _d["error_flg"] = (~_d["reward_delivered"].astype(bool)).astype(int)
        _d["lose_switch"] = _lose_switch(_d, variant=WSLS_VARIANT)
        _d["iti"] = _d["iti_s"] * 1000.0                 # plot_iti_full bins `iti` in ms
        _d["condition"] = _d["group"]                    # overlay LPS vs control

        _iti_params = defaults["iti"]["lose_switch"]
        _fig = _mp_viz.plot_iti_full(
            _d, "lose_switch", _iti_params, conditions=["LPS", "control"],
            title=f"{catalog['name']} — ITI lose-switch (post-drug, LPS vs control)",
        )
        return mo.vstack([
            mo.md(f"""
    ### P3 — ITI lose-switch (post-drug day, LPS vs control)

    **Question:** how does lose-switch vary with the inter-trial interval on the
    post-drug day, and does the ITI dependence differ between LPS and controls?

    **Approach:** trial data from the ARGUS view → §8 WSLS bridge → the validated
    `mp_analysis.viz.plot_iti_full` (5 panels: ITI histogram, CDF, lose-switch vs
    log-ITI regression with CI, per-bin counts, coefficient distribution). ITI params
    from the catalog (`min_trials_per_bin={_iti_params['min_trials_per_bin']}`,
    `regression_max_time_ms={_iti_params['regression_max_time_ms']}`).

    **How to read it:** expect a negative slope — longer ITI → lower lose-switch (the
    animal "forgets" the previous loss and reverts toward chance). Compare the LPS vs
    control regression lines/slopes; overlapping CI bands = no detectable group
    difference in the ITI effect.
    """),
            _fig,
        ])

    _()
    return


@app.cell
def q_post_lps_iti_win_stay_lps_vs_control():
    """P3 (win-stay) — ITI multi-panel (win-stay vs log-ITI) on the post-drug day, LPS vs control.

    The win-stay companion to `q_post_lps_iti_lose_switch_lps_vs_control`, reproducing the
    MATLAB AnalysisNotes page-3 BOTTOM figure (win-stay; delta_t=2000, threshold=50,
    polynomial order 2). Same §8 bridge → `mp_analysis.viz.plot_iti_full` path as the
    lose-switch panel; only the metric, the catalog's win-stay ITI params, and the
    quadratic fit differ.
    """
    def _():
        import mp_analysis.viz as _mp_viz
        from mp_analysis.metrics import win_stay as _win_stay

        _d = ds.view("trials", flag_policy="default_view_v1").copy()
        _d = _d[_d["group_id"].str.startswith(f"{EXPERIMENT_ID}/", na=False)]
        _d = _d[_d["condition"] == TEST_CONDITION].copy()
        assert not _d.empty, "no post_lps trials"
        _d["group"] = _d["group_id"].str.split("/").str[-1]
        _d = _d.sort_values(["session_id", "trial_number_in_session"], kind="stable")
        _d = _d.rename(columns={"choice": "well_id"})
        _d["error_flg"] = (~_d["reward_delivered"].astype(bool)).astype(int)
        _d["win_stay"] = _win_stay(_d, variant=WSLS_VARIANT)
        _d["iti"] = _d["iti_s"] * 1000.0                 # plot_iti_full bins `iti` in ms
        _d["condition"] = _d["group"]                    # overlay LPS vs control

        _iti_params = defaults["iti"]["win_stay"]
        _fig = _mp_viz.plot_iti_full(
            _d, "win_stay", _iti_params, conditions=["LPS", "control"],
            title=f"{catalog['name']} — ITI win-stay (post-drug, LPS vs control)",
        )
        return mo.vstack([
            mo.md(f"""
    ### P3 — ITI win-stay (post-drug day, LPS vs control)

    **Question:** how does win-stay vary with the inter-trial interval on the post-drug
    day, and does the ITI dependence differ between LPS and controls? (MATLAB
    AnalysisNotes page 3, bottom panel.)

    **Approach:** trial data from the ARGUS view → §8 WSLS bridge → the validated
    `mp_analysis.viz.plot_iti_full` (ITI histogram, CDF, win-stay vs log-ITI regression
    with CI, per-bin counts, coefficient distribution). Win-stay ITI params from the
    catalog (`bin_step_ms={_iti_params['bin_step_ms']}`,
    `min_trials_per_bin={_iti_params['min_trials_per_bin']}`, quadratic
    `poly_order={_iti_params['poly_order']}`) — the original MATLAB values (delta_t 2000,
    threshold 50, order 2).

    **How to read it:** win-stay's ITI dependence is weaker/flatter than lose-switch — the
    original notes read "win-stay looks unchanged". Compare the LPS vs control curves;
    overlapping CI bands = no detectable group difference. Descriptive (n≈8–9/group).
    """),
            _fig,
        ])

    _()
    return


@app.cell
def q_post_lps_per_session_metric_panels():
    """Ten per-session metrics, LPS vs control on the post-drug day — one panel, one dot per rat.

    The five WSLS / choice metrics are ARGUS's BAKED session-grain features read via
    `ds.features` (canonical, catalog variant — NOT recomputed; `entity_features` is a
    partitioned directory, so availability is checked through the API, never a file test).
    The five descriptives are simple per-session aggregates of the ARGUS view; the two
    latencies follow the DATA_DICTIONARY definitions (reaction = odor_port_off − cue;
    response = well_on − odor_port_off). One post-drug session per rat → one dot per rat.
    Figure is the validated `mp_analysis.viz.plot_metric_grid` (session mode), fed ARGUS data.
    """
    def _():
        import mp_analysis.viz as _mp_viz
        from scipy import stats as _sp

        _d = ds.view("trials", flag_policy="default_view_v1").copy()
        _d = _d[_d["group_id"].str.startswith(f"{EXPERIMENT_ID}/", na=False)]
        _d = _d[_d["condition"] == TEST_CONDITION].copy()
        assert not _d.empty, "no post_lps trials"
        _d["group"] = _d["group_id"].str.split("/").str[-1]
        _ready = set(_d["session_id"].unique())   # 17 analysis-ready sessions (P3920 flag-dropped)
        # Drop the per-TRIAL win_stay/lose_switch view columns so the baked SESSION
        # features (P(stay|win) / P(switch|lose)) merge in under those names without colliding.
        _d = _d.drop(columns=["win_stay", "lose_switch"], errors="ignore")

        # Five BAKED session-grain features via ds.features (canonical, catalog variant).
        _sess_sel = ds.select("session", where=f"condition == {TEST_CONDITION!r}",
                              flag_policy="default_view_v1")
        _baked = {
            "percent_correct":   "session_performance",
            "prob_choose_right": "session_prob_r",
            "win_stay":          "session_prob_win_stay",
            "lose_switch":       "session_prob_lose_switch",
            "response_entropy":  "session_entropy",
        }
        for _label, _feat in _baked.items():
            _f = ds.features(_sess_sel, _feat).rename(columns={"entity_id": "session_id", _feat: _label})
            _d = _d.merge(_f[_f["session_id"].isin(_ready)], on="session_id", how="left")

        # Five non-baked per-session descriptives (latencies per DATA_DICTIONARY).
        _d["n_trials"] = _d.groupby("session_id")["trial_id"].transform("size").astype(float)
        _d["reaction_time_s"] = _d["odor_port_off_time_s"] - _d["cue_time_s"]        # odor_port_off − tone_on
        _d["response_time_s"] = _d["response_time_s"] - _d["odor_port_off_time_s"]    # well_on − odor_port_off
        _d["mean_iti_s"] = _d["iti_s"]
        _d["frac_sampled_both_wells"] = _d["sampled_both_wells"].astype(float)
        _d["condition"] = _d["group"]                                                # plot_metric_grid groups by `condition`

        _metric_cols = ["n_trials", "percent_correct", "reaction_time_s", "response_time_s",
                        "response_entropy", "prob_choose_right", "lose_switch", "win_stay",
                        "mean_iti_s", "frac_sampled_both_wells"]
        # ds.features returns value as object dtype — coerce so the stats/aggregation are numeric.
        _d[_metric_cols] = _d[_metric_cols].apply(lambda _s: pd.to_numeric(_s, errors="coerce"))

        # One value per rat (each rat = one post-drug session) → group means for stats + sanity.
        _per_rat = _d.groupby(["group", "animal_id"])[_metric_cols].mean().reset_index()
        assert len(_per_rat) == 17, f"expected 17 rats, got {len(_per_rat)}"
        _fracs = ["percent_correct", "prob_choose_right", "win_stay", "lose_switch", "frac_sampled_both_wells"]
        assert ((_per_rat[_fracs] >= 0.0) & (_per_rat[_fracs] <= 1.0)).all().all(), "a probability/fraction left [0,1]"
        assert (_per_rat[["reaction_time_s", "response_time_s", "mean_iti_s"]] > 0).all().all(), "non-positive latency"

        _fig = _mp_viz.plot_metric_grid(
            _d, _metric_cols, mode="session",
            # MUST keep animal_id in group_cols: session mode draws one marker PER ANIMAL,
            # so dropping it (e.g. group_cols=["condition"]) yields silently-empty panels.
            group_cols=["condition", "animal_id"], ncols=5,
            title=f"{catalog['name']} — post-drug per-session metrics, LPS vs control (one dot = one rat)",
        )
        # A cell that runs is not a cell that drew data — guard against an empty figure.
        assert sum(len(_a.lines) + len(_a.collections) for _a in _fig.axes) > 0, \
            "metric grid drew no points — check group_cols / data"

        def _stat(_m):
            _l = _per_rat.loc[_per_rat["group"] == "LPS", _m].to_numpy()
            _c = _per_rat.loc[_per_rat["group"] == "control", _m].to_numpy()
            _t = _sp.ttest_ind(_l, _c, equal_var=False)              # Welch; between-subject
            _sem = lambda _a: _a.std(ddof=1) / np.sqrt(len(_a))
            return (f"| {_m} | {_l.mean():.3g} ± {_sem(_l):.2g} | {_c.mean():.3g} ± {_sem(_c):.2g} | "
                    f"{_t.statistic:.2f} | {_t.pvalue:.3f} |")
        _rows = "\n".join(_stat(_m) for _m in _metric_cols)

        return mo.vstack([
            mo.md(f"""
    ### Post-drug per-session metrics — LPS vs control (one dot = one rat)

    **Question:** on the post-drug test day, do LPS rats differ from vehicle controls
    across ten per-session behavioral metrics?

    **Approach:** one value per rat — each rat has a single post-drug session (n = 8
    LPS, 9 control; P3920 excluded at the 140-trial threshold). The five WSLS/choice
    metrics are ARGUS's **baked** session features (`ds.features`; catalog variant
    `{WSLS_VARIANT}`, entropy window {defaults['entropy_window']} bits). The five
    descriptives are per-session aggregates of the view (reaction = odor-port-off −
    cue; response = well-on − odor-port-off, per the data dictionary). Panels via the
    validated `mp_viz.plot_metric_grid` (session mode); test is independent (Welch).

    **How to read it:** each panel = one metric; each dot = one rat, LPS vs control.
    In matching pennies, percent-correct and prob-right sit near 0.5 by design;
    entropy is in bits (max {defaults['entropy_window']}). Only **lose-switch** is
    nominally higher in LPS (0.62 vs 0.57, uncorrected p≈0.02) — but it does **not**
    survive correction for the 10 comparisons (Bonferroni α≈0.005); reaction time,
    response time and both-wells fraction are weak trends (p≈0.07–0.08) and the rest
    are flat. With n≈8–9 per group, treat all as descriptive, not confirmatory.

    | Metric | LPS (n=8) | control (n=9) | Welch t | p |
    |---|---|---|---|---|
    {_rows}
    """),
            _fig,
        ])

    _()
    return


@app.cell
def q_post_lps_noresponse_rewards_lps_vs_control():
    """No-response proportion & rewards per session, LPS vs control (post-drug day).

    No-response trials (`no_response_trial` flag = empty choice) are DROPPED by
    default_view_v1, so both metrics are computed on the PRE-FLAG view
    (flag_policy=None), restricted to the same 17 analysis-ready rats (P3920 excluded
    at the 140-trial threshold). The proportion's denominator is ALL recorded trials in
    the session, so the trial counts here exceed the analysis-ready panel.
    One dot per rat; figure via mp_viz.plot_metric_grid (session mode).
    """
    def _():
        import mp_analysis.viz as _mp_viz
        from scipy import stats as _sp

        # Rat set = the 17 analysis-ready post-drug sessions (defines membership; excludes P3920).
        _filt = ds.view("trials", flag_policy="default_view_v1")
        _filt = _filt[_filt["group_id"].str.startswith(f"{EXPERIMENT_ID}/", na=False)]
        _ready = set(_filt[_filt["condition"] == TEST_CONDITION]["session_id"].unique())

        # Compute from the PRE-FLAG view (no-response trials are flagged out of default_view_v1).
        _raw = ds.view("trials", flag_policy=None)
        _raw = _raw[_raw["group_id"].str.startswith(f"{EXPERIMENT_ID}/", na=False)]
        _raw = _raw[(_raw["condition"] == TEST_CONDITION) & (_raw["session_id"].isin(_ready))].copy()
        assert not _raw.empty, "no pre-flag post_lps trials"
        _raw["group"] = _raw["group_id"].str.split("/").str[-1]
        _raw["is_no_response"] = _raw["trial_flags"].apply(
            lambda _v: "no_response_trial" in list(_v) if _v is not None else False
        )
        _raw["rewarded"] = _raw["reward_delivered"].astype(float)

        _per_sess = (_raw.groupby(["group", "animal_id", "session_id"])
                         .agg(total=("trial_id", "size"),
                              n_no_resp=("is_no_response", "sum"),
                              n_rewards=("rewarded", "sum"))
                         .reset_index())
        _per_sess["prop_no_response"] = _per_sess["n_no_resp"] / _per_sess["total"]
        assert len(_per_sess) == 17, f"expected 17 rats, got {len(_per_sess)}"
        assert _per_sess["prop_no_response"].between(0.0, 1.0).all(), "proportion left [0,1]"

        _metric_cols = ["prop_no_response", "n_rewards"]
        _m = _raw.merge(_per_sess[["session_id"] + _metric_cols], on="session_id", how="left")
        _m["condition"] = _m["group"]

        _fig = _mp_viz.plot_metric_grid(
            _m, _metric_cols, mode="session",
            group_cols=["condition", "animal_id"], ncols=2,
            title=f"{catalog['name']} — post-drug no-response & rewards, LPS vs control (one dot = one rat)",
        )
        # A cell that runs is not a cell that drew data — guard against an empty figure.
        assert sum(len(_a.lines) + len(_a.collections) for _a in _fig.axes) > 0, \
            "metric grid drew no points — check group_cols / data"

        def _stat(_metric):
            _l = _per_sess.loc[_per_sess["group"] == "LPS", _metric].to_numpy(float)
            _c = _per_sess.loc[_per_sess["group"] == "control", _metric].to_numpy(float)
            _t = _sp.ttest_ind(_l, _c, equal_var=False)              # Welch; between-subject
            _sem = lambda _a: _a.std(ddof=1) / np.sqrt(len(_a))
            return (f"| {_metric} | {_l.mean():.3g} ± {_sem(_l):.2g} | {_c.mean():.3g} ± {_sem(_c):.2g} | "
                    f"{_t.statistic:.2f} | {_t.pvalue:.3f} |")
        _rows = "\n".join(_stat(_metric) for _metric in _metric_cols)

        return mo.vstack([
            mo.md(f"""
    ### Post-drug no-response proportion & rewards per session — LPS vs control

    **Question:** on the post-drug day, do LPS rats differ from controls in the
    fraction of trials with no response, or in the number of rewards earned?

    **Approach:** both metrics from the **pre-flag** view (`flag_policy=None`) —
    no-response trials (`no_response_trial` flag = empty choice) are excluded from the
    analysis-ready view, so the proportion's denominator is *all* recorded trials in
    the session (trial counts here therefore exceed the analysis-ready panel). Same 17
    rats (8 LPS, 9 control; P3920 excluded). One dot per rat; independent (Welch) test.

    **How to read it:** no-response is rare (0–3% per rat) and trends *higher* in
    controls (≈0.65% vs 0.08%, p≈0.08) — driven largely by one control rat (P3928,
    2.8%). Rewards earned trend higher in controls (≈150 vs 131, p≈0.24) but partly
    track how many trials each rat ran. Neither is significant; treat as descriptive.

    | Metric | LPS (n=8) | control (n=9) | Welch t | p |
    |---|---|---|---|---|
    {_rows}
    """),
            _fig,
        ])

    _()
    return


@app.cell
def q_loseswitch_iti_regression_singlewell():
    """Lose-switch vs log-ITI LINEAR FIT, LPS vs control, single-well-sampled trials only.

    Focused single-panel regression — the linear-fit core of the 5-panel
    `q_post_lps_iti_lose_switch_lps_vs_control` sibling, isolated and overlaid LPS vs
    control on one axis (`mp_analysis.viz.plot_iti_comparison`, the validated
    `logITIvsParam_v2` figure).

    "Sampled only one well" == the catalog's `NoMultWellResp` WSLS variant: `lose_switch`
    is set to NaN on trials where the rat poked BOTH wells before choosing, and
    `run_iti_analysis` drops NaN rows from the binned means — so the fit is computed on
    single-well trials only. The metric is computed on the full within-session sequence
    FIRST (so the previous-trial-loss relationship is intact), then the multi-well trials
    fall out. §8 leaf bridge feeds ARGUS data to the leaf math/figure; nothing reimplemented.
    """
    def _():
        import mp_analysis.viz as _mp_viz
        from mp_analysis.iti_analysis import run_iti_analysis as _run_iti
        from mp_analysis.metrics import lose_switch as _lose_switch

        # "Only one well" is exactly the NoMultWellResp variant; the catalog default
        # already matches the question — assert so a future catalog edit can't silently
        # change which trials this answer covers.
        assert WSLS_VARIANT == "NoMultWellResp", (
            f"this question is restricted to single-well trials (NoMultWellResp), "
            f"but the catalog wsls_variant is {WSLS_VARIANT!r}"
        )

        # ARGUS view → scope to THIS experiment + the analyzed post-drug day.
        _d = ds.view("trials", flag_policy="default_view_v1").copy()
        _d = _d[_d["group_id"].str.startswith(f"{EXPERIMENT_ID}/", na=False)]
        _d = _d[_d["condition"] == TEST_CONDITION].copy()
        assert not _d.empty, "no post_lps trials"

        # §8 bridge: the view names choices `choice` / outcomes `reward_delivered`; the
        # WSLS math reads well_id / error_flg and needs within-session order intact so the
        # previous-trial-loss relation (hence lose_switch) is computed BEFORE multi-well
        # trials are NaN'd out.
        _d["group"] = _d["group_id"].str.split("/").str[-1]
        _d = _d.sort_values(["session_id", "trial_number_in_session"], kind="stable")
        _d = _d.rename(columns={"choice": "well_id"})
        _d["error_flg"] = (~_d["reward_delivered"].astype(bool)).astype(int)
        _d["lose_switch"] = _lose_switch(_d, variant=WSLS_VARIANT)  # NaN on multi-well trials
        _d["iti"] = _d["iti_s"] * 1000.0          # run_iti_analysis / plot bin `iti` in ms
        _d["condition"] = _d["group"]             # overlay LPS vs control on one axis

        # Single-well transparency: how many trials NoMultWellResp excludes (sampled both
        # wells) and how many post-loss single-well trials actually enter each group's fit.
        _by = _d.groupby("group")
        _tot = _by.size()
        _excl = _by["sampled_both_wells"].apply(lambda _s: int(_s.astype(bool).sum()))
        _used = _by["lose_switch"].apply(lambda _s: int(_s.notna().sum()))  # post-loss & single-well

        # Validated leaf regression + single-axes overlay. poly_order=1 (catalog) = linear.
        # results = {group: {"binned": df, "regression": {coef, r2, r2_adj, n_bins}}}.
        _iti_params = defaults["iti"]["lose_switch"]
        assert int(_iti_params["poly_order"]) == 1, "expected a linear (poly_order=1) fit"
        _results = _run_iti(_d, "lose_switch", _iti_params)
        _fig = _mp_viz.plot_iti_comparison(
            _d, "lose_switch", _iti_params, conditions=["LPS", "control"],
            results=_results, show_bands=True,
            title=f"{catalog['name']} — lose-switch vs log-ITI (single-well, post-drug)",
        )
        # A cell that runs is not a cell that drew data.
        assert sum(len(_a.lines) + len(_a.collections) for _a in _fig.axes) > 0, \
            "ITI regression figure drew no data"

        # Per-group fit summary (linear: coef = [slope, intercept]; slope < 0 expected —
        # longer ITI → lower lose-switch as the animal forgets the previous loss).
        def _summ(_g):
            _r = _results.get(_g, {}).get("regression", {})
            _coef = np.asarray(_r.get("coef", [np.nan, np.nan]), dtype=float)
            return {
                "slope": float(_coef[0]) if _coef.size else float("nan"),
                "r2": float(_r.get("r2", float("nan"))),
                "n_bins": int(_r.get("n_bins", 0)),
                "total": int(_tot.get(_g, 0)),
                "excl": int(_excl.get(_g, 0)),
                "used": int(_used.get(_g, 0)),
            }
        _S = {_g: _summ(_g) for _g in ("LPS", "control")}
        assert any(not np.isnan(_S[_g]["slope"]) for _g in _S), (
            "neither group reached the >=4 ITI bins needed for a linear fit "
            f"(min_trials_per_bin={_iti_params['min_trials_per_bin']}); "
            "loosen the bin threshold or widen regression_max_time_ms in the catalog"
        )

        def _row(_g):
            _s = _S[_g]
            _fit = f"{_s['slope']:+.3f}" if not np.isnan(_s["slope"]) else "no fit (<4 bins)"
            _r2 = f"{_s['r2']:.3f}" if not np.isnan(_s["r2"]) else "—"
            return (f"| {_g} | {_s['total']:,} | {_s['excl']:,} | {_s['used']:,} | "
                    f"{_s['n_bins']} | {_fit} | {_r2} |")
        _rows = "\n".join(_row(_g) for _g in ("LPS", "control"))

        return mo.vstack([
            mo.md(f"""
    ### Lose-switch vs log-ITI — linear fit, LPS vs control (single-well trials, post-drug)

    **Question:** on the post-drug test day, how does the probability of switching after
    a loss depend on the inter-trial interval, and does that ITI dependence differ between
    LPS and controls — counting only trials where the rat **sampled a single well**?

    **Approach:** ARGUS trials view → §8 WSLS bridge → `lose_switch` computed with the
    catalog `NoMultWellResp` variant (the single-well restriction: trials where the rat
    poked both wells are set to NaN and drop out of the fit). `iti` in ms, binned and
    regressed against log₁₀(ITI/s) by the validated `mp_analysis` ITI pipeline
    (`run_iti_analysis` + `plot_iti_comparison`), poly_order
    {_iti_params['poly_order']} = **linear**, `min_trials_per_bin`
    {_iti_params['min_trials_per_bin']}, fit window ≤ {_iti_params['regression_max_time_ms']/1000:.0f} s.
    Pooled trial-level bin means (matching the MATLAB `logITIvsParam_v2` convention).

    **How to read it:** x = ITI on a log scale, y = lose-switch rate per ITI bin
    (dots = bin mean ± SEM; line = linear fit; shaded = 95% band). A **negative slope** is
    the expected ITI effect — at long ITIs the animal "forgets" the previous loss and
    lose-switch reverts toward chance (0.5). Compare the two slopes/bands: overlapping
    bands ⇒ no detectable group difference in the ITI dependence.

    **Result** — slope is per log₁₀(ITI in s):

    | Group | Post-drug trials | Multi-well excluded | Trials in fit (post-loss, single-well) | ITI bins | Slope | R² |
    |---|---|---|---|---|---|---|
    {_rows}
    """),
            _fig,
        ])

    _()
    return


@app.cell
def q_winstay_iti_regression_quadratic():
    """Win-stay vs log-ITI QUADRATIC fit, LPS vs control.

    Win-side companion of `q_loseswitch_iti_regression_singlewell`, overlaid LPS vs
    control on one axis (`mp_analysis.viz.plot_iti_comparison`, the validated
    `logITIvsParam_v2` figure). The catalog fits win-stay with poly_order=2 (a
    quadratic), wider ITI bins, and a lower per-bin trial floor than lose-switch —
    win-stay's ITI dependence is non-monotonic, so a curve (not a line) is the right model.

    `win_stay` is computed through the §8 leaf bridge with the experiment's catalog WSLS
    variant (`NoMultWellResp`) — i.e. single-well-sampled trials, the lab-standard default
    for this experiment (NOT a filter specific to this question). The metric is computed on
    the full within-session sequence first so the previous-trial-win relation is intact.
    Nothing reimplemented: ARGUS feeds the leaf math/figure.
    """
    def _():
        import mp_analysis.viz as _mp_viz
        from mp_analysis.iti_analysis import run_iti_analysis as _run_iti
        from mp_analysis.metrics import win_stay as _win_stay

        # ARGUS view → scope to THIS experiment + the analyzed post-drug day.
        _d = ds.view("trials", flag_policy="default_view_v1").copy()
        _d = _d[_d["group_id"].str.startswith(f"{EXPERIMENT_ID}/", na=False)]
        _d = _d[_d["condition"] == TEST_CONDITION].copy()
        assert not _d.empty, "no post_lps trials"

        # §8 bridge: the view names choices `choice` / outcomes `reward_delivered`; the
        # WSLS math reads well_id / error_flg and needs within-session order intact so the
        # previous-trial-win relation (hence win_stay) is computed correctly.
        _d["group"] = _d["group_id"].str.split("/").str[-1]
        _d = _d.sort_values(["session_id", "trial_number_in_session"], kind="stable")
        _d = _d.rename(columns={"choice": "well_id"})
        _d["error_flg"] = (~_d["reward_delivered"].astype(bool)).astype(int)
        _d["win_stay"] = _win_stay(_d, variant=WSLS_VARIANT)  # catalog variant (NoMultWellResp)
        _d["iti"] = _d["iti_s"] * 1000.0          # run_iti_analysis / plot bin `iti` in ms
        _d["condition"] = _d["group"]             # overlay LPS vs control on one axis

        _by = _d.groupby("group")
        _tot = _by.size()
        _used = _by["win_stay"].apply(lambda _s: int(_s.notna().sum()))  # post-win trials in the fit

        # Validated leaf regression + single-axes overlay. poly_order=2 (catalog) = quadratic.
        # results = {group: {"binned": df, "regression": {coef, r2, r2_adj, n_bins}}}.
        _iti_params = defaults["iti"]["win_stay"]
        assert int(_iti_params["poly_order"]) == 2, "expected a quadratic (poly_order=2) fit"
        _results = _run_iti(_d, "win_stay", _iti_params)
        _fig = _mp_viz.plot_iti_comparison(
            _d, "win_stay", _iti_params, conditions=["LPS", "control"],
            results=_results, show_bands=True,
            title=f"{catalog['name']} — win-stay vs log-ITI (quadratic, post-drug)",
        )
        # A cell that runs is not a cell that drew data.
        assert sum(len(_a.lines) + len(_a.collections) for _a in _fig.axes) > 0, \
            "ITI regression figure drew no data"

        # Per-group fit summary (quadratic: coef = [a, b, c] → y = a·x² + b·x + c,
        # x = log10(ITI/s); no single slope, report the curvature a and linear term b).
        def _summ(_g):
            _r = _results.get(_g, {}).get("regression", {})
            _coef = np.asarray(_r.get("coef", [np.nan, np.nan, np.nan]), dtype=float)
            return {
                "a": float(_coef[0]) if _coef.size >= 1 else float("nan"),  # x² curvature
                "b": float(_coef[1]) if _coef.size >= 2 else float("nan"),  # x linear term
                "r2": float(_r.get("r2", float("nan"))),
                "n_bins": int(_r.get("n_bins", 0)),
                "total": int(_tot.get(_g, 0)),
                "used": int(_used.get(_g, 0)),
            }
        _S = {_g: _summ(_g) for _g in ("LPS", "control")}
        assert any(not np.isnan(_S[_g]["a"]) for _g in _S), (
            "neither group reached the >=4 ITI bins needed for a quadratic fit "
            f"(min_trials_per_bin={_iti_params['min_trials_per_bin']}); "
            "loosen the bin threshold or widen regression_max_time_ms in the catalog"
        )

        def _row(_g):
            _s = _S[_g]
            _a = f"{_s['a']:+.3f}" if not np.isnan(_s["a"]) else "no fit (<4 bins)"
            _b = f"{_s['b']:+.3f}" if not np.isnan(_s["b"]) else "—"
            _r2 = f"{_s['r2']:.3f}" if not np.isnan(_s["r2"]) else "—"
            return (f"| {_g} | {_s['total']:,} | {_s['used']:,} | "
                    f"{_s['n_bins']} | {_a} | {_b} | {_r2} |")
        _rows = "\n".join(_row(_g) for _g in ("LPS", "control"))

        return mo.vstack([
            mo.md(f"""
    ### Win-stay vs log-ITI — quadratic fit, LPS vs control (post-drug)

    **Question:** on the post-drug test day, how does the probability of repeating a
    choice after a win vary with the inter-trial interval, and does that ITI dependence
    differ between LPS and controls?

    **Approach:** ARGUS trials view → §8 WSLS bridge → `win_stay` (catalog variant
    `{WSLS_VARIANT}`), `iti` in ms, binned and regressed against log₁₀(ITI/s) by the
    validated `mp_analysis` ITI pipeline (`run_iti_analysis` + `plot_iti_comparison`),
    poly_order {_iti_params['poly_order']} = **quadratic**, `min_trials_per_bin`
    {_iti_params['min_trials_per_bin']}, fit window ≤ {_iti_params['regression_max_time_ms']/1000:.0f} s.
    Pooled trial-level bin means (matching the MATLAB `logITIvsParam_v2` convention). The
    quadratic (vs the linear lose-switch fit) is the catalog's model choice for win-stay,
    which is non-monotonic in ITI.

    **How to read it:** x = ITI on a log scale, y = win-stay rate per ITI bin (dots = bin
    mean ± SEM; curve = quadratic fit; shaded = 95% band). Win-stay runs 0.4–0.7 (chance =
    0.5). A quadratic captures a rise-then-fall (or fall-then-rise) shape that a line
    misses; the figure annotation gives each group's equation (y = a·x² + b·x + c) and R².
    Compare the two curves/bands — overlapping bands ⇒ no detectable group difference in
    the ITI dependence.

    **Result** — quadratic coefficients on x = log₁₀(ITI in s):

    | Group | Post-drug trials | Trials in fit (post-win) | ITI bins | x² coef (a) | x coef (b) | R² |
    |---|---|---|---|---|---|---|
    {_rows}
    """),
            _fig,
        ])

    _()
    return


@app.cell
def q_trialbin_overview_lps_vs_control(sel_post_lps):
    """Six metrics across the session in 20-trial bins, LPS vs control (post-drug day).

    A multi-metric P1 overview: lose-switch, win-stay, response time, ITI after wins, ITI
    after losses, and the fraction of trials sampling both wells — each as a 20-trial-bin
    time course with LPS vs control overlaid. Every panel's mean ± SEM comes from
    `ds.aggregate` over the SAME `bucket_consecutive` grouping with the canonical
    trial→session→animal hierarchy (SEM across animals); the math stays in the leaf and
    only the 2×3 panel layout is assembled here.

    Each metric is passed as a per-trial `pd.Series` indexed by `trial_id` (the uniform,
    unambiguous path — sidesteps object-dtype baked columns vs the feature registry):
      - lose_switch / win_stay : baked view columns coerced to float (catalog variant).
      - response time          : well_on − odor_port_off = `response_time_s` (a well-on
                                 TIMESTAMP in the view, not a duration) − `odor_port_off_time_s`.
      - ITI after win / loss   : `iti_s` split by the PREVIOUS trial's outcome, via a
                                 within-session shift of `reward_delivered` (ITI is the gap
                                 before the current choice, so "after a win" = prev trial won).
      - both-wells fraction    : `sampled_both_wells` (0/1) → mean = fraction.
    """
    def _():
        import matplotlib.pyplot as _plt

        # Trial-level frame for THIS comparison (post-drug, flag-filtered, scoped); sort
        # within session so the previous-trial shift is correct.
        _df = sel_post_lps.table().copy()
        _df = _df.sort_values(["session_id", "trial_number_in_session"], kind="stable")
        _idx = _df["trial_id"]

        # ITI split by the previous trial's outcome (NaN on session-first trial → dropped).
        _prev = _df.groupby("session_id", sort=False)["reward_delivered"].shift(1)
        _after_win = _prev.eq(True)
        _after_loss = _prev.eq(False)

        _ls = pd.Series(pd.to_numeric(_df["lose_switch"], errors="coerce").to_numpy(), index=_idx)
        _ws = pd.Series(pd.to_numeric(_df["win_stay"], errors="coerce").to_numpy(), index=_idx)
        _rt = pd.Series((_df["response_time_s"] - _df["odor_port_off_time_s"]).to_numpy(), index=_idx)
        _iti_w = pd.Series(_df["iti_s"].where(_after_win).to_numpy(), index=_idx)
        _iti_l = pd.Series(_df["iti_s"].where(_after_loss).to_numpy(), index=_idx)
        _both = pd.Series(pd.to_numeric(_df["sampled_both_wells"], errors="coerce").to_numpy(), index=_idx)

        # One shared grouping: capped at max_trial, consecutive 20-trial bins within session.
        _grouping = (
            sel_post_lps
            .filter(lambda row: row["trial_number_in_session"] < MAX_TRIAL,
                    label=f"trial_number_in_session<{MAX_TRIAL}")
            .bucket_consecutive(size=BIN_SIZE, within="session",
                                order_by="trial_number_in_session")
        )

        def _agg(_metric):
            _m = ds.aggregate(_grouping, metric=_metric, by=["group_id"],
                              hierarchy=["trial", "session", "animal"])
            _f = _m.to_dataframe(include_counts=True)
            _f["trial_bin"] = _f["group"].str.extract(r"(\d+)").astype(int)
            _f["grp"] = _f["group_id"].str.split("/").str[-1]
            return _f.sort_values(["grp", "trial_bin"])

        _colors = {"LPS": "#d62728", "control": "#1f77b4"}

        def _draw(_ax, _f, _ylabel, _chance):
            for _g in ("LPS", "control"):
                _gd = _f[_f["grp"] == _g]
                if _gd.empty:
                    continue
                _ax.errorbar(_gd["trial_bin"], _gd["mean"], yerr=_gd["sem"],
                             marker="o", ms=4, capsize=2, lw=1.5,
                             color=_colors[_g], label=_g)
            if _chance is not None:
                _ax.axhline(_chance, ls="--", c="gray", lw=0.8, zorder=0)
            _ax.set_title(_ylabel)
            _ax.set_xlabel(f"Trial bin (size {BIN_SIZE})")
            _ax.set_ylabel(_ylabel)

        # (series, panel label, chance line, sanity range)
        _specs = [
            (_ls,    "Lose-switch rate",        0.5,  (0.0, 1.0)),
            (_ws,    "Win-stay rate",           0.5,  (0.0, 1.0)),
            (_rt,    "Response time (s)",       None, (0.0, 30.0)),
            (_iti_w, "ITI after win (s)",       None, (0.0, 200.0)),
            (_iti_l, "ITI after loss (s)",      None, (0.0, 200.0)),
            (_both,  "Frac. sampling both wells", None, (0.0, 1.0)),
        ]

        _fig, _axes = _plt.subplots(2, 3, figsize=(15, 8))
        _axf = _axes.flatten()
        _summ = {}
        _n_an = {}
        for _i, (_metric, _ylabel, _chance, _rng) in enumerate(_specs):
            _f = _agg(_metric)
            assert not _f.empty, f"no aggregated data for {_ylabel}"
            assert _f["mean"].between(*_rng).all(), f"{_ylabel} mean outside {_rng}"
            _draw(_axf[_i], _f, _ylabel, _chance)
            _summ[_ylabel] = {_g: _f.loc[_f["grp"] == _g, "mean"].mean() for _g in ("LPS", "control")}
            for _g in ("LPS", "control"):
                _n_an[_g] = int(_f.loc[_f["grp"] == _g, "n_animals"].max())

        _axf[0].legend(frameon=False, loc="best")
        _fig.suptitle(
            f"{catalog['name']} — 20-trial-bin metrics, LPS vs control (post-drug test day)",
            fontsize=13,
        )
        _fig.tight_layout()
        # A cell that runs is not a cell that drew data.
        assert sum(len(_a.lines) + len(_a.collections) for _a in _fig.axes) > 0, \
            "panel grid drew no data — check the aggregation / group_cols"

        _rows = "\n".join(
            f"| {_s[1]} | {_summ[_s[1]]['LPS']:.3f} | {_summ[_s[1]]['control']:.3f} |"
            for _s in _specs
        )

        return mo.vstack([
            mo.md(f"""
    ### Across-session 20-trial-bin overview — LPS vs control (post-drug day)

    **Question:** across the post-drug test session (in {BIN_SIZE}-trial bins), how do LPS
    and control rats compare on lose-switch, win-stay, response time, ITI after wins vs
    after losses, and the fraction of trials sampling both wells?

    **Approach:** one shared `bucket_consecutive` grouping ({BIN_SIZE}-trial bins within
    session, capped at trial {MAX_TRIAL}); each metric aggregated through `ds.aggregate`
    with the canonical `trial→session→animal` hierarchy (SEM across animals), split by
    `group_id` (LPS vs control). ITI is split by the **previous** trial's outcome (a
    within-session shift of `reward_delivered`); response time is `well_on − odor_port_off`
    per the data dictionary. n = {_n_an.get('LPS', '?')} LPS, {_n_an.get('control', '?')}
    control (P3920 dropped at the 140-trial threshold).

    **How to read it:** each panel = one metric vs trial bin (bin 0 = session start); red =
    LPS, blue = control; error bars = animal-level SEM. The dashed line on the two WSLS
    panels is chance (0.5); lose-switch/win-stay run 0.4–0.7. Compare the two ITI panels to
    see the win-vs-loss ITI contrast within each group. These are descriptive time courses
    (n≈8–9/group, single day) — read trends, not significance.

    **Result** — mean across {BIN_SIZE}-trial bins:

    | Metric | LPS | control |
    |---|---|---|
    {_rows}
    """),
            _fig,
        ])

    _()
    return


@app.cell
def q_trialbin_lick_well_lps_vs_control(sel_post_lps):
    """Total licks, licks-before-reward, and time-in-well across the session in 20-trial
    bins, LPS vs control (post-drug day).

      - total_licks         : BAKED view column `licks_total` (tier-1) — the validated leaf
                              `mp_analysis.io._derived._compute_lick_metrics` run at ingest
                              over the raw `L/R_lick_ts` arrays. NaN on no-lick trials.
      - licks_before_reward : BAKED view column `licks_before_reward` (tier-1, leaf at ingest
                              over the raw `L/R_reward_ts` reference, no-reward → 0). The
                              column stores the RAW per-trial count; this cell applies Matlab's
                              GLOBAL mean+4·SD outlier cap (an aggregation-time policy) so the
                              panel reproduces the MATLAB figure.
      - time_in_well_s      : max(well_off) − well_on (view `response_time_s`). well_off is a
                              multi-value event with no baked reduction, so this one is still
                              aggregated from the canonical `events` table via the typed
                              `child_of` relation (events-derived, descriptive).

    Licks are now CROSS-VALIDATED against the original MATLAB (baked at ingest via the
    validated leaf; per-rat licks-before-reward ≈ MATLAB after the global cap, total ≈1%).
    Pre-trial pokes have their own cell (`q_trialbin_pre_trial_pokes_lps_vs_control`).
    """
    def _():
        import matplotlib.pyplot as _plt

        # Per-trial references from the analysis-ready view — licks are now BAKED view
        # columns (folded from entity_features at build time; §8 tier-1).
        _tv = sel_post_lps.table()[
            ["trial_id", "session_id", "response_time_s",
             "licks_total", "licks_before_reward"]
        ].copy()
        _idx = _tv["trial_id"]
        _trial_ids = set(_tv["trial_id"])
        _sess_ids = set(_tv["session_id"])

        # ---- total licks + licks-before-reward: BAKED leaf features (NOT reconstructed
        # from events — the event→trial reassignment diverges from the leaf's per-row
        # counting). ----
        _total_licks = pd.to_numeric(
            _tv.set_index("trial_id")["licks_total"], errors="coerce"
        ).reindex(_idx)
        _lbr_raw = pd.to_numeric(
            _tv.set_index("trial_id")["licks_before_reward"], errors="coerce"
        ).reindex(_idx)
        # Matlab caps lick counts GLOBALLY at mean+4·SD; the baked column is the raw
        # per-trial count, so apply that cap here (over the post-drug analysis set) to
        # reproduce the MATLAB figure.
        _v = _lbr_raw.dropna()
        _hi = _v.mean() + 4.0 * _v.std()
        _licks_before = _lbr_raw.where(_lbr_raw <= _hi, _v.mean())

        # ---- time in well = max(well_off) − well_on (view response_time_s), >0 else NaN.
        # well_off has no baked reduction → aggregate it from the canonical events table
        # via the typed child_of relation (events-derived). ----
        _ev = ds.table("events")
        _ev = _ev[_ev["session_id"].isin(_sess_ids) & _ev["event_type"].eq("well_off")][
            ["event_id", "time_s"]
        ].copy()
        _rel = ds.table("entity_relations")
        _rel = _rel[(_rel["source_kind"] == "event")
                    & (_rel["relation_type"] == "child_of")
                    & (_rel["target_kind"] == "interval")
                    & _rel["target_id"].isin(_trial_ids)]
        _ev["trial_id"] = _ev["event_id"].map(dict(zip(_rel["source_id"], _rel["target_id"])))
        _ev = _ev[_ev["trial_id"].notna()]
        _woff = _ev.groupby("trial_id")["time_s"].max()
        _won = _tv.set_index("trial_id")["response_time_s"]
        _tiw = (_woff.reindex(_idx).to_numpy() - _won.reindex(_idx).to_numpy())
        _tiw = pd.Series(np.where(_tiw > 0, _tiw, np.nan), index=_idx)

        # One shared grouping (20-trial bins within session, capped at max_trial).
        _grouping = (
            sel_post_lps
            .filter(lambda row: row["trial_number_in_session"] < MAX_TRIAL,
                    label=f"trial_number_in_session<{MAX_TRIAL}")
            .bucket_consecutive(size=BIN_SIZE, within="session",
                                order_by="trial_number_in_session")
        )

        def _agg(_series):
            _m = ds.aggregate(_grouping, metric=pd.Series(_series.to_numpy(), index=_idx),
                              by=["group_id"], hierarchy=["trial", "session", "animal"])
            _f = _m.to_dataframe(include_counts=True)
            _f["trial_bin"] = _f["group"].str.extract(r"(\d+)").astype(int)
            _f["grp"] = _f["group_id"].str.split("/").str[-1]
            return _f.sort_values(["grp", "trial_bin"])

        _colors = {"LPS": "#d62728", "control": "#1f77b4"}

        def _draw(_ax, _f, _ylabel):
            for _g in ("LPS", "control"):
                _gd = _f[_f["grp"] == _g]
                if _gd.empty:
                    continue
                _ax.errorbar(_gd["trial_bin"], _gd["mean"], yerr=_gd["sem"],
                             marker="o", ms=4, capsize=2, lw=1.5,
                             color=_colors[_g], label=_g)
            _ax.set_title(_ylabel)
            _ax.set_xlabel(f"Trial bin (size {BIN_SIZE})")
            _ax.set_ylabel(_ylabel)

        # (series, panel label, sanity range)
        _specs = [
            (_total_licks,  "Total licks / trial",         (0.0, 200.0)),
            (_licks_before, "Licks before reward / trial", (0.0, 200.0)),
            (_tiw,          "Time in well (s)",            (0.0, 60.0)),
        ]

        _fig, _axes = _plt.subplots(1, 3, figsize=(15, 4.5))
        _summ = {}
        _n_an = {}
        for _ax, (_series, _ylabel, _rng) in zip(_axes, _specs):
            _f = _agg(_series)
            assert not _f.empty, f"no aggregated data for {_ylabel}"
            assert _f["mean"].between(*_rng).all(), f"{_ylabel} mean outside {_rng}"
            _draw(_ax, _f, _ylabel)
            _summ[_ylabel] = {_g: _f.loc[_f["grp"] == _g, "mean"].mean() for _g in ("LPS", "control")}
            for _g in ("LPS", "control"):
                _n_an[_g] = int(_f.loc[_f["grp"] == _g, "n_animals"].max())

        _axes[0].legend(frameon=False, loc="best")
        _fig.suptitle(
            f"{catalog['name']} — 20-trial-bin lick/well metrics, LPS vs control (post-drug)",
            fontsize=13,
        )
        _fig.tight_layout()
        assert sum(len(_a.lines) + len(_a.collections) for _a in _fig.axes) > 0, \
            "panel grid drew no data"

        _rows = "\n".join(
            f"| {_s[1]} | {_summ[_s[1]]['LPS']:.2f} | {_summ[_s[1]]['control']:.2f} |"
            for _s in _specs
        )

        return mo.vstack([
            mo.md(f"""
    ### Lick & well metrics across the session ({BIN_SIZE}-trial bins) — LPS vs control

    **Question:** across the post-drug session, how do LPS and control rats compare on total
    licks, licks before reward, and time spent in the well?

    **Approach:** licks are now **baked trial features** (`licks_total` / `licks_before_reward`,
    folded into the view from `entity_features` — computed at ingest by the validated leaf
    `mp_analysis.io._derived._compute_lick_metrics` over the raw lick/reward arrays, §8 tier-1).
    `licks_before_reward` is stored raw; this cell applies MATLAB's global mean+4·SD cap. Time-
    in-well has no baked reduction, so it's still aggregated from the `events` table (`well_off`)
    via the typed `child_of` relation. All run through the same `bucket_consecutive` →
    `ds.aggregate` (trial→session→animal, SEM across animals) path. n = {_n_an.get('LPS','?')}
    LPS, {_n_an.get('control','?')} control.

    **How to read it:** each panel = one metric vs trial bin (bin 0 = session start); red =
    LPS, blue = control; error bars = animal-level SEM. Counts are over lick-bearing trials
    (no-lick trials are NaN).

    ✅ **Licks are cross-validated against MATLAB** (baked via the validated leaf at ingest;
    per-rat licks-before-reward ≈ MATLAB after the global cap, total ≈1%). **Time-in-well**
    remains events-derived (descriptive — no MATLAB ground truth was exported for it).
    Pre-trial pokes are in their own cell now (`q_trialbin_pre_trial_pokes_lps_vs_control`).
    Descriptive overall (n≈8–9/group, single day).

    **Result** — mean across {BIN_SIZE}-trial bins:

    | Metric | LPS | control |
    |---|---|---|
    {_rows}
    """),
            _fig,
        ])

    _()
    return


@app.cell
def q_timebin_overview_lps_vs_control(sel_post_lps):
    """Five metrics over SESSION TIME in 3-minute bins (first 45 min), LPS vs control.

    Time-binned counterpart to the trial-binned overview: response time, reaction time,
    lose-switch, win-stay, and fraction sampling both wells, plotted against elapsed session
    time. ARGUS has no time-bucket Grouping (only `bucket_consecutive` for trial counts), so
    each 3-min bin is a typed `Selection.filter(...)` on the real `session_elapsed_time_s`
    view column; `ds.aggregate(sel_bin, by=['group_id'])` then gives the per-group mean ±
    SEM with the canonical trial→session→animal hierarchy (SEM across animals).

    BIN WIDTH: the user asked for 3-minute bins (180 s), which OVERRIDES the catalog default
    `time_bin_seconds`; the 45-min window matches the catalog `max_session_time_min`.
    Metrics: response = well_on − odor_port_off (view `response_time_s` is the well-on
    timestamp); reaction = odor_port_off − cue; WSLS are the baked view features (catalog
    variant); both-wells = `sampled_both_wells` (0/1).
    """
    def _():
        import matplotlib.pyplot as _plt

        _TIME_BIN_S = 180                              # user-specified 3-min bins (override)
        _cat_tbs = defaults["time_bin_seconds"]        # catalog default (300s) — for the note
        _max_min = defaults["max_session_time_min"]    # 45 (catalog)
        _cap_s = _max_min * 60
        _n_bins = int(_cap_s // _TIME_BIN_S)

        _tv = sel_post_lps.table().copy()
        _idx = _tv["trial_id"]

        _resp = pd.Series((_tv["response_time_s"] - _tv["odor_port_off_time_s"]).to_numpy(), index=_idx)
        _react = pd.Series((_tv["odor_port_off_time_s"] - _tv["cue_time_s"]).to_numpy(), index=_idx)
        _ls = pd.Series(pd.to_numeric(_tv["lose_switch"], errors="coerce").to_numpy(), index=_idx)
        _ws = pd.Series(pd.to_numeric(_tv["win_stay"], errors="coerce").to_numpy(), index=_idx)
        _both = pd.Series(pd.to_numeric(_tv["sampled_both_wells"], errors="coerce").to_numpy(), index=_idx)

        def _agg_time(_series):
            _frames = []
            for _b in range(_n_bins):
                _lo, _hi = _b * _TIME_BIN_S, (_b + 1) * _TIME_BIN_S
                # Typed time-bin Selection via a numeric where-clause — NOT a closure lambda:
                # marimo name-mangles underscore-prefixed lambda default-args (`_lo=_lo` →
                # `_cell_..._lo`) and raises NameError at runtime (verify_cell doesn't catch it).
                _sb = ds.trials(
                    where=exp_where(
                        f"condition == {TEST_CONDITION!r} and "
                        f"session_elapsed_time_s >= {_lo} and session_elapsed_time_s < {_hi}"
                    ),
                    flag_policy="default_view_v1",
                )
                if len(_sb.ids) == 0:
                    continue
                _m = ds.aggregate(_sb, metric=pd.Series(_series.to_numpy(), index=_idx),
                                  by=["group_id"], hierarchy=["trial", "session", "animal"])
                _f = _m.to_dataframe(include_counts=True)
                _f["t_min"] = (_lo + _TIME_BIN_S / 2.0) / 60.0   # bin-center, minutes
                _f["grp"] = _f["group_id"].str.split("/").str[-1]
                _frames.append(_f)
            return pd.concat(_frames, ignore_index=True)

        _colors = {"LPS": "#d62728", "control": "#1f77b4"}

        def _draw(_ax, _f, _ylabel, _chance):
            for _g in ("LPS", "control"):
                _gd = _f[_f["grp"] == _g].sort_values("t_min")
                if _gd.empty:
                    continue
                _ax.errorbar(_gd["t_min"], _gd["mean"], yerr=_gd["sem"],
                             marker="o", ms=4, capsize=2, lw=1.5,
                             color=_colors[_g], label=_g)
            if _chance is not None:
                _ax.axhline(_chance, ls="--", c="gray", lw=0.8, zorder=0)
            _ax.set_title(_ylabel)
            _ax.set_xlabel("Session time (min)")
            _ax.set_ylabel(_ylabel)

        # (series, panel label, chance line, sanity range) — order matches the request.
        _specs = [
            (_resp,  "Response time (s)",         None, (0.0, 30.0)),
            (_react, "Reaction time (s)",         None, (0.0, 30.0)),
            (_ls,    "Lose-switch rate",          0.5,  (0.0, 1.0)),
            (_ws,    "Win-stay rate",             0.5,  (0.0, 1.0)),
            (_both,  "Frac. sampling both wells", None, (0.0, 1.0)),
        ]

        _fig, _axes = _plt.subplots(2, 3, figsize=(15, 8))
        _axf = _axes.flatten()
        _summ = {}
        _n_an = {}
        for _i, (_series, _ylabel, _chance, _rng) in enumerate(_specs):
            _f = _agg_time(_series)
            assert not _f.empty, f"no aggregated data for {_ylabel}"
            assert _f["mean"].between(*_rng).all(), f"{_ylabel} mean outside {_rng}"
            _draw(_axf[_i], _f, _ylabel, _chance)
            _summ[_ylabel] = {_g: _f.loc[_f["grp"] == _g, "mean"].mean() for _g in ("LPS", "control")}
            for _g in ("LPS", "control"):
                _n_an[_g] = int(_f.loc[_f["grp"] == _g, "n_animals"].max())
        _axf[-1].set_visible(False)   # 5 metrics in a 2×3 grid → hide the empty 6th panel

        _axf[0].legend(frameon=False, loc="best")
        _fig.suptitle(
            f"{catalog['name']} — {int(_TIME_BIN_S/60)}-min time-bin metrics, LPS vs control "
            f"(first {_max_min} min, post-drug)",
            fontsize=13,
        )
        _fig.tight_layout()
        assert sum(len(_a.lines) + len(_a.collections) for _a in _fig.axes) > 0, \
            "panel grid drew no data"

        _rows = "\n".join(
            f"| {_s[1]} | {_summ[_s[1]]['LPS']:.3f} | {_summ[_s[1]]['control']:.3f} |"
            for _s in _specs
        )

        return mo.vstack([
            mo.md(f"""
    ### Metrics over session time ({int(_TIME_BIN_S/60)}-min bins, first {_max_min} min) — LPS vs control

    **Question:** across the post-drug session (in {int(_TIME_BIN_S/60)}-minute bins of
    elapsed time), how do LPS and control rats compare on response time, reaction time,
    lose-switch, win-stay, and the fraction of trials sampling both wells?

    **Approach:** each 3-min bin is a typed `Selection.filter` on `session_elapsed_time_s`
    (0–{_max_min} min → {_n_bins} bins); each metric aggregated through `ds.aggregate` with
    the canonical `trial→session→animal` hierarchy (SEM across animals), split by `group_id`.
    Response = well_on − odor_port_off; reaction = odor_port_off − cue; WSLS = baked view
    features (variant `{WSLS_VARIANT}`). n = {_n_an.get('LPS','?')} LPS,
    {_n_an.get('control','?')} control.

    **How to read it:** x = session time (bin-center minutes); red = LPS, blue = control;
    error bars = animal-level SEM. The dashed line on the WSLS panels is chance (0.5). Unlike
    the trial-binned views, the x-axis is wall-clock-in-session, so satiation / fatigue
    effects appear as drift across minutes. The **3-min bin width overrides** the catalog
    default ({_cat_tbs:.0f}-s / {int(_cat_tbs/60)}-min `time_bin_seconds`). Descriptive only
    (n≈8–9/group, single day).

    **Result** — mean across {int(_TIME_BIN_S/60)}-min bins:

    | Metric | LPS | control |
    |---|---|---|
    {_rows}
    """),
            _fig,
        ])

    _()
    return


@app.cell
def q_timebin_counts_lps_vs_control(sel_post_lps):
    """Per 3-min time bin: TOTAL trials and TOTAL both-wells-sampled events (SUMS, not
    averages), LPS vs control (post-drug day).

    Unlike the other time-binned cells, these are **pooled counts**, so this does NOT use
    `ds.aggregate` (a hierarchical-mean machine with SEM across animals). Instead it counts
    directly on the flag-filtered Selection table (`sel_post_lps.table()`, boundary-compliant),
    binned by a derived `session_elapsed_time_s // 180` column:
      - total trials      = row count per (group, bin).
      - both-wells events = sum of `sampled_both_wells` (0/1) per (group, bin) = # trials
                            where the rat sampled both wells before choosing.

    ⚠️ These are RAW SUMS, not normalized per animal — LPS has 8 rats, control 9, so the
    group totals partly reflect that imbalance (and differing trials-per-rat). For a fair
    per-rat comparison use the averaged overview cells instead.
    """
    def _():
        import matplotlib.pyplot as _plt

        _TIME_BIN_S = 180                              # user-specified 3-min bins
        _max_min = defaults["max_session_time_min"]    # 45 (catalog)
        _cap_s = _max_min * 60

        _tv = sel_post_lps.table().copy()
        _tv = _tv[_tv["session_elapsed_time_s"] < _cap_s].copy()   # first 45 min
        _tv["t_bin"] = (_tv["session_elapsed_time_s"] // _TIME_BIN_S).astype(int)
        _tv["grp"] = _tv["group_id"].str.split("/").str[-1]
        _tv["both"] = pd.to_numeric(_tv["sampled_both_wells"], errors="coerce")   # 0/1; sum skips NaN

        _g = (_tv.groupby(["grp", "t_bin"])
                 .agg(n_trials=("trial_id", "size"), n_both=("both", "sum"))
                 .reset_index())
        _g["t_min"] = _g["t_bin"] * (_TIME_BIN_S / 60.0) + (_TIME_BIN_S / 120.0)   # bin-center, min
        assert (_g["n_both"] <= _g["n_trials"]).all(), "both-wells count exceeds trial count"

        _n_an = {_gg: int(_tv.loc[_tv["grp"] == _gg, "animal_id"].nunique()) for _gg in ("LPS", "control")}
        _tot = {_gg: (int((_tv["grp"] == _gg).sum()), int(_tv.loc[_tv["grp"] == _gg, "both"].sum()))
                for _gg in ("LPS", "control")}

        _colors = {"LPS": "#d62728", "control": "#1f77b4"}
        _fig, _axes = _plt.subplots(1, 2, figsize=(12, 4.5))
        _specs = [("n_trials", "Total trials per bin"),
                  ("n_both", "Total both-wells events per bin")]
        for _ax, (_col, _ylabel) in zip(_axes, _specs):
            for _gg in ("LPS", "control"):
                _gd = _g[_g["grp"] == _gg].sort_values("t_min")
                _ax.plot(_gd["t_min"], _gd[_col], marker="o", ms=4, lw=1.5,
                         color=_colors[_gg], label=_gg)
            _ax.set_title(_ylabel)
            _ax.set_xlabel("Session time (min)")
            _ax.set_ylabel("Count (pooled across animals)")
            _ax.set_ylim(bottom=0)

        _axes[0].legend(frameon=False, loc="best")
        _fig.suptitle(
            f"{catalog['name']} — per {int(_TIME_BIN_S/60)}-min bin: total trials & both-wells "
            f"events, LPS vs control (post-drug)",
            fontsize=13,
        )
        _fig.tight_layout()
        assert sum(len(_a.lines) + len(_a.collections) for _a in _fig.axes) > 0, \
            "count panels drew no data"

        return mo.vstack([
            mo.md(f"""
    ### Per {int(_TIME_BIN_S/60)}-min bin — total trials & both-wells events (sums), LPS vs control

    **Question:** within the post-drug session, how many trials — and how many both-wells-
    sampled trials — occur in each {int(_TIME_BIN_S/60)}-minute time bin, for LPS vs control?

    **Approach:** **pooled counts** on the flag-filtered post-drug Selection table, binned by
    `session_elapsed_time_s // {_TIME_BIN_S}s` (first {_max_min} min). Total trials = row
    count per (group, bin); both-wells events = Σ `sampled_both_wells` per (group, bin). This
    is deliberately **not** the `ds.aggregate` hierarchical-mean path — the question asks for
    sums, so there is no per-animal averaging and no SEM.

    **How to read it:** x = session time (bin-center min); red = LPS, blue = control; y = a
    raw count (no error bars — these are totals). Both metrics decline across the session as
    rats slow down / sample both wells less.

    ⚠️ **Not normalized:** these are pooled sums across **{_n_an['LPS']} LPS vs {_n_an['control']}
    control** rats — control's higher totals partly just reflect the extra animal and more
    trials per rat, **not** a per-rat effect. Trials counted are analysis-ready (flag-filtered;
    P3920 excluded at the 140-trial threshold). For a fair per-rat comparison, use the
    averaged time-bin / per-session cells.

    **Grand totals (first {_max_min} min):**

    | Group | Rats | Total trials | Total both-wells events |
    |---|---|---|---|
    | LPS | {_n_an['LPS']} | {_tot['LPS'][0]:,} | {_tot['LPS'][1]:,} |
    | control | {_n_an['control']} | {_tot['control'][0]:,} | {_tot['control'][1]:,} |
    """),
            _fig,
        ])

    _()
    return


@app.cell
def q_trials_bothwells_significance(sel_post_lps):
    """Is the LPS-vs-control difference in the per-bin count cell significant?

    The pooled SUMS (2223 vs 2686 trials, 252 vs 420 both-wells) are two aggregate numbers —
    not testable. Significance needs replication at the **animal** level (each rat = one
    independent observation; this is a between-subject design, one post-drug session per rat).
    So this collapses to per-rat scalars and tests LPS (n=8) vs control (n=9):
      - trials per rat
      - both-wells events per rat (count — confounded by trials-per-rat)
      - both-wells RATE per rat (the fair, trial-count-normalized comparison)

    Test = Welch's t (independent, unequal-variance — `mp_analysis.stats` ships only a PAIRED
    test, wrong here, so scipy directly, as the other between-subject cells do) + Mann-Whitney
    U (non-parametric, robust at small n). Cohen's d for effect size. All uncorrected/exploratory.
    """
    def _():
        import matplotlib.pyplot as _plt
        from scipy import stats as _sp

        _cap_s = defaults["max_session_time_min"] * 60
        _tv = sel_post_lps.table().copy()
        _tv = _tv[_tv["session_elapsed_time_s"] < _cap_s].copy()
        _tv["grp"] = _tv["group_id"].str.split("/").str[-1]
        _tv["both"] = pd.to_numeric(_tv["sampled_both_wells"], errors="coerce")
        _per = (_tv.groupby(["grp", "animal_id"])
                   .agg(n_trials=("trial_id", "size"), n_both=("both", "sum")).reset_index())
        _per["both_rate"] = _per["n_both"] / _per["n_trials"]
        assert _per.groupby("grp").size().min() >= 2, "need >=2 animals per group for a test"

        _specs = [("n_trials", "Trials per rat"),
                  ("n_both", "Both-wells events per rat"),
                  ("both_rate", "Both-wells rate per rat")]
        _colors = {"LPS": "#d62728", "control": "#1f77b4"}
        _fig, _axes = _plt.subplots(1, 3, figsize=(13, 4.2))
        _stats = {}
        for _ax, (_col, _lbl) in zip(_axes, _specs):
            _L = _per.loc[_per["grp"] == "LPS", _col].to_numpy(float)
            _C = _per.loc[_per["grp"] == "control", _col].to_numpy(float)
            _w = _sp.ttest_ind(_L, _C, equal_var=False)            # Welch (between-subject)
            _u = _sp.mannwhitneyu(_L, _C, alternative="two-sided")  # non-parametric
            _sd = np.sqrt(((len(_L) - 1) * _L.var(ddof=1) + (len(_C) - 1) * _C.var(ddof=1))
                          / (len(_L) + len(_C) - 2))
            _d = (_L.mean() - _C.mean()) / _sd if _sd > 0 else float("nan")
            _semL = _L.std(ddof=1) / np.sqrt(len(_L))
            _semC = _C.std(ddof=1) / np.sqrt(len(_C))
            _stats[_lbl] = (_L.mean(), _semL, _C.mean(), _semC,
                            float(_w.statistic), float(_w.pvalue), float(_u.pvalue), _d)
            # Per-rat strip (deterministic jitter — no RNG) + group-mean bar.
            for _i, (_gg, _vals) in enumerate([("LPS", _L), ("control", _C)]):
                _x = _i + np.linspace(-0.12, 0.12, len(_vals))
                _ax.scatter(_x, _vals, color=_colors[_gg], s=28, zorder=3, label=_gg)
                _ax.hlines(_vals.mean(), _i - 0.22, _i + 0.22, color=_colors[_gg], lw=2.5, zorder=2)
            _ax.set_xticks([0, 1])
            _ax.set_xticklabels(["LPS\n(n=8)", "control\n(n=9)"])
            _ax.set_title(f"{_lbl}\nWelch p={_w.pvalue:.3f} · MWU p={_u.pvalue:.3f}", fontsize=10)
            _ax.set_ylabel(_lbl)
            _ax.margins(x=0.3)

        _fig.suptitle(
            f"{catalog['name']} — per-rat LPS vs control (post-drug, between-subject)",
            fontsize=13,
        )
        _fig.tight_layout()
        assert sum(len(_a.lines) + len(_a.collections) for _a in _fig.axes) > 0, \
            "significance panels drew no data"

        _rows = "\n".join(
            f"| {_lbl} | {_s[0]:.3g} ± {_s[1]:.2g} | {_s[2]:.3g} ± {_s[3]:.2g} | "
            f"{_s[4]:.2f} | {_s[5]:.3f} | {_s[6]:.3f} | {_s[7]:+.2f} |"
            for _lbl, _s in _stats.items()
        )

        return mo.vstack([
            mo.md(f"""
    ### Is the LPS vs control difference significant? (per-rat, between-subject)

    **The pooled sums can't be tested** — significance needs replication, so the unit is the
    **rat** (n=8 LPS, 9 control; one post-drug session each). Welch's t (independent) +
    Mann-Whitney U; Cohen's d = (LPS−control)/pooled SD. **Uncorrected / exploratory.**

    | Metric | LPS (n=8) | control (n=9) | Welch t | Welch p | MWU p | Cohen's d |
    |---|---|---|---|---|---|---|
    {_rows}

    **Verdict.**
    - **Total trials: NOT significant** (p≈{_stats['Trials per rat'][5]:.2f}). The 2223-vs-2686
      gap is essentially the **8-vs-9 animal imbalance** + a few more trials per control rat —
      per-rat trial counts overlap heavily.
    - **Both-wells count/rat: NOT significant** (p≈{_stats['Both-wells events per rat'][5]:.2f}),
      and it's confounded by trials-per-rat anyway.
    - **Both-wells RATE/rat (the fair metric): borderline / suggestive** — Welch
      p={_stats['Both-wells rate per rat'][5]:.3f} (NS at 0.05), Mann-Whitney
      p={_stats['Both-wells rate per rat'][6]:.3f} (just under 0.05), with a **large effect**
      (d={_stats['Both-wells rate per rat'][7]:+.2f}); control samples both wells more than LPS.

    **How to read it:** dots = individual rats, bars = group means. The two tests straddle 0.05
    and n is small (8/9) → **underpowered**: a real, sizeable effect on both-wells rate, but not
    a robust significant difference on this single day. Consistent with the earlier per-session
    panel (both-wells ≈ weak trend, doesn't survive multiple-comparison correction). Treat as
    descriptive, not confirmatory.
    """),
            _fig,
        ])

    _()
    return


@app.cell
def q_trialbin_pre_trial_pokes_lps_vs_control(sel_post_lps):
    """Pre-trial odor-port pokes across the session in 20-trial bins, LPS vs control.

    Reproduces the MATLAB AnalysisNotes page-2 `NumPreTrialPokes` panel. `num_pre_trial_pokes`
    is now a BAKED trial feature (folded into the view from entity_features; computed at ingest
    by the validated leaf `mp_analysis.io._derived._compute_poke_metrics` over the raw
    `odor_port_all_on_ts` array), so it reproduces the MATLAB metric faithfully.

    ⚠️ DEBOUNCE-DOMINATED (interpret with care): ~94.5% of the counted "pre-trial pokes" are
    sub-30 ms double-detections of the SAME physical poke (raw vs debounced onset), so the value
    sits near ~1.0 on essentially every trial; only ~5% of trials have a genuine extra poke.
    MATLAB's own panel reflects the same artifact (~1.0–1.15), so ARGUS matches it — shown for
    figure parity, not as a strong behavioral readout.
    """
    def _():
        import matplotlib.pyplot as _plt

        _df = sel_post_lps.table().copy()
        _df = _df.sort_values(["session_id", "trial_number_in_session"], kind="stable")
        _idx = _df["trial_id"]
        _pokes = pd.Series(
            pd.to_numeric(_df["num_pre_trial_pokes"], errors="coerce").to_numpy(), index=_idx
        )

        _grouping = (
            sel_post_lps
            .filter(lambda row: row["trial_number_in_session"] < MAX_TRIAL,
                    label=f"trial_number_in_session<{MAX_TRIAL}")
            .bucket_consecutive(size=BIN_SIZE, within="session",
                                order_by="trial_number_in_session")
        )
        _m = ds.aggregate(_grouping, metric=_pokes, by=["group_id"],
                          hierarchy=["trial", "session", "animal"])
        _f = _m.to_dataframe(include_counts=True)
        _f["trial_bin"] = _f["group"].str.extract(r"(\d+)").astype(int)
        _f["grp"] = _f["group_id"].str.split("/").str[-1]
        _f = _f.sort_values(["grp", "trial_bin"])
        assert not _f.empty, "no aggregated pre-trial-poke data"
        assert _f["mean"].between(0.9, 10.0).all(), "pre-trial-poke mean outside [0.9, 10]"

        _colors = {"LPS": "#d62728", "control": "#1f77b4"}
        _fig, _ax = _plt.subplots(figsize=(6, 4.5))
        _n_an = {}
        for _g in ("LPS", "control"):
            _gd = _f[_f["grp"] == _g]
            if _gd.empty:
                continue
            _ax.errorbar(_gd["trial_bin"], _gd["mean"], yerr=_gd["sem"],
                         marker="o", ms=4, capsize=2, lw=1.5, color=_colors[_g], label=_g)
            _n_an[_g] = int(_gd["n_animals"].max())
        _ax.set_xlabel(f"Trial bin (size {BIN_SIZE})")
        _ax.set_ylabel("Pre-trial pokes / trial")
        _ax.set_title(f"{catalog['name']} — pre-trial pokes (post-drug)")
        _ax.legend(frameon=False, loc="best")
        _fig.tight_layout()
        assert sum(len(_a.lines) + len(_a.collections) for _a in _fig.axes) > 0, "figure drew no data"

        return mo.vstack([
            mo.md(f"""
    ### Pre-trial pokes across the session — LPS vs control

    **Question:** does the count of odor-port pokes before the trial-initiating poke differ
    between LPS and control over the post-drug session? (MATLAB AnalysisNotes p.2 `NumPreTrialPokes`.)

    **Approach:** the BAKED `num_pre_trial_pokes` view column (validated leaf
    `_compute_poke_metrics` over the raw `odor_port_all_on_ts` array, baked at ingest),
    aggregated trial→session→animal over {BIN_SIZE}-trial bins. n = {_n_an.get('LPS','?')} LPS,
    {_n_an.get('control','?')} control.

    ⚠️ **Debounce-dominated:** ~94.5% of these counts are double-detections of the same physical
    poke, so the value sits near ~1.0 on almost every trial; only ~5% of trials have a genuine
    extra poke. MATLAB's panel reflects the same artifact, so ARGUS **matches** it — shown for
    figure parity, not as a strong readout. Descriptive (n≈8–9/group, single day).
    """),
            _fig,
        ])

    _()
    return


@app.cell
def q_trialbin_cumulative_both_wells_lps_vs_control(sel_post_lps):
    """Cumulative count of both-wells-sampled trials across the session, LPS vs control.

    Reproduces the MATLAB AnalysisNotes page-2 `NumSumSampledBothWellBeforeTr` panel: the
    running within-session count of trials on which the rat sampled both wells, averaged
    across animals per 20-trial bin. It is the cumulative integral of the `sampled_both_wells`
    metric already shown per-bin in `q_trialbin_overview`, derived entirely from the validated
    view column (tier-1, analysis-code §8) — so unlike the lick/well cell it DOES reproduce
    MATLAB faithfully.
    """
    def _():
        import matplotlib.pyplot as _plt

        _df = sel_post_lps.table().copy()
        _df = _df.sort_values(["session_id", "trial_number_in_session"], kind="stable")
        _idx = _df["trial_id"]
        # Running within-session count of both-well-sampling trials (NaN → 0 so the
        # cumulative count is well-defined from the session's first trial).
        _both = pd.to_numeric(_df["sampled_both_wells"], errors="coerce").fillna(0.0)
        _cum = pd.Series(_both.groupby(_df["session_id"], sort=False).cumsum().to_numpy(),
                         index=_idx)

        _grouping = (
            sel_post_lps
            .filter(lambda row: row["trial_number_in_session"] < MAX_TRIAL,
                    label=f"trial_number_in_session<{MAX_TRIAL}")
            .bucket_consecutive(size=BIN_SIZE, within="session",
                                order_by="trial_number_in_session")
        )
        _m = ds.aggregate(_grouping, metric=_cum, by=["group_id"],
                          hierarchy=["trial", "session", "animal"])
        _f = _m.to_dataframe(include_counts=True)
        _f["trial_bin"] = _f["group"].str.extract(r"(\d+)").astype(int)
        _f["grp"] = _f["group_id"].str.split("/").str[-1]
        _f = _f.sort_values(["grp", "trial_bin"])
        assert not _f.empty, "no aggregated cumulative both-wells data"
        assert _f["mean"].between(0.0, float(MAX_TRIAL)).all(), "cumulative count outside [0, MAX_TRIAL]"

        _colors = {"LPS": "#d62728", "control": "#1f77b4"}
        _fig, _ax = _plt.subplots(figsize=(6, 4.5))
        _n_an = {}
        for _g in ("LPS", "control"):
            _gd = _f[_f["grp"] == _g]
            if _gd.empty:
                continue
            _ax.errorbar(_gd["trial_bin"], _gd["mean"], yerr=_gd["sem"],
                         marker="o", ms=4, capsize=2, lw=1.5, color=_colors[_g], label=_g)
            _n_an[_g] = int(_gd["n_animals"].max())
        _ax.set_xlabel(f"Trial bin (size {BIN_SIZE})")
        _ax.set_ylabel("Cumulative both-wells-sampled trials")
        _ax.set_title(f"{catalog['name']} — cumulative both-wells sampling (post-drug)")
        _ax.legend(frameon=False, loc="best")
        _fig.tight_layout()
        assert sum(len(_a.lines) + len(_a.collections) for _a in _fig.axes) > 0, "figure drew no data"

        return mo.vstack([
            mo.md(f"""
    ### Cumulative both-wells sampling across the session — LPS vs control

    **Question:** does the running count of "sampled both wells" accumulate differently in LPS
    vs control over the post-drug session? (MATLAB AnalysisNotes p.2 `NumSumSampledBothWellBeforeTr`.)

    **Approach:** per session, the within-session cumulative sum of the validated
    `sampled_both_wells` view column, aggregated trial→session→animal (SEM across animals) over
    the same {BIN_SIZE}-trial bins as the other overview panels. Tier-1 (validated view column)
    → reproduces MATLAB. n = {_n_an.get('LPS','?')} LPS, {_n_an.get('control','?')} control.

    **How to read it:** a monotonically climbing curve; a lower slope = the group sampled both
    wells on fewer trials. Descriptive (n≈8–9/group, single day).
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
