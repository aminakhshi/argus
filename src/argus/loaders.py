"""Public signal loaders (Phase 8 step C).

# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Dataset" lines 132-133
# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"SnippetBatch" lines 144-160
# SPEC: ANALYSIS_OPERATIONS_v0.35.md §"Snippets" lines 354-372
# SPEC: ANALYSIS_OPERATIONS_v0.35.md §"SnippetBatch" lines 140-160
# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"Required failure checks" line 564

The first canonical user-facing reader on top of the Phase 8 session
store. Reads aligned signal data through the canonical surface so
notebooks never touch ``h5py`` / ``pd.read_parquet`` directly (hard
rule #4).

Phase-8 subtract-pass (2026-05-28 Block 1 contract, v1):

- **Event-anchored selections only.** Interval/trial selections raise
  ``NotImplementedError`` with a pointer to the deferred trigger.
- **Ad-hoc window only.** ``grid`` / ``projection`` registries are
  deferred; ``grid_id="_ad_hoc_window_v1"`` is a sentinel and
  ``projection_id=None``.
- **No projection cache, no PolicySet.** Single ``alignment_policy``
  string until the bundle ships.
- **Default alignment_policy='approved_only'** per spec line 133.
  ``'allow_provisional'`` is an explicit opt-in for today's data
  (every ``photometry_mp_pilot`` session is provisional and no
  ``approve_alignment(...)`` workflow exists yet — `DEFERRED #22`).
- **No signal math.** Raw stream samples are sliced by index from the
  session store — no resampling, no filtering, no preprocessing
  (hard rule #1).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import numpy as np
import pandas as pd

from argus.errors import AlignmentNotApprovedError, ProjectionRequiredError
from argus.store import SessionStoreReader
from argus.tables import read_table

if TYPE_CHECKING:
    from argus.dataset import Dataset
    from argus.selection import Selection

__all__ = ["SnippetBatch", "SegmentBatch"]


_AD_HOC_GRID_ID = "_ad_hoc_window_v1"

# Alignment policies recognized by snippets(). Spec semantics:
# - 'approved_only' / 'strict' → status must be 'approved'
# - 'allow_provisional'        → status in {'approved', 'provisional'}; 'failed' rejected
# All three reject 'failed'.
_POLICY_ACCEPTED_STATUSES: dict[str, frozenset[str]] = {
    "approved_only": frozenset({"approved"}),
    "strict": frozenset({"approved"}),
    "allow_provisional": frozenset({"approved", "provisional"}),
}


# NOTE (S13/PH8-07, DEFERRED #35): `frozen=True` is deliberate-for-now. ADR-024 / the
# spec intend SnippetBatch as the *mutable* batch, but no consumer mutates it today
# (snippets returns it read-only; the deferred projection layer #25 must *rebuild*, not
# mutate, per ADR-035). Drop `frozen` only when a real in-place mutator lands.
# (SegmentBatch frozen IS correct.)
@dataclass(frozen=True)
class SnippetBatch:
    """Fixed-shape signal snippets aligned to per-entity anchor times.

    SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §"SnippetBatch"
    lines 144-160 + ``ANALYSIS_OPERATIONS_v0.35.md`` §"SnippetBatch"
    lines 140-160 (12-field canonical shape, ADR-024).

    Shape contract::

        data.shape == (len(entity_ids), len(stream_ids), len(time_axis_s))
        valid_mask.shape == data.shape

    Attributes
    ----------
    data
        Float64. ``nan`` where ``valid_mask`` is False.
    valid_mask
        Bool. ``False`` for samples that fall outside the source stream's
        recorded range (before sample 0 or after the last sample).
    entity_ids
        One id per snippet row (e.g. ``event_id`` for event selections).
        Preserves the input :class:`Selection` order exactly.
    stream_ids
        One ``streams.parquet.stream_id`` per snippet column.
    session_ids
        One per entity; same length as ``entity_ids``.
    time_axis_s
        Window-relative time (seconds). Shared across all entities + streams.
    anchor_times_s
        Absolute session-time of each entity's anchor.
    anchor_event_ids
        Source event id per entity for event selections; ``None`` for
        interval/trial selections (deferred).
    grid_id
        The registered grid's ``grid_id`` when ``snippets(..., grid=...)`` is
        used; ``"_ad_hoc_window_v1"`` for an ad-hoc ``window=`` call (ADR-035).
    projection_id
        Always ``None`` in v1 (no projection applied; the projection step is
        the next Phase-8 deliverable).
    source_map
        One row per (entity_id, stream_id) joining ``entity_id``,
        ``session_id``, ``stream_id``, ``raw_file_id``, ``alignment_id``,
        ``ingest_run_id``.
    provenance
        Free-form dict capturing the call's resolved parameters (window,
        alignment_policy, argus version, per-stream sample rates).
    """

    data: np.ndarray
    valid_mask: np.ndarray
    entity_ids: np.ndarray
    stream_ids: list[str]
    session_ids: np.ndarray
    time_axis_s: np.ndarray
    anchor_times_s: np.ndarray
    anchor_event_ids: np.ndarray | None
    grid_id: str
    projection_id: str | None
    source_map: pd.DataFrame
    provenance: dict = field(default_factory=dict)


def _snippets_impl(
    ds: "Dataset",
    selection: "Selection",
    streams: list[str] | tuple[str, ...],
    *,
    anchor: str = "self",
    window: tuple[float, float] = (-1.0, 1.0),
    grid: "str | object | None" = None,
    sample_rate_hz: float | None = None,
    alignment_policy: str = "approved_only",
) -> SnippetBatch:
    """Internal implementation of :meth:`argus.dataset.Dataset.snippets`.

    See :class:`SnippetBatch` for the return contract and the module
    docstring for v1's subtract-pass scope.

    When *grid* is given (a registered ``grid_id`` string or a
    :class:`~argus.grids.GridSpec`), the window, sample rate, and fixed length
    come from the grid and the output ``grid_id`` is the grid's id. The grid's
    ``sample_rate_hz`` must equal the stream's native rate — otherwise
    resampling would be required, which raises
    :class:`~argus.errors.ProjectionRequiredError` (the projection step is not
    yet shipped). With ``grid=None`` the legacy ad-hoc window is used and
    ``grid_id`` is ``"_ad_hoc_window_v1"`` (ADR-035).
    """
    # ------------------------------------------------------------------
    # Argument validation (fail loudly before doing any I/O).
    # ------------------------------------------------------------------
    if selection.kind != "event":
        raise NotImplementedError(
            f"snippets(...) v1 supports event selections only; got "
            f"kind={selection.kind!r}. Interval/trial anchors land when "
            f"named-anchor resolution via task schemas does (Phase 8 "
            f"step D / Phase 9 gate)."
        )
    if anchor != "self":
        raise NotImplementedError(
            f"snippets(...) v1 supports anchor='self' only; got "
            f"anchor={anchor!r}. Non-'self' anchors require interval/trial "
            f"selections, which are deferred."
        )
    if alignment_policy not in _POLICY_ACCEPTED_STATUSES:
        raise ValueError(
            f"Unknown alignment_policy={alignment_policy!r}. "
            f"Valid: {sorted(_POLICY_ACCEPTED_STATUSES)}."
        )
    if sample_rate_hz is not None:
        raise NotImplementedError(
            "snippets(..., sample_rate_hz=...) (resampling) is deferred; "
            "pass a named grid= instead (the grid carries the target rate)."
        )

    # Resolve a named grid (str → registry lookup; GridSpec → as-is). The grid
    # carries window + sample rate + fixed length; passing an explicit
    # non-default window alongside a grid is a conflict (the grid would win and
    # silently ignore the window arg — fail loud instead).
    grid_spec = None
    if grid is not None:
        grid_spec = ds.grid(grid) if isinstance(grid, str) else grid
        if getattr(grid_spec, "grid_type", None) != "sampled_time_axis":
            raise NotImplementedError(
                f"snippets(..., grid=...) supports grid_type="
                f"'sampled_time_axis' only; got "
                f"{getattr(grid_spec, 'grid_type', None)!r}. bin_edges / "
                f"normalized_interval are deferred "
                f"(docs/dev/ARGUS_v0.35_DEFERRED.md #23)."
            )
        if tuple(window) != (-1.0, 1.0):
            raise ValueError(
                f"Pass either window= or grid=, not both: the grid "
                f"{grid_spec.grid_id!r} carries its own window "
                f"{tuple(grid_spec.window)}."
            )
        window = tuple(grid_spec.window)

    if len(window) != 2 or window[1] <= window[0]:
        raise ValueError(
            f"window must be a (t0, t1) pair with t1 > t0; got {window!r}."
        )

    stream_names = list(streams)
    if not stream_names:
        raise ValueError("snippets(...) requires at least one stream name.")

    # ------------------------------------------------------------------
    # Resolve entities → (entity_id, session_id, anchor_time_s).
    # ------------------------------------------------------------------
    entity_rows = selection.table(["event_id", "session_id", "time_s"])
    entity_ids = entity_rows["event_id"].to_numpy()
    session_ids = entity_rows["session_id"].to_numpy()
    anchor_times = entity_rows["time_s"].to_numpy(dtype=np.float64)
    n_entities = len(entity_ids)

    if n_entities == 0:
        raise ValueError(
            "snippets(...) called on an empty Selection."
        )

    unique_sessions = sorted(set(session_ids.tolist()))

    # ------------------------------------------------------------------
    # Resolve (session, stream_name) → streams.parquet row.
    # ------------------------------------------------------------------
    streams_df = read_table(ds.root, "streams")
    in_scope = streams_df[
        streams_df["session_id"].isin(unique_sessions)
        & streams_df["stream_name"].isin(stream_names)
    ]

    # Build a (session_id, stream_name) → row lookup; require uniqueness.
    stream_row_lookup: dict[tuple[str, str], pd.Series] = {}
    for session_id in unique_sessions:
        for stream_name in stream_names:
            match = in_scope[
                (in_scope["session_id"] == session_id)
                & (in_scope["stream_name"] == stream_name)
            ]
            if len(match) == 0:
                raise ValueError(
                    f"No streams.parquet row for session={session_id!r} "
                    f"stream_name={stream_name!r}."
                )
            if len(match) > 1:
                raise ValueError(
                    f"Multiple streams.parquet rows for session="
                    f"{session_id!r} stream_name={stream_name!r}; "
                    f"expected exactly one."
                )
            stream_row_lookup[(session_id, stream_name)] = match.iloc[0]

    # ``SnippetBatch.stream_ids`` is the column label list — one entry
    # per requested stream. We use the catalog channel name (the user's
    # input) rather than the session-prefixed physical PK from
    # ``streams.parquet`` because the physical id varies per session;
    # the source_map carries the per-(entity, stream) physical id for
    # traceability.
    stream_ids = list(stream_names)

    # ------------------------------------------------------------------
    # Enforce alignment_policy against session_alignment.parquet.
    # ------------------------------------------------------------------
    sa = read_table(ds.root, "session_alignment")
    sa_lookup = {
        row["session_id"]: row
        for _, row in sa.iterrows()
        if row["session_id"] in unique_sessions
    }
    accepted = _POLICY_ACCEPTED_STATUSES[alignment_policy]
    for session_id in unique_sessions:
        if session_id not in sa_lookup:
            raise AlignmentNotApprovedError(
                f"Session {session_id!r} has no session_alignment row; "
                f"snippets(...) refuses to load."
            )
        status = sa_lookup[session_id]["status"]
        if status not in accepted:
            raise AlignmentNotApprovedError(
                f"Session {session_id!r} has alignment status={status!r}, "
                f"which is not accepted by alignment_policy="
                f"{alignment_policy!r} (accepted: {sorted(accepted)})."
            )

    # Per-session affine clock transform (ADR-039): map a session-time anchor
    # onto the stream's device-local clock before slicing —
    #   device_time_s = scale * session_time_s + offset_s
    # Streams are stored in device-local time (ingest/photometry.py); events
    # and anchors are in the canonical session clock (DATA_ARCHITECTURE §15).
    # A missing/NaN scale (e.g. a pre-ADR-039 materialized table) falls back to
    # identity (scale=1, offset=0) — the prior, transform-free behavior.
    session_transform: dict[str, tuple[float, float]] = {}
    for session_id in unique_sessions:
        row = sa_lookup[session_id]
        sc = row["scale"] if "scale" in row.index else float("nan")
        if pd.isna(sc):
            session_transform[session_id] = (1.0, 0.0)
        else:
            off = row["offset_s"]
            session_transform[session_id] = (
                float(sc),
                float(off) if pd.notna(off) else 0.0,
            )

    # ------------------------------------------------------------------
    # Resolve session-store paths and read each stream once per session.
    # ------------------------------------------------------------------
    sessions_df = read_table(ds.root, "sessions")
    animal_lookup = dict(
        zip(sessions_df["session_id"], sessions_df["primary_animal_id"])
    )

    # session_id → {stream_name: StreamPayload}
    payloads: dict[str, dict[str, object]] = {}
    for session_id in unique_sessions:
        animal_id = animal_lookup.get(session_id)
        if animal_id is None:
            raise ValueError(
                f"Session {session_id!r} not present in sessions.parquet."
            )
        h5_path = (
            ds.root / "session_store" / animal_id / f"{session_id}.h5"
        )
        per_session: dict[str, object] = {}
        with SessionStoreReader(h5_path) as reader:
            for stream_name in stream_names:
                row = stream_row_lookup[(session_id, stream_name)]
                per_session[stream_name] = reader.read_stream(row["stream_id"])
        payloads[session_id] = per_session

    # ------------------------------------------------------------------
    # Build the fixed-shape time axis from the first stream's fs.
    #
    # v1 assumes every requested stream shares the same fs (all
    # photometry channels in a session come from the same Doric file
    # → same sample rate). If we ever request streams with different fs,
    # the time axis decision needs the named-grid registry; raise.
    # ------------------------------------------------------------------
    all_sample_rates: set[float] = set()
    for session_id in unique_sessions:
        for stream_name in stream_names:
            all_sample_rates.add(float(payloads[session_id][stream_name].sample_rate_hz))
    if len(all_sample_rates) > 1:
        raise NotImplementedError(
            f"snippets(...) v1 requires a single sample rate across all "
            f"(session, stream) pairs; got {sorted(all_sample_rates)}. "
            f"Multi-rate loading lands with the named-grid registry."
        )
    fs = next(iter(all_sample_rates))

    if grid_spec is not None:
        # Named grid: the grid defines the axis. Its rate must match the
        # stream's native rate — otherwise going onto the grid means
        # resampling, which needs a (not-yet-shipped) projection (ADR-035).
        if abs(float(grid_spec.sample_rate_hz) - fs) > 1e-9:
            raise ProjectionRequiredError(
                f"Grid {grid_spec.grid_id!r} is "
                f"{float(grid_spec.sample_rate_hz)} Hz but the requested "
                f"stream(s) are natively {fs} Hz. Projecting onto a "
                f"different-rate grid requires a resampling projection (not "
                f"yet shipped — Phase 8 projection step). Use a matching-rate "
                f"grid, or pass projection=... once it lands."
            )
        from argus.grids import _sampled_axis_hash

        time_axis_s = np.asarray(grid_spec.time_axis_s, dtype=np.float64)
        n_timepoints = int(grid_spec.n_samples)
        resolved_grid_id = grid_spec.grid_id
        time_axis_hash = _sampled_axis_hash(time_axis_s)
    else:
        # Ad-hoc window (legacy): inclusive-end axis. The +1 here differs from
        # the extract_epochs / named-grid convention by one sample (ADR-035);
        # named grids are the parity-correct path.
        n_timepoints = int(round((window[1] - window[0]) * fs)) + 1
        time_axis_s = window[0] + np.arange(n_timepoints) / fs
        resolved_grid_id = _AD_HOC_GRID_ID
        time_axis_hash = None

    # ------------------------------------------------------------------
    # Slice per-entity windows out of each stream.
    # ------------------------------------------------------------------
    n_streams = len(stream_names)
    data = np.full((n_entities, n_streams, n_timepoints), np.nan, dtype=np.float64)
    valid_mask = np.zeros((n_entities, n_streams, n_timepoints), dtype=bool)

    for entity_idx in range(n_entities):
        session_id = session_ids[entity_idx]
        anchor_t = anchor_times[entity_idx]
        for stream_idx, stream_name in enumerate(stream_names):
            payload = payloads[session_id][stream_name]
            stream_data = payload.data
            t0_stream = float(payload.t0_session_time_s)
            n_samples = int(stream_data.shape[0])

            # Map the session-time anchor onto the stream's device-local clock
            # via the per-session affine transform (ADR-039). The window
            # (time_axis_s) is added in device samples around the mapped anchor
            # — unscaled, matching photometry_analysis.epochs.extract_epochs
            # (which slices n_pre/n_post samples around the anchor index, not a
            # rate-scaled window). t0_stream is device-local; sample i is at
            # device time t0_stream + i/fs.
            scale_sess, offset_sess = session_transform[session_id]
            mapped_anchor = scale_sess * anchor_t + offset_sess
            src_idx = np.round(
                (mapped_anchor + time_axis_s - t0_stream) * fs
            ).astype(np.int64)

            in_bounds = (src_idx >= 0) & (src_idx < n_samples)
            if in_bounds.any():
                data[entity_idx, stream_idx, in_bounds] = stream_data[
                    src_idx[in_bounds]
                ]
                valid_mask[entity_idx, stream_idx, in_bounds] = True

    # ------------------------------------------------------------------
    # Compose source_map (one row per entity × stream).
    # ------------------------------------------------------------------
    raw_files = read_table(ds.root, "raw_files")
    ssf = read_table(ds.root, "session_source_files")
    photometry_raw_links = ssf.merge(
        raw_files[raw_files["file_kind"] == "photometry_raw"][["raw_file_id"]],
        on="raw_file_id",
    )[["session_id", "raw_file_id", "ingest_run_id"]]
    raw_link_lookup = {
        row["session_id"]: row for _, row in photometry_raw_links.iterrows()
    }

    source_rows: list[dict] = []
    for entity_idx in range(n_entities):
        session_id = session_ids[entity_idx]
        link = raw_link_lookup.get(session_id)
        for stream_name in stream_names:
            row = stream_row_lookup[(session_id, stream_name)]
            source_rows.append(
                {
                    "entity_id": entity_ids[entity_idx],
                    "session_id": session_id,
                    "stream_id": row["stream_id"],
                    "stream_name": stream_name,
                    "raw_file_id": (
                        link["raw_file_id"] if link is not None else None
                    ),
                    "alignment_id": row["alignment_id"],
                    "ingest_run_id": (
                        link["ingest_run_id"] if link is not None else None
                    ),
                }
            )
    source_map = pd.DataFrame(source_rows)

    provenance = {
        "alignment_policy": alignment_policy,
        "window_s": (float(window[0]), float(window[1])),
        "anchor": anchor,
        "n_sessions": len(unique_sessions),
        "n_streams_requested": n_streams,
        "n_entities": n_entities,
        "stream_sample_rates_hz": {name: fs for name in stream_names},
        "grid_id": resolved_grid_id,
        "time_axis_hash": time_axis_hash,
        "projection_id": None,
    }

    return SnippetBatch(
        data=data,
        valid_mask=valid_mask,
        entity_ids=entity_ids,
        stream_ids=stream_ids,
        session_ids=session_ids,
        time_axis_s=time_axis_s,
        anchor_times_s=anchor_times,
        anchor_event_ids=entity_ids.copy(),
        grid_id=resolved_grid_id,
        projection_id=None,
        source_map=source_map,
        provenance=provenance,
    )


@dataclass(frozen=True)
class SegmentBatch:
    """Ragged / variable-length signal segments over interval selections.

    SPEC: ``ANALYSIS_OPERATIONS_v0.35.md`` §"SegmentBatch" lines 163-176
    + §"Segments" lines 374-386 ("Without resampling, output is ragged").

    Unlike :class:`SnippetBatch` (fixed-shape, ``valid_mask``-padded), each
    interval yields its own length, so raggedness is advertised explicitly by
    the per-entity ``data`` / ``time_axes_s`` lists.

    Attributes
    ----------
    data
        One ``(n_streams, n_samples_i)`` float64 array per selected interval,
        in input-selection order. ``n_samples_i`` varies per interval (native
        mode).
    entity_ids
        One ``interval_id`` per ``data`` element; same order/length as ``data``.
    stream_ids
        The requested stream names (one per row of each ``data`` array).
    time_axes_s
        One absolute session-time vector per interval (length ``n_samples_i``),
        shared across that interval's streams.
    dropped
        One row per interval that produced no samples (e.g. the interval falls
        entirely outside the recorded range): ``entity_id, session_id, reason``.
    provenance
        Resolved call parameters (alignment_policy, n requested, per-session
        sample rates, ``resample_to=None``).
    """

    data: list
    entity_ids: np.ndarray
    stream_ids: tuple
    time_axes_s: list
    dropped: pd.DataFrame
    provenance: dict = field(default_factory=dict)


def _segments_impl(
    ds: "Dataset",
    selection: "Selection",
    streams: list[str] | tuple[str, ...],
    *,
    resample_to: float | None = None,
    alignment_policy: str = "approved_only",
) -> SegmentBatch:
    """Internal implementation of :meth:`argus.dataset.Dataset.segments`.

    Native-mode only (Phase-8 subtract-pass): each interval ``[start, end)`` is
    sliced from the session store at the stream's native rate, producing a
    ragged per-interval array. ``resample_to`` is not None requires the deferred
    resampling-projection layer (DEFERRED #25) and raises
    :class:`~argus.errors.ProjectionRequiredError`.
    """
    # ------------------------------------------------------------------
    # Argument validation (fail loudly before I/O).
    # ------------------------------------------------------------------
    if selection.kind not in ("interval", "block"):
        raise NotImplementedError(
            f"segments(...) v1 supports interval/block selections only; got "
            f"kind={selection.kind!r}. (Snippets, not segments, anchor on "
            f"events.)"
        )
    if resample_to is not None:
        raise ProjectionRequiredError(
            "segments(..., resample_to=...) requires the resampling-projection "
            "layer, which is deferred (docs/dev/ARGUS_v0.35_DEFERRED.md #25). Use "
            "native mode (resample_to=None) for ragged segments at the stream's "
            "native rate."
        )
    if alignment_policy not in _POLICY_ACCEPTED_STATUSES:
        raise ValueError(
            f"Unknown alignment_policy={alignment_policy!r}. "
            f"Valid: {sorted(_POLICY_ACCEPTED_STATUSES)}."
        )

    stream_names = list(streams)
    if not stream_names:
        raise ValueError("segments(...) requires at least one stream name.")

    # ------------------------------------------------------------------
    # Resolve entities → (interval_id, session_id, start_s, end_s), in
    # selection order, via the intervals table (identity join, not row pos).
    # ------------------------------------------------------------------
    intervals_df = read_table(ds.root, "intervals")
    iv_by_id = intervals_df.set_index("interval_id")
    entity_ids = [str(x) for x in selection.ids]
    if not entity_ids:
        raise ValueError("segments(...) called on an empty Selection.")

    iv_rows: list[tuple[str, str, float, float | None]] = []
    for interval_id in entity_ids:
        if interval_id not in iv_by_id.index:
            raise ValueError(
                f"segments(...): interval_id {interval_id!r} not in "
                f"intervals.parquet."
            )
        row = iv_by_id.loc[interval_id]
        end = row["end_time_s"]
        iv_rows.append(
            (
                interval_id,
                str(row["session_id"]),
                float(row["start_time_s"]),
                None if pd.isna(end) else float(end),
            )
        )

    unique_sessions = sorted({r[1] for r in iv_rows})

    # ------------------------------------------------------------------
    # Resolve (session, stream_name) → streams.parquet row (require unique).
    # ------------------------------------------------------------------
    streams_df = read_table(ds.root, "streams")
    in_scope = streams_df[
        streams_df["session_id"].isin(unique_sessions)
        & streams_df["stream_name"].isin(stream_names)
    ]
    stream_row_lookup: dict[tuple[str, str], pd.Series] = {}
    for session_id in unique_sessions:
        for stream_name in stream_names:
            match = in_scope[
                (in_scope["session_id"] == session_id)
                & (in_scope["stream_name"] == stream_name)
            ]
            if len(match) == 0:
                raise ValueError(
                    f"No streams.parquet row for session={session_id!r} "
                    f"stream_name={stream_name!r}."
                )
            if len(match) > 1:
                raise ValueError(
                    f"Multiple streams.parquet rows for session="
                    f"{session_id!r} stream_name={stream_name!r}."
                )
            stream_row_lookup[(session_id, stream_name)] = match.iloc[0]

    # ------------------------------------------------------------------
    # Enforce alignment_policy (same contract as snippets).
    # ------------------------------------------------------------------
    sa = read_table(ds.root, "session_alignment")
    sa_lookup = {
        r["session_id"]: r
        for _, r in sa.iterrows()
        if r["session_id"] in unique_sessions
    }
    accepted = _POLICY_ACCEPTED_STATUSES[alignment_policy]
    for session_id in unique_sessions:
        if session_id not in sa_lookup:
            raise AlignmentNotApprovedError(
                f"Session {session_id!r} has no session_alignment row; "
                f"segments(...) refuses to load."
            )
        status = sa_lookup[session_id]["status"]
        if status not in accepted:
            raise AlignmentNotApprovedError(
                f"Session {session_id!r} has alignment status={status!r}, "
                f"which is not accepted by alignment_policy="
                f"{alignment_policy!r} (accepted: {sorted(accepted)})."
            )

    # ------------------------------------------------------------------
    # Read each stream once per session; enforce one native rate per session.
    # ------------------------------------------------------------------
    sessions_df = read_table(ds.root, "sessions")
    animal_lookup = dict(
        zip(sessions_df["session_id"], sessions_df["primary_animal_id"])
    )
    payloads: dict[str, dict[str, object]] = {}
    session_fs: dict[str, float] = {}
    for session_id in unique_sessions:
        animal_id = animal_lookup.get(session_id)
        if animal_id is None:
            raise ValueError(
                f"Session {session_id!r} not present in sessions.parquet."
            )
        h5_path = ds.root / "session_store" / animal_id / f"{session_id}.h5"
        per_session: dict[str, object] = {}
        rates: set[float] = set()
        with SessionStoreReader(h5_path) as reader:
            for stream_name in stream_names:
                row = stream_row_lookup[(session_id, stream_name)]
                payload = reader.read_stream(row["stream_id"])
                per_session[stream_name] = payload
                rates.add(float(payload.sample_rate_hz))
        if len(rates) > 1:
            raise NotImplementedError(
                f"segments(...) requires a single native rate across the "
                f"requested streams within session {session_id!r}; got "
                f"{sorted(rates)}. Multi-rate segments need the projection "
                f"layer (DEFERRED #25)."
            )
        payloads[session_id] = per_session
        session_fs[session_id] = next(iter(rates))

    # ------------------------------------------------------------------
    # Slice each interval [start, end) out of its session's streams.
    # ------------------------------------------------------------------
    data: list = []
    time_axes_s: list = []
    kept_entity_ids: list[str] = []
    dropped_rows: list[dict] = []

    for interval_id, session_id, start_s, end_s in iv_rows:
        per_session = payloads[session_id]
        fs = session_fs[session_id]
        # All streams in a session share fs + t0 (photometry from one Doric).
        ref = per_session[stream_names[0]]
        t0 = float(ref.t0_session_time_s)
        n_samples = int(ref.data.shape[0])
        idx = np.arange(n_samples)
        times = t0 + idx / fs
        upper = times < end_s if end_s is not None else np.ones(n_samples, dtype=bool)
        mask = (times >= start_s) & upper
        src_idx = idx[mask]
        if src_idx.size == 0:
            dropped_rows.append(
                {
                    "entity_id": interval_id,
                    "session_id": session_id,
                    "reason": "no samples in interval (outside recorded range)",
                }
            )
            continue
        seg = np.vstack(
            [
                per_session[name].data[src_idx].astype(np.float64)
                for name in stream_names
            ]
        )
        data.append(seg)
        time_axes_s.append(times[mask].astype(np.float64))
        kept_entity_ids.append(interval_id)

    dropped = pd.DataFrame(
        dropped_rows, columns=["entity_id", "session_id", "reason"]
    )

    provenance = {
        "alignment_policy": alignment_policy,
        "resample_to": None,
        "mode": "native",
        "n_intervals_requested": len(entity_ids),
        "n_intervals_returned": len(kept_entity_ids),
        "n_streams_requested": len(stream_names),
        "n_sessions": len(unique_sessions),
        "session_sample_rates_hz": dict(session_fs),
    }

    return SegmentBatch(
        data=data,
        entity_ids=np.asarray(kept_entity_ids, dtype=object),
        stream_ids=tuple(stream_names),
        time_axes_s=time_axes_s,
        dropped=dropped,
        provenance=provenance,
    )


