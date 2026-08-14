"""Round-trip read/write tests for the Phase 8 clock-and-alignment trio.

# SPEC: DATA_ARCHITECTURE_v0.35.md §"clock_sources.parquet" lines 290-299
# SPEC: DATA_ARCHITECTURE_v0.35.md §"session_alignment.parquet" lines 301-321
# SPEC: DATA_ARCHITECTURE_v0.35.md §"clock_transforms.parquet" lines 1071-1085

Validates that hand-crafted Parquet fixtures for each table flow through
``argus.tables.read_table`` (the only legitimate disk → DataFrame path per
``.claude/rules/argus-migration.md`` hard rule #4) and that the schema
registry rejects bad ``status`` values at read time.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from argus.errors import SchemaValidationError
from argus.tables import read_table


# ---------------------------------------------------------------------------
# Fixture frames
# ---------------------------------------------------------------------------


def _clock_sources_df() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "clock_id": ["CLK_S001_task", "CLK_S001_photometry"],
            "session_id": ["S001", "S001"],
            "clock_name": ["med_pc_task_clock", "doric_photometry_clock"],
            "clock_type": ["task", "photometry"],
            "native_units": ["seconds", "samples"],
            "notes": [None, "Doric Neuroscience Studio v5.4"],
        }
    )


def _session_alignment_df() -> pd.DataFrame:
    """Three rows exercising each ``status`` value.

    Row 0: ``approved`` with full residuals + approver.
    Row 1: ``provisional`` with auto-computed transform, no human review
           (``approved_by=NULL``) — the Q1 encoding.
    Row 2: ``failed`` with null residuals and null end time (open-ended).
    """
    return pd.DataFrame(
        {
            "alignment_id": ["ALN_S001_v1", "ALN_S002_v1", "ALN_S003_v1"],
            "session_id": ["S001", "S002", "S003"],
            "reference_clock_id": [
                "CLK_S001_task",
                "CLK_S002_task",
                "CLK_S003_task",
            ],
            "method": ["TTL solve", "TTL solve", "TTL solve"],
            "transform_model": [
                "constant offset",
                "affine drift",
                "constant offset",
            ],
            "offset_s": [0.012, 0.008, 0.0],
            "max_residual_error_ms": [3.2, 5.1, None],
            "rms_residual_error_ms": [1.1, 1.9, None],
            "valid_start_time_s": [0.0, 0.0, 0.0],
            "valid_end_time_s": [3600.0, 3450.5, None],
            "status": ["approved", "provisional", "failed"],
            "computed_by": [
                "auto_ttl_solver_v1",
                "auto_ttl_solver_v1",
                "auto_ttl_solver_v1",
            ],
            "approved_by": ["aaron", None, None],
            "software_version": [
                "argus@phase-8",
                "argus@phase-8",
                "argus@phase-8",
            ],
            "created_at": [
                "2026-05-28T00:00:00",
                "2026-05-28T00:00:00",
                "2026-05-28T00:00:00",
            ],
        }
    )


def _clock_transforms_df() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "clock_transform_id": [
                "XFM_S001_photo_to_task",
                "XFM_S002_photo_to_task",
            ],
            "session_id": ["S001", "S002"],
            "source_clock_id": [
                "CLK_S001_photometry",
                "CLK_S002_photometry",
            ],
            "target_clock_id": ["CLK_S001_task", "CLK_S002_task"],
            "method": ["TTL fit", "drift model"],
            "parameters_json": [
                '{"offset_s": 0.012, "drift_ppm": 0.0}',
                '{"offset_s": 0.008, "drift_ppm": 1.4}',
            ],
            "residual_error_ms": [1.4, 2.2],
            "status": ["approved", "provisional"],
            "source_run_id": ["RUN_phase8_align_v1", None],
        }
    )


# ---------------------------------------------------------------------------
# Round-trip via the canonical loader
# ---------------------------------------------------------------------------


def _write_table(root: Path, name: str, df: pd.DataFrame) -> None:
    tables = root / "tables"
    tables.mkdir(parents=True, exist_ok=True)
    df.to_parquet(tables / f"{name}.parquet", index=False)


@pytest.mark.parametrize(
    "name, df_fn",
    [
        ("clock_sources", _clock_sources_df),
        ("session_alignment", _session_alignment_df),
        ("clock_transforms", _clock_transforms_df),
    ],
)
def test_roundtrip_clean_fixture(tmp_path: Path, name: str, df_fn):
    """Each table writes → reads back via ``read_table`` with no schema errors."""
    original = df_fn()
    _write_table(tmp_path, name, original)
    loaded = read_table(tmp_path, name)
    pd.testing.assert_frame_equal(loaded, original)


def test_session_alignment_bad_status_rejected_on_read(tmp_path: Path):
    """A deliberately bad ``status`` value triggers ``SchemaValidationError`` at read.

    Q1 resolution recorded 2026-05-28: ``unverified`` is not a valid value;
    "transform written, no human review yet" is encoded as
    ``status='provisional', approved_by=NULL``.
    """
    bad = _session_alignment_df()
    bad.loc[1, "status"] = "unverified"
    _write_table(tmp_path, "session_alignment", bad)
    with pytest.raises(SchemaValidationError, match="session_alignment"):
        read_table(tmp_path, "session_alignment")


def test_clock_transforms_bad_status_rejected_on_read(tmp_path: Path):
    bad = _clock_transforms_df()
    bad.loc[0, "status"] = "draft"
    _write_table(tmp_path, "clock_transforms", bad)
    with pytest.raises(SchemaValidationError, match="clock_transforms"):
        read_table(tmp_path, "clock_transforms")


def test_clock_sources_open_vocabulary_round_trips(tmp_path: Path):
    """An unusual ``clock_type`` value (open vocabulary) round-trips cleanly."""
    df = _clock_sources_df()
    df.loc[0, "clock_type"] = "custom_lab_dev_clock"
    _write_table(tmp_path, "clock_sources", df)
    loaded = read_table(tmp_path, "clock_sources")
    assert loaded.loc[0, "clock_type"] == "custom_lab_dev_clock"
