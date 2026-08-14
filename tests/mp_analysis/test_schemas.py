"""Tests for mp_analysis.schemas.

Each schema is tested with:
  - a valid minimal DataFrame that must pass
  - invalid DataFrames (wrong type, missing column, out-of-range value)
  - the validate_dataframe() helper

The inheritance chain (RawSessionSchema → ExperimentSchema → WSLSSchema)
is also exercised.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pandera.pandas as pa
import pytest

from mp_analysis.schemas import (
    BinnedMeansSchema,
    ExperimentSchema,
    ITIBinnedSchema,
    RawSessionSchema,
    WSLSSchema,
    validate_dataframe,
)


# ---------------------------------------------------------------------------
# Shared builders
# ---------------------------------------------------------------------------


def _raw_session_df(n: int = 5) -> pd.DataFrame:
    """Minimal DataFrame that satisfies RawSessionSchema."""
    return pd.DataFrame({
        "animal_id": ["P1000"] * n,
        "session_date": ["2024-01-01"] * n,
        "session_id": ["P1000_2024-01-01_120000"] * n,
        "trial_number": list(range(1, n + 1)),
        "error_flg": [0.0, 1.0, 0.0, 1.0, 0.0][:n],
        "session_elapsed_time": [float(i * 30) for i in range(n)],
    })


def _experiment_df(n: int = 5) -> pd.DataFrame:
    """Minimal DataFrame that satisfies ExperimentSchema."""
    df = _raw_session_df(n)
    df["condition"] = "none"
    df["iti"] = [float("nan")] + [5000.0] * (n - 1)
    df["sampled_both_wells"] = [0.0] * n
    return df


def _wsls_df(n: int = 5) -> pd.DataFrame:
    """Minimal DataFrame that satisfies WSLSSchema."""
    df = _experiment_df(n)
    df["win_stay"] = [float("nan")] + [1.0, 0.0, 1.0, 0.0][:n - 1]
    df["lose_switch"] = [float("nan")] + [0.0, 1.0, 0.0, 1.0][:n - 1]
    return df


def _binned_means_df() -> pd.DataFrame:
    return pd.DataFrame({
        "condition": ["none", "none", "clon", "clon"],
        "trial_bin": [1, 2, 1, 2],
        "mean": [0.5, 0.6, 0.4, 0.7],
        "sem": [0.02, 0.03, 0.01, 0.04],
        "count": [3, 3, 3, 3],
    })


def _iti_binned_df() -> pd.DataFrame:
    return pd.DataFrame({
        "bin_idx": [1, 2, 3],
        "right_edge_ms": [2000.0, 4000.0, 8000.0],
        "x": [np.log10(2.0), np.log10(4.0), np.log10(8.0)],
        "mean": [0.4, 0.5, 0.6],
        "sem": [0.02, 0.03, 0.04],
        "count": [10, 12, 8],
        "n_total": [15, 18, 10],
    })


# ---------------------------------------------------------------------------
# RawSessionSchema
# ---------------------------------------------------------------------------


class TestRawSessionSchema:
    def test_valid_passes(self):
        RawSessionSchema.validate(_raw_session_df())

    def test_missing_animal_id_raises(self):
        df = _raw_session_df().drop(columns=["animal_id"])
        with pytest.raises(pa.errors.SchemaError):
            RawSessionSchema.validate(df)

    def test_missing_trial_number_raises(self):
        df = _raw_session_df().drop(columns=["trial_number"])
        with pytest.raises(pa.errors.SchemaError):
            RawSessionSchema.validate(df)

    def test_zero_trial_number_raises(self):
        df = _raw_session_df()
        df.loc[0, "trial_number"] = 0
        with pytest.raises(pa.errors.SchemaError):
            RawSessionSchema.validate(df)

    def test_invalid_error_flg_raises(self):
        df = _raw_session_df()
        df.loc[0, "error_flg"] = 2.0  # not in {0.0, 1.0}
        with pytest.raises(pa.errors.SchemaError):
            RawSessionSchema.validate(df)

    def test_negative_elapsed_time_raises(self):
        df = _raw_session_df()
        df.loc[0, "session_elapsed_time"] = -1.0
        with pytest.raises(pa.errors.SchemaError):
            RawSessionSchema.validate(df)

    def test_bad_date_format_raises(self):
        df = _raw_session_df()
        df["session_date"] = "01/01/2024"  # wrong format
        with pytest.raises(pa.errors.SchemaError):
            RawSessionSchema.validate(df)

    def test_extra_columns_allowed(self):
        """Strict=False means unrecognised columns do not fail validation."""
        df = _raw_session_df()
        df["well_id"] = "L"
        df["odor_port_on_ts"] = 12345.0
        RawSessionSchema.validate(df)


# ---------------------------------------------------------------------------
# ExperimentSchema
# ---------------------------------------------------------------------------


class TestExperimentSchema:
    def test_valid_passes(self):
        ExperimentSchema.validate(_experiment_df())

    def test_inherits_raw_session_checks(self):
        """Inherits trial_number ≥ 1 check from RawSessionSchema."""
        df = _experiment_df()
        df.loc[0, "trial_number"] = -1
        with pytest.raises(pa.errors.SchemaError):
            ExperimentSchema.validate(df)

    def test_null_condition_allowed(self):
        """condition may be null for sessions outside catalog windows."""
        df = _experiment_df()
        df.loc[0, "condition"] = None
        ExperimentSchema.validate(df)

    def test_null_iti_allowed(self):
        """ITI is NaN for the first trial of each session."""
        df = _experiment_df()
        df["iti"] = float("nan")
        ExperimentSchema.validate(df)

    def test_invalid_sampled_both_wells_raises(self):
        df = _experiment_df()
        df.loc[0, "sampled_both_wells"] = 0.5  # not in {0.0, 1.0, NaN}
        with pytest.raises(pa.errors.SchemaError):
            ExperimentSchema.validate(df)

    def test_missing_condition_column_raises(self):
        df = _experiment_df().drop(columns=["condition"])
        with pytest.raises(pa.errors.SchemaError):
            ExperimentSchema.validate(df)


# ---------------------------------------------------------------------------
# WSLSSchema
# ---------------------------------------------------------------------------


class TestWSLSSchema:
    def test_valid_passes(self):
        WSLSSchema.validate(_wsls_df())

    def test_inherits_experiment_checks(self):
        df = _wsls_df()
        df.loc[0, "error_flg"] = 99.0  # invalid
        with pytest.raises(pa.errors.SchemaError):
            WSLSSchema.validate(df)

    def test_nan_wsls_allowed(self):
        """win_stay / lose_switch are NaN on first trial and opposite-outcome trials."""
        df = _wsls_df()
        df["win_stay"] = float("nan")
        df["lose_switch"] = float("nan")
        WSLSSchema.validate(df)

    def test_invalid_win_stay_value_raises(self):
        df = _wsls_df()
        df.loc[1, "win_stay"] = 2.0  # not in {0.0, 1.0, NaN}
        with pytest.raises(pa.errors.SchemaError):
            WSLSSchema.validate(df)

    def test_missing_lose_switch_raises(self):
        df = _wsls_df().drop(columns=["lose_switch"])
        with pytest.raises(pa.errors.SchemaError):
            WSLSSchema.validate(df)


# ---------------------------------------------------------------------------
# BinnedMeansSchema
# ---------------------------------------------------------------------------


class TestBinnedMeansSchema:
    def test_valid_passes(self):
        BinnedMeansSchema.validate(_binned_means_df())

    def test_negative_sem_raises(self):
        df = _binned_means_df()
        df.loc[0, "sem"] = -0.01
        with pytest.raises(pa.errors.SchemaError):
            BinnedMeansSchema.validate(df)

    def test_zero_count_raises(self):
        df = _binned_means_df()
        df.loc[0, "count"] = 0
        with pytest.raises(pa.errors.SchemaError):
            BinnedMeansSchema.validate(df)

    def test_null_mean_allowed(self):
        """mean may be NaN when a bin has no valid data."""
        df = _binned_means_df()
        df.loc[0, "mean"] = float("nan")
        BinnedMeansSchema.validate(df)

    def test_extra_columns_allowed(self):
        df = _binned_means_df()
        df["animal_id"] = "P1000"
        BinnedMeansSchema.validate(df)


# ---------------------------------------------------------------------------
# ITIBinnedSchema
# ---------------------------------------------------------------------------


class TestITIBinnedSchema:
    def test_valid_passes(self):
        ITIBinnedSchema.validate(_iti_binned_df())

    def test_zero_right_edge_ms_raises(self):
        df = _iti_binned_df()
        df.loc[0, "right_edge_ms"] = 0.0
        with pytest.raises(pa.errors.SchemaError):
            ITIBinnedSchema.validate(df)

    def test_negative_sem_raises(self):
        df = _iti_binned_df()
        df.loc[0, "sem"] = -0.01
        with pytest.raises(pa.errors.SchemaError):
            ITIBinnedSchema.validate(df)

    def test_n_total_less_than_count_raises(self):
        """Custom dataframe check: n_total >= count."""
        df = _iti_binned_df()
        df.loc[0, "n_total"] = 5   # count is 10 → violation
        with pytest.raises(pa.errors.SchemaError):
            ITIBinnedSchema.validate(df)

    def test_n_total_equal_to_count_passes(self):
        df = _iti_binned_df()
        df["n_total"] = df["count"]  # exactly equal → valid
        ITIBinnedSchema.validate(df)


# ---------------------------------------------------------------------------
# validate_dataframe helper
# ---------------------------------------------------------------------------


class TestValidateDataframe:
    def test_valid_df_returns_df(self):
        df = _wsls_df()
        result = validate_dataframe(df, WSLSSchema)
        assert isinstance(result, pd.DataFrame)
        assert len(result) == len(df)

    def test_invalid_df_raises_schema_error(self):
        df = _raw_session_df()
        df.loc[0, "error_flg"] = 5.0
        with pytest.raises(pa.errors.SchemaError):
            validate_dataframe(df, RawSessionSchema)

    def test_head_parameter_limits_rows(self):
        """head= validates only the first N rows; errors in later rows are ignored."""
        df = _raw_session_df(n=5)
        df.loc[4, "error_flg"] = 9.0  # error is in row 4, outside head=3
        # Should pass because only the first 3 rows are validated
        validate_dataframe(df, RawSessionSchema, head=3)

    def test_head_parameter_catches_early_error(self):
        df = _raw_session_df(n=5)
        df.loc[1, "error_flg"] = 9.0  # error is in row 1, inside head=3
        with pytest.raises(pa.errors.SchemaError):
            validate_dataframe(df, RawSessionSchema, head=3)

    def test_lazy_mode_collects_all_errors(self):
        """lazy=True raises SchemaErrors with all failures rather than stopping early."""
        df = _raw_session_df(n=5)
        df.loc[0, "error_flg"] = 9.0
        df.loc[1, "trial_number"] = -5
        with pytest.raises(pa.errors.SchemaErrors):
            validate_dataframe(df, RawSessionSchema, lazy=True)
