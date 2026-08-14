"""Reader + writer-helper round-trip tests for the Phase 8 session store.

# SPEC: DATA_ARCHITECTURE_v0.35.md §"Session store" lines 665-707
# SPEC: DATA_ARCHITECTURE_v0.35.md "Suggested HDF5 layout" lines 686-705
# SPEC: docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md Phase 8 line 336
"""

from __future__ import annotations

from pathlib import Path

import h5py
import numpy as np
import pytest

from argus.store import SessionStoreReader, StreamPayload
from argus.store._writer import _write_dense_uniform_stream


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_store_with_one_stream(
    tmp_path: Path,
    *,
    animal_id: str = "P7763",
    session_id: str = "P7763_S001",
    stream_id: str = "P7763_S001__S_green",
    n_samples: int = 1200,
    sample_rate_hz: float = 120.5,
    t0_session_time_s: float = 0.0,
) -> tuple[Path, np.ndarray]:
    """Build a fixture session-store .h5 with one dense_uniform stream.

    Returns the project-root tmp dir + the array that was written so
    tests can compare against it.
    """
    h5_path = tmp_path / "session_store" / animal_id / f"{session_id}.h5"
    rng = np.random.default_rng(seed=42)
    data = rng.standard_normal(n_samples).astype(np.float32)
    _write_dense_uniform_stream(
        h5_path,
        stream_id=stream_id,
        data=data,
        sample_rate_hz=sample_rate_hz,
        t0_session_time_s=t0_session_time_s,
        channel_labels=["green"],
        units="V",
        session_attrs={
            "session_id": session_id,
            "animal_id": animal_id,
            "argus_version": "test",
        },
        alignment_attrs={
            "alignment_id": f"{session_id}__ALN_v1",
            "status": "provisional",
            "transform_model": "affine drift",
        },
    )
    return tmp_path, data


# ---------------------------------------------------------------------------
# Writer / file layout
# ---------------------------------------------------------------------------


def test_writer_creates_canonical_hdf5_layout(tmp_path: Path):
    """File layout matches DATA_ARCHITECTURE_v0.35.md lines 686-705 verbatim.

    The spec calls for ``/session``, ``/session/metadata``,
    ``/session/alignment``, ``/streams/{stream_id}/data``, and stream
    group attrs ``sample_rate_hz``, ``t0_session_time_s``,
    ``channel_labels``. We verify each one is present.
    """
    root, _ = _make_store_with_one_stream(tmp_path)
    h5_path = root / "session_store" / "P7763" / "P7763_S001.h5"

    with h5py.File(h5_path, "r") as f:
        # Session-level groups.
        assert "/session" in f
        assert "/session/metadata" in f
        assert "/session/alignment" in f
        # Stream-level group + data dataset.
        assert "/streams/P7763_S001__S_green" in f
        assert "/streams/P7763_S001__S_green/data" in f
        # Stream-level metadata attrs (spec lines 693-695).
        attrs = f["/streams/P7763_S001__S_green"].attrs
        assert "sample_rate_hz" in attrs
        assert "t0_session_time_s" in attrs
        assert "channel_labels" in attrs


def test_writer_session_attrs_persist(tmp_path: Path):
    root, _ = _make_store_with_one_stream(tmp_path)
    h5_path = root / "session_store" / "P7763" / "P7763_S001.h5"
    with h5py.File(h5_path, "r") as f:
        meta = dict(f["/session/metadata"].attrs)
        align = dict(f["/session/alignment"].attrs)
    assert meta["session_id"] == "P7763_S001"
    assert meta["animal_id"] == "P7763"
    assert meta["argus_version"] == "test"
    assert "created_at" in meta
    assert align["alignment_id"] == "P7763_S001__ALN_v1"
    assert align["status"] == "provisional"


def test_writer_rejects_channel_label_mismatch(tmp_path: Path):
    h5_path = tmp_path / "session_store" / "P7763" / "P7763_S001.h5"
    data = np.zeros((10, 2), dtype=np.float32)
    with pytest.raises(ValueError, match="channel_labels length"):
        _write_dense_uniform_stream(
            h5_path,
            stream_id="X",
            data=data,
            sample_rate_hz=100.0,
            t0_session_time_s=0.0,
            channel_labels=["only_one"],  # but data has 2 channels
            units="V",
        )


def test_writer_rejects_duplicate_stream_in_same_file(tmp_path: Path):
    root, _ = _make_store_with_one_stream(tmp_path)
    h5_path = root / "session_store" / "P7763" / "P7763_S001.h5"
    with pytest.raises(ValueError, match="already exists"):
        _write_dense_uniform_stream(
            h5_path,
            stream_id="P7763_S001__S_green",  # collision
            data=np.zeros(10, dtype=np.float32),
            sample_rate_hz=120.5,
            t0_session_time_s=0.0,
            channel_labels=["green"],
            units="V",
        )


def test_writer_can_append_distinct_stream_to_existing_file(tmp_path: Path):
    """Multi-stream sessions are written by repeated calls to the helper."""
    root, _ = _make_store_with_one_stream(tmp_path)
    h5_path = root / "session_store" / "P7763" / "P7763_S001.h5"
    _write_dense_uniform_stream(
        h5_path,
        stream_id="P7763_S001__S_control",
        data=np.zeros(1200, dtype=np.float32),
        sample_rate_hz=120.5,
        t0_session_time_s=0.0,
        channel_labels=["control"],
        units="V",
    )
    with h5py.File(h5_path, "r") as f:
        assert sorted(f["/streams"].keys()) == [
            "P7763_S001__S_control",
            "P7763_S001__S_green",
        ]


# ---------------------------------------------------------------------------
# Reader construction + lifecycle
# ---------------------------------------------------------------------------


def test_reader_open_resolves_canonical_path(tmp_path: Path):
    """``open`` resolves to ``<root>/session_store/{animal_id}/{session_id}.h5``."""
    root, _ = _make_store_with_one_stream(tmp_path)
    reader = SessionStoreReader.open(
        root, animal_id="P7763", session_id="P7763_S001"
    )
    assert reader.path == root / "session_store" / "P7763" / "P7763_S001.h5"


def test_reader_missing_file_raises_filenotfound(tmp_path: Path):
    with pytest.raises(FileNotFoundError, match="not found"):
        SessionStoreReader.open(
            tmp_path, animal_id="GHOST", session_id="GHOST_S001"
        )


def test_reader_context_manager_closes_handle(tmp_path: Path):
    root, _ = _make_store_with_one_stream(tmp_path)
    reader = SessionStoreReader.open(
        root, animal_id="P7763", session_id="P7763_S001"
    )
    with reader as r:
        assert r._handle is not None
    assert reader._handle is None


def test_reader_close_is_idempotent(tmp_path: Path):
    root, _ = _make_store_with_one_stream(tmp_path)
    reader = SessionStoreReader.open(
        root, animal_id="P7763", session_id="P7763_S001"
    )
    reader.close()
    reader.close()  # second call must not raise


# ---------------------------------------------------------------------------
# Reader query
# ---------------------------------------------------------------------------


def test_reader_list_streams(tmp_path: Path):
    root, _ = _make_store_with_one_stream(tmp_path)
    reader = SessionStoreReader.open(
        root, animal_id="P7763", session_id="P7763_S001"
    )
    assert reader.list_streams() == ["P7763_S001__S_green"]


def test_reader_has_stream(tmp_path: Path):
    root, _ = _make_store_with_one_stream(tmp_path)
    reader = SessionStoreReader.open(
        root, animal_id="P7763", session_id="P7763_S001"
    )
    assert reader.has_stream("P7763_S001__S_green") is True
    assert reader.has_stream("GHOST") is False


def test_reader_list_streams_inside_with_block_keeps_handle_open(tmp_path: Path):
    root, _ = _make_store_with_one_stream(tmp_path)
    with SessionStoreReader.open(
        root, animal_id="P7763", session_id="P7763_S001"
    ) as reader:
        # Multiple queries reuse the same handle.
        assert reader.list_streams() == ["P7763_S001__S_green"]
        assert reader.has_stream("P7763_S001__S_green")
        # Handle still open after the queries.
        assert reader._handle is not None


# ---------------------------------------------------------------------------
# Reader read_stream — the load-bearing test
# ---------------------------------------------------------------------------


def test_read_stream_returns_typed_payload(tmp_path: Path):
    root, written = _make_store_with_one_stream(
        tmp_path, sample_rate_hz=120.5, t0_session_time_s=0.0
    )
    reader = SessionStoreReader.open(
        root, animal_id="P7763", session_id="P7763_S001"
    )
    payload = reader.read_stream("P7763_S001__S_green")

    assert isinstance(payload, StreamPayload)
    assert payload.stream_id == "P7763_S001__S_green"
    assert payload.sample_rate_hz == pytest.approx(120.5)
    assert payload.t0_session_time_s == pytest.approx(0.0)
    assert payload.channel_labels == ("green",)
    # Extra attrs flow into the free-form bag.
    assert payload.attributes["units"] == "V"
    assert payload.attributes["sampling_kind"] == "dense_uniform"


def test_read_stream_data_round_trips_byte_for_byte(tmp_path: Path):
    """Round-trip preserves the array."""
    root, written = _make_store_with_one_stream(tmp_path)
    reader = SessionStoreReader.open(
        root, animal_id="P7763", session_id="P7763_S001"
    )
    payload = reader.read_stream("P7763_S001__S_green")
    np.testing.assert_array_equal(payload.data, written)


def test_read_stream_returns_copy_not_view(tmp_path: Path):
    """File handle is closed before return; array has no live backend ref.

    Verifies the spec rule (IMPLEMENTATION_CONTRACT_v0.35.md line 79):
    loaders do not expose backend paths as user-facing API. An HDF5 view
    would tie the array to the open file handle — and our reader
    explicitly closes the handle when used outside a ``with`` block.
    """
    root, _ = _make_store_with_one_stream(tmp_path)
    reader = SessionStoreReader.open(
        root, animal_id="P7763", session_id="P7763_S001"
    )
    payload = reader.read_stream("P7763_S001__S_green")
    # Reader is not inside a with-block, so no handle should be held.
    assert reader._handle is None
    # Mutating the returned array must not raise (it would if it were a
    # read-only HDF5 view).
    payload.data[0] = 999.0
    assert payload.data[0] == 999.0


def test_read_stream_unknown_stream_raises_keyerror(tmp_path: Path):
    root, _ = _make_store_with_one_stream(tmp_path)
    reader = SessionStoreReader.open(
        root, animal_id="P7763", session_id="P7763_S001"
    )
    with pytest.raises(KeyError, match="not found"):
        reader.read_stream("GHOST_stream")


def test_read_stream_multichannel_preserves_shape(tmp_path: Path):
    """A (n_samples, n_channels) write round-trips as 2-D with right shape."""
    h5_path = tmp_path / "session_store" / "P7763" / "P7763_S001.h5"
    data = np.arange(20, dtype=np.float32).reshape(10, 2)
    _write_dense_uniform_stream(
        h5_path,
        stream_id="P7763_S001__S_multichannel",
        data=data,
        sample_rate_hz=100.0,
        t0_session_time_s=0.0,
        channel_labels=["green", "red"],
        units="V",
    )
    reader = SessionStoreReader.open(
        tmp_path, animal_id="P7763", session_id="P7763_S001"
    )
    payload = reader.read_stream("P7763_S001__S_multichannel")
    assert payload.data.shape == (10, 2)
    assert payload.channel_labels == ("green", "red")
    np.testing.assert_array_equal(payload.data, data)


def test_read_stream_uses_existing_handle_inside_with_block(tmp_path: Path):
    """Inside ``with``: handle stays open across reads (no re-open per read)."""
    root, _ = _make_store_with_one_stream(tmp_path)
    with SessionStoreReader.open(
        root, animal_id="P7763", session_id="P7763_S001"
    ) as reader:
        handle_before = reader._handle
        reader.read_stream("P7763_S001__S_green")
        handle_after = reader._handle
        assert handle_before is handle_after  # not re-opened
        assert handle_after is not None


# ---------------------------------------------------------------------------
# Session metadata / alignment accessors
# ---------------------------------------------------------------------------


def test_session_metadata_round_trips(tmp_path: Path):
    root, _ = _make_store_with_one_stream(tmp_path)
    reader = SessionStoreReader.open(
        root, animal_id="P7763", session_id="P7763_S001"
    )
    meta = reader.session_metadata()
    assert meta["session_id"] == "P7763_S001"
    assert meta["animal_id"] == "P7763"


def test_session_alignment_round_trips(tmp_path: Path):
    root, _ = _make_store_with_one_stream(tmp_path)
    reader = SessionStoreReader.open(
        root, animal_id="P7763", session_id="P7763_S001"
    )
    align = reader.session_alignment()
    assert align["alignment_id"] == "P7763_S001__ALN_v1"
    assert align["status"] == "provisional"


# ---------------------------------------------------------------------------
# Malformed stores
# ---------------------------------------------------------------------------


def test_read_stream_missing_data_dataset_raises_valueerror(tmp_path: Path):
    """A stream group without ``data`` is malformed."""
    h5_path = tmp_path / "session_store" / "P7763" / "P7763_S001.h5"
    h5_path.parent.mkdir(parents=True)
    with h5py.File(h5_path, "w") as f:
        f.create_group("/streams/BROKEN")
        # Intentionally NOT creating /streams/BROKEN/data.

    reader = SessionStoreReader.open(
        tmp_path, animal_id="P7763", session_id="P7763_S001"
    )
    with pytest.raises(ValueError, match="missing required 'data'"):
        reader.read_stream("BROKEN")


def test_read_stream_missing_t0_attribute_raises_valueerror(tmp_path: Path):
    """A stream group without ``t0_session_time_s`` attr is malformed."""
    h5_path = tmp_path / "session_store" / "P7763" / "P7763_S001.h5"
    h5_path.parent.mkdir(parents=True)
    with h5py.File(h5_path, "w") as f:
        g = f.create_group("/streams/BROKEN")
        g.create_dataset("data", data=np.zeros(10))
        # Intentionally not setting t0_session_time_s.
    reader = SessionStoreReader.open(
        tmp_path, animal_id="P7763", session_id="P7763_S001"
    )
    with pytest.raises(ValueError, match="t0_session_time_s"):
        reader.read_stream("BROKEN")


def test_empty_store_list_streams_is_empty(tmp_path: Path):
    """A bare session file with no /streams group lists empty."""
    h5_path = tmp_path / "session_store" / "P7763" / "P7763_S001.h5"
    h5_path.parent.mkdir(parents=True)
    with h5py.File(h5_path, "w") as f:
        f.create_group("/session")
    reader = SessionStoreReader.open(
        tmp_path, animal_id="P7763", session_id="P7763_S001"
    )
    assert reader.list_streams() == []
    assert reader.has_stream("anything") is False
