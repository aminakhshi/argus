import marimo

__generated_with = "0.23.4"
app = marimo.App(width="medium")

with app.setup:
    """Imports, dataset open, photometry catalog, and ARGUS photometry constants.

    ARGUS-stack version of the photometry_mp_pilot analysis (Phase 9.5 S8, gap
    G6; ADR-033 — one ARGUS worked example per modality).

    Key difference from the legacy direct-`photometry_analysis` path: signals are
    read through `Dataset.snippets` (the canonical session store) and reduced /
    drawn / QC'd / split entirely through the ARGUS public surface — never
    `photometry_analysis.io.load_experiment` / `extract_epochs` / `get_signals`,
    and never a `trial_number` merge.

    ARGUS photometry surface used here (all Phase 9.5):
      - `Dataset.snippets`            — canonical signal extraction (Phase 8)
      - `Dataset.aggregate_trace`     — group-mean trace reduction      (S4)
      - `argus.plot_group_snippets`    — mean ± SEM PETH figure          (S5)
      - `argus.summarize_epochs`       — per-trial epoch metrics         (S4b)
      - `Dataset.event_trial_features`— typed-ID cross-modal join       (S7)
      - `Dataset.quality_report`      — photometry QC accessor          (S6)
      - `Dataset.begin_run`           — AnalysisRun provenance          (Phase 6)
    """
    import dataclasses

    import marimo as mo
    import numpy as np
    import pandas as pd
    import matplotlib.pyplot as plt

    from argus import (
        Dataset,
        plot_group_snippets,
        summarize_epochs,
        resolve_data_root,
    )
    from argus.grids import register_default_grids
    from pathlib import Path

    # Catalog YAML reader (no ARGUS equivalent yet — same finding as the
    # behavioral notebook; reaches into the photometry catalog leaf for display
    # metadata only, not for data access).
    import photometry_analysis.catalog as phot_catalog

    PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent  # notebooks/examples/<file> -> repo root
    catalog = phot_catalog.load_photometry_catalog(
        PROJECT_ROOT / "catalogs" / "photometry_mp_pilot.yaml"
    )
    defaults = phot_catalog.get_analysis_defaults(catalog)
    DATA_ROOT = resolve_data_root(project_root=PROJECT_ROOT)
    ds = Dataset(DATA_ROOT)

    # --- ARGUS photometry constants -------------------------------------------
    # The catalog's default_event 'tone_on_s' is the canonical 'cue' event in
    # ARGUS (annotations.py:797); default_channel 'green' -> conditioned stream
    # 'green_dff'. The PETH uses the registered 100 Hz tone grid (ADR-035).
    STREAM_DFF = f"{defaults['default_channel']}_dff"           # 'green_dff'
    EVENT_TYPE = "cue"                                          # == 'tone_on_s'
    GRID_ID = "tone_photometry_100hz_v1"
    PETH_WINDOW = tuple(defaults["peth_window"])               # (-5, 10) s
    BASELINE_WINDOW = tuple(defaults["baseline_window"])       # (-5, -1) s
    # Demo animal P7763 (same animal/stream/event as the frozen B3 PETH
    # baseline). `cue_selection` restricts to sessions that actually carry the
    # photometry stream, so this runs on a fresh clone even when a session ships
    # behavioral-only (uncommitted .doric); with a single photometry session the
    # across-session SEM collapses toward 0.
    DEMO_ANIMAL = "P7763"

    # Baseline sample span on the 100 Hz grid: [-5,10] window -> idx 0:400 == [-5,-1].
    _FS = 100.0
    _BL_LO = max(0, int(round((BASELINE_WINDOW[0] - PETH_WINDOW[0]) * _FS)))
    _BL_HI = int(round((BASELINE_WINDOW[1] - PETH_WINDOW[0]) * _FS))

    def baseline_normalize(batch):
        """Per-epoch baseline subtraction over the catalog baseline window.

        `aggregate_trace` / `summarize_epochs` are baseline-free by spec (the
        snippet path carries no baseline); this is the documented caller
        pre-step, mirroring `photometry_analysis.epochs.extract_epochs(baseline=)`.
        Returns a NEW `SnippetBatch` (the dataclass is frozen).
        """
        _data = batch.data.copy()
        _bl = np.nanmean(_data[:, :, _BL_LO:_BL_HI], axis=2, keepdims=True)
        return dataclasses.replace(batch, data=_data - _bl)

    def cue_selection(animal_id=None, session_id=None):
        """Cue-event Selection (the PETH anchors) for an animal or session.

        Restricted to ALIGNMENT-OK photometry sessions. A session is excluded if
        either (a) it carries no photometry stream — a fresh clone may include
        behavioral-only sessions (uncommitted `.doric`) that have cue events but
        no signal; or (b) its clock alignment FAILED (`session_alignment.status ==
        'failed'`, e.g. P7763_S003) — `ds.snippets` accepts only
        'approved'/'provisional' and raises on a failed session, refusing the
        whole batch. Including either kind would make `ds.snippets` raise.
        """
        _ev = ds.table("events")
        _phot_sessions = set(
            ds.table("streams")
            .loc[lambda d: d["modality"] == "photometry", "session_id"]
            .unique()
        )
        _aligned = set(
            ds.table("session_alignment")
            .loc[lambda d: d["status"].isin(["approved", "provisional"]), "session_id"]
        )
        _ok = _phot_sessions & _aligned
        _m = (_ev["event_type"] == EVENT_TYPE) & _ev["session_id"].isin(_ok)
        if animal_id is not None:
            _m = _m & (_ev["animal_id"] == animal_id)
        if session_id is not None:
            _m = _m & (_ev["session_id"] == session_id)
        return ds.selection_from_ids("event", _ev.loc[_m, "event_id"].to_numpy())


@app.cell
def experiment_header():
    """Experiment header rendered from the photometry catalog (read-only)."""
    def _():
        _chans = ", ".join(catalog["photometry"]["channels"])
        return mo.md(f"""
    # {catalog['name']} — ARGUS stack

    > {catalog['research_question']}

    **Animals**: {', '.join(catalog['groups']['all']['animals'])} &nbsp;|&nbsp;
    **Channels**: {_chans} &nbsp;|&nbsp;
    **Default channel**: `{defaults['default_channel']}` → stream `{STREAM_DFF}` &nbsp;|&nbsp;
    **Event**: `{defaults['default_event']}` (canonical `{EVENT_TYPE}`) &nbsp;|&nbsp;
    **Window**: `{PETH_WINDOW}` s, baseline `{BASELINE_WINDOW}` s

    *Phase 9.5 S8 (gap G6): matching-pennies fiber photometry analyzed
    end-to-end **through ARGUS** — `Dataset.snippets` → `aggregate_trace` /
    `summarize_epochs` → `plot_group_snippets`, QC via `Dataset.quality_report`,
    split-by-WSLS via the typed `entity_relations` cross-modal join. No
    `photometry_analysis` direct load; no `trial_number` merge.*
    """)

    _()
    return


@app.cell
def setup_grids():
    """Register the canonical photometry grids (idempotent, one-time setup).

    `register_default_grids` writes `analysis_grids.parquet` through an
    `AnalysisRun` (hard rule #5; content-hashed, so re-running replaces rows in
    place). Downstream cells depend on `grids_ready` so marimo runs this first.
    """
    def _():
        _ids = register_default_grids(ds)
        _out = mo.md(
            f"**Photometry grids registered** (idempotent): "
            f"{', '.join(f'`{g}`' for g in _ids)}"
        )
        return _out, tuple(_ids)

    _out, grids_ready = _()
    _out
    return (grids_ready,)


@app.cell
def quality_check():
    """Per-session QC through `Dataset.quality_report` (S6).

    Always the first analysis step on photometry sessions: surfaces SNR /
    bleaching / saturation (frozen `photometry_analysis.quality` math) plus the
    canonical alignment residual + status, with a warning when the max residual
    exceeds the 50 ms threshold.
    """
    def _():
        _sessions = sorted(
            ds.table("streams")
            .loc[lambda d: d["modality"] == "photometry", "session_id"]
            .unique()
        )
        _rows = []
        _warns = []
        for _sid in _sessions:
            _rep = ds.quality_report(_sid)
            _aq = _rep["alignment_quality"]
            _rows.append(
                f"| `{_sid}` | {_aq['quality']} | {_aq['rms_residual_error_ms']:.1f} | "
                f"{_aq['max_residual_error_ms']:.1f} | {_aq['status']} | "
                f"{len(_rep['warnings'])} |"
            )
            _warns.extend(f"- `{_sid}`: {_w}" for _w in _rep["warnings"])
        _warn_md = "\n".join(_warns) if _warns else "_None._"
        return mo.md(f"""
    ## Signal & alignment quality

    Via `ds.quality_report(session_id)` → frozen `photometry_analysis.quality`
    (math unchanged), alignment block from canonical `session_alignment`.

    | Session | Alignment | rms (ms) | max (ms) | Status | # warnings |
    |---|---|---|---|---|---|
    {chr(10).join(_rows)}

    **Warnings**

    {_warn_md}
    """)

    _()
    return


@app.cell
def peth_tone_aligned(grids_ready):
    """Tone-aligned PETH for the demo animal via `plot_group_snippets` (S5/S4).

    `ds.snippets` (canonical extraction) → baseline pre-step → `plot_group_snippets`
    (reduces via `aggregate_trace` → frozen `group_mean`, mean ± SEM across the
    animal's sessions). Same animal/stream/event/grid as the frozen B3 baseline.
    """
    def _():
        _sel = cue_selection(animal_id=DEMO_ANIMAL)
        _batch = baseline_normalize(
            ds.snippets(
                _sel, streams=[STREAM_DFF], grid=GRID_ID,
                alignment_policy="allow_provisional",
            )
        )
        _fig = plot_group_snippets(
            _batch, by="session",
            title=f"Tone-aligned PETH — {DEMO_ANIMAL} ({STREAM_DFF})",
            ylabel=f"{defaults['default_channel']} dF/F (mean ± SEM)",
        )
        return mo.vstack([
            mo.md(f"""
    ## Tone-aligned PETH ({DEMO_ANIMAL})

    **What this shows:** mean ± SEM of the conditioned `{STREAM_DFF}` signal in a
    `{PETH_WINDOW}` s window around tone onset, baseline-normalized over
    `{BASELINE_WINDOW}` s, averaged trial → session.

    **Why it matters:** the canonical reward/cue-aligned dopamine/calcium
    response; the SEM band is across the animal's sessions.

    **How to read it:** dashed line = tone onset (t=0); shaded band = SEM.
    """),
            _fig,
        ])

    _()
    return


@app.cell
def epoch_summary_metrics(grids_ready):
    """Per-trial epoch metrics via `summarize_epochs` (S4b).

    The scalar counterpart to the PETH: peak amplitude / latency / mean / AUC
    per trial (frozen `photometry_analysis.epochs.epoch_summary`), keyed by the
    canonical `entity_id`. Feed these into `ds.aggregate` for animal-level rollups.
    """
    def _():
        _sel = cue_selection(animal_id=DEMO_ANIMAL)
        _batch = baseline_normalize(
            ds.snippets(
                _sel, streams=[STREAM_DFF], grid=GRID_ID,
                alignment_policy="allow_provisional",
            )
        )
        _summ = summarize_epochs(_batch)
        _metrics = ["peak_amplitude", "peak_latency", "mean_in_window", "auc"]
        _desc = _summ[_metrics].describe().loc[["mean", "std", "min", "max"]]
        return mo.vstack([
            mo.md(f"""
    ## Per-trial epoch metrics ({DEMO_ANIMAL}, n={len(_summ)} trials)

    Via `summarize_epochs(batch)` → frozen `epoch_summary`. One row per trial;
    summary of the four metric columns below.
    """),
            mo.md(_desc.to_markdown(floatfmt=".4f")),
        ])

    _()
    return


@app.cell
def peth_by_win_stay(grids_ready):
    """Split the PETH by behaviour (win-stay vs lose-shift) through ARGUS (S7).

    The behavioral label comes from `ds.event_trial_features` — each cue event
    is mapped to its parent trial via the typed `entity_relations` `child_of`
    join (NOT a `trial_number` merge, hard rule #3), then `win_stay` is read from
    the trials view. Each group is reduced with `aggregate_trace` and drawn as
    mean ± SEM.
    """
    def _():
        _sel = cue_selection(animal_id=DEMO_ANIMAL)
        _feats = ds.event_trial_features(_sel, ["win_stay"])
        _ws = dict(zip(_feats["event_id"], _feats["win_stay"]))

        fig, _ax = plt.subplots(figsize=(7, 4))
        _palette = {"win-stay": "#0072B2", "lose-shift": "#D55E00"}
        _counts = {}
        for _label, _want in [("win-stay", True), ("lose-shift", False)]:
            _ids = np.array([e for e in _sel.ids if _ws.get(e) == _want])
            _counts[_label] = int(len(_ids))
            if len(_ids) == 0:
                continue
            _b = baseline_normalize(
                ds.snippets(
                    ds.selection_from_ids("event", _ids),
                    streams=[STREAM_DFF], grid=GRID_ID,
                    alignment_policy="allow_provisional",
                )
            )
            _tr = ds.aggregate_trace(_b, by="session")
            _t = _tr.data["time_s"].to_numpy()
            _m = _tr.data["mean"].to_numpy()
            _s = _tr.data["sem"].to_numpy()
            _ax.plot(_t, _m, color=_palette[_label], label=f"{_label} (n={len(_ids)})")
            _ax.fill_between(_t, _m - _s, _m + _s, color=_palette[_label], alpha=0.25, linewidth=0)
        _ax.axvline(0.0, color="0.4", linestyle="--", linewidth=1)
        _ax.set_xlabel("time (s)")
        _ax.set_ylabel(f"{defaults['default_channel']} dF/F (mean ± SEM)")
        _ax.set_title(f"PETH by win-stay — {DEMO_ANIMAL} ({STREAM_DFF})")
        _ax.legend(loc="best")
        _ax.grid(True, alpha=0.3)
        fig.tight_layout()

        return mo.vstack([
            mo.md(f"""
    ## PETH split by win-stay ({DEMO_ANIMAL})

    **What this shows:** tone-aligned `{STREAM_DFF}` for win-stay
    (n={_counts.get('win-stay', 0)}) vs lose-shift (n={_counts.get('lose-shift', 0)})
    trials. The behavioral label is attached **by typed ID** through
    `ds.event_trial_features` (event → parent trial via `entity_relations`), not
    a `trial_number` merge.

    **Why it matters:** differential cue/reward responses by behavioral strategy.

    **How to read it:** dashed line = tone onset; shaded band = SEM across sessions.
    """),
            fig,
        ])

    _()
    return


@app.cell
def provenance_run(grids_ready):
    """Record this PETH analysis as a durable `AnalysisRun` (Phase 6 provenance).

    `begin_run` captures git commit + dirty flag + environment at run time
    (hard rule #6); `finish` writes the `analysis_runs` row. This makes the
    photometry analysis above reproducible/traceable — the "with provenance"
    half of the Horizon-1 bar.
    """
    def _():
        _run = ds.begin_run(
            "photometry_mp_pilot_peth_argus",
            parameters={
                "animal_id": DEMO_ANIMAL,
                "stream": STREAM_DFF,
                "event_type": EVENT_TYPE,
                "grid_id": GRID_ID,
                "window_s": list(PETH_WINDOW),
                "baseline_s": list(BASELINE_WINDOW),
                "reducer": "group_mean",
            },
        )
        _run.finish(notes="Tone-aligned green_dff PETH for P7763 via the ARGUS photometry surface.")
        return mo.md(f"""
    ## Provenance

    Recorded as `AnalysisRun` **`{_run.run_id}`** (parameters: animal, stream,
    event, grid, window, baseline). `begin_run` captured the git commit, working
    tree status, and environment at run time; `finish` wrote the `analysis_runs`
    row. The analysis above is now traceable to code + parameters + inputs.
    """)

    _()
    return


if __name__ == "__main__":
    app.run()
