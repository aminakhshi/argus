"""Session-store reader for aligned signal data.

# SPEC: DATA_ARCHITECTURE_v0.35.md §"Session store" lines 665-707
# SPEC: DATA_ARCHITECTURE_v0.35.md "Suggested HDF5 layout" lines 686-705
# SPEC: docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md Phase 8 line 336

Reader-only surface. Writes happen via the private
:func:`argus.store._writer._write_dense_uniform_stream` helper, which is
consumed by ``argus.ingest.photometry`` (Phase 8 step B). End-user code
never opens a session store .h5 directly — analysis goes through
``Dataset.snippets``/``segments``/``load_continuous`` per
FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 1014-1016.

Returned arrays are **copies** (not HDF5 views): the file handle closes
before :meth:`SessionStoreReader.read_stream` returns. This honours
IMPLEMENTATION_CONTRACT_v0.35.md line 79 ("Loaders do not expose backend
paths as user-facing API") — a view ties the caller's array to the
backend file handle, which is exactly what the rule forbids.

Phase-8 subtract-pass (2026-05-28 Block 1 contract):

- Dense-uniform streams only. ``timestamps`` dataset for dense_irregular
  and ``/units/{unit_id}`` for spike trains are deferred.
- No time-window slicing on read. ``Dataset.snippets`` will window via
  ``t0_session_time_s + i/sample_rate_hz`` arithmetic on the returned
  copy. Bytewise window reads land when files exceed ~1 GB.
- No runtime ``BackendAccessError`` stack-inspection bypass detector.
  The PreToolUse hook ``.claude/hooks/argus-forbidden-patterns.sh`` and
  hard rule #4 in ``.claude/rules/argus-migration.md`` handle enforcement
  at edit time.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import h5py
import numpy as np

__all__ = ["SessionStoreReader", "StreamPayload"]


@dataclass(frozen=True)
class StreamPayload:
    """One stream's data + metadata, fully read into memory.

    All fields are concrete Python/NumPy objects with no live backend
    references; the underlying HDF5 file is already closed by the time
    the caller receives this object.

    Attributes
    ----------
    stream_id
        Canonical stream identifier matching ``streams.parquet.stream_id``.
    data
        NumPy array. Shape ``(n_samples,)`` for ``n_channels=1`` (the
        common photometry case) or ``(n_samples, n_channels)`` for
        multi-channel streams.
    sample_rate_hz
        Sampling rate for dense-uniform streams. ``None`` for kinds
        that don't have a fixed rate (none of those land in Phase 8).
    t0_session_time_s
        Canonical session time of sample index 0. Combined with
        ``sample_rate_hz`` gives the session-time of every sample:
        ``t0_session_time_s + i / sample_rate_hz``.
    channel_labels
        One label per channel. Tuple of length ``n_channels``.
    attributes
        Free-form HDF5 attrs not extracted into the typed fields above
        (e.g. ``units``, ``sampling_kind``). String → string mapping.
    """

    stream_id: str
    data: np.ndarray
    sample_rate_hz: Optional[float]
    t0_session_time_s: float
    channel_labels: tuple[str, ...]
    attributes: dict[str, str]


# HDF5 internal paths (constant — change requires session-store version bump).
_SESSION_GROUP = "/session"
_SESSION_METADATA_GROUP = "/session/metadata"
_SESSION_ALIGNMENT_GROUP = "/session/alignment"
_STREAMS_GROUP = "/streams"

# Reserved attribute names extracted into the StreamPayload typed fields.
# Everything else under the stream group's attrs falls into ``attributes``.
_TYPED_STREAM_ATTRS = frozenset(
    {"sample_rate_hz", "t0_session_time_s", "channel_labels"}
)


class SessionStoreReader:
    """Read aligned signal arrays from one session's .h5 file.

    Constructed via :meth:`open`. Use as a context manager when reading
    multiple streams to keep the file handle open across reads; call
    :meth:`read_stream` standalone for one-shot access (the reader will
    open and close the file each time if not already inside a ``with``
    block).

    Examples
    --------
    >>> with SessionStoreReader.open(root, animal_id='P7763',
    ...                              session_id='P7763_S001') as r:
    ...     payload = r.read_stream('P7763_S001__S_green')
    ...     print(payload.data.shape, payload.sample_rate_hz)
    """

    def __init__(self, h5_path: Path):
        if not h5_path.is_file():
            raise FileNotFoundError(
                f"Session store file not found: {h5_path}. "
                "Run the photometry ingest first."
            )
        self._h5_path = h5_path
        self._handle: Optional[h5py.File] = None

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------

    @classmethod
    def open(
        cls,
        root: str | Path,
        *,
        animal_id: str,
        session_id: str,
    ) -> "SessionStoreReader":
        """Resolve the canonical path and construct a reader.

        Path convention: ``<root>/session_store/{animal_id}/{session_id}.h5``
        per DATA_ARCHITECTURE_v0.35.md lines 679-682 + 841.
        """
        h5_path = (
            Path(root) / "session_store" / animal_id / f"{session_id}.h5"
        )
        return cls(h5_path)

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def __enter__(self) -> "SessionStoreReader":
        self._handle = h5py.File(self._h5_path, "r")
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    def close(self) -> None:
        if self._handle is not None:
            self._handle.close()
            self._handle = None

    @property
    def path(self) -> Path:
        """Absolute path to the underlying .h5 file."""
        return self._h5_path

    # ------------------------------------------------------------------
    # Query
    # ------------------------------------------------------------------

    def list_streams(self) -> list[str]:
        """Return the stream IDs present in this session store."""
        with self._scoped_handle() as f:
            if _STREAMS_GROUP not in f:
                return []
            return sorted(f[_STREAMS_GROUP].keys())

    def has_stream(self, stream_id: str) -> bool:
        """Whether *stream_id* is present in this session store."""
        with self._scoped_handle() as f:
            return (
                _STREAMS_GROUP in f
                and stream_id in f[_STREAMS_GROUP]
            )

    # ------------------------------------------------------------------
    # Read
    # ------------------------------------------------------------------

    def read_stream(self, stream_id: str) -> StreamPayload:
        """Return *stream_id*'s data + typed metadata as a copy.

        The HDF5 file is closed (or the open handle is unaffected, if
        inside a ``with`` block) before this method returns. The
        returned NumPy array is a copy with no live backend reference.

        Raises
        ------
        KeyError
            If *stream_id* is not present in this session store.
        ValueError
            If the stream group is missing a required dataset/attribute.
        """
        with self._scoped_handle() as f:
            if _STREAMS_GROUP not in f or stream_id not in f[_STREAMS_GROUP]:
                raise KeyError(
                    f"Stream {stream_id!r} not found in {self._h5_path.name}. "
                    f"Available: {sorted(f.get(_STREAMS_GROUP, {}).keys())}"
                )
            group = f[_STREAMS_GROUP][stream_id]

            if "data" not in group:
                raise ValueError(
                    f"Stream {stream_id!r} missing required 'data' dataset."
                )

            # Snapshot to memory — this severs the view/handle linkage.
            data = np.asarray(group["data"][...])

            attrs = dict(group.attrs)
            try:
                t0_session_time_s = float(attrs["t0_session_time_s"])
            except KeyError as exc:
                raise ValueError(
                    f"Stream {stream_id!r} missing required attribute "
                    f"'t0_session_time_s'."
                ) from exc

            sample_rate_hz = (
                float(attrs["sample_rate_hz"])
                if "sample_rate_hz" in attrs
                else None
            )

            channel_labels = _decode_channel_labels(
                attrs.get("channel_labels"), n_channels=_n_channels(data)
            )

            extra = {
                k: _decode_attr(v)
                for k, v in attrs.items()
                if k not in _TYPED_STREAM_ATTRS
            }

        return StreamPayload(
            stream_id=stream_id,
            data=data,
            sample_rate_hz=sample_rate_hz,
            t0_session_time_s=t0_session_time_s,
            channel_labels=channel_labels,
            attributes=extra,
        )

    def session_metadata(self) -> dict[str, str]:
        """Return ``/session/metadata`` group attrs as a string dict.

        Empty dict if the group is absent (which means an older or
        partial session store — not an error here, but downstream
        callers may treat it as one).
        """
        with self._scoped_handle() as f:
            if _SESSION_METADATA_GROUP not in f:
                return {}
            return {k: _decode_attr(v) for k, v in f[_SESSION_METADATA_GROUP].attrs.items()}

    def session_alignment(self) -> dict[str, str]:
        """Return ``/session/alignment`` group attrs as a string dict."""
        with self._scoped_handle() as f:
            if _SESSION_ALIGNMENT_GROUP not in f:
                return {}
            return {k: _decode_attr(v) for k, v in f[_SESSION_ALIGNMENT_GROUP].attrs.items()}

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _scoped_handle(self):
        """Return a context manager yielding an open h5py.File.

        If the reader is already inside a ``with`` block (``self._handle``
        is set), yield that handle and don't close it. Otherwise open a
        new handle for the scope of this call and close it on exit.
        """
        outer = self

        class _Scope:
            def __init__(self) -> None:
                self._opened_here: Optional[h5py.File] = None

            def __enter__(self) -> h5py.File:
                if outer._handle is not None:
                    return outer._handle
                self._opened_here = h5py.File(outer._h5_path, "r")
                return self._opened_here

            def __exit__(self, *exc) -> None:
                if self._opened_here is not None:
                    self._opened_here.close()
                    self._opened_here = None

        return _Scope()


# ---------------------------------------------------------------------------
# Attribute decoders
# ---------------------------------------------------------------------------


def _decode_attr(value):
    """Convert an HDF5-stored attr back to a Python-friendly value."""
    if isinstance(value, bytes):
        return value.decode("utf-8")
    if isinstance(value, np.ndarray) and value.dtype.kind in ("S", "U", "O"):
        return tuple(_decode_attr(x) for x in value.tolist())
    if isinstance(value, np.generic):
        return value.item()
    return value


def _decode_channel_labels(value, *, n_channels: int) -> tuple[str, ...]:
    """Decode the ``channel_labels`` HDF5 attribute to a tuple of strings."""
    if value is None:
        # No labels written — synthesize positional ones so callers always
        # have an ``n_channels``-long tuple.
        return tuple(f"ch{i}" for i in range(n_channels))
    decoded = _decode_attr(value)
    if isinstance(decoded, tuple):
        return tuple(str(x) for x in decoded)
    if isinstance(decoded, str):
        # Single-channel case may round-trip as a bare string.
        return (decoded,)
    return tuple(str(x) for x in decoded)


def _n_channels(data: np.ndarray) -> int:
    if data.ndim == 1:
        return 1
    return int(data.shape[1])
