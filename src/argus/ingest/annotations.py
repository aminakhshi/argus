"""Behavioral annotations → intervals, events, and entity_relations (Phase 3).

Four public functions, each appending to one canonical Parquet table:

- :func:`ingest_annotations`      → ``intervals.parquet`` (trial intervals)
- :func:`ingest_block_intervals`  → ``intervals.parquet`` (block intervals)
- :func:`ingest_events`           → ``events.parquet``
- :func:`ingest_entity_relations` → ``entity_relations.parquet``

Column layouts follow ``DATA_ARCHITECTURE_v0.35.md``.

Usage::

    from argus.ingest.annotations import (
        ingest_annotations, ingest_block_intervals,
        ingest_events, ingest_entity_relations,
    )
    ingest_annotations("catalogs/clonidine_pilot.yaml", "data")
    ingest_block_intervals("catalogs/clonidine_pilot.yaml", "data")
    ingest_events("catalogs/clonidine_pilot.yaml", "data")
    ingest_entity_relations("catalogs/clonidine_pilot.yaml", "data")
"""

from __future__ import annotations

import hashlib
import json
import warnings
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd
import yaml

import mp_analysis.io as mp_io
from mp_analysis.block_analysis import set_block_by_probability
from argus.ids import format_event_id, format_interval_id
from argus.ingest._paths import data_subpath
from argus.schemas import conform_to_schema
from argus.ingest.task_schema import load_task_schema, validate_session_events

__all__ = [
    "ingest_annotations",
    "ingest_block_intervals",
    "ingest_entity_relations",
    "ingest_events",
    "ingest_source_record_map",
    "reconcile_event_trial_numbers",
]

# Offset added to block_id when generating interval_ids, to avoid collisions
# with trial interval_ids (max trials per session ~350; 10 000 is well clear).
_BLOCK_ID_OFFSET = 10_000


def _shift_ts_columns_in_place(df: pd.DataFrame, shift_ms: float) -> None:
    """Add ``shift_ms`` to every ``*_ts`` column in *df* (in place).

    Single-value `*_ts` columns are loaded as float64 by
    :func:`mp_analysis.io.load_session` and shift via vector addition.
    Multi-value `*_ts` columns (e.g. ``L_lick_ts``, ``R_lick_ts``) are
    object-typed space-separated float strings — each token is parsed,
    shifted, and re-serialized. NaN cells are left as-is.

    Pass E3 uses this to place CSV B's raw millisecond timestamps on CSV
    A's clock so the events ingest can compute correct ``time_s`` values
    for events from either half of a merged session.
    """
    ts_cols = [c for c in df.columns if c.endswith("_ts")]
    for col in ts_cols:
        if pd.api.types.is_numeric_dtype(df[col]):
            df[col] = df[col] + shift_ms
            continue
        # Object/string column — multi-value tokens or NaN.
        def _shift_tokens(cell: object) -> object:
            if not isinstance(cell, str):
                return cell  # NaN / None passthrough
            stripped = cell.strip()
            if not stripped:
                return cell
            shifted_tokens = []
            for token in stripped.split():
                try:
                    shifted_tokens.append(repr(float(token) + shift_ms))
                except ValueError:
                    shifted_tokens.append(token)
            return " ".join(shifted_tokens)
        df[col] = df[col].map(_shift_tokens)


def _compute_wall_clock_offset_s(rec_time_a: str, rec_time_b: str) -> float:
    """Return ``(rec_time_b - rec_time_a)`` in seconds.

    .. deprecated::
        Superseded by :func:`_compute_merge_offset_s`. Kept for one pass
        so existing tests/imports don't break before they're updated.
        The wall-clock-start-to-start gap is the wrong quantity when
        CSV A's recording duration exceeds it (see PROGRESS.md journal
        2026-05-11 for the diagnosis on P3319 2024-05-16).
    """
    def _parse(t: str) -> float:
        h, m, s = t.split(":")
        return int(h) * 3600 + int(m) * 60 + int(s)
    return _parse(rec_time_b) - _parse(rec_time_a)


def _compute_merge_offset_s(df_a: pd.DataFrame) -> float:
    """Offset for placing CSV B after CSV A under hardware-reset merge.

    Returns ``(latest_ts_in_CSV_A - first_trial_start_ts) / 1000`` in
    seconds, so CSV B's first ``trial_start_ts`` lands strictly after
    every CSV A timestamp (including the last trial's ``house_light_on_ts``,
    final licks, etc.).

    Realizes the ``reason: "hardware reset"`` semantic recorded in
    ``catalogs/*.yaml`` ``same_day_overrides`` entries (ADR-026): CSV A
    ended (hardware was reset), then CSV B started. The idle-gap between
    CSV A's last activity and CSV B's start is assumed 0 — we have no
    signal to measure it.

    Earlier attempt used ``session_elapsed_time.iloc[-1]`` which is the
    *start* of CSV A's last trial; CSV A activity continues for some
    seconds beyond that (the trial duration). That left a few CSV A
    events homeless across the boundary — see PROGRESS.md journal
    2026-05-11 for the diagnosis.

    Parameters
    ----------
    df_a
        CSV A's trial DataFrame as returned by
        :func:`mp_analysis.io.load_session`. Must contain
        ``trial_start_ts`` and any number of ``*_ts`` columns
        (single-value numeric or multi-value space-separated strings).
    """
    t0 = float(df_a["trial_start_ts"].iloc[0])
    max_ts = t0
    for col in df_a.columns:
        if not col.endswith("_ts"):
            continue
        series = df_a[col]
        if pd.api.types.is_numeric_dtype(series):
            v = series.max(skipna=True)
            if pd.notna(v):
                max_ts = max(max_ts, float(v))
        else:
            # Multi-value string columns like L_lick_ts.
            for cell in series.dropna():
                if not isinstance(cell, str):
                    continue
                stripped = cell.strip()
                if not stripped:
                    continue
                for token in stripped.split():
                    try:
                        max_ts = max(max_ts, float(token))
                    except ValueError:
                        pass
    return (max_ts - t0) / 1000.0


def _rel_src(path, root) -> str:
    """A ``source_ref`` stored data-root-relative (portable + deterministic).

    ADR-043: paths in canonical tables are data-root-relative, so a session's
    source CSV is recorded as e.g. ``raw/<exp>/<sess>/BEH.csv`` rather than an
    absolute machine path. ``_resolve_source_ref_to_abs`` resolves it back
    under the data root when building ``source_record_map``.
    """
    p = Path(path)
    try:
        return str(p.relative_to(root))
    except ValueError:
        return str(p)


def _resolve_merged_beh_sources(
    ssf: pd.DataFrame, raw_files: pd.DataFrame, data_root: Path
) -> dict[str, list[dict]]:
    """Return ``{session_id: [{csv_path, raw_file_id, rec_time}, ...]}``
    for sessions bound to ≥2 primary-behavior CSVs (the ADR-026 merge case).

    Single-CSV sessions are absent from the returned dict — callers should
    fall back to :func:`_find_beh_csvs` / :func:`_resolve_beh_sources` for
    those. Entries are sorted by ``recording_start_time_claimed`` ascending,
    so index 0 is CSV A (earliest) and index 1 is CSV B per Pass E1's
    convention.
    """
    beh = ssf[ssf["role"] == "primary_behavior"].merge(
        raw_files[
            ["raw_file_id", "original_path", "original_filename",
             "recording_start_time_claimed"]
        ],
        on="raw_file_id",
    )
    csv_only = beh[
        beh["original_filename"].str.lower().str.endswith(".csv")
    ].copy()

    result: dict[str, list[dict]] = {}
    for session_id, group in csv_only.groupby("session_id"):
        if len(group) < 2:
            continue
        ordered = group.sort_values(
            ["recording_start_time_claimed", "raw_file_id"]
        )
        entries = []
        for _, row in ordered.iterrows():
            p = Path(row["original_path"])
            if not p.is_absolute():
                p = data_subpath(data_root, p)
            entries.append(
                {
                    "csv_path": p,
                    "raw_file_id": str(row["raw_file_id"]),
                    "rec_time": row["recording_start_time_claimed"],
                }
            )
        result[str(session_id)] = entries
    return result


# Columns the trial/event/block ingest dereferences directly; a session lacking
# any of them cannot be canonicalized (it would KeyError mid-build).
_REQUIRED_TRIAL_COLUMNS = (
    "trial_start_ts",
    "well_id",
    "well_on_ts",
    "session_elapsed_time",
)


def _session_rejection_reason(df: pd.DataFrame) -> Optional[str]:
    """Reason this session cannot be canonicalized, or ``None`` if it's fine.

    A **rejected** session is one ARGUS cannot turn into canonical trials/events
    at all — distinct from a flag-policy exclusion (post-ingest, reversible) or a
    low-trial-count flag. Rather than crash the build or write garbled rows, the
    caller skips it (no trials/events) and warns; the catalog ``exclusions`` block
    documents it. Three reject cases, all from genuinely degenerate/corrupt raw:

    1. **Empty** — zero trials; nothing to canonicalize.
    2. **Missing required columns** — an aborted recording that lacks the fields
       the ingest reads (``well_id`` etc.), which would otherwise KeyError.
    3. **Non-monotonic clock** — ``session_elapsed_time`` steps backward, i.e.
       two clock segments concatenated into one file (a hardware reset saved as a
       single CSV); it would produce negative times that fail the schema.

    Valid sessions carry the full column set and a forward-only clock, so this
    never false-positives on them. Legit same-day merges are constructed
    monotonic upstream (ADR-026) via the merged branch and never reach here.
    """
    if len(df) == 0:
        return "empty recording (0 trials) — nothing to canonicalize"
    missing = [c for c in _REQUIRED_TRIAL_COLUMNS if c not in df.columns]
    if missing:
        return (
            f"missing required column(s) {missing} — the recording lacks fields "
            f"the ingest needs to build trials/events (aborted/partial session)"
        )
    t = df["session_elapsed_time"].to_numpy(dtype=float)
    bad = np.flatnonzero(np.diff(t) < 0)
    if bad.size:
        i = int(bad[0]) + 1
        return (
            f"non-monotonic session clock: session_elapsed_time drops from "
            f"{t[i - 1]:.1f}s to {t[i]:.1f}s at trial index {i} of {len(t)} "
            f"(two clock segments concatenated into one file)"
        )
    return None


def _load_trials_for_session(
    session_id: str,
    beh_single: dict[str, Path],
    beh_merged: dict[str, list[dict]],
) -> Optional[tuple[pd.DataFrame, list[Path]]]:
    """Return ``(trial_df, source_paths_per_trial)`` for ``session_id``.

    - **Single CSV** (session_id in *beh_single*): identical to
      ``mp_io.load_session(csv_path)``; ``source_paths_per_trial`` is the
      same path repeated ``len(df)`` times.
    - **Merged CSVs** (session_id in *beh_merged*): loads both CSVs via
      ``mp_io.load_session``, time-shifts CSV B's ``session_elapsed_time``
      by ``(B.rec_time − A.rec_time)`` seconds per ADR-026, renumbers
      CSV B's ``trial_number`` to ``N+1..N+M``, overwrites the
      filename-derived ``session_id`` column with the canonical merged id,
      and concatenates. ``source_paths_per_trial[i]`` traces row *i* back
      to its originating CSV (for ``intervals.source_ref`` provenance).

    Returns ``None`` if the session is in neither dict (caller decides
    whether that's an error or a skip).
    """
    # Check merged first: a session with ≥2 CSVs also appears in beh_single
    # (which picks the earliest). The merged branch is the authoritative one.
    if session_id in beh_merged:
        entries = beh_merged[session_id]
        # Two-CSV case is the only one supported by ADR-026; >2 is unreachable
        # under the current data layout (an AssertionError here would signal
        # a bug in _resolve_merged_beh_sources or upstream ingest).
        assert len(entries) == 2, (
            f"Pass E2 expects exactly 2 CSVs for merged session {session_id!r}, "
            f"got {len(entries)}. ADR-026 covers two-acquisition merges only; "
            f"three-plus would need an explicit ADR."
        )
        csv_a = entries[0]
        csv_b = entries[1]
        df_a = mp_io.load_session(csv_a["csv_path"])
        df_b = mp_io.load_session(csv_b["csv_path"]).copy()

        # Each source segment must be internally valid on its OWN clock before we
        # splice them. The cross-seam offset (below) only repairs the A→B join, so
        # a single source CSV that itself contains an embedded hardware reset
        # (its own clock segments concatenated) would survive as an intra-segment
        # non-monotonic clock. Apply the same rejection guard the single-CSV branch
        # uses, per source, so the monotonicity contract is enforced uniformly.
        # (Checked pre-offset; a clean single-acquisition CSV always passes.)
        for _seg_label, _seg in (("A", df_a), ("B", df_b)):
            _seg_reason = _session_rejection_reason(_seg)
            if _seg_reason is not None:
                warnings.warn(
                    f"Rejected merged session {session_id}: source CSV {_seg_label} "
                    f"{_seg_reason}. Excluded from the canonical tables (a merged "
                    f"session needs two internally-valid acquisitions). Document it "
                    f"in the catalog's `exclusions` block to make the exclusion "
                    f"explicit and reversible.",
                    stacklevel=2,
                )
                return None

        # Hardware-reset semantic per the catalog `reason` field: CSV B picks
        # up immediately after CSV A's last trial. Previous implementation
        # used (rec_time_b - rec_time_a), which is the wrong quantity when
        # CSV A's duration exceeds the wall-clock-start gap — see PROGRESS.md
        # journal 2026-05-11 for the P3319 2024-05-16 diagnosis.
        offset_s = _compute_merge_offset_s(df_a)
        n_a = len(df_a)

        # Pass E2: session_elapsed_time is the trial-level second-grain time.
        df_b["session_elapsed_time"] = df_b["session_elapsed_time"] + offset_s
        df_b["trial_number"] = df_b["trial_number"] + n_a

        # Pass E3: shift every raw `*_ts` column in df_b onto CSV A's clock
        # so the events ingest (which uses `t0 = df["trial_start_ts"].iloc[0]`,
        # picked from CSV A's first trial) computes correct per-event
        # `time_s = (ts - t0) / 1000` for CSV B's events too.
        t0_a = float(df_a["trial_start_ts"].iloc[0])
        t0_b = float(df_b["trial_start_ts"].iloc[0])
        shift_ms = t0_a + offset_s * 1000.0 - t0_b
        _shift_ts_columns_in_place(df_b, shift_ms)

        # Belt-and-suspenders: after the shift, CSV B's first trial must
        # start at or after CSV A's last trial. Catches future regressions
        # in offset computation. Equality is allowed (degenerate case:
        # CSV A's last trial has zero duration → CSV B picks up at the
        # same instant; under [start, end) half-open semantics, boundary
        # events land in CSV B's interval which is the intended behaviour).
        csv_a_last_start_ms = float(df_a["trial_start_ts"].iloc[-1])
        csv_b_first_shifted_ms = float(df_b["trial_start_ts"].iloc[0])
        assert csv_b_first_shifted_ms >= csv_a_last_start_ms, (
            f"Merged-session offset bug in {session_id!r}: after shift, "
            f"CSV B's first trial_start_ts ({csv_b_first_shifted_ms} ms) "
            f"precedes CSV A's last trial_start_ts "
            f"({csv_a_last_start_ms} ms). offset_s={offset_s}."
        )

        merged = pd.concat([df_a, df_b], ignore_index=True)
        # Overwrite the filename-derived session_id (CSV A's vs CSV B's stem)
        # with the canonical merged session_id so downstream code sees one
        # consistent value across the concatenated frame.
        if "session_id" in merged.columns:
            merged["session_id"] = session_id

        sources: list[Path] = (
            [csv_a["csv_path"]] * n_a + [csv_b["csv_path"]] * len(df_b)
        )
        return merged, sources

    if session_id in beh_single:
        csv_path = beh_single[session_id]
        df = mp_io.load_session(csv_path)
        reason = _session_rejection_reason(df)
        if reason is not None:
            warnings.warn(
                f"Rejected session {session_id}: {reason}. Excluded from the "
                f"canonical tables — no trials/events are built for it (it cannot "
                f"be canonicalized). Document it in the catalog's `exclusions` "
                f"block to make the exclusion explicit and reversible.",
                stacklevel=2,
            )
            return None
        return df, [csv_path] * len(df)

    return None


_INTERVALS_COLUMNS = [
    "interval_id",
    "session_id",
    "animal_id",
    "interval_type",
    "label",
    "trial_number_in_session",
    "start_time_s",
    "end_time_s",
    "source",
    "source_ref",
    "annotation_status",
    "notes",
]


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def ingest_annotations(
    yaml_path: str | Path,
    root: str | Path,
    *,
    project_root: Optional[str | Path] = None,
) -> pd.DataFrame:
    """Emit one trial-interval row per trial into ``intervals.parquet``.

    Only sessions whose ``primary_animal_id`` appears in *yaml_path*'s
    ``groups`` are processed, so multiple catalogs can safely share one root.

    Parameters
    ----------
    yaml_path
        Path to the experiment YAML catalog.
    root
        Dataset root.  ``<root>/tables/`` must already contain
        ``sessions.parquet``, ``raw_files.parquet``, and
        ``session_source_files.parquet`` (run ``ingest_catalog`` +
        ``ingest_raw_files`` first).
    project_root
        Root of the project (parent of ``data/``).  Used to resolve
        relative ``original_path`` values in ``raw_files.parquet``.
        Defaults to ``yaml_path.parent.parent``.

    Returns
    -------
    pd.DataFrame
        The new rows added in this call (same schema as on-disk
        ``intervals.parquet``).
    """
    yaml_path = Path(yaml_path)
    root = Path(root)
    if project_root is None:
        project_root = yaml_path.parent.parent
    project_root = Path(project_root)

    with open(yaml_path) as fh:
        catalog: dict = yaml.safe_load(fh)

    enrolled: set[str] = {
        a for g in catalog["groups"].values() for a in g.get("animals", [])
    }

    tables_dir = root / "tables"
    sessions = pd.read_parquet(tables_dir / "sessions.parquet")
    raw_files = pd.read_parquet(tables_dir / "raw_files.parquet")
    ssf = pd.read_parquet(tables_dir / "session_source_files.parquet")

    beh_single = _find_beh_csvs(ssf, raw_files, root)
    beh_merged = _resolve_merged_beh_sources(ssf, raw_files, root)

    rows: list[dict] = []
    for _, session_row in sessions.iterrows():
        animal_id = str(session_row["primary_animal_id"])
        if animal_id not in enrolled:
            continue
        session_id = str(session_row["session_id"])
        loaded = _load_trials_for_session(session_id, beh_single, beh_merged)
        if loaded is None:
            warnings.warn(
                f"No behavioral CSV found for {session_id} — skipping",
                stacklevel=2,
            )
            continue
        df, source_paths = loaded
        n = len(df)

        for i in range(n):
            trial_row = df.iloc[i]
            trial_num = int(trial_row["trial_number"])
            start_s = float(trial_row["session_elapsed_time"])
            # At a CSV boundary in a merged session, the next trial belongs
            # to the other CSV and may have an earlier session-time (the
            # wall-clock-gap places CSV B's t=0 at a discrete jump, which
            # under ADR-026 can be before CSV A's actual end). The interval
            # of CSV A's last trial is therefore unbounded — end_time_s = NaN
            # — matching the convention for the final trial of any session.
            at_csv_boundary = i + 1 < n and source_paths[i] != source_paths[i + 1]
            end_s = (
                float("nan")
                if (i + 1 >= n or at_csv_boundary)
                else float(df.iloc[i + 1]["session_elapsed_time"])
            )
            rows.append(
                {
                    "interval_id": format_interval_id(session_id, trial_num),
                    "session_id": session_id,
                    "animal_id": animal_id,
                    "interval_type": "trial",
                    "label": "trial",
                    "trial_number_in_session": trial_num,
                    "start_time_s": start_s,
                    "end_time_s": end_s,
                    "source": "extracted",
                    "source_ref": _rel_src(source_paths[i], root),
                    "annotation_status": "provisional",
                    "notes": None,
                }
            )

    new_df = _build_df(rows)

    path = tables_dir / "intervals.parquet"
    merged = _append_dedup(path, new_df, "interval_id")
    merged = conform_to_schema(merged, "intervals")
    merged.to_parquet(path, index=False)
    update_manifest_table_hash(root, "intervals")

    return new_df


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _resolve_beh_sources(
    ssf: pd.DataFrame,
    raw_files: pd.DataFrame,
    data_root: Path,
) -> dict[str, dict]:
    """Return ``{session_id: {csv_path, raw_file_id, ingest_run_id}}``.

    Single source of truth for the CSV → session binding used by every
    Phase 3 ingest function. Same-day double acquisitions are now split
    into distinct ``session_id`` values upstream (ADR-016), so each
    session has at most one primary-behavior CSV. If more than one is
    found (e.g. legacy data on disk), the earliest by acquisition time
    is selected and a warning is raised — but ``source_record_map`` and
    ``intervals``/``events`` will *both* see the same selection, so the
    file referenced by extracted entities matches the raw_file_id stored
    alongside them.
    """
    beh = ssf[ssf["role"] == "primary_behavior"].copy()
    merged = beh.merge(
        raw_files[
            ["raw_file_id", "original_path", "original_filename",
             "recording_start_time_claimed"]
        ],
        on="raw_file_id",
    )
    csv_rows = merged[
        merged["original_filename"].str.lower().str.endswith(".csv")
    ].copy()

    result: dict[str, dict] = {}
    for session_id, group in csv_rows.groupby("session_id"):
        if len(group) > 1:
            chosen = group.sort_values(
                ["recording_start_time_claimed", "raw_file_id"]
            ).iloc[0]
            warnings.warn(
                f"{session_id} has {len(group)} behavioral CSVs after split; "
                f"using earliest: {chosen['original_filename']}",
                stacklevel=4,
            )
        else:
            chosen = group.iloc[0]
        p = Path(chosen["original_path"])
        if not p.is_absolute():
            p = data_subpath(data_root, p)
        result[str(session_id)] = {
            "csv_path": p,
            "raw_file_id": str(chosen["raw_file_id"]),
            "ingest_run_id": (
                None
                if pd.isna(chosen.get("ingest_run_id"))
                else str(chosen["ingest_run_id"])
            ),
        }
    return result


def _find_beh_csvs(
    ssf: pd.DataFrame,
    raw_files: pd.DataFrame,
    data_root: Path,
) -> dict[str, Path]:
    """Backwards-compatible shim over :func:`_resolve_beh_sources`."""
    return {
        sid: info["csv_path"]
        for sid, info in _resolve_beh_sources(ssf, raw_files, data_root).items()
    }


def ingest_block_intervals(
    yaml_path: str | Path,
    root: str | Path,
    *,
    project_root: Optional[str | Path] = None,
) -> pd.DataFrame:
    """Emit one block-interval row per block per session into ``intervals.parquet``.

    Uses :func:`mp_analysis.block_analysis.set_block_by_probability` to detect
    block boundaries from ``L_reward_id`` / ``R_reward_id`` changes.  For tasks
    without reward-probability manipulation (e.g. basic matching pennies), this
    produces exactly one block per session (``block_id=1``), which is correct —
    the session IS the block.

    Block intervals use ``interval_type='block'`` and a counter offset of
    ``_BLOCK_ID_OFFSET`` to avoid colliding with trial ``interval_id`` values.
    ``trial_number_in_session`` is ``<NA>`` for all block rows.

    ``start_time_s`` = ``session_elapsed_time`` of the first trial in the block.
    ``end_time_s``   = ``session_elapsed_time`` of the first trial of the next
                       block; ``NaN`` for the last block in a session.

    Appended idempotently to ``<root>/tables/intervals.parquet``.
    """
    yaml_path = Path(yaml_path)
    root = Path(root)
    if project_root is None:
        project_root = yaml_path.parent.parent
    project_root = Path(project_root)

    with open(yaml_path) as fh:
        catalog: dict = yaml.safe_load(fh)

    enrolled: set[str] = {
        a for g in catalog["groups"].values() for a in g.get("animals", [])
    }

    tables_dir = root / "tables"
    sessions = pd.read_parquet(tables_dir / "sessions.parquet")
    raw_files = pd.read_parquet(tables_dir / "raw_files.parquet")
    ssf = pd.read_parquet(tables_dir / "session_source_files.parquet")

    beh_single = _find_beh_csvs(ssf, raw_files, root)
    beh_merged = _resolve_merged_beh_sources(ssf, raw_files, root)

    rows: list[dict] = []
    for _, session_row in sessions.iterrows():
        animal_id = str(session_row["primary_animal_id"])
        if animal_id not in enrolled:
            continue
        session_id = str(session_row["session_id"])
        loaded = _load_trials_for_session(session_id, beh_single, beh_merged)
        if loaded is None:
            warnings.warn(
                f"No behavioral CSV found for {session_id} — skipping",
                stacklevel=2,
            )
            continue
        df, source_paths = loaded
        # Block detection runs on the merged trial frame — blocks span the
        # logical merged session per ADR-026.
        df = set_block_by_probability(df)

        # If block_analysis couldn't assign blocks (missing columns), skip.
        if df["block_id"].isna().all():
            continue

        df = df.reset_index(drop=True)
        elapsed = df["session_elapsed_time"].to_numpy()

        for block_id_float in sorted(df["block_id"].dropna().unique()):
            block_id = int(block_id_float)
            mask = df["block_id"] == block_id_float
            block_df = df[mask]

            first_pos = block_df.index[0]
            last_pos = block_df.index[-1]

            start_s = float(elapsed[first_pos])

            next_pos = last_pos + 1
            # Mirror the trial-interval rule: at a CSV A→B boundary, the
            # next-trial session_elapsed_time would be CSV B's t=0 = offset_s,
            # which can be before the block's true end. Cap with NaN.
            if next_pos < len(df) and source_paths[last_pos] != source_paths[next_pos]:
                end_s = float("nan")
            else:
                end_s = (
                    float(elapsed[next_pos]) if next_pos < len(df) else float("nan")
                )

            block_type = block_df["block_type"].iloc[0]
            label = str(block_type) if pd.notna(block_type) else None

            # For merged sessions, source_ref points to CSV A (the block's
            # first trial); the block may span both CSVs but block-level
            # provenance follows the canonical block-start trial.
            rows.append(
                {
                    "interval_id": format_interval_id(
                        session_id, _BLOCK_ID_OFFSET + block_id
                    ),
                    "session_id": session_id,
                    "animal_id": animal_id,
                    "interval_type": "block",
                    "label": label,
                    "trial_number_in_session": pd.NA,
                    "start_time_s": start_s,
                    "end_time_s": end_s,
                    "source": "extracted",
                    "source_ref": _rel_src(source_paths[first_pos], root),
                    "annotation_status": "provisional",
                    "notes": None,
                }
            )

    new_df = _build_df(rows)
    path = tables_dir / "intervals.parquet"
    merged = _append_dedup(path, new_df, "interval_id")
    merged = conform_to_schema(merged, "intervals")
    merged.to_parquet(path, index=False)
    update_manifest_table_hash(root, "intervals")
    return new_df


def _build_df(rows: list[dict]) -> pd.DataFrame:
    # trial_number_in_session is nullable Int64 so block intervals (which have
    # no single trial number) can coexist as <NA> in the same column.
    if not rows:
        return pd.DataFrame(columns=_INTERVALS_COLUMNS).astype(
            {
                "trial_number_in_session": "Int64",
                "start_time_s": "float64",
                "end_time_s": "float64",
            }
        )
    df = pd.DataFrame(rows)
    df["trial_number_in_session"] = df["trial_number_in_session"].astype("Int64")
    df["start_time_s"] = df["start_time_s"].astype("float64")
    df["end_time_s"] = df["end_time_s"].astype("float64")
    return df


def _append_dedup(path: Path, new_df: pd.DataFrame, pk: str) -> pd.DataFrame:
    if not path.is_file():
        return new_df
    existing = pd.read_parquet(path)
    if new_df.empty:
        return existing
    if existing.empty:
        return new_df
    kept = existing[~existing[pk].isin(set(new_df[pk]))]
    return pd.concat([kept, new_df], ignore_index=True)


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------

_EVENTS_COLUMNS = [
    "event_id",
    "session_id",
    "animal_id",
    "event_type",
    "label",
    "trial_number_in_session",
    "time_s",
    "source",
    "source_ref",
    "annotation_status",
    "notes",
]


def ingest_events(
    yaml_path: str | Path,
    root: str | Path,
    *,
    project_root: Optional[str | Path] = None,
    task_schema_dir: Optional[str | Path] = None,
) -> pd.DataFrame:
    """Emit one row per behavioral event into ``events.parquet``.

    Five event types are extracted from each trial row:

    - **nose_poke** — ``odor_port_on_ts`` (always present; required by
      ``task_schemas/matching_pennies.yaml`` per ADR-017)
    - **cue** — ``tone_on_ts`` (always present)
    - **response** — ``well_on_ts``; ``label`` is the chosen side (``well_id``)
    - **reward** — ``L_reward_ts`` or ``R_reward_ts`` when non-NaN; ``label``
      is ``L`` or ``R``
    - **lick** — every timestamp in ``L_lick_ts`` / ``R_lick_ts`` with
      non-negative session time; ``label`` is ``L`` or ``R``

    All timestamps are converted from absolute milliseconds to session-clock
    seconds via ``t0 = trial_start_ts[0]``, matching how
    ``mp_analysis.io.load_session`` computes ``session_elapsed_time``.

    Parameters
    ----------
    yaml_path
        Path to the experiment YAML catalog.
    root
        Dataset root.
    project_root
        Root of the project.  Defaults to ``yaml_path.parent.parent``.
    task_schema_dir
        Directory containing ``<task_id>.yaml`` schema files.  When provided
        (or when ``<project_root>/task_schemas/`` exists), each session's
        events are validated against the task schema before being written.
        Pass ``None`` to skip validation.
    """
    yaml_path = Path(yaml_path)
    root = Path(root)
    if project_root is None:
        project_root = yaml_path.parent.parent
    project_root = Path(project_root)

    with open(yaml_path) as fh:
        catalog: dict = yaml.safe_load(fh)

    enrolled: set[str] = {
        a for g in catalog["groups"].values() for a in g.get("animals", [])
    }

    # Resolve task schema for validation (optional).
    task_id: str = catalog.get("task", "")
    schema: dict | None = None
    if task_schema_dir is None:
        candidate = project_root / "catalogs" / "task_schemas"
        if (candidate / f"{task_id}.yaml").exists():
            task_schema_dir = candidate
    if task_schema_dir is not None and task_id:
        try:
            schema = load_task_schema(task_id, task_schema_dir)
        except FileNotFoundError:
            pass  # no schema for this task — validation skipped

    tables_dir = root / "tables"
    sessions = pd.read_parquet(tables_dir / "sessions.parquet")
    raw_files = pd.read_parquet(tables_dir / "raw_files.parquet")
    ssf = pd.read_parquet(tables_dir / "session_source_files.parquet")

    beh_single = _find_beh_csvs(ssf, raw_files, root)
    beh_merged = _resolve_merged_beh_sources(ssf, raw_files, root)

    rows: list[dict] = []
    for _, session_row in sessions.iterrows():
        animal_id = str(session_row["primary_animal_id"])
        if animal_id not in enrolled:
            continue
        session_id = str(session_row["session_id"])
        loaded = _load_trials_for_session(session_id, beh_single, beh_merged)
        if loaded is None:
            warnings.warn(
                f"No behavioral CSV found for {session_id} — skipping",
                stacklevel=2,
            )
            continue
        df, source_paths = loaded
        t0 = float(df["trial_start_ts"].iloc[0])
        event_counter = 0

        for idx, (_, trial_row) in enumerate(df.iterrows()):
            trial_num = int(trial_row["trial_number"])
            src = str(source_paths[idx])

            def _make(etype: str, ts_ms: float, label: str | None) -> dict:
                nonlocal event_counter
                event_counter += 1
                return {
                    "event_id": format_event_id(session_id, event_counter),
                    "session_id": session_id,
                    "animal_id": animal_id,
                    "event_type": etype,
                    "label": label,
                    "trial_number_in_session": trial_num,
                    "time_s": (ts_ms - t0) / 1000.0,
                    "source": "extracted",
                    "source_ref": _rel_src(src, root),
                    "annotation_status": "provisional",
                    "notes": None,
                }

            # Nose-poke (ADR-017): odor port entry, anchor for np_delay_time_s.
            # Guarded with pd.notna like every other event below: an aborted or
            # partial trial can leave these "fires on every trial" timestamps
            # empty, and an event with no time_s cannot be classified to a trial
            # (a null merge key would crash _classify_events_to_trials).
            np_ts = trial_row["odor_port_on_ts"]
            if pd.notna(np_ts):
                rows.append(_make("nose_poke", float(np_ts), None))

            # Odor port off — fires on every (completed) trial; rat removes nose.
            opoff_ts = trial_row["odor_port_off_ts"]
            if pd.notna(opoff_ts):
                rows.append(_make("odor_port_off", float(opoff_ts), None))

            # Cue
            cue_ts = trial_row["tone_on_ts"]
            if pd.notna(cue_ts):
                rows.append(_make("cue", float(cue_ts), None))

            # Tone off — multi-value column (firmware emits multiple ticks
            # per trial). Parse as a space-separated list, emit one event per
            # timestamp. Same parsing as licks / well_off.
            raw = trial_row.get("tone_off_ts")
            if pd.notna(raw) if isinstance(raw, (int, float)) else (raw is not None and str(raw).strip()):
                for token in str(raw).split():
                    try:
                        ts_ms = float(token)
                    except ValueError:
                        continue
                    time_s = (ts_ms - t0) / 1000.0
                    if time_s < 0:
                        continue
                    rows.append(_make("tone_off", ts_ms, None))

            # Response
            well_ts = trial_row["well_on_ts"]
            if pd.notna(well_ts):
                rows.append(_make("response", float(well_ts), str(trial_row["well_id"])))

            # Reward (at most one of L / R per trial)
            for side in ("L", "R"):
                col = f"{side}_reward_ts"
                if col in trial_row.index:
                    val = trial_row[col]
                    if pd.notna(val):
                        rows.append(_make("reward", float(val), side))

            # House light on — fires iff trial was unrewarded. Anchors the
            # previous-trial-end for ITI computation on loss trials (Pass 4).
            hl = trial_row.get("house_light_on_ts", float("nan"))
            if pd.notna(hl):
                rows.append(_make("house_light_on", float(hl), None))

            # Licks — multi-value strings; filter pre-session timestamps
            for side in ("L", "R"):
                col = f"{side}_lick_ts"
                if col not in trial_row.index:
                    continue
                raw = trial_row[col]
                if pd.isna(raw) if isinstance(raw, float) else not str(raw).strip():
                    continue
                for token in str(raw).split():
                    try:
                        ts_ms = float(token)
                    except ValueError:
                        continue
                    time_s = (ts_ms - t0) / 1000.0
                    if time_s < 0:
                        continue
                    rows.append(_make("lick", ts_ms, side))

            # Well-exit events (ADR-029) — multi-value strings, same format as
            # licks. Consumed by build_trials_view._compute_sampled_both_wells
            # to detect multi-well exploration trials for the NoMultWellResp
            # WSLS variant. Pre-session timestamps filtered like licks.
            for side in ("L", "R"):
                col = f"{side}_well_all_off_ts"
                if col not in trial_row.index:
                    continue
                raw = trial_row[col]
                if pd.isna(raw) if isinstance(raw, float) else not str(raw).strip():
                    continue
                for token in str(raw).split():
                    try:
                        ts_ms = float(token)
                    except ValueError:
                        continue
                    time_s = (ts_ms - t0) / 1000.0
                    if time_s < 0:
                        continue
                    rows.append(_make("well_off", ts_ms, side))

        # Validate this session's events against the task schema.
        if schema is not None:
            session_rows = [r for r in rows if r["session_id"] == session_id]
            if session_rows:
                session_ev_df = pd.DataFrame(session_rows)
                validate_session_events(session_id, session_ev_df, schema)

    new_df = _build_events_df(rows)
    path = tables_dir / "events.parquet"
    merged = _append_dedup(path, new_df, "event_id")
    merged = conform_to_schema(merged, "events")
    merged.to_parquet(path, index=False)
    # ADR-019: if entity_relations already exists on disk (re-ingest scenario),
    # immediately reconcile so trial_number_in_session can never drift between
    # CSV-row attribution (just written) and time-based child_of (already
    # canonical). Safe no-op when relations don't exist yet (first-time ingest).
    reconcile_event_trial_numbers(root)
    update_manifest_table_hash(root, "events")
    return new_df


def _build_events_df(rows: list[dict]) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame(columns=_EVENTS_COLUMNS).astype(
            {"trial_number_in_session": "int64", "time_s": "float64"}
        )
    df = pd.DataFrame(rows)
    df["trial_number_in_session"] = df["trial_number_in_session"].astype("int64")
    df["time_s"] = df["time_s"].astype("float64")
    return df


# ---------------------------------------------------------------------------
# Entity relations
# ---------------------------------------------------------------------------

_RELATIONS_COLUMNS = [
    "relation_id",   # synthetic PK: "{source_id}__{target_id}__{relation_type}"
    "source_kind",
    "source_id",
    "target_kind",
    "target_id",
    "relation_type",
    "source_run_id",
    "confidence",
    "created_at",
    "notes",
]


def ingest_entity_relations(
    yaml_path: str | Path,
    root: str | Path,
    *,
    project_root: Optional[str | Path] = None,
) -> pd.DataFrame:
    """Emit cross-entity links into ``entity_relations.parquet``.

    Two relation types are emitted for each session:

    **event → trial interval** (``child_of``)
        Every event is linked to the trial interval whose ``[start_time_s,
        end_time_s)`` half-open window contains the event's ``time_s``
        (ADR-013).  Classification uses ``pd.merge_asof`` for efficiency:
        for each event, finds the latest trial start ≤ ``event.time_s``,
        then filters out events that fall at or beyond the trial's
        ``end_time_s`` (unbounded last trial keeps all remaining events).
        This avoids the forbidden ``trial_number`` join (CLAUDE_RULES §3).

    **block interval → trial interval** (``contains``)
        Every trial interval is linked to its parent block, determined by
        re-running :func:`set_block_by_probability` on the raw behavioral CSV.

    A synthetic ``relation_id`` column (``"{source_id}__{target_id}__{relation_type}"``)
    serves as the deduplication primary key.

    ``source_run_id`` is ``None`` for extracted relations (no AnalysisRun
    provenance required for deterministic structural linkage).

    Requires ``intervals.parquet`` and ``events.parquet`` to already exist.
    """
    yaml_path = Path(yaml_path)
    root = Path(root)
    if project_root is None:
        project_root = yaml_path.parent.parent
    project_root = Path(project_root)

    with open(yaml_path) as fh:
        catalog: dict = yaml.safe_load(fh)

    enrolled: set[str] = {
        a for g in catalog["groups"].values() for a in g.get("animals", [])
    }

    tables_dir = root / "tables"
    intervals = pd.read_parquet(tables_dir / "intervals.parquet")
    events = pd.read_parquet(tables_dir / "events.parquet")
    sessions = pd.read_parquet(tables_dir / "sessions.parquet")

    trial_ivs = intervals[intervals["interval_type"] == "trial"]
    block_ivs = intervals[intervals["interval_type"] == "block"]

    now = datetime.now(timezone.utc).isoformat()
    rows: list[dict] = []

    for _, session_row in sessions.iterrows():
        animal_id = str(session_row["primary_animal_id"])
        if animal_id not in enrolled:
            continue
        session_id = str(session_row["session_id"])

        s_trials = trial_ivs[trial_ivs["session_id"] == session_id]
        s_events = events[events["session_id"] == session_id]
        s_blocks = block_ivs[block_ivs["session_id"] == session_id]

        if s_trials.empty:
            continue

        # --- 1. event → trial (child_of) using [start, end) time semantics ---
        for ev_id, trial_iid in _classify_events_to_trials(s_events, s_trials):
            rows.append(
                _relation_row(
                    source_kind="event",
                    source_id=ev_id,
                    target_kind="interval",
                    target_id=trial_iid,
                    relation_type="child_of",
                    now=now,
                )
            )

        # --- 2. block → trial (contains) using [start, end) time semantics ---
        if not s_blocks.empty:
            for trial_iid, block_iid in _classify_trials_to_blocks(
                s_trials, s_blocks
            ):
                rows.append(
                    _relation_row(
                        source_kind="interval",
                        source_id=block_iid,
                        target_kind="interval",
                        target_id=trial_iid,
                        relation_type="contains",
                        now=now,
                    )
                )

    new_df = _build_relations_df(rows)
    path = tables_dir / "entity_relations.parquet"
    merged = _append_dedup(path, new_df, "relation_id")
    merged = conform_to_schema(merged, "entity_relations")
    merged.to_parquet(path, index=False)
    update_manifest_table_hash(root, "entity_relations")

    # ADR-019: events.trial_number_in_session must agree with the canonical
    # entity_relations.child_of trial. CSV-row attribution can disagree with
    # time-based classification (e.g. anticipatory licks attributed by the
    # CSV to the upcoming trial but happening physically inside the previous
    # trial). Reconcile so the column matches the relation.
    reconcile_event_trial_numbers(root)

    return new_df


def reconcile_event_trial_numbers(root: str | Path) -> int:
    """Rewrite ``events.trial_number_in_session`` from ``entity_relations.child_of``.

    See ADR-019. The events column is a denormalized convenience whose value
    is canonically determined by the trial whose half-open
    ``[start_time_s, end_time_s)`` window contains the event. After
    ``ingest_entity_relations`` builds the ``child_of`` relations, this
    function joins them back into ``events.parquet`` and overwrites the
    column wherever it disagrees with the canonical assignment.

    Idempotent: calling twice on already-reconciled data is a no-op.
    Events with no ``child_of`` trial (e.g. pre-session timestamps that
    fall outside every interval) are left with ``<NA>``.

    Parameters
    ----------
    root
        Dataset root containing ``tables/events.parquet``,
        ``tables/intervals.parquet``, and ``tables/entity_relations.parquet``.

    Returns
    -------
    int
        Number of event rows whose ``trial_number_in_session`` was updated
        by this call.
    """
    root = Path(root)
    tables_dir = root / "tables"
    events_path = tables_dir / "events.parquet"
    intervals_path = tables_dir / "intervals.parquet"
    relations_path = tables_dir / "entity_relations.parquet"
    # Robust to partial pipeline state: if any input is missing, the
    # canonical assignment doesn't exist yet, so there's nothing to
    # reconcile. Returning 0 makes the function safe to call at any
    # ingest stage.
    if not (events_path.exists() and intervals_path.exists() and relations_path.exists()):
        return 0

    events = pd.read_parquet(events_path)
    intervals = pd.read_parquet(intervals_path)
    relations = pd.read_parquet(relations_path)

    if events.empty or relations.empty:
        return 0

    trial_iv = intervals.loc[
        intervals["interval_type"] == "trial",
        ["interval_id", "trial_number_in_session"],
    ].rename(
        columns={
            "interval_id": "_target_id",
            "trial_number_in_session": "_canonical_trial_num",
        }
    )

    child = relations.loc[
        (relations["source_kind"] == "event")
        & (relations["target_kind"] == "interval")
        & (relations["relation_type"] == "child_of"),
        ["source_id", "target_id"],
    ].rename(columns={"source_id": "event_id", "target_id": "_target_id"})

    canonical = child.merge(trial_iv, on="_target_id", how="left")[
        ["event_id", "_canonical_trial_num"]
    ]

    merged = events.merge(canonical, on="event_id", how="left")

    old_col = events["trial_number_in_session"]
    new_col = merged["_canonical_trial_num"]

    # Only count *real* changes (treat NA == NA as equal).
    both_na = old_col.isna() & new_col.isna()
    same = (old_col == new_col) | both_na
    n_changed = int((~same).sum())

    if n_changed == 0:
        return 0

    events["trial_number_in_session"] = new_col.astype("int64")
    events = conform_to_schema(events, "events")
    events.to_parquet(events_path, index=False)
    update_manifest_table_hash(root, "events")
    return n_changed


def _classify_events_to_trials(
    s_events: pd.DataFrame,
    s_trials: pd.DataFrame,
) -> list[tuple[str, str]]:
    """Return ``[(event_id, trial_interval_id)]`` using ``[start, end)`` semantics.

    For each event, the owning trial is the one whose ``start_time_s`` is the
    largest value ≤ ``event.time_s`` AND whose ``end_time_s > event.time_s``
    (or ``end_time_s`` is NaN, meaning the last unbounded trial).

    Implemented with ``pd.merge_asof`` (O(N log N)) to avoid a nested loop.
    """
    if s_events.empty or s_trials.empty:
        return []

    trials_sorted = (
        s_trials[["interval_id", "start_time_s", "end_time_s"]]
        .sort_values("start_time_s")
        .reset_index(drop=True)
    )
    events_sorted = (
        s_events[["event_id", "time_s"]]
        .sort_values("time_s")
        .reset_index(drop=True)
    )

    # Find the trial whose start is the latest value ≤ event.time_s.
    merged = pd.merge_asof(
        events_sorted,
        trials_sorted,
        left_on="time_s",
        right_on="start_time_s",
        direction="backward",
    )

    # Keep only events inside the half-open window:
    # event belongs to trial if time_s < end_time_s OR end_time_s is NaN.
    inside = merged[
        merged["end_time_s"].isna() | (merged["time_s"] < merged["end_time_s"])
    ]

    return [
        (str(r["event_id"]), str(r["interval_id"]))
        for _, r in inside.iterrows()
        if pd.notna(r["interval_id"])
    ]


def _classify_trials_to_blocks(
    s_trials: pd.DataFrame,
    s_blocks: pd.DataFrame,
) -> list[tuple[str, str]]:
    """Return ``[(trial_interval_id, block_interval_id)]`` via ``[start, end)`` semantics.

    A trial belongs to the block whose ``start_time_s`` is the largest value
    ≤ ``trial.start_time_s`` AND whose ``end_time_s > trial.start_time_s``
    (or ``end_time_s`` is NaN for the last unbounded block).
    """
    if s_trials.empty or s_blocks.empty:
        return []

    blocks_sorted = (
        s_blocks[["interval_id", "start_time_s", "end_time_s"]]
        .sort_values("start_time_s")
        .reset_index(drop=True)
    )
    trials_sorted = (
        s_trials[["interval_id", "start_time_s"]]
        .sort_values("start_time_s")
        .reset_index(drop=True)
    )

    merged = pd.merge_asof(
        trials_sorted,
        blocks_sorted,
        on="start_time_s",
        direction="backward",
        suffixes=("_trial", "_block"),
    )

    inside = merged[
        merged["end_time_s"].isna()
        | (merged["start_time_s"] < merged["end_time_s"])
    ]

    return [
        (str(r["interval_id_trial"]), str(r["interval_id_block"]))
        for _, r in inside.iterrows()
        if pd.notna(r["interval_id_block"])
    ]


def _relation_row(
    *,
    source_kind: str,
    source_id: str,
    target_kind: str,
    target_id: str,
    relation_type: str,
    now: str,
) -> dict:
    return {
        "relation_id": f"{source_id}__{target_id}__{relation_type}",
        "source_kind": source_kind,
        "source_id": source_id,
        "target_kind": target_kind,
        "target_id": target_id,
        "relation_type": relation_type,
        "source_run_id": None,
        "confidence": None,
        "created_at": now,
        "notes": None,
    }


def _build_relations_df(rows: list[dict]) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame(columns=_RELATIONS_COLUMNS)
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Source record map
# ---------------------------------------------------------------------------

_SRM_COLUMNS = [
    "canonical_kind",
    "canonical_id",
    "raw_file_id",
    "source_record_id",
    "ingest_run_id",
    "source_role",
]


def ingest_source_record_map(
    yaml_path: str | Path,
    root: str | Path,
    *,
    project_root: Optional[str | Path] = None,
) -> pd.DataFrame:
    """Map every canonical entity back to its source raw file and row.

    One row per canonical entity (event or interval), tracing it to:

    - **events** → the CSV trial row it was extracted from
      (``source_record_id`` = trial number as string).
    - **trial intervals** → same CSV trial row.
    - **block intervals** → the range of CSV trial rows spanning the block
      (``source_record_id`` = ``"first_trial-last_trial"``).

    ``ingest_run_id`` is ``None`` in Phase 3; Phase 6 will attach
    ``AnalysisRun`` provenance for derived entities.

    Requires ``intervals.parquet``, ``events.parquet``,
    ``raw_files.parquet``, and ``session_source_files.parquet``
    to already exist under ``<root>/tables/``.

    Appended idempotently to ``<root>/tables/source_record_map.parquet``,
    deduplicated on ``canonical_id``.
    """
    yaml_path = Path(yaml_path)
    root = Path(root)
    if project_root is None:
        project_root = yaml_path.parent.parent
    project_root = Path(project_root)

    with open(yaml_path) as fh:
        catalog: dict = yaml.safe_load(fh)

    enrolled: set[str] = {
        a for g in catalog["groups"].values() for a in g.get("animals", [])
    }

    tables_dir = root / "tables"
    sessions = pd.read_parquet(tables_dir / "sessions.parquet")
    raw_files = pd.read_parquet(tables_dir / "raw_files.parquet")
    ssf = pd.read_parquet(tables_dir / "session_source_files.parquet")
    intervals = pd.read_parquet(tables_dir / "intervals.parquet")
    events = pd.read_parquet(tables_dir / "events.parquet")

    # Single-CSV resolver (for non-merged sessions and for run_id lookup).
    sources = _resolve_beh_sources(ssf, raw_files, root)
    # Merge resolver (Pass E4): also used to build the merged trial frame
    # so block intervals get correct trial-range source_record_ids.
    beh_single = _find_beh_csvs(ssf, raw_files, root)
    beh_merged = _resolve_merged_beh_sources(ssf, raw_files, root)

    # Map each on-disk CSV path → its raw_file_id, so per-entity source_ref
    # values (set in Pass E2/E3 to the originating CSV) route to the right
    # raw_file_id. This is the key trick that makes merged-session
    # provenance work without per-entity if/else.
    path_to_raw_file_id: dict[str, str] = {}
    for _, rf in raw_files.iterrows():
        p = Path(rf["original_path"])
        if not p.is_absolute():
            p = data_subpath(root, p)
        path_to_raw_file_id[str(p)] = str(rf["raw_file_id"])

    def _resolve_source_ref_to_abs(src_ref: str) -> str:
        """Normalize a per-entity ``source_ref`` to the same absolute form
        used as keys in ``path_to_raw_file_id``.

        Pre-2026-05-23, this function did a literal string lookup. Clonidine
        ingest writes absolute paths into ``source_ref`` (matched the dict
        keys, lookup succeeded); the photometry ingest writes relative
        paths (lookup silently missed → 1,221 events had no SRM row, which
        broke ``validate_canonical_tables``). Resolving both sides to
        absolute makes the SRM build robust to either convention without
        rewriting historic events.
        """
        p = Path(src_ref)
        if not p.is_absolute():
            p = data_subpath(root, p)
        return str(p)

    rows: list[dict] = []

    for _, session_row in sessions.iterrows():
        animal_id = str(session_row["primary_animal_id"])
        if animal_id not in enrolled:
            continue
        session_id = str(session_row["session_id"])
        info = sources.get(session_id)
        if info is None:
            continue
        run_id = info["ingest_run_id"]

        s_trials = intervals[
            (intervals["session_id"] == session_id)
            & (intervals["interval_type"] == "trial")
        ]
        s_blocks = intervals[
            (intervals["session_id"] == session_id)
            & (intervals["interval_type"] == "block")
        ]
        s_events = events[events["session_id"] == session_id]

        # Trial intervals — one row per trial. raw_file_id resolves per-row
        # via source_ref so merged sessions correctly split between CSV A
        # and CSV B.
        for _, row in s_trials.iterrows():
            rf_id = path_to_raw_file_id.get(
                _resolve_source_ref_to_abs(str(row["source_ref"]))
            )
            if rf_id is None:
                continue
            rows.append(
                {
                    "canonical_kind": "interval",
                    "canonical_id": row["interval_id"],
                    "raw_file_id": rf_id,
                    "source_record_id": str(int(row["trial_number_in_session"])),
                    "ingest_run_id": run_id,
                    "source_role": "created_from",
                }
            )

        # Block intervals — record the trial range over the merged frame
        # (single sessions degenerate to the legacy behavior).
        if not s_blocks.empty and not s_trials.empty:
            loaded = _load_trials_for_session(session_id, beh_single, beh_merged)
            if loaded is not None:
                df_beh, _ = loaded
                df_beh = set_block_by_probability(df_beh)
                for _, blk in s_blocks.iterrows():
                    block_num = int(blk["interval_id"].split("__I")[1]) - _BLOCK_ID_OFFSET
                    block_mask = df_beh["block_id"] == float(block_num)
                    block_trials = df_beh[block_mask]["trial_number"]
                    if block_trials.empty:
                        rec_id = None
                    else:
                        rec_id = f"{int(block_trials.min())}-{int(block_trials.max())}"
                    blk_rf_id = path_to_raw_file_id.get(
                        _resolve_source_ref_to_abs(str(blk["source_ref"]))
                    )
                    if blk_rf_id is None:
                        continue
                    rows.append(
                        {
                            "canonical_kind": "interval",
                            "canonical_id": blk["interval_id"],
                            "raw_file_id": blk_rf_id,
                            "source_record_id": rec_id,
                            "ingest_run_id": run_id,
                            "source_role": "created_from",
                        }
                    )

        # Events — one row per event, pointing to its CSV trial row's raw_file.
        for _, ev in s_events.iterrows():
            ev_rf_id = path_to_raw_file_id.get(
                _resolve_source_ref_to_abs(str(ev["source_ref"]))
            )
            if ev_rf_id is None:
                continue
            rows.append(
                {
                    "canonical_kind": "event",
                    "canonical_id": ev["event_id"],
                    "raw_file_id": ev_rf_id,
                    "source_record_id": str(int(ev["trial_number_in_session"])),
                    "ingest_run_id": run_id,
                    "source_role": "created_from",
                }
            )

    new_df = _build_srm_df(rows)
    path = tables_dir / "source_record_map.parquet"
    merged = _append_dedup(path, new_df, "canonical_id")
    merged = conform_to_schema(merged, "source_record_map")
    merged.to_parquet(path, index=False)
    update_manifest_table_hash(root, "source_record_map")
    return new_df


def _build_srm_df(rows: list[dict]) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame(columns=_SRM_COLUMNS)
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Manifest update — Phase 3 table hashes
# ---------------------------------------------------------------------------


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def update_manifest_table_hash(root: Path, table_name: str) -> None:
    """Refresh ``dataset_manifest.json`` with the current hash of *table_name*.

    Phase 3 ingest functions call this after writing each Parquet so the
    manifest tracks the live hash of every canonical table — Phase 4's
    view-freshness check (and any future ``StaleViewError`` logic) joins
    against ``table_hashes`` for these source tables.
    """
    root = Path(root)
    # Manifest is a sibling of tables/ at the data root per the spec File layout
    # (ADR-011).
    manifest_path = root / "dataset_manifest.json"
    table_path = root / "tables" / f"{table_name}.parquet"
    if not table_path.is_file():
        return
    digest = _sha256_file(table_path)

    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text())
    else:
        manifest = {
            "dataset_id": "gruber_lab_argus",
            "schema_version": "0.35",
            "ingested_catalogs": [],
            "created_at": datetime.now(timezone.utc).isoformat(),
            "table_hashes": {},
            "software_version": "argus-0.35-phase-3",
        }
    manifest.setdefault("table_hashes", {})
    manifest["table_hashes"][table_name] = digest
    manifest["last_built_at"] = datetime.now(timezone.utc).isoformat()
    # Bump software version to reflect Phase 3 contents once any Phase 3
    # table is hashed; Phase 2 manifests pre-existed at "phase-2".
    manifest["software_version"] = "argus-0.35-phase-3"
    manifest_path.write_text(json.dumps(manifest, indent=2))
