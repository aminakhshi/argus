"""Tests for the three Phase 8 clock-and-alignment schemas.

# SPEC: DATA_ARCHITECTURE_v0.35.md §"clock_sources.parquet" lines 290-299
# SPEC: DATA_ARCHITECTURE_v0.35.md §"session_alignment.parquet" lines 301-321
# SPEC: DATA_ARCHITECTURE_v0.35.md §"clock_transforms.parquet" lines 1071-1085
# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md line 905 (alignment policy trio)
"""

from __future__ import annotations

import pandas as pd
import pandera.pandas as pa
import pytest

from argus.schemas import (
    SCHEMA_REGISTRY,
    ClockSourcesSchema,
    ClockTransformsSchema,
    SessionAlignmentSchema,
    get_schema,
)


# ---------------------------------------------------------------------------
# clock_sources.parquet
# ---------------------------------------------------------------------------


def _clock_sources_row() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "clock_id": ["CLK_S001_task"],
            "session_id": ["S001"],
            "clock_name": ["med_pc_task_clock"],
            "clock_type": ["task"],
            "native_units": ["seconds"],
            "notes": [None],
        }
    )


def test_clock_sources_accepts_valid_row():
    ClockSourcesSchema.validate(_clock_sources_row())


def test_clock_sources_in_registry():
    assert "clock_sources" in SCHEMA_REGISTRY
    assert get_schema("clock_sources") is ClockSourcesSchema


def test_clock_sources_rejects_duplicate_clock_id():
    df = pd.concat([_clock_sources_row(), _clock_sources_row()], ignore_index=True)
    with pytest.raises(pa.errors.SchemaError):
        ClockSourcesSchema.validate(df)


@pytest.mark.parametrize(
    "clock_type",
    ["task", "photometry", "video", "ephys", "custom_lab_dev_clock"],
)
def test_clock_sources_open_vocabulary_clock_type(clock_type: str):
    """Per A0b audit precedent, ``clock_type`` is open vocabulary (no isin)."""
    df = _clock_sources_row()
    df.loc[0, "clock_type"] = clock_type
    ClockSourcesSchema.validate(df)


def test_clock_sources_rejects_null_required_columns():
    for col in ("clock_id", "session_id", "clock_name", "clock_type", "native_units"):
        df = _clock_sources_row()
        df.loc[0, col] = None
        with pytest.raises(pa.errors.SchemaError):
            ClockSourcesSchema.validate(df)


def test_clock_sources_notes_nullable():
    df = _clock_sources_row()
    df.loc[0, "notes"] = None  # already None, but explicit
    ClockSourcesSchema.validate(df)


# ---------------------------------------------------------------------------
# session_alignment.parquet
# ---------------------------------------------------------------------------


def _session_alignment_row() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "alignment_id": ["ALN_S001_v1"],
            "session_id": ["S001"],
            "reference_clock_id": ["CLK_S001_task"],
            "method": ["TTL solve"],
            "transform_model": ["constant offset"],
            "offset_s": [0.012],
            "max_residual_error_ms": [3.2],
            "rms_residual_error_ms": [1.1],
            "valid_start_time_s": [0.0],
            "valid_end_time_s": [3600.0],
            "status": ["approved"],
            "computed_by": ["auto_ttl_solver_v1"],
            "approved_by": ["aaron"],
            "software_version": ["argus@phase-8"],
            "created_at": ["2026-05-28T00:00:00"],
        }
    )


def test_session_alignment_accepts_valid_row():
    SessionAlignmentSchema.validate(_session_alignment_row())


def test_session_alignment_in_registry():
    assert "session_alignment" in SCHEMA_REGISTRY
    assert get_schema("session_alignment") is SessionAlignmentSchema


@pytest.mark.parametrize("status", ["approved", "provisional", "failed"])
def test_session_alignment_accepts_each_status(status: str):
    """The three controlled vocabulary values per SPEC line 315."""
    df = _session_alignment_row()
    df.loc[0, "status"] = status
    SessionAlignmentSchema.validate(df)


@pytest.mark.parametrize(
    "bad_status", ["unverified", "pending", "draft", "", "APPROVED"]
)
def test_session_alignment_rejects_unknown_status(bad_status: str):
    """Closed vocabulary: only ``approved | provisional | failed`` allowed.

    Resolution recorded 2026-05-28 (PROGRESS.md journal): no 4th
    ``unverified`` value — that state is encoded as
    ``status='provisional', approved_by=NULL``.
    """
    df = _session_alignment_row()
    df.loc[0, "status"] = bad_status
    with pytest.raises(pa.errors.SchemaError):
        SessionAlignmentSchema.validate(df)


def test_session_alignment_provisional_with_null_approver():
    """The Q1 encoding: pipeline auto-wrote, no human review yet."""
    df = _session_alignment_row()
    df.loc[0, "status"] = "provisional"
    df.loc[0, "computed_by"] = "auto_ttl_solver_v1"
    df.loc[0, "approved_by"] = None
    SessionAlignmentSchema.validate(df)


def test_session_alignment_failed_with_null_residuals():
    """Failed alignment may have no residuals — both error columns nullable."""
    df = _session_alignment_row()
    df.loc[0, "status"] = "failed"
    df.loc[0, "max_residual_error_ms"] = None
    df.loc[0, "rms_residual_error_ms"] = None
    SessionAlignmentSchema.validate(df)


def test_session_alignment_open_ended_valid_end():
    """``valid_end_time_s`` nullable per ADR-013 open-ended-upper-bound convention."""
    df = _session_alignment_row()
    df.loc[0, "valid_end_time_s"] = None
    SessionAlignmentSchema.validate(df)


def test_session_alignment_rejects_negative_valid_start():
    df = _session_alignment_row()
    df.loc[0, "valid_start_time_s"] = -0.01
    with pytest.raises(pa.errors.SchemaError):
        SessionAlignmentSchema.validate(df)


def test_session_alignment_rejects_duplicate_alignment_id():
    df = pd.concat(
        [_session_alignment_row(), _session_alignment_row()], ignore_index=True
    )
    with pytest.raises(pa.errors.SchemaError):
        SessionAlignmentSchema.validate(df)


@pytest.mark.parametrize(
    "method",
    ["TTL solve", "pulse matching", "drift fit", "manual", "lab_custom_v2"],
)
def test_session_alignment_open_vocabulary_method(method: str):
    df = _session_alignment_row()
    df.loc[0, "method"] = method
    SessionAlignmentSchema.validate(df)


@pytest.mark.parametrize(
    "transform_model",
    ["constant offset", "affine drift", "piecewise fit", "custom_quintic_v1"],
)
def test_session_alignment_open_vocabulary_transform_model(transform_model: str):
    df = _session_alignment_row()
    df.loc[0, "transform_model"] = transform_model
    SessionAlignmentSchema.validate(df)


# ---------------------------------------------------------------------------
# clock_transforms.parquet
# ---------------------------------------------------------------------------


def _clock_transforms_row() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "clock_transform_id": ["XFM_S001_photo_to_task"],
            "session_id": ["S001"],
            "source_clock_id": ["CLK_S001_photometry"],
            "target_clock_id": ["CLK_S001_task"],
            "method": ["TTL fit"],
            "parameters_json": ['{"offset_s": 0.012, "drift_ppm": 0.0}'],
            "residual_error_ms": [1.4],
            "status": ["approved"],
            "source_run_id": ["RUN_phase8_align_v1"],
        }
    )


def test_clock_transforms_accepts_valid_row():
    ClockTransformsSchema.validate(_clock_transforms_row())


def test_clock_transforms_in_registry():
    assert "clock_transforms" in SCHEMA_REGISTRY
    assert get_schema("clock_transforms") is ClockTransformsSchema


@pytest.mark.parametrize("status", ["approved", "provisional", "failed"])
def test_clock_transforms_accepts_each_status(status: str):
    df = _clock_transforms_row()
    df.loc[0, "status"] = status
    ClockTransformsSchema.validate(df)


@pytest.mark.parametrize(
    "bad_status", ["unverified", "pending", "draft", "", "APPROVED"]
)
def test_clock_transforms_rejects_unknown_status(bad_status: str):
    df = _clock_transforms_row()
    df.loc[0, "status"] = bad_status
    with pytest.raises(pa.errors.SchemaError):
        ClockTransformsSchema.validate(df)


def test_clock_transforms_rejects_duplicate_clock_transform_id():
    df = pd.concat(
        [_clock_transforms_row(), _clock_transforms_row()], ignore_index=True
    )
    with pytest.raises(pa.errors.SchemaError):
        ClockTransformsSchema.validate(df)


def test_clock_transforms_source_run_id_nullable():
    """Manually-entered transforms have no source run."""
    df = _clock_transforms_row()
    df.loc[0, "source_run_id"] = None
    ClockTransformsSchema.validate(df)


def test_clock_transforms_residual_error_nullable():
    """Failed transforms may have no residual."""
    df = _clock_transforms_row()
    df.loc[0, "status"] = "failed"
    df.loc[0, "residual_error_ms"] = None
    ClockTransformsSchema.validate(df)


@pytest.mark.parametrize(
    "method",
    ["offset", "TTL fit", "pulse matching", "drift model", "piecewise affine",
     "custom_method_v1"],
)
def test_clock_transforms_open_vocabulary_method(method: str):
    df = _clock_transforms_row()
    df.loc[0, "method"] = method
    ClockTransformsSchema.validate(df)


def test_clock_transforms_rejects_null_required_columns():
    for col in (
        "clock_transform_id",
        "session_id",
        "source_clock_id",
        "target_clock_id",
        "method",
        "parameters_json",
        "status",
    ):
        df = _clock_transforms_row()
        df.loc[0, col] = None
        with pytest.raises(pa.errors.SchemaError):
            ClockTransformsSchema.validate(df)
