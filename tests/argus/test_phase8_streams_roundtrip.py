"""Round-trip read/write tests for the Phase 8 streams registry.

# SPEC: DATA_ARCHITECTURE_v0.35.md §"streams.parquet" lines 323-340
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from argus.errors import SchemaValidationError
from argus.tables import read_table


def _streams_df() -> pd.DataFrame:
    """Three rows exercising the dense_uniform path + each quality_status."""
    return pd.DataFrame(
        {
            "stream_id": [
                "S001__S_green",
                "S001__S_control",
                "S002__S_red_VS",
            ],
            "session_id": ["S001", "S001", "S002"],
            "stream_name": ["green", "control", "red_VS"],
            "modality": ["photometry", "photometry", "photometry"],
            "sampling_kind": ["dense_uniform", "dense_uniform", "dense_uniform"],
            "n_channels": pd.array([1, 1, 1], dtype="Int64"),
            "sample_rate_hz": [120.0, 120.0, 120.0],
            "units": ["V", "V", "V"],
            "alignment_id": [
                "ALN_S001_v1",
                "ALN_S001_v1",
                "ALN_S002_v1",
            ],
            "backend_path": [
                "streams/S001__S_green",
                "streams/S001__S_control",
                "streams/S002__S_red_VS",
            ],
            "quality_status": ["ok", "warning", "failed"],
            "notes": [None, "low SNR on session 001 control channel", None],
        }
    )


def _write_table(root: Path, name: str, df: pd.DataFrame) -> None:
    tables = root / "tables"
    tables.mkdir(parents=True, exist_ok=True)
    df.to_parquet(tables / f"{name}.parquet", index=False)


def test_streams_roundtrip_clean_fixture(tmp_path: Path):
    original = _streams_df()
    _write_table(tmp_path, "streams", original)
    loaded = read_table(tmp_path, "streams")
    pd.testing.assert_frame_equal(loaded, original)


def test_streams_bad_sampling_kind_rejected_on_read(tmp_path: Path):
    bad = _streams_df()
    bad.loc[1, "sampling_kind"] = "continuous"  # spec literal: dense_uniform et al.
    _write_table(tmp_path, "streams", bad)
    with pytest.raises(SchemaValidationError, match="streams"):
        read_table(tmp_path, "streams")


def test_streams_bad_quality_status_rejected_on_read(tmp_path: Path):
    bad = _streams_df()
    bad.loc[0, "quality_status"] = "unknown"  # spec literal: ok | warning | failed
    _write_table(tmp_path, "streams", bad)
    with pytest.raises(SchemaValidationError, match="streams"):
        read_table(tmp_path, "streams")


def test_streams_open_vocabulary_modality_round_trips(tmp_path: Path):
    """An unusual ``modality`` value (open vocabulary) round-trips cleanly."""
    df = _streams_df()
    df.loc[0, "modality"] = "thermal_imaging"
    _write_table(tmp_path, "streams", df)
    loaded = read_table(tmp_path, "streams")
    assert loaded.loc[0, "modality"] == "thermal_imaging"
