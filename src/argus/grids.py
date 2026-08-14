"""Named analysis grids — reusable, versioned target time axes.

A *grid* is a named target time axis (or bin scheme) that snippet/segment
loaders project streams onto. Naming the axis once — in a registered,
content-hashed record — is what lets ``ds.snippets(..., grid='reward_…')``
return a fixed shape for every entity and carry the axis identity in
provenance, instead of every notebook cell re-deriving an ad-hoc window.

SPEC:
- ``GridSpec`` dataclass: ``ANALYSIS_OPERATIONS_v0.35.md`` §"GridSpec" lines 664-680.
- ``analysis_grids.parquet`` table: ``DATA_ARCHITECTURE_v0.35.md`` §"analysis_grids.parquet" lines 1091-1104.
- ``grid()`` / ``register_grid()`` on ``Dataset``: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` lines 534, 536.

Phase-8 scope (ADR-035):

- Only ``grid_type='sampled_time_axis'`` is *constructed*. ``bin_edges``
  (spikes/LFP) and ``normalized_interval`` (ragged segments) are admitted by
  the schema vocabulary but their axis construction is deferred (DEFERRED.md
  #23) — there is no spikes/LFP/segments consumer yet.
- The sampled time axis pins to the **``photometry_analysis.epochs.extract_epochs``
  convention** (``n_pre = round(|t0|·fs)``, ``n_post = round(t1·fs)``,
  ``axis = arange(-n_pre, n_post)/fs`` — exclusive end), NOT the round-5 ad-hoc
  ``_ad_hoc_window_v1`` snippets path (inclusive end, ``+1``). The named grid
  must be the parity-correct axis the Phase-9 gate reproduces. See ADR-035.
- The three default grids register at the lab's **native 100 Hz**, not the
  spec-example 50 Hz (ADR-035): a 50 Hz grid would require a downsampling
  projection and break B3/B4 parity.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Optional

import numpy as np
import pandas as pd

from argus.tables import read_table

if TYPE_CHECKING:
    from argus.dataset import Dataset

__all__ = [
    "GridSpec",
    "make_sampled_grid",
    "make_grid_id",
    "DEFAULT_GRIDS",
    "register_default_grids",
]


@dataclass(frozen=True)
class GridSpec:
    """Reusable target time or bin grid.

    SPEC: ``ANALYSIS_OPERATIONS_v0.35.md`` §"GridSpec" lines 664-680 (exact
    field set). ``time_axis_hash`` and ``approved`` are NOT dataclass fields —
    they live on the ``analysis_grids.parquet`` row (the hash stands in for the
    materialized ``time_axis_s``; ``approved`` is a table-level flag set at
    registration).

    Notes
    -----
    Following the spec, this is ``frozen=True`` with the default ``__eq__``.
    Because ``time_axis_s``/``edges_s`` are NumPy arrays, comparing two
    ``GridSpec`` instances with ``==`` (or hashing one) is unsupported —
    compare fields individually. This mirrors :class:`argus.loaders.SnippetBatch`.
    """

    grid_id: str
    grid_type: str  # sampled_time_axis, bin_edges, normalized_interval
    anchor_role: str | None
    window: tuple[float, float] | None
    sample_rate_hz: float | None
    bin_width_s: float | None
    n_samples: int | None
    time_axis_s: np.ndarray | None = None
    edges_s: np.ndarray | None = None


# ---------------------------------------------------------------------------
# Sampled-time-axis construction (extract_epochs convention — ADR-035)
# ---------------------------------------------------------------------------


def _sampled_time_axis(window: tuple[float, float], sample_rate_hz: float) -> np.ndarray:
    """Deterministic window-relative time axis for a sampled grid.

    Matches ``photometry_analysis.epochs.extract_epochs`` (epochs.py lines
    87-92): ``n_pre = round(|t0|·fs)``, ``n_post = round(t1·fs)``,
    ``axis = arange(-n_pre, n_post)/fs``. The end is **exclusive**, so a
    ``(-5, 10)`` window at 100 Hz yields 1500 samples (not 1501). This is the
    Matlab-validated convention behind the B3 baseline (ADR-035).

    The window must straddle the anchor (``t0 <= 0 <= t1``); that is the
    domain ``extract_epochs`` is valid over (it splits the window at the
    anchor via ``n_pre``/``n_post``).
    """
    t0, t1 = float(window[0]), float(window[1])
    if not (t0 <= 0.0 <= t1):
        raise ValueError(
            f"Sampled-grid window must straddle the anchor (t0 <= 0 <= t1); "
            f"got window=({t0}, {t1}). This matches the extract_epochs "
            f"convention (ADR-035)."
        )
    if sample_rate_hz <= 0:
        raise ValueError(f"sample_rate_hz must be > 0; got {sample_rate_hz!r}.")
    n_pre = int(round(abs(t0) * sample_rate_hz))
    n_post = int(round(t1 * sample_rate_hz))
    return (np.arange(-n_pre, n_post) / float(sample_rate_hz)).astype(np.float64)


def _sampled_axis_hash(time_axis_s: np.ndarray) -> str:
    """SHA256 of the float64 axis bytes — the grid's deterministic identity."""
    arr = np.ascontiguousarray(time_axis_s, dtype=np.float64)
    return hashlib.sha256(arr.tobytes()).hexdigest()


def make_sampled_grid(
    grid_id: str,
    *,
    anchor_role: str | None,
    window: tuple[float, float],
    sample_rate_hz: float,
) -> GridSpec:
    """Construct a fully-materialized ``sampled_time_axis`` :class:`GridSpec`.

    Derives ``n_samples`` and ``time_axis_s`` from ``(window, sample_rate_hz)``
    so the three fields cannot disagree. This is the safe constructor that
    absorbs the value the ``TimeGrid`` subclass would have added (DEFERRED.md
    #24) without forking the canonical ``GridSpec`` type.
    """
    axis = _sampled_time_axis(window, sample_rate_hz)
    return GridSpec(
        grid_id=grid_id,
        grid_type="sampled_time_axis",
        anchor_role=anchor_role,
        window=(float(window[0]), float(window[1])),
        sample_rate_hz=float(sample_rate_hz),
        bin_width_s=None,
        n_samples=int(len(axis)),
        time_axis_s=axis,
        edges_s=None,
    )


# ---------------------------------------------------------------------------
# Persistence (analysis_grids.parquet)
# ---------------------------------------------------------------------------


def _append_dedup(path: Path, new_df: pd.DataFrame, pk: str) -> pd.DataFrame:
    """Append-or-replace rows by primary key (mirrors ingest/streams.py).

    A re-registered ``grid_id`` replaces its prior row rather than
    duplicating it. Grids are content-hashed, so a re-register with the same
    parameters is a no-op in value.
    """
    if not path.is_file():
        return new_df
    existing = pd.read_parquet(path)
    if new_df.empty:
        return existing
    if existing.empty:
        return new_df
    mask = existing[pk].isin(set(new_df[pk]))
    kept = existing[~mask]
    return pd.concat([kept, new_df], ignore_index=True)


def _grid_row(spec: GridSpec) -> dict:
    """Flatten a sampled :class:`GridSpec` into an ``analysis_grids`` row.

    Derives + validates ``n_samples`` and ``time_axis_hash`` from
    ``(window, sample_rate_hz)``; raises if a caller-supplied ``n_samples`` or
    ``time_axis_s`` is inconsistent with the derived axis (the safety check
    that keeps a hand-built ``GridSpec`` from registering a lying axis).
    """
    if spec.grid_type != "sampled_time_axis":
        raise NotImplementedError(
            f"register_grid(...) builds grid_type='sampled_time_axis' only; "
            f"got {spec.grid_type!r}. bin_edges / normalized_interval "
            f"construction is deferred (docs/dev/ARGUS_v0.35_DEFERRED.md #23) — no "
            f"spikes/LFP/segments consumer exists yet."
        )
    if spec.window is None or spec.sample_rate_hz is None:
        raise ValueError(
            "A sampled_time_axis grid requires both `window` and "
            "`sample_rate_hz`."
        )
    axis = _sampled_time_axis(spec.window, spec.sample_rate_hz)
    n_samples = int(len(axis))
    axis_hash = _sampled_axis_hash(axis)

    if spec.n_samples is not None and int(spec.n_samples) != n_samples:
        raise ValueError(
            f"GridSpec.n_samples={spec.n_samples} disagrees with the axis "
            f"derived from window={spec.window} @ {spec.sample_rate_hz} Hz "
            f"(={n_samples}). Build grids via make_sampled_grid(...) to avoid "
            f"this."
        )
    if spec.time_axis_s is not None and not np.array_equal(
        np.asarray(spec.time_axis_s, dtype=np.float64), axis
    ):
        raise ValueError(
            f"GridSpec.time_axis_s for {spec.grid_id!r} does not match the "
            f"axis derived from its window/rate. Build grids via "
            f"make_sampled_grid(...)."
        )

    return {
        "grid_id": spec.grid_id,
        "grid_type": "sampled_time_axis",
        "anchor_role": spec.anchor_role,
        "window_start_s": float(spec.window[0]),
        "window_end_s": float(spec.window[1]),
        "sample_rate_hz": float(spec.sample_rate_hz),
        "bin_width_s": None,
        "n_samples": n_samples,
        "time_axis_hash": axis_hash,
        "approved": True,
    }


def _register_grid_impl(ds: "Dataset", spec: GridSpec, *, run_id: str) -> str:
    """Append one grid row to ``analysis_grids.parquet``; return its ``grid_id``.

    SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` line 536
    (``register_grid(self, spec, *, run_id) -> str``).

    ``run_id`` is required by the spec signature: registration must happen
    inside an :class:`~argus.runs.AnalysisRunHandle` (hard rule #5). The grid
    row itself carries no ``run_id`` column (the canonical
    ``analysis_grids.parquet`` schema has none); the run→grid linkage lives in
    that run's ``analysis_runs.parameters``. ``approved`` is ``True`` for every
    registered grid — provisional/draft grids await the DraftRun lifecycle
    (Horizon 3).
    """
    if not run_id:
        raise ValueError(
            "register_grid(...) requires a non-empty run_id; open an "
            "AnalysisRun with ds.begin_run(...) first (hard rule #5)."
        )
    row = _grid_row(spec)
    new_df = pd.DataFrame([row]).astype(
        {
            "window_start_s": "float64",
            "window_end_s": "float64",
            "sample_rate_hz": "float64",
            "bin_width_s": "float64",
            "n_samples": "Int64",
            "approved": "bool",
        }
    )
    path = ds.tables_dir / "analysis_grids.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    merged = _append_dedup(path, new_df, pk="grid_id")
    merged.to_parquet(path, index=False)
    return spec.grid_id


def _grid_impl(ds: "Dataset", grid_id: str) -> GridSpec:
    """Read a registered grid back into a fully-materialized :class:`GridSpec`.

    SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` line 534
    (``grid(self, grid_id) -> GridSpec``).

    Recomputes the time axis from the stored window/rate and verifies it
    against the stored ``time_axis_hash`` — an integrity check that catches a
    corrupted or hand-edited ``analysis_grids.parquet``.
    """
    path = ds.tables_dir / "analysis_grids.parquet"
    if not path.is_file():
        raise ValueError(
            f"No registered grid {grid_id!r}: analysis_grids.parquet does not "
            f"exist under {ds.tables_dir}. Register grids first "
            f"(argus.grids.register_default_grids(ds))."
        )
    df = read_table(ds.root, "analysis_grids")
    match = df[df["grid_id"] == grid_id]
    if len(match) == 0:
        raise ValueError(
            f"No registered grid with grid_id={grid_id!r}. "
            f"Registered grids: {sorted(df['grid_id'].tolist())}."
        )
    row = match.iloc[0]

    grid_type = str(row["grid_type"])
    if grid_type != "sampled_time_axis":
        raise NotImplementedError(
            f"grid({grid_id!r}) has grid_type={grid_type!r}; only "
            f"sampled_time_axis is materialized in Phase 8 "
            f"(docs/dev/ARGUS_v0.35_DEFERRED.md #23)."
        )

    window = (float(row["window_start_s"]), float(row["window_end_s"]))
    sample_rate_hz = float(row["sample_rate_hz"])
    axis = _sampled_time_axis(window, sample_rate_hz)

    stored_hash = row["time_axis_hash"]
    if stored_hash is not None and not pd.isna(stored_hash):
        recomputed = _sampled_axis_hash(axis)
        if recomputed != str(stored_hash):
            raise ValueError(
                f"Grid {grid_id!r} integrity check failed: stored "
                f"time_axis_hash {str(stored_hash)[:12]}… does not match the "
                f"axis recomputed from its window/rate ({recomputed[:12]}…). "
                f"analysis_grids.parquet may be corrupted."
            )

    anchor_role = row["anchor_role"]
    anchor_role = None if anchor_role is None or pd.isna(anchor_role) else str(anchor_role)

    return GridSpec(
        grid_id=grid_id,
        grid_type="sampled_time_axis",
        anchor_role=anchor_role,
        window=window,
        sample_rate_hz=sample_rate_hz,
        bin_width_s=None,
        n_samples=int(row["n_samples"]),
        time_axis_s=axis,
        edges_s=None,
    )


# ---------------------------------------------------------------------------
# Default lab grids (ADR-035: native 100 Hz, peth window [-5, 10])
# ---------------------------------------------------------------------------

_DEFAULT_WINDOW: tuple[float, float] = (-5.0, 10.0)
_DEFAULT_RATE_HZ: float = 100.0
_GRID_ROLES: tuple[str, ...] = ("tone", "reward", "cue")


def _fmt_num(x: float) -> str:
    """Compact, id-safe number: 100.0 -> '100', -5.0 -> '-5', 120.5 -> '120p5'."""
    return f"{float(x):g}".replace(".", "p")


def make_grid_id(
    anchor_role: str,
    sample_rate_hz: float,
    window: tuple[float, float] = _DEFAULT_WINDOW,
) -> str:
    """Deterministic grid id encoding role, rate, and (when non-default) window.

    The lab-default ``[-5, 10]`` s window yields the legacy ids
    (``tone_photometry_100hz_v1`` …), so existing grids and the B3/B4 baselines
    are unchanged. A different rate or window yields a DISTINCT id, so a
    catalog-derived grid registered into the shared ``analysis_grids.parquet``
    can never clobber the default 100 Hz grids.
    """
    rate = _fmt_num(sample_rate_hz)
    if tuple(float(w) for w in window) == _DEFAULT_WINDOW:
        return f"{anchor_role}_photometry_{rate}hz_v1"
    w = f"{_fmt_num(window[0])}_{_fmt_num(window[1])}"
    return f"{anchor_role}_photometry_{rate}hz_w{w}_v1"


def _build_grids(
    window: tuple[float, float], sample_rate_hz: float
) -> list[GridSpec]:
    """The three lab grids (tone / reward / cue) at a given window + sample rate."""
    return [
        make_sampled_grid(
            make_grid_id(role, sample_rate_hz, window),
            anchor_role=role,
            window=window,
            sample_rate_hz=sample_rate_hz,
        )
        for role in _GRID_ROLES
    ]


# The default lab grids: native 100 Hz, [-5, 10] s (ADR-035 — B3/B4 parity).
DEFAULT_GRIDS: list[GridSpec] = _build_grids(_DEFAULT_WINDOW, _DEFAULT_RATE_HZ)


def register_default_grids(
    ds: "Dataset",
    *,
    sample_rate_hz: float = _DEFAULT_RATE_HZ,
    window: tuple[float, float] = _DEFAULT_WINDOW,
) -> list[str]:
    """Register the three lab photometry grids (tone / reward / cue) under one ``AnalysisRun``.

    Idempotent: re-running replaces the rows in place (content-hashed, so values
    are unchanged). Returns the registered ``grid_id`` list.

    Defaults are the lab-standard native 100 Hz, ``[-5, 10]`` s grids — see
    ADR-035 for why 100 Hz (B3/B4 parity) rather than the spec-example 50 Hz; the
    default call is byte-for-byte the legacy behavior (same ids, same axes). To
    onboard a photometry experiment recorded at a **different native rate**, or
    analyzed over a **different window**, pass ``sample_rate_hz`` / ``window``:
    read the rate from the stream store (``ds.table('streams')['sample_rate_hz']``)
    and the window from the catalog ``peth_window``, then use the matching id from
    :func:`make_grid_id`. The grid rate MUST equal the stream's native rate or
    ``ds.snippets`` raises :class:`~argus.errors.ProjectionRequiredError`
    (resampling is deferred, DEFERRED #—).
    """
    grids = _build_grids(window, sample_rate_hz)
    handle = ds.begin_run(
        "register_default_grids_v1",
        parameters={
            "grid_ids": [g.grid_id for g in grids],
            "sample_rate_hz": float(sample_rate_hz),
            "window_s": [float(window[0]), float(window[1])],
            "convention": "extract_epochs",
            "adr": "ADR-035",
        },
    )
    try:
        grid_ids = [
            _register_grid_impl(ds, g, run_id=handle.run_id) for g in grids
        ]
    finally:
        handle.finish(
            notes=f"register 3 lab photometry grids @{_fmt_num(sample_rate_hz)}Hz "
            f"window {tuple(float(w) for w in window)} (ADR-035)"
        )
    return grid_ids
