"""Read-side provenance / traceability accessors on ``Dataset`` (Phase 8).

# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Required public methods on Dataset" lines 527-532
# SPEC: ANALYSIS_OPERATIONS_v0.35.md §"Datapoint traceability" lines 729-751
# SPEC: CODE_EXAMPLES_v0.35.md §"Checking which files produced a session" lines 739-745
# SPEC: CODE_EXAMPLES_v0.35.md §"Finding the trial/block for an arbitrary photometry time" lines 790-797
# SPEC: DATA_ARCHITECTURE_v0.35.md §"source_record_map.parquet" lines 1002-1015

These complete the datapoint-traceability surface alongside
:func:`argus.trace.trace_sample`. All return typed IDs / canonical-table rows —
never folder paths (hard rules #3, #4). Read-only: every accessor reads
canonical tables through :func:`argus.tables.read_table`; none write.

Phase-8 subtract-pass (2026-05-30 Block-1 contract):

- ``source_map`` supports ``event`` / ``interval`` / ``block`` selections (the
  signal-anchoring kinds); ``trial`` / ``session`` / ``animal`` raise
  ``NotImplementedError`` with a pointer. With ``streams=None`` it returns
  behavior-side lineage only.
- ``trace_entity`` resolves ``event`` and ``interval`` entities (the canonical
  entity tables that ``source_record_map`` covers); its dict is the
  entity-level analog of ``trace_sample`` (the spec gives only the signature).
- No caching; every call reads fresh.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Iterable, Optional

import pandas as pd

from argus.tables import read_table

if TYPE_CHECKING:
    from argus.dataset import Dataset
    from argus.selection import Selection

__all__ = [
    "raw_files",
    "source_files",
    "source_map",
    "trace_entity",
    "interval_at",
]


# ---------------------------------------------------------------------------
# raw_files / source_files
# ---------------------------------------------------------------------------


def raw_files(
    ds: "Dataset",
    *,
    session_id: Optional[str] = None,
    animal_id: Optional[str] = None,
    modality: Optional[str] = None,
) -> pd.DataFrame:
    """Return ``raw_files.parquet`` rows, optionally scoped.

    SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` line 527.

    ``modality`` filters the ``raw_files.modality`` column directly.
    ``session_id`` / ``animal_id`` scope to files *linked* to those sessions
    via ``session_source_files`` (and ``sessions`` for the animal → session
    hop) — i.e. the files that actually produced the session(s), not the
    unreliable ``animal_id_claimed`` column.
    """
    raw = read_table(ds.root, "raw_files")
    if modality is not None:
        raw = raw[raw["modality"] == modality]

    if session_id is not None or animal_id is not None:
        ssf = read_table(ds.root, "session_source_files")[["session_id", "raw_file_id"]]
        if animal_id is not None:
            sessions = read_table(ds.root, "sessions")
            sess_ids = set(
                sessions.loc[
                    sessions["primary_animal_id"] == animal_id, "session_id"
                ].tolist()
            )
            ssf = ssf[ssf["session_id"].isin(sess_ids)]
        if session_id is not None:
            ssf = ssf[ssf["session_id"] == session_id]
        linked = set(ssf["raw_file_id"].tolist())
        raw = raw[raw["raw_file_id"].isin(linked)]

    return raw.reset_index(drop=True)


def source_files(
    ds: "Dataset",
    session_id: str,
    *,
    role: Optional[str] = None,
) -> pd.DataFrame:
    """Return the raw files that produced *session_id* (with link metadata).

    SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` line 528;
    ``CODE_EXAMPLES_v0.35.md`` lines 739-745 ("output includes behavior,
    photometry, video, sync ... files with confidence and link method").

    Joins ``session_source_files`` (role, confidence, link_method) with
    ``raw_files`` (modality, file_kind, original_filename, content hash) on
    ``raw_file_id``. ``role`` filters to one source role
    (e.g. ``'primary_behavior'``, ``'photometry'``).
    """
    ssf = read_table(ds.root, "session_source_files")
    ssf = ssf[ssf["session_id"] == session_id]
    if role is not None:
        ssf = ssf[ssf["role"] == role]

    raw = read_table(ds.root, "raw_files")
    raw_cols = [
        c
        for c in ("raw_file_id", "modality", "file_kind", "original_filename",
                  "content_hash_sha256", "status")
        if c in raw.columns
    ]
    merged = ssf.merge(raw[raw_cols], on="raw_file_id", how="left")
    return merged.reset_index(drop=True)


# ---------------------------------------------------------------------------
# source_map
# ---------------------------------------------------------------------------


def _entity_id_col_and_table(ds: "Dataset", kind: str) -> tuple[str, pd.DataFrame]:
    """(id_column, source DataFrame) for an entity *kind* that carries session_id."""
    if kind == "event":
        return "event_id", read_table(ds.root, "events")
    if kind in ("interval", "block"):
        return "interval_id", read_table(ds.root, "intervals")
    raise NotImplementedError(
        f"source_map(...) supports event/interval/block selections; got "
        f"kind={kind!r}. trial/session/animal source maps are deferred."
    )


def source_map(
    ds: "Dataset",
    selection: "Selection",
    streams: Optional[Iterable[str]] = None,
) -> pd.DataFrame:
    """Per-entity (× per-stream) source lineage for *selection*.

    SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` line 529;
    ``ANALYSIS_OPERATIONS_v0.35.md`` line 161 — "which raw behavior file, which
    raw signal file, which ingest run, and which alignment transform produced
    each row/stream combination".

    With ``streams=None`` returns one row per entity with the behavior-side
    lineage (``behavior_source_file_id`` + ``ingest_run_id`` via
    ``source_record_map`` ``created_from``). With ``streams`` given, expands to
    one row per (entity, stream) adding ``stream_id``,
    ``signal_source_file_id`` (the photometry raw file), and ``alignment_id``.
    Rows preserve the input selection's entity order.
    """
    id_col, src = _entity_id_col_and_table(ds, selection.kind)
    entity_ids = [str(x) for x in selection.ids]
    session_of = dict(
        zip(src[id_col].astype(str), src["session_id"].astype(str))
    )

    # Behavior-side lineage: source_record_map created_from per entity.
    beh_file: dict[str, object] = {}
    beh_run: dict[str, object] = {}
    try:
        srm = read_table(ds.root, "source_record_map")
        cf = srm[srm["source_role"] == "created_from"]
        cf = cf[cf["canonical_id"].isin(entity_ids)]
        beh_file = dict(zip(cf["canonical_id"].astype(str), cf["raw_file_id"]))
        if "ingest_run_id" in cf.columns:
            beh_run = dict(zip(cf["canonical_id"].astype(str), cf["ingest_run_id"]))
    except FileNotFoundError:
        pass

    stream_names = None if streams is None else list(streams)

    # When streams are requested, prebuild per-session signal-file + stream
    # lookups (photometry raw file via session_source_files; physical stream_id
    # + alignment_id via streams.parquet).
    sig_file_of_session: dict[str, object] = {}
    stream_rows: dict[tuple[str, str], pd.Series] = {}
    if stream_names:
        sessions_in_scope = {
            session_of[e] for e in entity_ids if e in session_of
        }
        try:
            raw = read_table(ds.root, "raw_files")
            ssf = read_table(ds.root, "session_source_files")
            photo = ssf.merge(
                raw[raw["file_kind"] == "photometry_raw"][["raw_file_id"]],
                on="raw_file_id",
            )
            sig_file_of_session = dict(
                zip(photo["session_id"].astype(str), photo["raw_file_id"])
            )
        except FileNotFoundError:
            pass
        streams_df = read_table(ds.root, "streams")
        in_scope = streams_df[
            streams_df["session_id"].isin(sessions_in_scope)
            & streams_df["stream_name"].isin(stream_names)
        ]
        for _, row in in_scope.iterrows():
            stream_rows[(str(row["session_id"]), str(row["stream_name"]))] = row

    out_rows: list[dict] = []
    for entity_id in entity_ids:
        session_id = session_of.get(entity_id)
        base = {
            "entity_id": entity_id,
            "session_id": session_id,
            "behavior_source_file_id": beh_file.get(entity_id),
            "ingest_run_id": beh_run.get(entity_id),
        }
        if not stream_names:
            out_rows.append(base)
            continue
        for stream_name in stream_names:
            row = stream_rows.get((str(session_id), str(stream_name)))
            out_rows.append(
                {
                    **base,
                    "stream_name": stream_name,
                    "stream_id": None if row is None else str(row["stream_id"]),
                    "signal_source_file_id": sig_file_of_session.get(session_id),
                    "alignment_id": None if row is None else str(row["alignment_id"]),
                }
            )

    return pd.DataFrame(out_rows)


# ---------------------------------------------------------------------------
# trace_entity
# ---------------------------------------------------------------------------


def trace_entity(ds: "Dataset", entity_id: str) -> dict:
    """Trace a canonical entity back to its session, animal, and source file.

    SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` line 530.

    Entity-level analog of :func:`argus.trace.trace_sample`. Resolves an
    ``event`` or ``interval`` entity (the canonical entity tables that
    ``source_record_map`` covers) and returns a dict::

        entity_id, canonical_kind, session_id, animal_id,
        source_file_id, ingest_run_id,
        + event:    time_s, event_type
        + interval: start_time_s, end_time_s, interval_type

    Raises ``ValueError`` if *entity_id* names no event or interval.
    """
    entity_id = str(entity_id)

    events = read_table(ds.root, "events")
    ev = events[events["event_id"].astype(str) == entity_id]
    if len(ev):
        row = ev.iloc[0]
        kind = "event"
        type_fields = {
            "time_s": float(row["time_s"]),
            "event_type": (
                None if pd.isna(row.get("event_type")) else str(row["event_type"])
            ),
        }
    else:
        intervals = read_table(ds.root, "intervals")
        iv = intervals[intervals["interval_id"].astype(str) == entity_id]
        if not len(iv):
            raise ValueError(
                f"trace_entity: no event or interval with id {entity_id!r}."
            )
        row = iv.iloc[0]
        kind = "interval"
        end = row.get("end_time_s")
        type_fields = {
            "start_time_s": float(row["start_time_s"]),
            "end_time_s": None if pd.isna(end) else float(end),
            "interval_type": (
                None if pd.isna(row.get("interval_type"))
                else str(row["interval_type"])
            ),
        }

    session_id = str(row["session_id"])
    sessions = read_table(ds.root, "sessions")
    sess = sessions[sessions["session_id"] == session_id]
    animal_id = (
        str(sess.iloc[0]["primary_animal_id"])
        if len(sess) and sess.iloc[0]["primary_animal_id"] is not None
        else None
    )

    source_file_id = None
    ingest_run_id = None
    try:
        srm = read_table(ds.root, "source_record_map")
        cf = srm[
            (srm["canonical_id"].astype(str) == entity_id)
            & (srm["source_role"] == "created_from")
        ]
        if len(cf):
            source_file_id = (
                None if pd.isna(cf.iloc[0]["raw_file_id"])
                else str(cf.iloc[0]["raw_file_id"])
            )
            if "ingest_run_id" in cf.columns and not pd.isna(cf.iloc[0]["ingest_run_id"]):
                ingest_run_id = str(cf.iloc[0]["ingest_run_id"])
    except FileNotFoundError:
        pass

    return {
        "entity_id": entity_id,
        "canonical_kind": kind,
        "session_id": session_id,
        "animal_id": animal_id,
        "source_file_id": source_file_id,
        "ingest_run_id": ingest_run_id,
        **type_fields,
    }


# ---------------------------------------------------------------------------
# interval_at
# ---------------------------------------------------------------------------


def interval_at(
    ds: "Dataset",
    session_id: str,
    time_s: float,
    *,
    interval_type: str,
) -> "Selection":
    """Return the *interval_type* interval of *session_id* containing *time_s*.

    SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` line 532;
    ``CODE_EXAMPLES_v0.35.md`` lines 790-797. The interval convention is
    **half-open** ``[start_time_s, end_time_s)`` — ``time == start`` is inside,
    ``time == end`` is not (``ANALYSIS_OPERATIONS_v0.35.md`` line 341).

    Returns an interval :class:`~argus.selection.Selection` with the matching
    interval ids (0 or 1 under non-overlapping intervals; all matches if the
    data overlaps). A NULL ``end_time_s`` is treated as open-ended (contains
    any ``time_s >= start``).
    """
    intervals = read_table(ds.root, "intervals")
    same = intervals[
        (intervals["session_id"] == session_id)
        & (intervals["interval_type"] == interval_type)
        & (intervals["start_time_s"] <= time_s)
    ]
    end = same["end_time_s"]
    contains = end.isna() | (time_s < end)
    hits = same[contains]
    return ds.selection_from_ids(
        "interval",
        hits["interval_id"].to_numpy(),
        label=f"interval_at({session_id},{time_s},{interval_type})",
    )
