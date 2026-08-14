"""Clock sources + session alignment + clock transforms ingest (Phase 8).

# SPEC: DATA_ARCHITECTURE_v0.35.md §"clock_sources.parquet" lines 290-299
# SPEC: DATA_ARCHITECTURE_v0.35.md §"session_alignment.parquet" lines 301-321
# SPEC: DATA_ARCHITECTURE_v0.35.md §"clock_transforms.parquet" lines 1071-1085
# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"AnalysisRunHandle" lines 218-230
# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 138 (begin_run signature)
# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 565 (loader-side enforcement)

For each photometry session in a catalog, wraps existing
``photometry_analysis`` loaders to compute per-session clock alignment and
appends rows to ``<root>/tables/clock_sources.parquet``,
``<root>/tables/session_alignment.parquet``, and — when a ``Dataset`` is
passed via ``ds=`` — ``<root>/tables/clock_transforms.parquet``.

Hard rule #1 compliance: this module *wraps* the validated math in
``photometry_analysis.io.doric.load_doric``,
``photometry_analysis.io.alignment.detect_trial_events``, and
``photometry_analysis.io.alignment.compute_time_mapping``. It does not
reimplement clock-mapping math.

Rule #5 compliance: when ``ds`` is provided, every ``clock_transforms``
row with ``status='provisional'`` (i.e. carrying derived math output)
is produced by a ``compute_clock_transform_v1`` ``AnalysisRun``;
``source_run_id`` is non-NULL and resolves to a row in
``analysis_runs.parquet``. ``status='failed'`` rows are tombstones with
``source_run_id=NULL`` and ``parameters_json='{"fit_form":"n/a"}'`` —
they record an attempt without persisting a derived value, so no
``AnalysisRun`` is opened.

Subtract-pass (Phase 8 mid-cut, 2026-05-28):

- One transform row per session (photometry → task). Multi-source clock
  merging (3+ clocks per session) is ``DEFERRED #18``.
- No handle-side ``write_clock_transforms`` API; the ingest writes the
  row directly with ``source_run_id=handle.run_id`` (``DEFERRED #19``).
- Behavioral-only catalogs (no ``photometry:`` section) get zero rows.
- ``status='provisional'`` for successful auto-computed alignments;
  ``status='failed'`` for any loader / fit error (Q1 encoding 2026-05-28).
- When ``ds`` is ``None`` (default), ``clock_transforms.parquet`` is not
  written and no ``AnalysisRunHandle`` is created — byte-identical to
  the 2026-05-28 round-2 behavior.
"""

from __future__ import annotations

import json
import subprocess
import warnings
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Optional

import pandas as pd
import yaml

from argus.ingest._paths import data_relative, data_subpath
from argus.schemas import conform_to_schema
from argus.tables import read_table

if TYPE_CHECKING:
    from argus.dataset import Dataset

__all__ = ["ingest_clock_alignment"]


# Spec-required columns for the two tables (order matches DATA_ARCHITECTURE_v0.35).
# clock_sources is the UNION of the two conflicting canonical definitions
# (early §290-299: clock_name; v0.35-additions §1059-1069: source_file_id,
# nominal_rate_hz). ADR-037 records the union resolution.
_CLOCK_SOURCES_COLS = [
    "clock_id",
    "session_id",
    "clock_name",
    "source_file_id",
    "clock_type",
    "native_units",
    "nominal_rate_hz",
    "notes",
]
_SESSION_ALIGNMENT_COLS = [
    "alignment_id",
    "session_id",
    "reference_clock_id",
    "method",
    "transform_model",
    "scale",
    "offset_s",
    "max_residual_error_ms",
    "rms_residual_error_ms",
    "valid_start_time_s",
    "valid_end_time_s",
    "status",
    "computed_by",
    "approved_by",
    "software_version",
    "created_at",
]
_CLOCK_TRANSFORMS_COLS = [
    "clock_transform_id",
    "session_id",
    "source_clock_id",
    "target_clock_id",
    "method",
    "parameters_json",
    "residual_error_ms",
    "status",
    "source_run_id",
]

# SPEC quote (DATA_ARCHITECTURE_v0.35.md line 1079):
#   method | offset, TTL fit, pulse matching, drift model, piecewise affine
# We pick the literal "TTL fit"; the affine shape lives in parameters_json.fit_form.
_TRANSFORM_METHOD = "TTL fit"
_TRANSFORM_RUN_NAME = "compute_clock_transform_v1"

# Task-clock metadata is hardcoded for matching-pennies / Med-PC sessions.
# Trigger to revisit: first non-Med-PC task enters the system.
_TASK_CLOCK_NAME = "med_pc_task_clock"
_TASK_CLOCK_NATIVE_UNITS = "seconds"


def ingest_clock_alignment(
    catalog_yaml: str | Path,
    root: str | Path,
    project_root: Optional[str | Path] = None,
    *,
    ds: Optional["Dataset"] = None,
) -> dict[str, pd.DataFrame]:
    """Append clock_sources + session_alignment (+ clock_transforms) for a catalog.

    Parameters
    ----------
    catalog_yaml
        Path to the experiment catalog YAML. Must declare a top-level
        ``photometry:`` section (with ``sync.digital_channel`` +
        ``sync.behavioral_event``) and a ``data.source_path`` pointing at
        the raw-file directory for the experiment.
    root
        Canonical tables root. Reads ``<root>/tables/sessions.parquet``,
        ``<root>/tables/raw_files.parquet``, and
        ``<root>/tables/session_source_files.parquet``; writes
        ``<root>/tables/clock_sources.parquet`` and
        ``<root>/tables/session_alignment.parquet``. When *ds* is
        provided, also writes ``<root>/tables/clock_transforms.parquet``
        and appends one row per provisional session to
        ``<root>/tables/analysis_runs.parquet`` via
        :class:`~argus.runs.AnalysisRunHandle`.
    project_root
        Root used to resolve ``original_path`` strings in
        ``raw_files.parquet`` (which are stored relative to the
        project root by :func:`argus.ingest.raw_files.ingest_raw_files`).
        Defaults to ``<catalog_yaml>.parent.parent`` — i.e., the parent
        of the ``catalogs/`` directory, matching the Phase 2 convention.
    ds
        Optional :class:`~argus.dataset.Dataset`. When provided, the
        function writes ``clock_transforms`` rows and opens one
        ``compute_clock_transform_v1`` ``AnalysisRun`` per provisional
        session so ``source_run_id`` resolves into ``analysis_runs.parquet``
        (rule #5). When ``None`` (default), no transform rows are written
        and behavior is byte-identical to the 2026-05-28 round-2 version.

    Returns
    -------
    dict[str, pd.DataFrame]
        Keys: ``clock_sources``, ``session_alignment`` always; plus
        ``clock_transforms`` when ``ds`` is provided.
    """
    yaml_path = Path(catalog_yaml)
    catalog = yaml.safe_load(yaml_path.read_text())
    root = Path(root)
    if project_root is None:
        project_root = yaml_path.parent.parent
    project_root = Path(project_root)

    # Behavioral-only catalogs: no rows.
    if "photometry" not in catalog:
        out = {
            "clock_sources": _empty_clock_sources(),
            "session_alignment": _empty_session_alignment(),
        }
        if ds is not None:
            out["clock_transforms"] = _empty_clock_transforms()
        return out

    sync = catalog["photometry"].get("sync", {})
    digital_channel = sync.get("digital_channel", "DIO02")
    behavioral_event = sync.get("behavioral_event", "tone_on_ts")
    gap_threshold_s = sync.get("gap_threshold_s")

    source_path = catalog["data"]["source_path"]

    raw_files = read_table(root, "raw_files")
    session_source_files = read_table(root, "session_source_files")

    # Scope to this catalog's raw files. Compare in the data-root-relative form
    # so it works regardless of how original_path was stored (ADR-043).
    in_catalog = (
        raw_files["original_path"].fillna("").map(data_relative)
        .str.startswith(data_relative(source_path))
    )
    rf = raw_files[in_catalog]

    doric_files = rf[rf["file_kind"] == "photometry_raw"][
        ["raw_file_id", "original_path"]
    ]
    beh_files = rf[rf["file_kind"] == "photometry_csv"][
        ["raw_file_id", "original_path"]
    ]

    doric_links = session_source_files[["session_id", "raw_file_id"]].merge(
        doric_files, on="raw_file_id"
    )
    beh_links = session_source_files[["session_id", "raw_file_id"]].merge(
        beh_files, on="raw_file_id"
    )

    git_sha = _git_short_sha(project_root)
    software_version = f"argus@{git_sha}" if git_sha else "argus@unknown"
    computed_by = f"argus.ingest.clock_alignment.ingest_clock_alignment@{git_sha}"
    now_iso = datetime.now(timezone.utc).isoformat()

    cs_rows: list[dict] = []
    sa_rows: list[dict] = []
    ct_rows: list[dict] = []

    # Parameters captured into each AnalysisRun. Session_id is added per row.
    base_run_parameters = {
        "digital_channel": digital_channel,
        "behavioral_event": behavioral_event,
        "gap_threshold_s": gap_threshold_s,
        "wraps": "photometry_analysis.io.alignment.compute_time_mapping",
    }

    for session_id in sorted(doric_links["session_id"].unique()):
        doric_row = doric_links[doric_links["session_id"] == session_id].iloc[0]
        doric_rel = doric_row["original_path"]
        doric_raw_file_id = doric_row["raw_file_id"]
        beh_match = beh_links[beh_links["session_id"] == session_id]
        if beh_match.empty:
            warnings.warn(
                f"No behavioral CSV linked to {session_id}; skipping alignment.",
                stacklevel=2,
            )
            continue
        beh_rel = beh_match["original_path"].iloc[0]
        beh_raw_file_id = beh_match["raw_file_id"].iloc[0]

        doric_path = data_subpath(root, doric_rel)
        beh_path = data_subpath(root, beh_rel)

        result = _align_one_session(
            doric_path=doric_path,
            beh_path=beh_path,
            digital_channel=digital_channel,
            behavioral_event=behavioral_event,
            gap_threshold_s=gap_threshold_s,
        )

        cs_rows.extend(
            _build_clock_sources_rows(
                session_id=session_id,
                photo_clock_name=result["photo_clock_name"],
                fs_photo=result["fs_photo"],
                photo_source_file_id=doric_raw_file_id,
                task_source_file_id=beh_raw_file_id,
            )
        )
        sa_rows.append(
            _build_session_alignment_row(
                session_id=session_id,
                scale=result["scale"],
                offset_s=result["offset_session_s"],
                max_residual_error_ms=result["max_residual_error_ms"],
                rms_residual_error_ms=result["rms_residual_error_ms"],
                valid_end_time_s=result["valid_end_time_s"],
                status=result["status"],
                transform_model=result["transform_model"],
                computed_by=computed_by,
                software_version=software_version,
                created_at=now_iso,
            )
        )

        if ds is not None:
            # Rule #5: provisional rows carry derived values (scale, offset);
            # each one must be produced by an AnalysisRun. Failed rows are
            # tombstones with NULL source_run_id (no derived value persisted).
            if result["status"] == "provisional":
                run_params = {**base_run_parameters, "session_id": session_id}
                handle = ds.begin_run(
                    name=_TRANSFORM_RUN_NAME, parameters=run_params
                )
                ct_rows.append(
                    _build_clock_transform_row_provisional(
                        session_id=session_id,
                        scale=result["scale"],
                        offset_s=result["offset_s"],
                        max_residual_error_ms=result["max_residual_error_ms"],
                        source_run_id=handle.run_id,
                    )
                )
                handle.finish(
                    notes=f"clock_transforms write for {session_id}"
                )
            else:
                ct_rows.append(
                    _build_clock_transform_row_failed(session_id=session_id)
                )

    new_cs = (
        pd.DataFrame(cs_rows, columns=_CLOCK_SOURCES_COLS)
        if cs_rows
        else _empty_clock_sources()
    )
    if sa_rows:
        new_sa = pd.DataFrame(sa_rows, columns=_SESSION_ALIGNMENT_COLS).astype(
            {
                "scale": "float64",
                "offset_s": "float64",
                "max_residual_error_ms": "float64",
                "rms_residual_error_ms": "float64",
                "valid_start_time_s": "float64",
                "valid_end_time_s": "float64",
            }
        )
    else:
        new_sa = _empty_session_alignment()

    tables_dir = root / "tables"
    tables_dir.mkdir(parents=True, exist_ok=True)

    cs_path = tables_dir / "clock_sources.parquet"
    sa_path = tables_dir / "session_alignment.parquet"

    cs_full = _append_dedup(cs_path, new_cs, pk="clock_id")
    sa_full = _append_dedup(sa_path, new_sa, pk="alignment_id")

    cs_full = conform_to_schema(cs_full, "clock_sources")
    sa_full = conform_to_schema(sa_full, "session_alignment")
    cs_full.to_parquet(cs_path, index=False)
    sa_full.to_parquet(sa_path, index=False)

    out = {"clock_sources": new_cs, "session_alignment": new_sa}

    if ds is not None:
        if ct_rows:
            new_ct = pd.DataFrame(ct_rows, columns=_CLOCK_TRANSFORMS_COLS).astype(
                {"residual_error_ms": "float64"}
            )
        else:
            new_ct = _empty_clock_transforms()
        ct_path = tables_dir / "clock_transforms.parquet"
        ct_full = _append_dedup(ct_path, new_ct, pk="clock_transform_id")
        ct_full = conform_to_schema(ct_full, "clock_transforms")
        ct_full.to_parquet(ct_path, index=False)
        out["clock_transforms"] = new_ct

    return out


# ---------------------------------------------------------------------------
# Internals
# ---------------------------------------------------------------------------


def _align_one_session(
    *,
    doric_path: Path,
    beh_path: Path,
    digital_channel: str,
    behavioral_event: str,
    gap_threshold_s: Optional[float],
) -> dict:
    """Compute alignment for one session by wrapping photometry_analysis loaders.

    Returns a dict with the fields needed to build clock_sources +
    session_alignment rows. On any failure (missing TTL edges,
    trial-count mismatch, missing behavioral column), returns a
    ``status='failed'`` result with NULL residuals and ``offset_s=0.0``.
    """
    # Import lazily so unit tests can monkeypatch without importing
    # the full photometry_analysis stack at collection time.
    from photometry_analysis.io.alignment import (
        compute_time_mapping,
        detect_trial_events,
    )
    from photometry_analysis.io.behavioral import load_behavioral
    from photometry_analysis.io.doric import load_doric

    # The catalog declares the trial-sync channel by hardware DIO name
    # (e.g. "DIO02"). load_doric maps (group, dataset) pairs to friendlier
    # column names via its digital_map; we override that map so the channel
    # we want is reachable by a known column name regardless of the
    # default-map's naming convention.
    custom_digital_map = {"trial_sync": ("DigitalIO", digital_channel)}

    try:
        doric = load_doric(doric_path, digital_map=custom_digital_map)
    except (FileNotFoundError, KeyError) as exc:
        warnings.warn(
            f"load_doric failed for {doric_path.name}: {exc}",
            stacklevel=2,
        )
        return _failed_alignment_result(photo_clock_name="unknown", fs_photo=0.0)

    fs_photo = float(doric["metadata"]["fs"])
    photo_clock_name = _doric_clock_name(doric_path, doric["metadata"])

    digital = doric["digital"]
    if "trial_sync" not in digital.columns:
        warnings.warn(
            f"Digital channel {digital_channel!r} missing from {doric_path.name}; "
            "writing failed alignment row.",
            stacklevel=2,
        )
        return _failed_alignment_result(photo_clock_name=photo_clock_name, fs_photo=fs_photo)

    fs_digital = float(doric["metadata"].get("fs_digital", fs_photo))

    # Match the validated extraction pipeline's min_edges rule
    # (photometry_analysis.io.extract:98-99): a high-rate digital channel
    # (>=1 kHz, e.g. the 10 kHz medium-hallway sessions) needs min_edges=2 to
    # reject spurious single-pulse bursts; 100 Hz channels use min_edges=1.
    # Without this, the 10 kHz session detects a spurious extra trial event,
    # mis-pairs the TTL fit, and stores a wrong scale (~0.9956 vs ~1.00061).
    min_edges = 2 if fs_digital >= 1000 else 1

    try:
        phot_times = detect_trial_events(
            digital_signal=digital["trial_sync"].to_numpy(),
            time_vector=digital["time_s"].to_numpy(),
            fs=fs_digital,
            gap_threshold=gap_threshold_s,
            min_edges=min_edges,
        )
    except ValueError as exc:
        warnings.warn(
            f"detect_trial_events failed for {doric_path.name}: {exc}",
            stacklevel=2,
        )
        return _failed_alignment_result(photo_clock_name=photo_clock_name, fs_photo=fs_photo)

    try:
        beh = load_behavioral(beh_path)
    except (FileNotFoundError, ValueError) as exc:
        warnings.warn(
            f"load_behavioral failed for {beh_path.name}: {exc}",
            stacklevel=2,
        )
        return _failed_alignment_result(photo_clock_name=photo_clock_name, fs_photo=fs_photo)

    if behavioral_event not in beh.columns:
        warnings.warn(
            f"Behavioral event column {behavioral_event!r} missing from "
            f"{beh_path.name}; writing failed alignment row.",
            stacklevel=2,
        )
        return _failed_alignment_result(photo_clock_name=photo_clock_name, fs_photo=fs_photo)

    beh_times_ms = beh[behavioral_event].dropna().to_numpy()

    try:
        mapping = compute_time_mapping(phot_times, beh_times_ms)
    except ValueError as exc:
        warnings.warn(
            f"compute_time_mapping failed for {doric_path.name}: {exc}",
            stacklevel=2,
        )
        return _failed_alignment_result(photo_clock_name=photo_clock_name, fs_photo=fs_photo)

    valid_end_time_s = (
        float(beh_times_ms[-1]) / 1000.0 if len(beh_times_ms) else None
    )

    # Re-parameterize the raw-beh offset into the canonical session clock so
    # downstream loaders need only (scale, offset_session_s) — ADR-039. The
    # fit is `phot_s = scale * beh_s + offset_raw` on raw `tone_on_ts/1000`
    # (alignment.py:101); events' `time_s` origin is `trial_start_ts[0]`
    # (annotations.py:135), so `beh_s = session_time_s + t0_beh_s` and
    # `phot_s = scale*session_time_s + (scale*t0_beh_s + offset_raw)`.
    # `offset_s` is kept raw for the clock_transforms `fit_form`;
    # `offset_session_s` is the session-parameterized value session_alignment
    # stores.
    scale = float(mapping["scale"])
    offset_raw = float(mapping["offset"])
    if "trial_start_ts" in beh.columns and len(beh["trial_start_ts"]):
        t0_beh_s = float(beh["trial_start_ts"].iloc[0]) / 1000.0
    else:
        warnings.warn(
            f"{beh_path.name}: no trial_start_ts column; session_alignment "
            "offset cannot be re-parameterized to session time (ADR-039). "
            "Falling back to t0_beh_s=0.",
            stacklevel=2,
        )
        t0_beh_s = 0.0

    return {
        "photo_clock_name": photo_clock_name,
        "fs_photo": fs_photo,
        "scale": scale,
        "offset_s": offset_raw,
        "offset_session_s": scale * t0_beh_s + offset_raw,
        "max_residual_error_ms": float(mapping["max_residual_ms"]),
        "rms_residual_error_ms": float(mapping["residual_ms"]),
        "valid_end_time_s": valid_end_time_s,
        "status": "provisional",
        "transform_model": "affine drift",
    }


def _failed_alignment_result(*, photo_clock_name: str, fs_photo: float) -> dict:
    return {
        "photo_clock_name": photo_clock_name,
        "fs_photo": fs_photo,
        "scale": float("nan"),
        "offset_s": 0.0,
        "offset_session_s": 0.0,
        "max_residual_error_ms": None,
        "rms_residual_error_ms": None,
        "valid_end_time_s": None,
        "status": "failed",
        "transform_model": "unknown",
    }


def _doric_clock_name(doric_path: Path, metadata: dict) -> str:
    """Best-effort hardware clock name for the photometry source."""
    system = metadata.get("source_system") or "doric_nc500"
    return f"{system}_{doric_path.stem}"


def _build_clock_sources_rows(
    *,
    session_id: str,
    photo_clock_name: str,
    fs_photo: float,
    photo_source_file_id: Optional[str] = None,
    task_source_file_id: Optional[str] = None,
) -> list[dict]:
    # ``source_file_id`` + ``nominal_rate_hz`` are the v0.35-additions columns
    # (DATA_ARCHITECTURE §1059-1069) added by ADR-037. The task clock's source
    # file is the behavioral CSV whose timestamps define the Med-PC task clock;
    # the photometry clock's source is the Doric file. ``nominal_rate_hz`` is
    # the photometry sampling rate (the task clock is event-timestamped → None).
    return [
        {
            "clock_id": f"{session_id}__C_task",
            "session_id": session_id,
            "clock_name": _TASK_CLOCK_NAME,
            "source_file_id": task_source_file_id,
            "clock_type": "task",
            "native_units": _TASK_CLOCK_NATIVE_UNITS,
            "nominal_rate_hz": None,
            "notes": None,
        },
        {
            "clock_id": f"{session_id}__C_photo",
            "session_id": session_id,
            "clock_name": photo_clock_name,
            "source_file_id": photo_source_file_id,
            "clock_type": "photometry",
            "native_units": "samples",
            "nominal_rate_hz": float(fs_photo) if fs_photo else None,
            "notes": f"fs={fs_photo:.1f} Hz" if fs_photo else None,
        },
    ]


def _build_session_alignment_row(
    *,
    session_id: str,
    scale: float,
    offset_s: float,
    max_residual_error_ms: Optional[float],
    rms_residual_error_ms: Optional[float],
    valid_end_time_s: Optional[float],
    status: str,
    transform_model: str,
    computed_by: str,
    software_version: str,
    created_at: str,
) -> dict:
    # `offset_s` here is the session-parameterized offset (ADR-039):
    # device_time_s = scale * session_time_s + offset_s. `scale` is NaN for
    # failed alignments.
    return {
        "alignment_id": f"{session_id}__ALN_v1",
        "session_id": session_id,
        "reference_clock_id": f"{session_id}__C_task",
        "method": "TTL solve",
        "transform_model": transform_model,
        "scale": scale,
        "offset_s": offset_s,
        "max_residual_error_ms": max_residual_error_ms,
        "rms_residual_error_ms": rms_residual_error_ms,
        "valid_start_time_s": 0.0,
        "valid_end_time_s": valid_end_time_s,
        "status": status,
        "computed_by": computed_by,
        "approved_by": None,
        "software_version": software_version,
        "created_at": created_at,
    }


def _build_clock_transform_row_provisional(
    *,
    session_id: str,
    scale: float,
    offset_s: float,
    max_residual_error_ms: Optional[float],
    source_run_id: str,
) -> dict:
    params_json = json.dumps(
        {
            "fit_form": "phot_time_s = scale * beh_time_s + offset_s",
            "scale": float(scale),
            "offset_s": float(offset_s),
        },
        sort_keys=True,
    )
    return {
        "clock_transform_id": f"{session_id}__T_photo_to_task_v1",
        "session_id": session_id,
        "source_clock_id": f"{session_id}__C_photo",
        "target_clock_id": f"{session_id}__C_task",
        "method": _TRANSFORM_METHOD,
        "parameters_json": params_json,
        "residual_error_ms": max_residual_error_ms,
        "status": "provisional",
        "source_run_id": source_run_id,
    }


def _build_clock_transform_row_failed(*, session_id: str) -> dict:
    """Tombstone row: attempt recorded, no derived value persisted."""
    return {
        "clock_transform_id": f"{session_id}__T_photo_to_task_v1",
        "session_id": session_id,
        "source_clock_id": f"{session_id}__C_photo",
        "target_clock_id": f"{session_id}__C_task",
        "method": _TRANSFORM_METHOD,
        "parameters_json": json.dumps({"fit_form": "n/a"}, sort_keys=True),
        "residual_error_ms": None,
        "status": "failed",
        "source_run_id": None,
    }


def _empty_clock_sources() -> pd.DataFrame:
    return pd.DataFrame(columns=_CLOCK_SOURCES_COLS).astype(
        {
            "clock_id": "object",
            "session_id": "object",
            "clock_name": "object",
            "source_file_id": "object",
            "clock_type": "object",
            "native_units": "object",
            "nominal_rate_hz": "float64",
            "notes": "object",
        }
    )


def _empty_session_alignment() -> pd.DataFrame:
    return pd.DataFrame(columns=_SESSION_ALIGNMENT_COLS).astype(
        {
            "alignment_id": "object",
            "session_id": "object",
            "reference_clock_id": "object",
            "method": "object",
            "transform_model": "object",
            "offset_s": "float64",
            "max_residual_error_ms": "float64",
            "rms_residual_error_ms": "float64",
            "valid_start_time_s": "float64",
            "valid_end_time_s": "float64",
            "status": "object",
            "computed_by": "object",
            "approved_by": "object",
            "software_version": "object",
            "created_at": "object",
        }
    )


def _empty_clock_transforms() -> pd.DataFrame:
    return pd.DataFrame(columns=_CLOCK_TRANSFORMS_COLS).astype(
        {
            "clock_transform_id": "object",
            "session_id": "object",
            "source_clock_id": "object",
            "target_clock_id": "object",
            "method": "object",
            "parameters_json": "object",
            "residual_error_ms": "float64",
            "status": "object",
            "source_run_id": "object",
        }
    )


def _append_dedup(path: Path, new_df: pd.DataFrame, pk: str) -> pd.DataFrame:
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


def _git_short_sha(project_root: Path) -> Optional[str]:
    try:
        out = subprocess.run(
            ["git", "-C", str(project_root), "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
        return out.stdout.strip() or None
    except (subprocess.SubprocessError, FileNotFoundError):
        return None
