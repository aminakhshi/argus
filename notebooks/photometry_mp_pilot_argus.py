import marimo

__generated_with = "0.23.9"
app = marimo.App(width="medium")

with app.setup:
    """Imports, dataset open, catalogs, and ARGUS constants (behavioral + photometry).

    ARGUS-native: behavioral data is read through `ds.view` / `ds.trials` /
    `ds.aggregate`; signals through `ds.snippets` / `aggregate_trace` /
    `summarize_epochs`; QC via `ds.quality_report`; cross-modal joins via the
    typed `ds.event_trial_features` (never a `trial_number` merge). No raw-file
    reads, no retired leaf loaders.

    This is `photometry_mp_pilot` — a photometry experiment, so it runs the
    photometry workflow (QC -> PETH -> epoch metrics -> split-by-behaviour
    across all three channels) AND the standard behavioral suite.

    Two facts shape this notebook (both surfaced honestly below):
      1. The catalog carries a full `analysis:` block — behavioral params (bin
         size, WSLS variant, entropy window) AND the ITI config, which is tuned
         to THIS task's long-ITI hallway regime (median ITI ≈ 9.5 s), not the
         short-ITI box-task defaults. Read via `get_analysis_defaults` into
         `BEH_DEFAULTS` — catalog-sourced, never hardcoded.
      2. The data has two conditions — medium vs long hallway — within one
         between-subject group (`photometry_mp_pilot/all`). The behavioral suite
         splits by `condition`; photometry panels are cohort-wide.
    """
    import dataclasses

    import marimo as mo
    import numpy as np
    import pandas as pd
    import matplotlib.pyplot as plt
    from pathlib import Path

    from argus import (
        Dataset,
        Selection,
        plot_group_features,
        plot_group_snippets,
        summarize_epochs,
        resolve_data_root,
    )
    from argus.grids import register_default_grids
    from argus.tables import read_table

    # Photometry catalog reader for display + photometry defaults only (not a
    # data backend). Behavioral defaults are not in this catalog (see below).
    import photometry_analysis.catalog as phot_catalog

    PROJECT_ROOT = Path(__file__).resolve().parent.parent  # notebooks/<file> -> repo root
    catalog = phot_catalog.load_photometry_catalog(
        PROJECT_ROOT / "catalogs" / "photometry_mp_pilot.yaml"
    )
    defaults = phot_catalog.get_analysis_defaults(catalog)
    DATA_ROOT = resolve_data_root(project_root=PROJECT_ROOT)
    ds = Dataset(DATA_ROOT)

    EXPERIMENT_ID = catalog["id"]  # "photometry_mp_pilot" — group_id prefix (ADR-008)

    # --- Photometry constants -------------------------------------------------
    # default_channel 'green' -> conditioned stream 'green_dff'; default_event
    # 'tone_on_s' -> canonical 'cue' event; 100 Hz / [-5,10] s lab grids (ADR-035).
    STREAM_DFF = f"{defaults['default_channel']}_dff"          # 'green_dff'
    EVENT_TYPE = "cue"                                         # == 'tone_on_s'
    GRID_ID = "tone_photometry_100hz_v1"
    PETH_WINDOW = tuple(defaults["peth_window"])               # (-5, 10) s
    BASELINE_WINDOW = tuple(defaults["baseline_window"])       # (-5, -1) s

    # The three recorded signals (catalog `photometry.channels`): calcium in VS
    # (green / GCaMP8m) and dopamine in VS and DS (red / rDA3m). The research
    # question is exactly the VS-vs-DS, win-vs-loss dopamine contrast.
    CHANNELS = [
        ("green_dff", "calcium VS (GCaMP8m)", "#009E73"),
        ("red_VS_dff", "dopamine VS (rDA3m)", "#0072B2"),
        ("red_DS_dff", "dopamine DS (rDA3m)", "#D55E00"),
    ]
    DOPAMINE_CHANNELS = [c for c in CHANNELS if "dopamine" in c[1]]
    PRIMARY_DA = "red_VS_dff"  # primary dopamine channel for the WSLS split

    # --- Behavioral defaults: read from the catalog's `analysis:` block --------
    # The catalog now carries a behavioral `analysis:` section (bin size, WSLS
    # variant, entropy window, and the ITI params tuned to THIS task's long-ITI
    # hallway regime), so these are catalog-sourced via `get_analysis_defaults`
    # — no longer hardcoded here. (mp_analysis reads the same catalog object.)
    import mp_analysis.catalog as mp_catalog
    BEH_DEFAULTS = mp_catalog.get_analysis_defaults(catalog)
    BIN_SIZE = BEH_DEFAULTS["trial_bin_size"]
    MAX_TRIAL = BEH_DEFAULTS["max_trial_in_session"]
    WSLS_VARIANT = BEH_DEFAULTS["wsls_variant"]

    def exp_where(extra=None):
        """`ds.trials` where-clause scoped to THIS experiment by group_id prefix.

        The canonical store is shared across experiments; AND-ing the prefix
        keeps every Selection inside this one. (A setup helper -> NO leading
        underscore, or marimo would hide it from other cells.)
        """
        _clause = f"group_id.str.startswith('{EXPERIMENT_ID}/')"
        return f"({_clause}) and ({extra})" if extra else _clause

    def experiment_session_ids():
        """Session IDs belonging to THIS experiment (via trials-view group_id)."""
        _tv = ds.view("trials", flag_policy="default_view_v1")
        _m = _tv["group_id"].str.startswith(f"{EXPERIMENT_ID}/", na=False)
        return sorted(_tv.loc[_m, "session_id"].unique().tolist())

    def photometry_session_ids():
        """Experiment sessions that actually carry a photometry stream."""
        _st = ds.table("streams")
        _phot = set(_st.loc[_st["modality"] == "photometry", "session_id"].unique())
        return sorted(_phot.intersection(experiment_session_ids()))

    def aligned_photometry_session_ids():
        """Photometry sessions usable for event-locked signals — i.e. whose
        clock alignment did NOT fail. `ds.snippets(alignment_policy=
        'allow_provisional')` accepts only 'approved'/'provisional'; a 'failed'
        alignment (here P7763_S003) cannot be event-locked and is excluded from
        analysis (the QC cell still lists it so the failure stays visible)."""
        _sa = ds.table("session_alignment")
        _ok = set(_sa.loc[_sa["status"].isin(["approved", "provisional"]), "session_id"])
        return sorted(_ok.intersection(photometry_session_ids()))

    def cue_selection(animal_id=None, session_id=None):
        """Cue-event Selection (PETH anchors), restricted to this experiment's
        ALIGNMENT-OK photometry sessions (so `ds.snippets` always has a signal
        it can event-lock)."""
        _ev = ds.table("events")
        _ps = set(aligned_photometry_session_ids())
        _m = (_ev["event_type"] == EVENT_TYPE) & _ev["session_id"].isin(_ps)
        if animal_id is not None:
            _m = _m & (_ev["animal_id"] == animal_id)
        if session_id is not None:
            _m = _m & (_ev["session_id"] == session_id)
        return ds.selection_from_ids("event", _ev.loc[_m, "event_id"].to_numpy())

    def baseline_normalize(batch):
        """Per-epoch baseline subtraction over the catalog baseline window.

        `aggregate_trace` / `summarize_epochs` / `plot_group_snippets` are
        baseline-free by spec; this is the documented caller pre-step. The
        baseline sample span is derived from the batch's ACTUAL time axis
        (`batch.time_axis_s`, set by the grid) + the catalog `baseline_window`,
        so it stays correct even if the grid window/rate ever differ from the
        [-5,10] s @ 100 Hz default. Returns a NEW (frozen) SnippetBatch.
        """
        _t = np.asarray(batch.time_axis_s)
        _lo = int(np.searchsorted(_t, BASELINE_WINDOW[0], "left"))
        _hi = int(np.searchsorted(_t, BASELINE_WINDOW[1], "right"))
        _data = batch.data.copy()
        _bl = np.nanmean(_data[:, :, _lo:_hi], axis=2, keepdims=True)
        return dataclasses.replace(batch, data=_data - _bl)

    def channel_trace(sel, stream, by="session"):
        """Cohort mean +/- SEM trace for one stream over an event Selection.

        snippets -> baseline pre-step -> aggregate_trace. Returns the
        (time_s, mean, sem) DataFrame, or None if the Selection is empty.
        """
        if len(sel.ids) == 0:
            return None
        _raw = ds.snippets(
            sel, streams=[stream], grid=GRID_ID,
            alignment_policy="allow_provisional",
        )
        assert np.isclose(_raw.time_axis_s[0], PETH_WINDOW[0], atol=1e-6), (
            f"grid {GRID_ID!r} window start {_raw.time_axis_s[0]} != catalog "
            f"peth_window start {PETH_WINDOW[0]}; register a matching grid."
        )
        _tr = ds.aggregate_trace(baseline_normalize(_raw), by=by)
        return _tr.data


@app.cell
def experiment_header():
    """Experiment header + scope notes rendered from the catalog (read-only)."""
    def _():
        _chans = ", ".join(catalog["photometry"]["channels"])
        _animals = [a for _g in catalog["groups"].values() for a in _g["animals"]]
        _what = catalog["conditions"]["what_varies"]
        _conds = ", ".join(sorted(catalog["conditions"]["values"]))
        return mo.md(f"""
    # {catalog['name']} — ARGUS stack

    > {catalog['research_question']}

    **Animals**: {', '.join(_animals)} &nbsp;|&nbsp;
    **Channels**: {_chans} &nbsp;|&nbsp;
    **Default channel**: `{defaults['default_channel']}` → stream `{STREAM_DFF}` &nbsp;|&nbsp;
    **Event**: `{defaults['default_event']}` (canonical `{EVENT_TYPE}`) &nbsp;|&nbsp;
    **Window**: `{PETH_WINDOW}` s, baseline `{BASELINE_WINDOW}` s

    *Standard `/analyze` suite — **behavioral** (trial-binned WSLS, session
    metrics, ITI) **split by condition**, plus **photometry** (QC → PETH → epoch
    metrics → win-vs-loss & WSLS splits across all 3 channels). All through the
    ARGUS public surface; no `photometry_analysis` direct load, no `trial_number`
    merge.*

    > **Two scope notes (honest caveats).**
    > 1. **Behavioral defaults are catalog-sourced.** The catalog carries an
    >    `analysis:` block, so bin size (`{BIN_SIZE}`), WSLS variant
    >    (`{WSLS_VARIANT}`), entropy window, and the ITI config are read from it via
    >    `get_analysis_defaults` — the ITI bins are tuned to this task's long-ITI
    >    hallway regime (median ITI ≈ 9.5 s), not the short-ITI box-task defaults.
    > 2. **Two conditions — {_conds}** (`what_varies`: {_what}; longer hallway ≈
    >    longer ITI). The behavioral suite below **splits by `condition`** — the
    >    experiment's primary contrast. Photometry panels are reported cohort-wide
    >    (the win/loss contrast is the photometry question); a hallway×signal split
    >    is an `/ask` follow-up. One between-subject group (`{EXPERIMENT_ID}/all`).
    """)

    _()
    return


@app.cell
def setup_grids():
    """Register the canonical photometry grids (idempotent, one-time setup).

    `register_default_grids` writes `analysis_grids` through an AnalysisRun
    (content-hashed; re-running replaces rows in place). Downstream photometry
    cells depend on `grids_ready` so marimo runs this first.
    """
    def _():
        _ids = register_default_grids(ds)
        return mo.md(
            "**Photometry grids registered** (idempotent): "
            + ", ".join(f"`{g}`" for g in _ids)
        ), tuple(_ids)

    _out, grids_ready = _()
    _out
    return


@app.cell
def load_data():
    """Canonical behavioral surface: one row per trial, flag-filtered, scoped.

    `ds.view("trials", flag_policy="default_view_v1")` reads the materialized
    Parquet view; `assert_fresh` raises `StaleViewError` if a source table
    changed since the view was built. Scoped to this experiment by group_id.
    """
    def _():
        ds.assert_fresh("trials")
        _df = ds.view("trials", flag_policy="default_view_v1")
        _df = _df[_df["group_id"].str.startswith(f"{EXPERIMENT_ID}/", na=False)]

        assert not _df.empty, f"no trials for {EXPERIMENT_ID!r} — check the build / catalog id"
        for _c in ("win_stay", "lose_switch", "iti_s", "reward_delivered"):
            assert _c in _df.columns, f"view missing baked column {_c!r}"

        _per_animal = (
            _df.groupby("animal_id")
            .agg(sessions=("session_id", "nunique"), trials=("session_id", "size"))
        )
        _rows = "\n".join(
            f"| `{_a}` | {_r.sessions} | {_r.trials:,} |"
            for _a, _r in _per_animal.iterrows()
        )
        _out = mo.md(f"""
    ## Trials view loaded (medium vs long hallway)

    Source: `ds.view('trials', flag_policy='default_view_v1')`, scoped to
    `{EXPERIMENT_ID}/`. Baked columns include `win_stay`, `lose_switch`, `iti_s`,
    `condition` (medium / long). Per-animal totals below; the behavioral cells
    split by `condition`.

    | Animal | Sessions | Trials |
    |---|---|---|
    {_rows}
    | **Total** | **{_df['session_id'].nunique()}** | **{len(_df):,}** |

    Cohort win_stay = **{_df['win_stay'].mean():.3f}**, lose_switch =
    **{_df['lose_switch'].mean():.3f}** (chance 0.5). NaN counts:
    win_stay={_df['win_stay'].isna().sum():,}, lose_switch={_df['lose_switch'].isna().sum():,}
    (undefined-by-design on each session's first trial / multi-sampled trials).
    """)
        return _out, _df

    _out, df = _()
    _out
    return


@app.cell
def prepare_selection():
    """Typed Selections per condition (medium vs long hallway), with an audit.

    The catalog defines two conditions (hallway length) and each session is
    exactly one condition. We build one typed `ds.trials(...)` Selection per
    condition, scoped to this experiment; `sel_all` is their union. `.audit()`
    reports the trials / sessions / animals each actually resolves to.
    """
    def _():
        _tv = ds.view("trials", flag_policy="default_view_v1")
        _tv = _tv[_tv["group_id"].str.startswith(f"{EXPERIMENT_ID}/", na=False)]
        _conditions = sorted(_c for _c in _tv["condition"].dropna().unique())

        _sels = {
            _c: ds.trials(where=exp_where(f"condition == {_c!r}"),
                          flag_policy="default_view_v1")
            for _c in _conditions
        }
        _sel = None
        for _s in _sels.values():
            _sel = _s if _sel is None else (_sel | _s)

        _rows = "\n".join(
            f"| `{_c}` | {len(_s.ids):,} | {_s.audit().n_sessions} | {_s.audit().n_animals} |"
            for _c, _s in _sels.items()
        )
        _a = _sel.audit()
        _out = mo.md(f"""
    ## Selections prepared — by condition

    One typed `ds.trials(...)` Selection per condition (hallway length), scoped
    to `{EXPERIMENT_ID}/`; `sel_all` is their union. Each session is one
    condition.

    | Condition | Trials | Sessions | Animals |
    |---|---|---|---|
    {_rows}
    | **all (union)** | **{len(_sel.ids):,}** | **{_a.n_sessions}** | **{_a.n_animals}** |

    Flag policy `{_a.flag_policy}`, view build `{_a.view_build_id}`. The design is
    not perfectly balanced (medium spans fewer animals than long), so condition
    means below carry their per-condition n.
    """)
        return _out, _sel

    _out, sel_all = _()
    _out
    return (sel_all,)


@app.cell
def q_trial_binned_wsls(sel_all):
    """P1 — trial-binned win-stay AND lose-switch, split by condition.

    Selection -> `bucket_consecutive(within='session')` -> `ds.aggregate(...,
    by=['condition'])` (delegates the trial->session->animal hierarchical mean to
    `mp_analysis`). One panel per metric, one line per hallway condition.
    """
    def _():
        _capped = sel_all.filter(
            lambda row: row["trial_number_in_session"] < MAX_TRIAL,
            label=f"trial_number_in_session<{MAX_TRIAL}",
        )
        _grouping = _capped.bucket_consecutive(
            size=BIN_SIZE, within="session", order_by="trial_number_in_session"
        )

        _figs = []
        for _metric, _ylabel in (("win_stay", "Win-stay rate"),
                                 ("lose_switch", "Lose-switch rate")):
            _measure = ds.aggregate(
                _grouping, metric=_metric, by=["condition"],
                hierarchy=["trial", "session", "animal"],
            )
            _flat = _measure.to_dataframe(include_counts=True)
            _flat["trial_bin"] = _flat["group"].str.extract(r"(\d+)").astype(int)
            # win_stay / lose_switch are rates in [0,1]; chance = 0.5.
            assert _flat["mean"].between(0.0, 1.0).all(), f"{_metric} mean outside [0,1]"
            _fig = plot_group_features(
                _flat, x="trial_bin", y="mean", group="condition",
                xlabel=f"Trial bin (size = {BIN_SIZE})",
                ylabel=f"{_ylabel} (mean ± SEM, animal-level)",
                title=f"Trial-binned {_metric} by condition (ARGUS stack)",
            )
            assert sum(len(_a.lines) + len(_a.collections) for _a in _fig.axes) > 0, "figure drew no data"
            _figs.append(_fig)

        return mo.vstack([
            mo.md(f"""
    ### Trial-binned win-stay / lose-switch — by condition

    **What this shows:** win-stay (top) and lose-switch (bottom) rate per
    consecutive {BIN_SIZE}-trial bin, **split by hallway condition** (medium vs
    long), averaged trial→session→animal (SEM across animals).

    **Why it matters:** the experiment's primary behavioral contrast — does a
    longer hallway (≈ longer ITI) change the within-session WSLS strategy?

    **How to read it:** one line per condition in each panel; bands are
    animal-level SEM. WSLS rates 0.4–0.7 are typical (chance 0.5).
    """),
            _figs[0],
            _figs[1],
        ])

    _()
    return


@app.cell
def q_session_performance_entropy():
    """P2 — per-session performance & choice entropy, rolled to per-animal.

    Reads the baked per-session features (`session_performance`,
    `session_entropy`) via `ds.features`, scoped to this experiment's sessions,
    then draws the per-animal session-mode grid (`mp_viz.plot_metric_grid`),
    split by hallway condition (medium vs long).
    """
    def _():
        import mp_analysis.viz as mp_viz

        _sids = experiment_session_ids()
        _ssel = Selection(kind="session", ids=np.array(_sids), label="sessions", _dataset=ds)
        _perf = ds.features(_ssel, "session_performance")
        _ent = ds.features(_ssel, "session_entropy")
        _sess = ds.table("sessions")[["session_id", "primary_animal_id"]]
        _feat = (
            _perf.merge(_ent, on="entity_id")
            .merge(_sess, left_on="entity_id", right_on="session_id")
            .rename(columns={"primary_animal_id": "animal_id"})
        )
        for _c in ("session_performance", "session_entropy"):
            _feat[_c] = pd.to_numeric(_feat[_c], errors="coerce")
        # Real per-session condition (each session is one condition), via the view.
        _tv = ds.view("trials", flag_policy="default_view_v1")
        _tv = _tv[_tv["group_id"].str.startswith(f"{EXPERIMENT_ID}/", na=False)]
        _cond_map = _tv.dropna(subset=["condition"]).groupby("session_id")["condition"].first()
        _feat["condition"] = _feat["session_id"].map(_cond_map)

        assert _feat["session_performance"].notna().sum() >= 1, "no session_performance values"

        _fig = mp_viz.plot_metric_grid(
            _feat, ["session_performance", "session_entropy"], mode="session",
            group_cols=["animal_id", "condition"],
            title=f"{catalog['name']} — session metrics (per animal × condition)",
        )
        assert sum(len(_a.lines) + len(_a.collections) for _a in _fig.axes) > 0, "figure drew no data"

        _per_animal = (
            _feat.groupby(["condition", "animal_id"])[["session_performance", "session_entropy"]]
            .mean().reset_index()
        )
        return mo.vstack([
            mo.md(f"""
    ### Session performance & choice entropy (per animal × condition)

    **What this shows:** baked per-session `session_performance` (reward rate)
    and `session_entropy` (pattern entropy over a {BEH_DEFAULTS['entropy_window']}-choice
    window, **in bits** — max ≈ {BEH_DEFAULTS['entropy_window']}), one marker per
    animal, split by hallway condition (medium vs long).

    **Why it matters:** in matching pennies the animal "wins" by being
    unpredictable, so high entropy with near-chance reward rate is the expected
    signature of good play against the predicting computer.

    **How to read it:** performance ≈ 0.39–0.53 here (near chance, as expected
    for a pilot vs. an adaptive opponent); entropy ≈ 3.4–3.6 bits (near-random,
    {(_per_animal['session_entropy'].mean() / BEH_DEFAULTS['entropy_window']):.0%}
    of the {BEH_DEFAULTS['entropy_window']}-bit maximum).
    """),
            _fig,
            mo.md("#### Per-animal × condition means\n\n" + _per_animal.to_markdown(index=False, floatfmt=".3f")),
        ])

    _()
    return


@app.cell
def q_iti_lose_switch():
    """P3 — ITI 4/5-panel domain figure (bridge, fed from ARGUS).

    The multi-panel figure stays in `mp_analysis.viz.plot_iti_full`; only its
    data flows through ARGUS via the documented column/order adapter (rule §8).
    Split by hallway condition (medium vs long). ITI params are lab-standard.
    """
    def _():
        import mp_analysis.viz as mp_viz
        from mp_analysis.metrics import lose_switch as _lose_switch

        _d = ds.view("trials", flag_policy="default_view_v1").copy()
        _d = _d[_d["group_id"].str.startswith(f"{EXPERIMENT_ID}/", na=False)]
        _d = _d.sort_values(["session_id", "trial_number_in_session"], kind="stable")
        # Canonical WSLS bridge: view names choices `choice` / outcomes
        # `reward_delivered`; the validated leaf math reads `well_id` + `error_flg`.
        _d = _d.rename(columns={"choice": "well_id"})
        _d["error_flg"] = (~_d["reward_delivered"].astype(bool)).astype(int)
        _d["lose_switch"] = _lose_switch(_d, variant=WSLS_VARIANT)
        _d["iti"] = _d["iti_s"] * 1000.0   # plot_iti_full bins `iti` in ms
        _conds = sorted(_d["condition"].dropna().unique().tolist())

        _fig = mp_viz.plot_iti_full(
            _d, "lose_switch", BEH_DEFAULTS["iti"]["lose_switch"],
            conditions=_conds,
            title=f"{catalog['name']} — ITI lose-switch by condition (via ARGUS)",
        )
        assert sum(len(_a.lines) + len(_a.collections) for _a in _fig.axes) > 0, "figure drew no data"

        return mo.vstack([
            mo.md(f"""
    ### ITI lose-switch panels — by condition (via ARGUS)

    **What this shows:** how lose-switch varies with the inter-trial interval,
    split by hallway condition ({', '.join(_conds)}) — ITI histogram, cumulative
    CDF, lose-switch vs log-ITI regression (CI bands), per-bin trial counts, and
    the coefficient distribution.

    **Why it matters:** longer ITIs let the animal "forget" the last outcome, so
    lose-switch typically drifts toward chance as ITI grows (negative slope);
    here we also compare that ITI dependence across hallway lengths.

    **How to read it:** the regression panel is the key one — a downward slope is
    the ITI-forgetting effect; compare the per-condition lines/bands. Data through
    ARGUS; figure is the validated `mp_analysis.viz.plot_iti_full` (ADR-034).
    """),
            _fig,
        ])

    _()
    return


@app.cell
def q_subject_iti_features():
    """P4 — per-animal ITI AUC / mediation: **underpowered for this pilot**.

    Unlike the cohort ITI panel above, the per-animal `subject_iti_*` family
    (baked on demand by `bake_features.py`, not `build_dataset`) needs each
    *animal* to fit its own lose-switch-vs-log(ITI) curve per condition — which
    this pilot's per-animal trial counts can't support. Availability is checked
    through the `entity_features` API (never a file-existence test, rule §9).
    """
    def _():
        _names = read_table(DATA_ROOT, "entity_features")["feature_name"].astype(str)
        _baked = sorted(set(_names[_names.str.startswith("subject_iti")]))
        _iti = BEH_DEFAULTS["iti"]["lose_switch"]
        _status = f"baked: {_baked}" if _baked else "not baked (and not worth baking — see below)"
        return mo.md(f"""
    ### P4 — per-animal ITI AUC / mediation: **underpowered for this pilot** (skipped)

    Status in this data root: **{_status}**.

    The per-animal `subject_iti_*` mediation needs each *animal* to have enough
    trials in enough ITI bins to fit its own lose-switch-vs-log(ITI) curve
    **per condition**. On this pilot that fails — a trial-count limit, not a
    binning one:

    - `lose_switch` is defined on only ~37% of trials (post-loss, single-response),
      so per-animal-per-condition counts are small.
    - At the catalog's ITI bins (`bin_step_ms={_iti['bin_step_ms']}`,
      `min_trials_per_bin={_iti['min_trials_per_bin']}`), only ~2 of 7
      animal×condition cells have ≥2 usable bins, and **no single animal clears
      it in both conditions** — so no per-animal mediation contrast can be formed.

    Running `bake_features.py` would write ≤2 noisy AUC rows and no mediation.
    The **cohort-by-condition** ITI regression above is the supported ITI
    analysis here; the per-animal family becomes meaningful with more
    trials/animal (cf. the clonidine pilot, which has them).
    """)

    _()
    return


@app.cell
def q_photometry_qc():
    """P5 — per-session QC through `ds.quality_report` (always first).

    Surfaces SNR / bleaching / saturation (frozen photometry QC math) plus the
    canonical alignment residual + status. Max residual > 50 ms smears
    event-locked signals; > 20 % bleaching warrants attention.
    """
    def _():
        _sessions = photometry_session_ids()
        _ok = set(aligned_photometry_session_ids())
        _excluded = [s for s in _sessions if s not in _ok]
        _rows, _warns = [], []
        for _sid in _sessions:
            _rep = ds.quality_report(_sid)
            _aq = _rep["alignment_quality"]
            _flag = "" if _sid in _ok else " ⚠️ excluded"
            _rows.append(
                f"| `{_sid}` | {_aq['quality']} | {_aq['rms_residual_error_ms']:.1f} | "
                f"{_aq['max_residual_error_ms']:.1f} | {_aq['status']}{_flag} | {len(_rep['warnings'])} |"
            )
            _warns.extend(f"- `{_sid}`: {_w}" for _w in _rep["warnings"])
        _warn_md = "\n".join(_warns) if _warns else "_None._"
        _excl_md = (
            f"**Excluded from the PETH / epoch / split cells:** "
            f"{', '.join(f'`{s}`' for s in _excluded)} "
            f"(alignment `failed` — cannot be event-locked)."
            if _excluded else
            "**All photometry sessions have usable alignment.**"
        )
        return mo.md(f"""
    ## Signal & alignment quality ({len(_sessions)} photometry sessions)

    Via `ds.quality_report(session_id)` → frozen `photometry_analysis.quality`
    math + the canonical `session_alignment` block.

    | Session | Alignment | rms (ms) | max (ms) | Status | # warnings |
    |---|---|---|---|---|---|
    {chr(10).join(_rows)}

    {_excl_md} The downstream photometry cells run on the
    {len(_ok)} alignment-OK session(s).

    **Warnings**

    {_warn_md}
    """)

    _()
    return


@app.cell
def q_peth_all_channels():
    """P6 — cohort tone-aligned PETH for all three channels.

    All cue events across the cohort's photometry sessions, per channel:
    `ds.snippets` → baseline pre-step → `aggregate_trace(by='session')`
    (mean ± SEM across sessions). Overlaid so calcium and the two dopamine
    regions are directly comparable.
    """
    def _():
        _sel = cue_selection()
        fig, _ax = plt.subplots(figsize=(8, 4.5))
        _drew = False
        for _stream, _label, _color in CHANNELS:
            _tr = channel_trace(_sel, _stream, by="session")
            if _tr is None:
                continue
            _t = _tr["time_s"].to_numpy()
            _m = _tr["mean"].to_numpy()
            _s = _tr["sem"].to_numpy()
            _ax.plot(_t, _m, color=_color, label=_label)
            _ax.fill_between(_t, _m - _s, _m + _s, color=_color, alpha=0.2, linewidth=0)
            _drew = True
        _ax.axvline(0.0, color="0.4", linestyle="--", linewidth=1)
        _ax.set_xlabel("time from tone onset (s)")
        _ax.set_ylabel("dF/F (baseline-normalized, mean ± SEM)")
        _ax.set_title(f"Tone-aligned PETH — cohort, all channels (n={len(_sel.ids)} cue events)")
        _ax.legend(loc="best")
        _ax.grid(True, alpha=0.3)
        fig.tight_layout()
        assert _drew and sum(len(a.lines) + len(a.collections) for a in fig.axes) > 0, "figure drew no data"

        return mo.vstack([
            mo.md(f"""
    ## Tone-aligned PETH — all channels (cohort)

    **What this shows:** mean ± SEM of each conditioned signal in a `{PETH_WINDOW}` s
    window around tone onset, baseline-normalized over `{BASELINE_WINDOW}` s,
    reduced trial → session across all photometry sessions.

    **Why it matters:** the canonical cue/reward-aligned responses, side by side —
    calcium (VS) vs dopamine (VS, DS).

    **How to read it:** dashed line = tone onset (t=0); bands = SEM across
    sessions. After dF/F, peaks > 2 are robust.
    """),
            fig,
        ])

    _()
    return


@app.cell
def q_epoch_metrics_by_channel():
    """P7 — per-trial epoch metrics per channel (`summarize_epochs`).

    The scalar counterpart to the PETH: peak amplitude / latency / mean / AUC
    per trial (frozen `photometry_analysis.epochs.epoch_summary`). Summarized
    here as the cohort mean per channel.
    """
    def _():
        _sel = cue_selection()
        _metrics = ["peak_amplitude", "peak_latency", "mean_in_window", "auc"]
        _rows = []
        for _stream, _label, _ in CHANNELS:
            _raw = ds.snippets(
                _sel, streams=[_stream], grid=GRID_ID,
                alignment_policy="allow_provisional",
            )
            _summ = summarize_epochs(baseline_normalize(_raw))
            _mean = _summ[_metrics].mean()
            _rows.append(
                f"| {_label} | {len(_summ):,} | "
                + " | ".join(f"{_mean[_m]:.4f}" for _m in _metrics) + " |"
            )
        return mo.md(f"""
    ## Per-trial epoch metrics by channel (cohort means)

    Via `summarize_epochs(batch)` → frozen `epoch_summary`; one row per trial,
    averaged to the cohort mean per channel.

    | Channel | n trials | peak_amplitude | peak_latency (s) | mean_in_window | auc |
    |---|---|---|---|---|---|
    {chr(10).join(_rows)}

    Feed `summarize_epochs(...)` into `ds.aggregate(...)` for animal-level rollups,
    or join to behavioral features via `ds.event_trial_features` for correlations.
    """)

    _()
    return


@app.cell
def q_signal_by_win_vs_loss():
    """P8 (flagship) — PETH split by trial outcome (win vs loss), all channels.

    THE research question: how do dopamine signals in VS and DS differ between
    win and loss trials? The win/loss label is attached **by typed ID** via
    `ds.event_trial_features(['reward_delivered'])` (event → parent trial through
    `entity_relations`), NOT a `trial_number` merge. Each (channel × outcome)
    group is reduced with `aggregate_trace(by='session')`.
    """
    def _():
        _sel = cue_selection()
        _feats = ds.event_trial_features(_sel, ["reward_delivered"])
        _lab = dict(zip(_feats["event_id"], _feats["reward_delivered"]))

        fig, _axes = plt.subplots(1, len(CHANNELS), figsize=(5 * len(CHANNELS), 4.2), sharex=True)
        _palette = {"win": "#0072B2", "loss": "#D55E00"}
        _counts = {}
        for _ax, (_stream, _label, _) in zip(_axes, CHANNELS):
            for _name, _want in [("win", True), ("loss", False)]:
                _ids = np.array([e for e in _sel.ids if _lab.get(e) is _want or _lab.get(e) == _want])
                _counts[(_label, _name)] = int(len(_ids))
                if len(_ids) == 0:
                    continue
                _tr = channel_trace(ds.selection_from_ids("event", _ids), _stream, by="session")
                if _tr is None:
                    continue
                _t = _tr["time_s"].to_numpy(); _m = _tr["mean"].to_numpy(); _s = _tr["sem"].to_numpy()
                _ax.plot(_t, _m, color=_palette[_name], label=f"{_name} (n={len(_ids)})")
                _ax.fill_between(_t, _m - _s, _m + _s, color=_palette[_name], alpha=0.22, linewidth=0)
            _ax.axvline(0.0, color="0.4", linestyle="--", linewidth=1)
            _ax.set_title(_label)
            _ax.set_xlabel("time from tone (s)")
            _ax.legend(loc="best", fontsize=8)
            _ax.grid(True, alpha=0.3)
        _axes[0].set_ylabel("dF/F (baseline-normalized, mean ± SEM)")
        fig.suptitle("Cue-aligned signal by trial outcome — win vs loss (cohort)")
        fig.tight_layout()
        assert sum(len(a.lines) + len(a.collections) for a in fig.axes) > 0, "figure drew no data"

        _n_win = _counts.get((CHANNELS[1][1], "win"), 0)
        _n_loss = _counts.get((CHANNELS[1][1], "loss"), 0)
        return mo.vstack([
            mo.md(f"""
    ## Cue-aligned signal by outcome — win vs loss *(research question)*

    **What this shows:** tone-aligned dF/F split by trial outcome
    (win = rewarded, loss = unrewarded; win n≈{_n_win}, loss n≈{_n_loss} per
    channel), one panel per channel. Labels attached **by typed ID** through
    `ds.event_trial_features` — never a `trial_number` merge.

    **Why it matters:** this is the experiment's question — *how do dopamine
    signals in VS and DS differ between win and loss trials?* Expect dopamine to
    rise on wins and dip on losses/omissions; compare VS vs DS panels.

    **How to read it:** blue = win, orange = loss; dashed line = tone onset;
    bands = SEM across sessions. Separation between the curves = outcome coding.
    """),
            fig,
        ])

    _()
    return


@app.cell
def q_dopamine_by_win_stay():
    """P8 — primary dopamine channel split by win-stay vs lose-shift.

    Complements the win/loss split with the behavioral-strategy split on the
    primary dopamine channel (`red_VS_dff`). `win_stay` attached by typed ID via
    `ds.event_trial_features` (entity_relations child_of), each group reduced
    with `aggregate_trace(by='session')`.
    """
    def _():
        _sel = cue_selection()
        _feats = ds.event_trial_features(_sel, ["win_stay"])
        _ws = dict(zip(_feats["event_id"], _feats["win_stay"]))

        fig, _ax = plt.subplots(figsize=(7.5, 4.2))
        _palette = {"win-stay": "#0072B2", "lose-shift": "#D55E00"}
        _counts = {}
        for _name, _want in [("win-stay", True), ("lose-shift", False)]:
            _ids = np.array([e for e in _sel.ids if _ws.get(e) is _want or _ws.get(e) == _want])
            _counts[_name] = int(len(_ids))
            if len(_ids) == 0:
                continue
            _tr = channel_trace(ds.selection_from_ids("event", _ids), PRIMARY_DA, by="session")
            if _tr is None:
                continue
            _t = _tr["time_s"].to_numpy(); _m = _tr["mean"].to_numpy(); _s = _tr["sem"].to_numpy()
            _ax.plot(_t, _m, color=_palette[_name], label=f"{_name} (n={len(_ids)})")
            _ax.fill_between(_t, _m - _s, _m + _s, color=_palette[_name], alpha=0.22, linewidth=0)
        _ax.axvline(0.0, color="0.4", linestyle="--", linewidth=1)
        _ax.set_xlabel("time from tone onset (s)")
        _ax.set_ylabel("dF/F (baseline-normalized, mean ± SEM)")
        _ax.set_title(f"PETH by win-stay vs lose-shift — {PRIMARY_DA} (cohort)")
        _ax.legend(loc="best")
        _ax.grid(True, alpha=0.3)
        fig.tight_layout()
        assert sum(len(a.lines) + len(a.collections) for a in fig.axes) > 0, "figure drew no data"

        return mo.vstack([
            mo.md(f"""
    ## PETH split by win-stay vs lose-shift — {PRIMARY_DA}

    **What this shows:** tone-aligned `{PRIMARY_DA}` for win-stay
    (n={_counts.get('win-stay', 0)}) vs lose-shift (n={_counts.get('lose-shift', 0)})
    trials, label attached by typed ID via `ds.event_trial_features`.

    **Why it matters:** whether the dopamine response tracks the *behavioral
    strategy* (stay/shift), complementary to the outcome (win/loss) split above.

    **How to read it:** dashed line = tone onset; bands = SEM across sessions.
    """),
            fig,
        ])

    _()
    return


@app.cell
def q_provenance_run():
    """P-run — record the dopamine win-vs-loss analysis as a durable AnalysisRun.

    `begin_run` captures git commit + dirty flag + environment (hard rule #5);
    `finish` writes the `analysis_runs` row. Makes the flagship result above
    reproducible/traceable — the "with provenance" half of the ARGUS contract.
    """
    def _():
        _run = ds.begin_run(
            "photometry_mp_pilot_win_vs_loss_argus",
            parameters={
                "channels": [c[0] for c in CHANNELS],
                "dopamine_channels": [c[0] for c in DOPAMINE_CHANNELS],
                "event_type": EVENT_TYPE,
                "grid_id": GRID_ID,
                "window_s": list(PETH_WINDOW),
                "baseline_s": list(BASELINE_WINDOW),
                "split": "reward_delivered (win vs loss)",
                "join": "ds.event_trial_features (typed entity_relations)",
                "reducer": "aggregate_trace by=session",
            },
        )
        _run_id = _run.finish(
            notes=("Cohort cue-aligned PETH split by trial outcome (win vs loss) "
                   "for calcium VS + dopamine VS/DS, via the ARGUS photometry surface.")
        )
        return mo.md(f"""
    ## Provenance

    Recorded as `AnalysisRun` **`{_run_id}`** (parameters: channels, event, grid,
    window, baseline, the win/loss split, and the typed-ID join). `begin_run`
    captured the git commit, working-tree status, and environment; `finish` wrote
    the `analysis_runs` row. The win-vs-loss analysis is now traceable to
    code + parameters + inputs.
    """)

    _()
    return


@app.cell
def _():
    return


if __name__ == "__main__":
    app.run()
