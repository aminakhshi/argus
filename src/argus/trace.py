"""Per-sample provenance tracing (Phase 8).

# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Required public methods on Dataset" line 531
# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"functional API" line 960
# SPEC: CODE_EXAMPLES_v0.35.md §"Tracing one photometry sample back to raw files" lines 777-788
# SPEC: IMPLEMENTATION_CONTRACT_v0.35.md §"Traceability tests" lines 364, 367
# SPEC: ANALYSIS_OPERATIONS_v0.35.md §"Datapoint traceability" lines 729-743
# SPEC: DATA_ARCHITECTURE_v0.35.md §"source_record_map.parquet" lines 1002-1015

``trace_sample`` answers "where did this one number come from?" for any cell
of a :class:`~argus.loaders.SnippetBatch`. It is the canonical traceability
surface the spec asks to be implemented *early and fully*
(``ARGUS_v0.35_DOCUMENTATION.md`` line 6981) — never folder paths, only typed
IDs (hard rules #3, #4).

Return contract — the **union** of the two canonical lists, which do not
contradict (one names ``grid_id``/``projection_id``, the other names
``anchor_event_id``/``clock_transform_id``). Returning the union satisfies
both the CODE_EXAMPLES "Expected contents" block and the IMPLEMENTATION_CONTRACT
traceability test #1::

    entity_id                 stream_id              session_id
    animal_id                 absolute_session_time_s
    anchor_event_id           grid_id                projection_id
    signal_source_file_id     behavior_source_file_id
    alignment_id              clock_transform_id

Resolution sources (no signal math, no row-position identity):

- Batch-carried (no I/O): ``entity_id``, ``session_id``, ``anchor_event_id``,
  ``grid_id``, ``projection_id``, ``absolute_session_time_s``; and from
  ``batch.source_map`` (keyed by the *identity* tuple ``(entity_id,
  stream_name)``, never row position): ``stream_id``, ``signal_source_file_id``
  (the photometry raw file), ``alignment_id``.
- ``sessions.parquet`` → ``animal_id``.
- ``source_record_map.parquet`` → ``behavior_source_file_id`` (the raw file the
  anchor entity was ``created_from`` — per-entity, so it disambiguates a
  session with >1 behavior file).
- ``clock_sources`` + ``clock_transforms`` → ``clock_transform_id`` (the
  session's photometry-clock → canonical-clock transform).

Phase-8 subtract-pass (2026-05-30 Block 1 contract):

- ``group_id`` (the looser trace-chain narrative at
  ANALYSIS_OPERATIONS line 742, not the canonical return block) is **not**
  returned — ``DEFERRED #26``.
- ``clock_transform_id`` resolves the **photometry** source clock only (the
  sole modality present); stream-modality → clock_type generalization is
  multi-clock work (``DEFERRED #18``).
- The "containing trial/block interval if requested" hop
  (ANALYSIS_OPERATIONS line 738) is the separate :meth:`Dataset.interval_at`
  method, not part of this dict.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from argus.tables import read_table

if TYPE_CHECKING:
    from argus.dataset import Dataset
    from argus.loaders import SnippetBatch

__all__ = ["trace_sample"]


def _resolve_stream_index(stream, stream_ids: list[str]) -> tuple[int, str]:
    """Map *stream* (a name in ``stream_ids`` or an int column index) → (index, name)."""
    if isinstance(stream, (int, np.integer)) and not isinstance(stream, bool):
        idx = int(stream)
        if not (0 <= idx < len(stream_ids)):
            raise IndexError(
                f"trace_sample stream index {idx} out of range for "
                f"{len(stream_ids)} stream(s)."
            )
        return idx, stream_ids[idx]
    if stream in stream_ids:
        idx = stream_ids.index(stream)
        return idx, stream_ids[idx]
    raise ValueError(
        f"trace_sample got unknown stream={stream!r}; "
        f"batch streams are {stream_ids}."
    )


def _source_map_row(batch: "SnippetBatch", entity_id, stream_name):
    """Identity-keyed lookup of the ``(entity_id, stream_name)`` source-map row.

    Filters by the identity tuple — never by row position (hard rule #3).
    Duplicate entity rows (same event twice in a Selection) carry identical
    source columns, so ``.iloc[0]`` is unambiguous.
    """
    sm = batch.source_map
    match = sm[(sm["entity_id"] == entity_id) & (sm["stream_name"] == stream_name)]
    if len(match) == 0:
        raise ValueError(
            f"No source_map row for entity_id={entity_id!r} "
            f"stream_name={stream_name!r}; batch is internally inconsistent."
        )
    return match.iloc[0]


def _behavior_source_file_id(ds: "Dataset", entity_id) -> str | None:
    """The raw file the anchor entity was ``created_from`` (``source_record_map``).

    Per-entity lineage (DATA_ARCHITECTURE line 1002-1015) — disambiguates a
    session that has more than one behavior file. ``None`` when the table is
    absent or carries no ``created_from`` row for the entity.
    """
    try:
        srm = read_table(ds.root, "source_record_map")
    except FileNotFoundError:
        return None
    rows = srm[
        (srm["canonical_id"] == entity_id)
        & (srm["source_role"] == "created_from")
    ]
    if len(rows) == 0:
        return None
    return str(rows.iloc[0]["raw_file_id"])


def _clock_transform_id(ds: "Dataset", session_id) -> str | None:
    """The session's photometry-clock → canonical-clock transform id.

    Resolves the photometry source clock (``clock_sources.clock_type ==
    'photometry'``), then the ``clock_transforms`` row whose
    ``source_clock_id`` is that clock. ``None`` when either table is absent or
    the session has no photometry clock / transform. Multi-modal source-clock
    resolution is ``DEFERRED #18``.
    """
    try:
        clock_sources = read_table(ds.root, "clock_sources")
        clock_transforms = read_table(ds.root, "clock_transforms")
    except FileNotFoundError:
        return None
    photo = clock_sources[
        (clock_sources["session_id"] == session_id)
        & (clock_sources["clock_type"] == "photometry")
    ]
    if len(photo) == 0:
        return None
    photo_clock_id = photo.iloc[0]["clock_id"]
    transforms = clock_transforms[
        (clock_transforms["session_id"] == session_id)
        & (clock_transforms["source_clock_id"] == photo_clock_id)
    ]
    if len(transforms) == 0:
        return None
    return str(transforms.iloc[0]["clock_transform_id"])


def trace_sample(
    ds: "Dataset",
    batch: "SnippetBatch",
    *,
    entity_index: int,
    stream,
    time_index: int,
) -> dict:
    """Trace one snippet sample back to its source files and IDs.

    Implements :meth:`argus.dataset.Dataset.trace_sample`. See the module
    docstring for the 12-key return contract and resolution sources.

    Parameters
    ----------
    ds
        The dataset the *batch* was loaded from (provides table access).
    batch
        A :class:`~argus.loaders.SnippetBatch` from :meth:`Dataset.snippets`.
    entity_index
        Row index into ``batch`` (0 ≤ i < n_entities).
    stream
        A stream name in ``batch.stream_ids`` or an int column index.
    time_index
        Sample index into ``batch.time_axis_s`` (0 ≤ k < n_timepoints).

    Returns
    -------
    dict
        The 12 traceability fields (see module docstring). All values are
        plain ``str``/``float``/``None`` — never numpy scalars or paths.

    Raises
    ------
    IndexError
        If *entity_index*, *time_index*, or an int *stream* is out of range.
    ValueError
        If *stream* names no column in the batch.
    """
    n_entities = len(batch.entity_ids)
    n_time = len(batch.time_axis_s)
    if not (0 <= entity_index < n_entities):
        raise IndexError(
            f"trace_sample entity_index {entity_index} out of range for "
            f"{n_entities} entit{'y' if n_entities == 1 else 'ies'}."
        )
    if not (0 <= time_index < n_time):
        raise IndexError(
            f"trace_sample time_index {time_index} out of range for "
            f"{n_time} timepoint(s)."
        )

    stream_ids = list(batch.stream_ids)
    _, stream_name = _resolve_stream_index(stream, stream_ids)

    entity_id = batch.entity_ids[entity_index]
    session_id = batch.session_ids[entity_index]
    anchor_event_id = (
        None
        if batch.anchor_event_ids is None
        else batch.anchor_event_ids[entity_index]
    )
    absolute_session_time_s = float(
        batch.anchor_times_s[entity_index] + batch.time_axis_s[time_index]
    )

    sm_row = _source_map_row(batch, entity_id, stream_name)

    # animal_id from sessions.parquet.
    sessions = read_table(ds.root, "sessions")
    animal_match = sessions[sessions["session_id"] == session_id]
    animal_id = (
        str(animal_match.iloc[0]["primary_animal_id"])
        if len(animal_match) and animal_match.iloc[0]["primary_animal_id"] is not None
        else None
    )

    return {
        "entity_id": str(entity_id),
        "stream_id": str(sm_row["stream_id"]),
        "session_id": str(session_id),
        "animal_id": animal_id,
        "absolute_session_time_s": absolute_session_time_s,
        "anchor_event_id": None if anchor_event_id is None else str(anchor_event_id),
        "grid_id": None if batch.grid_id is None else str(batch.grid_id),
        "projection_id": (
            None if batch.projection_id is None else str(batch.projection_id)
        ),
        "signal_source_file_id": (
            None if sm_row["raw_file_id"] is None else str(sm_row["raw_file_id"])
        ),
        "behavior_source_file_id": _behavior_source_file_id(ds, entity_id),
        "alignment_id": (
            None if sm_row["alignment_id"] is None else str(sm_row["alignment_id"])
        ),
        "clock_transform_id": _clock_transform_id(ds, session_id),
    }
