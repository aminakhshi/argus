"""Schema tests for the Phase 8 streams registry.

# SPEC: DATA_ARCHITECTURE_v0.35.md §"streams.parquet" lines 323-340
"""

from __future__ import annotations

import pandas as pd
import pandera.pandas as pa
import pytest

from argus.schemas import SCHEMA_REGISTRY, StreamsSchema, get_schema


def _streams_row() -> pd.DataFrame:
    """One valid row exercising all 12 spec columns."""
    return pd.DataFrame(
        {
            "stream_id": ["S001__S_green"],
            "session_id": ["S001"],
            "stream_name": ["green"],
            "modality": ["photometry"],
            "sampling_kind": ["dense_uniform"],
            "n_channels": pd.array([1], dtype="Int64"),
            "sample_rate_hz": [120.0],
            "units": ["V"],
            "alignment_id": ["ALN_S001_v1"],
            "backend_path": ["streams/S001__S_green"],
            "quality_status": ["ok"],
            "notes": [None],
        }
    )


# ---------------------------------------------------------------------------
# Basic acceptance + registry wiring
# ---------------------------------------------------------------------------


def test_streams_accepts_valid_row():
    StreamsSchema.validate(_streams_row())


def test_streams_in_registry():
    assert "streams" in SCHEMA_REGISTRY
    assert get_schema("streams") is StreamsSchema


# ---------------------------------------------------------------------------
# Primary key
# ---------------------------------------------------------------------------


def test_streams_rejects_duplicate_stream_id():
    df = pd.concat([_streams_row(), _streams_row()], ignore_index=True)
    with pytest.raises(pa.errors.SchemaError):
        StreamsSchema.validate(df)


# ---------------------------------------------------------------------------
# Closed controlled vocabularies (SPEC literals)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "sampling_kind",
    ["dense_uniform", "dense_irregular", "sparse_timestamps", "ragged"],
)
def test_streams_accepts_spec_sampling_kinds(sampling_kind: str):
    """SPEC: DATA_ARCHITECTURE_v0.35.md line 331 lists exactly these four."""
    df = _streams_row()
    df.loc[0, "sampling_kind"] = sampling_kind
    if sampling_kind != "dense_uniform":
        df.loc[0, "sample_rate_hz"] = None  # not required for non-dense_uniform
    StreamsSchema.validate(df)


@pytest.mark.parametrize("bad", ["continuous", "DENSE_UNIFORM", "spikes", ""])
def test_streams_rejects_non_spec_sampling_kind(bad: str):
    df = _streams_row()
    df.loc[0, "sampling_kind"] = bad
    with pytest.raises(pa.errors.SchemaError):
        StreamsSchema.validate(df)


@pytest.mark.parametrize("quality_status", ["ok", "warning", "failed"])
def test_streams_accepts_spec_quality_status(quality_status: str):
    """SPEC: DATA_ARCHITECTURE_v0.35.md line 337 lists exactly these three."""
    df = _streams_row()
    df.loc[0, "quality_status"] = quality_status
    StreamsSchema.validate(df)


@pytest.mark.parametrize("bad", ["unknown", "approved", "OK", ""])
def test_streams_rejects_non_spec_quality_status(bad: str):
    df = _streams_row()
    df.loc[0, "quality_status"] = bad
    with pytest.raises(pa.errors.SchemaError):
        StreamsSchema.validate(df)


# ---------------------------------------------------------------------------
# Open vocabularies (precedent: clock_type / event_type)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "modality",
    ["photometry", "lfp", "video_pose", "speed", "ephys_rate", "spike_times", "thermal_imaging"],
)
def test_streams_open_vocabulary_modality(modality: str):
    """SPEC: DATA_ARCHITECTURE_v0.35.md line 330 ends with 'etc.' — open vocabulary."""
    df = _streams_row()
    df.loc[0, "modality"] = modality
    StreamsSchema.validate(df)


@pytest.mark.parametrize("stream_name", ["DA_L", "GCaMP_NAc", "CA1_LFP", "position_xy", "custom_xyz"])
def test_streams_open_vocabulary_stream_name(stream_name: str):
    df = _streams_row()
    df.loc[0, "stream_name"] = stream_name
    df.loc[0, "stream_id"] = f"S001__S_{stream_name}"
    StreamsSchema.validate(df)


# ---------------------------------------------------------------------------
# Nullability
# ---------------------------------------------------------------------------


def test_streams_n_channels_nullable():
    df = _streams_row()
    df["n_channels"] = pd.array([pd.NA], dtype="Int64")
    StreamsSchema.validate(df)


def test_streams_sample_rate_hz_nullable():
    """Non-uniform streams have no fixed rate."""
    df = _streams_row()
    df.loc[0, "sampling_kind"] = "sparse_timestamps"
    df.loc[0, "sample_rate_hz"] = None
    StreamsSchema.validate(df)


def test_streams_notes_nullable():
    df = _streams_row()
    df.loc[0, "notes"] = None
    StreamsSchema.validate(df)


@pytest.mark.parametrize(
    "col",
    [
        "stream_id",
        "session_id",
        "stream_name",
        "modality",
        "sampling_kind",
        "units",
        "alignment_id",
        "backend_path",
        "quality_status",
    ],
)
def test_streams_rejects_null_required_columns(col: str):
    df = _streams_row()
    df.loc[0, col] = None
    with pytest.raises(pa.errors.SchemaError):
        StreamsSchema.validate(df)


# ---------------------------------------------------------------------------
# n_channels range
# ---------------------------------------------------------------------------


def test_streams_rejects_zero_n_channels():
    """``n_channels`` >= 1; zero would be meaningless."""
    df = _streams_row()
    df["n_channels"] = pd.array([0], dtype="Int64")
    with pytest.raises(pa.errors.SchemaError):
        StreamsSchema.validate(df)
