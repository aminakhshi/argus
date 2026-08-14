"""Tests for photometry_analysis.schemas."""

import numpy as np
import pandas as pd
import pytest
import pandera as pa

from photometry_analysis.schemas import (
    EpochSummarySchema,
    EventTableSchema,
    ExtractedSignalSchema,
    validate_dataframe,
)


class TestExtractedSignalSchema:

    def test_valid_signals(self):
        df = pd.DataFrame({
            "time_s": [0.0, 0.01, 0.02],
            "green": [0.5, 0.6, 0.7],
            "red_VS": [0.3, 0.4, 0.5],
            "red_DS": [0.2, 0.3, 0.4],
            "control": [1.0, 1.1, 1.2],
        })
        result = validate_dataframe(df, ExtractedSignalSchema)
        assert len(result) == 3

    def test_negative_time_fails(self):
        df = pd.DataFrame({
            "time_s": [-1.0, 0.0, 1.0],
            "green": [0.5, 0.6, 0.7],
        })
        with pytest.raises(pa.errors.SchemaError):
            validate_dataframe(df, ExtractedSignalSchema)

    def test_extra_columns_allowed(self):
        df = pd.DataFrame({
            "time_s": [0.0, 0.01],
            "green": [0.5, 0.6],
            "extra_col": [1, 2],
        })
        result = validate_dataframe(df, ExtractedSignalSchema)
        assert "extra_col" in result.columns


class TestEventTableSchema:

    def test_valid_events(self):
        df = pd.DataFrame({
            "trial_number": [1, 2, 3],
            "outcome": [0.0, 1.0, 0.0],
            "animal_id": ["P001", "P001", "P001"],
            "session_id": ["P001_2026-01-01"] * 3,
        })
        result = validate_dataframe(df, EventTableSchema)
        assert len(result) == 3

    def test_invalid_outcome(self):
        df = pd.DataFrame({
            "trial_number": [1, 2],
            "outcome": [0.0, 2.0],  # invalid: not 0 or 1
            "animal_id": ["P001", "P001"],
            "session_id": ["P001_2026-01-01"] * 2,
        })
        with pytest.raises(pa.errors.SchemaError):
            validate_dataframe(df, EventTableSchema)

    def test_zero_trial_number_fails(self):
        df = pd.DataFrame({
            "trial_number": [0, 1],  # 0 is invalid (must be >= 1)
            "outcome": [0.0, 1.0],
            "animal_id": ["P001", "P001"],
            "session_id": ["P001_2026-01-01"] * 2,
        })
        with pytest.raises(pa.errors.SchemaError):
            validate_dataframe(df, EventTableSchema)


class TestEpochSummarySchema:

    def test_valid_summary(self):
        df = pd.DataFrame({
            "trial_number": [1, 2, 3],
            "peak_amplitude": [0.5, 0.3, 0.8],
            "peak_latency": [0.5, 1.0, 0.2],
            "mean_in_window": [0.2, 0.1, 0.4],
            "auc": [0.5, 0.3, 0.9],
        })
        result = validate_dataframe(df, EpochSummarySchema)
        assert len(result) == 3

    def test_missing_metric_column_fails(self):
        df = pd.DataFrame({
            "trial_number": [1, 2],
            "peak_amplitude": [0.5, 0.3],
            # missing peak_latency, mean_in_window, auc
        })
        with pytest.raises(pa.errors.SchemaError):
            validate_dataframe(df, EpochSummarySchema)


class TestValidateDataframe:

    def test_head_parameter(self):
        df = pd.DataFrame({
            "time_s": np.arange(100, dtype=float) / 100,
            "green": np.random.randn(100),
        })
        # Should only validate first 5 rows
        result = validate_dataframe(df, ExtractedSignalSchema, head=5)
        assert len(result) == 5

    def test_lazy_collects_all_errors(self):
        df = pd.DataFrame({
            "time_s": [-1.0, -2.0],  # two errors
            "green": [0.5, 0.6],
        })
        with pytest.raises(pa.errors.SchemaErrors):
            validate_dataframe(df, ExtractedSignalSchema, lazy=True)
