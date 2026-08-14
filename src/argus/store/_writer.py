"""Private writer helpers for the session store.

# SPEC: DATA_ARCHITECTURE_v0.35.md §"Session store" lines 665-707

Not part of the public ``argus.store`` API. The ingest layer
(``argus.ingest.photometry``, Phase 8 step B) is the only legitimate
caller; tests use this module to construct fixtures.

Phase-8 scope: dense-uniform streams only. Adding ``timestamps`` (for
dense_irregular) or ``/units/{unit_id}`` will land in their own Block 1
when needed — adding them prematurely would be the kind of unused
abstraction `.claude/rules/argus-migration.md` cautions against.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import h5py
import numpy as np

__all__ = ["_write_dense_uniform_stream", "_delete_stream"]


_SESSION_GROUP = "/session"
_SESSION_METADATA_GROUP = "/session/metadata"
_SESSION_ALIGNMENT_GROUP = "/session/alignment"
_STREAMS_GROUP = "/streams"


def _write_dense_uniform_stream(
    h5_path: str | Path,
    *,
    stream_id: str,
    data: np.ndarray,
    sample_rate_hz: float,
    t0_session_time_s: float,
    channel_labels: list[str] | tuple[str, ...],
    units: str,
    sampling_kind: str = "dense_uniform",
    session_attrs: Optional[dict] = None,
    alignment_attrs: Optional[dict] = None,
) -> None:
    """Write or append one dense-uniform stream to a session-store .h5.

    Creates the file if it does not exist. On first write also creates
    ``/session/metadata`` and ``/session/alignment`` groups, populating
    them from *session_attrs* and *alignment_attrs* respectively. On
    subsequent writes those groups are left alone — the assumption is
    that the alignment + session identity were locked at file creation.

    Parameters
    ----------
    h5_path
        Target file. Parent directories are created as needed.
    stream_id
        Becomes the HDF5 group name under ``/streams/``. Must match the
        ``stream_id`` PK in ``streams.parquet``.
    data
        1-D ``(n_samples,)`` for ``n_channels=1`` or 2-D
        ``(n_samples, n_channels)``. Stored as written, no dtype coercion.
    sample_rate_hz, t0_session_time_s
        Per-spec metadata attrs on the stream group.
    channel_labels
        One label per channel; length must match the channel dimension of
        *data*.
    units
        Free-form units string (mirrors ``streams.parquet.units``).
    sampling_kind
        Defaults to ``"dense_uniform"`` (the only kind this helper
        supports today; passed explicitly so tests can write a deliberately
        wrong value to verify reader behaviour).
    session_attrs, alignment_attrs
        Optional dicts written as attrs on ``/session/metadata`` and
        ``/session/alignment`` respectively, only on first creation of
        the file. Keys/values must be HDF5-storable scalars or short
        strings.

    Raises
    ------
    ValueError
        If *channel_labels* length disagrees with *data*'s channel
        dimension, or if a stream with the same id already exists in
        the file.
    """
    h5_path = Path(h5_path)
    h5_path.parent.mkdir(parents=True, exist_ok=True)

    n_channels = 1 if data.ndim == 1 else int(data.shape[1])
    if len(channel_labels) != n_channels:
        raise ValueError(
            f"channel_labels length ({len(channel_labels)}) does not match "
            f"data channel count ({n_channels}) for stream {stream_id!r}."
        )

    with h5py.File(h5_path, "a") as f:
        # First-write file scaffolding.
        if _SESSION_GROUP not in f:
            session_grp = f.create_group(_SESSION_GROUP)
            metadata_grp = session_grp.create_group("metadata")
            alignment_grp = session_grp.create_group("alignment")
            for k, v in (session_attrs or {}).items():
                metadata_grp.attrs[k] = v
            metadata_grp.attrs.setdefault(
                "created_at", datetime.now(timezone.utc).isoformat()
            )
            for k, v in (alignment_attrs or {}).items():
                alignment_grp.attrs[k] = v

        streams_grp = f.require_group(_STREAMS_GROUP)
        if stream_id in streams_grp:
            raise ValueError(
                f"Stream {stream_id!r} already exists in {h5_path.name}; "
                "session-store writes are not idempotent at the stream level."
            )

        stream_grp = streams_grp.create_group(stream_id)
        stream_grp.create_dataset("data", data=np.asarray(data))
        stream_grp.attrs["sample_rate_hz"] = float(sample_rate_hz)
        stream_grp.attrs["t0_session_time_s"] = float(t0_session_time_s)
        # Variable-length string array for channel labels.
        stream_grp.attrs["channel_labels"] = np.array(
            list(channel_labels), dtype=h5py.string_dtype(encoding="utf-8")
        )
        stream_grp.attrs["sampling_kind"] = sampling_kind
        stream_grp.attrs["units"] = units


def _delete_stream(h5_path: str | Path, stream_id: str) -> bool:
    """Delete one ``/streams/{stream_id}`` group if present.

    Enables re-running a derived-stream producer (e.g.
    ``argus.ingest.conditioning.condition_photometry``) without tripping
    the "already exists" guard in :func:`_write_dense_uniform_stream`:
    delete-then-write replaces the stream in place. Leaves the
    ``/session`` groups and all other streams untouched.

    Returns ``True`` if a group was deleted, ``False`` if the file or
    stream did not exist.
    """
    h5_path = Path(h5_path)
    if not h5_path.is_file():
        return False
    with h5py.File(h5_path, "a") as f:
        streams_grp = f.get(_STREAMS_GROUP)
        if streams_grp is None or stream_id not in streams_grp:
            return False
        del streams_grp[stream_id]
        return True
