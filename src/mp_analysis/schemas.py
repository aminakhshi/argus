"""Pandera DataFrame schemas for the mp_analysis pipeline.

Each schema class validates the structure and value constraints of DataFrames
produced at specific pipeline stages.  Schemas are **opt-in** validation
layers — existing library functions are not modified.  Call them explicitly
in analysis code or notebooks to catch data issues early.

Usage
-----
>>> from mp_analysis.schemas import ExperimentSchema, validate_dataframe
>>> validate_dataframe(df, ExperimentSchema)   # raises if invalid

Schema hierarchy
----------------
RawSessionSchema
    └── ExperimentSchema
            ├── WSLSSchema
            ├── ExtendedExperimentSchema
            └── BlockAnalysisSchema

BinnedMeansSchema   (standalone — output of compute_*_bin_means)
ITIBinnedSchema     (standalone — output of iti_binned_summary)
"""

from __future__ import annotations

import warnings
from typing import Optional

import pandas as pd
import pandera.pandas as pa
from pandera.pandas import DataFrameModel
from pandera.typing.pandas import Series


# ---------------------------------------------------------------------------
# RawSessionSchema — output of load_session()
# ---------------------------------------------------------------------------


class RawSessionSchema(DataFrameModel):
    """Validates the output of :func:`mp_analysis.io.load_session`.

    Only the columns that are always present regardless of experiment are
    checked here.  The raw CSV columns (timestamps, lick counts, etc.) vary
    by experiment and are NOT listed — Pandera ignores unspecified columns
    when ``Config.strict = False`` (the default).
    """

    animal_id: Series[str] = pa.Field(
        nullable=False,
        description="Rat identifier extracted from filename (e.g. 'P3316').",
    )
    session_date: Series[str] = pa.Field(
        nullable=False,
        str_matches=r"^\d{4}-\d{2}-\d{2}$",
        description="Session date in YYYY-MM-DD format.",
    )
    session_id: Series[str] = pa.Field(
        nullable=False,
        description="Unique session key: '{animal_id}_{session_date}_{HHMMSS}'.",
    )
    trial_number: Series[int] = pa.Field(
        ge=1,
        nullable=False,
        description="1-indexed trial position within the session file.",
    )
    error_flg: Series[float] = pa.Field(
        isin=[0.0, 1.0],
        nullable=False,
        description="0 = correct choice, 1 = error (wrong choice or no-go).",
    )
    session_elapsed_time: Series[float] = pa.Field(
        ge=0.0,
        nullable=False,
        description="Seconds since the first trial_start_ts in this session.",
    )

    class Config:
        strict = False  # allow extra columns from CSV
        coerce = False


# ---------------------------------------------------------------------------
# ExperimentSchema — output of load_experiment()
# ---------------------------------------------------------------------------


class ExperimentSchema(RawSessionSchema):
    """Validates the output of :func:`mp_analysis.io.load_experiment`.

    Extends :class:`RawSessionSchema` with columns added by the experiment
    loader: condition label, ITI, sampled_both_wells, and timing metrics.
    """

    condition: Series[str] = pa.Field(
        nullable=True,  # sessions outside any catalog window may be None
        description="Condition label from the catalog (e.g. 'none', 'clon').",
    )
    iti: Series[float] = pa.Field(
        nullable=True,  # NaN for the first trial of each session
        description="Inter-trial interval in milliseconds.",
    )
    sampled_both_wells: Series[float] = pa.Field(
        isin=[0.0, 1.0],
        nullable=True,
        description="1 if animal visited both wells this trial, else 0.",
    )

    class Config:
        strict = False
        coerce = False


# ---------------------------------------------------------------------------
# WSLSSchema — output of add_wsls()
# ---------------------------------------------------------------------------


class WSLSSchema(ExperimentSchema):
    """Validates the output of :func:`mp_analysis.metrics.add_wsls`.

    Extends :class:`ExperimentSchema` with the win_stay and lose_switch
    columns.  Both are float (0.0 / 1.0) with NaN for trials where the
    metric is undefined (first trial of a session, or the opposite outcome).
    """

    win_stay: Series[float] = pa.Field(
        isin=[0.0, 1.0],
        nullable=True,
        description="1 = repeated choice after win; 0 = switched after win. "
                    "NaN on loss trials, first trial, or multi-well trials.",
    )
    lose_switch: Series[float] = pa.Field(
        isin=[0.0, 1.0],
        nullable=True,
        description="1 = switched choice after loss; 0 = stayed after loss. "
                    "NaN on win trials, first trial, or multi-well trials.",
    )

    class Config:
        strict = False
        coerce = False


# ---------------------------------------------------------------------------
# BinnedMeansSchema — output of compute_trial_bin_means / compute_time_bin_means
# ---------------------------------------------------------------------------


class ExtendedExperimentSchema(ExperimentSchema):
    """Validates output of ``load_experiment(compute_extended=True)``.

    Extends :class:`ExperimentSchema` with derived fields from Phases 3–4.
    All new columns are nullable because they depend on raw timestamp columns
    that may not be present in every experiment.
    """

    iti_after_win: Series[float] = pa.Field(
        nullable=True,
        description="ITI (ms) when the previous trial was a win.",
    )
    iti_after_lose: Series[float] = pa.Field(
        nullable=True,
        description="ITI (ms) when the previous trial was a loss.",
    )
    test_day_idx: Series[float] = pa.Field(
        ge=1.0,
        nullable=True,
        description="1-indexed test day number per animal.",
    )
    consec_trial_idx: Series[float] = pa.Field(
        ge=1.0,
        nullable=True,
        description="Consecutive trial index across all sessions per animal.",
    )
    prob_same: Series[float] = pa.Field(
        ge=0.0,
        le=1.0,
        nullable=True,
        description="P(same choice as previous trial) per session.",
    )
    prob_no_resp: Series[float] = pa.Field(
        ge=0.0,
        le=1.0,
        nullable=True,
        description="Proportion of no-response trials per session.",
    )

    class Config:
        strict = False
        coerce = False


class BlockAnalysisSchema(ExperimentSchema):
    """Validates output after block analysis functions have been applied.

    All block columns are nullable because they only apply to experiments
    with block structure (probability or magnitude manipulations).
    """

    block_id: Series[float] = pa.Field(
        ge=1.0,
        nullable=True,
        description="Block number (1-indexed) within the session.",
    )
    block_trial_idx: Series[float] = pa.Field(
        ge=1.0,
        nullable=True,
        description="Trial index within the current block.",
    )

    class Config:
        strict = False
        coerce = False


class BinnedMeansSchema(DataFrameModel):
    """Validates the output of :func:`mp_analysis.metrics.compute_trial_bin_means`
    and :func:`mp_analysis.metrics.compute_time_bin_means`.

    The ``condition`` column and bin-index column (``trial_bin`` or
    ``time_bin``) vary with the grouping arguments but are always present
    when using the default ``group_cols``.  They are listed as optional here
    so this schema also works when ``group_cols`` is customised.

    The ``mean`` range is NOT validated because it depends on the metric.
    """

    mean: Series[float] = pa.Field(
        nullable=True,
        description="Hierarchically-averaged mean of the metric in this bin.",
    )
    sem: Series[float] = pa.Field(
        ge=0.0,
        nullable=True,
        description="Standard error of the mean across animals.",
    )
    count: Series[int] = pa.Field(
        ge=1,
        nullable=False,
        description="Number of subjects (animals or sessions) contributing.",
    )

    class Config:
        strict = False
        coerce = False


# ---------------------------------------------------------------------------
# ITIBinnedSchema — output of iti_binned_summary()
# ---------------------------------------------------------------------------


class ITIBinnedSchema(DataFrameModel):
    """Validates the output of :func:`mp_analysis.iti_analysis.iti_binned_summary`."""

    bin_idx: Series[int] = pa.Field(
        nullable=False,
        description="1-indexed bin number.",
    )
    right_edge_ms: Series[float] = pa.Field(
        gt=0.0,
        nullable=False,
        description="Right edge of the ITI bin in milliseconds.",
    )
    x: Series[float] = pa.Field(
        nullable=False,
        description="log10(right_edge_ms / 1000) — the x-axis used for regression.",
    )
    mean: Series[float] = pa.Field(
        nullable=True,
        description="Mean of the behavioural metric in this ITI bin.",
    )
    sem: Series[float] = pa.Field(
        ge=0.0,
        nullable=True,
        description="Standard error of the mean.",
    )
    count: Series[int] = pa.Field(
        nullable=False,
        description="Number of subjects (or trials if non-hierarchical) in this bin.",
    )
    n_total: Series[int] = pa.Field(
        nullable=False,
        description="Total number of trials in this bin regardless of NaN metric.",
    )

    @pa.dataframe_check
    def n_total_ge_count(cls, df: pd.DataFrame) -> Series[bool]:
        """n_total must be at least as large as count."""
        return df["n_total"] >= df["count"]

    class Config:
        strict = False
        coerce = False


# ---------------------------------------------------------------------------
# Convenience helper
# ---------------------------------------------------------------------------


def validate_dataframe(
    df: pd.DataFrame,
    schema: type[DataFrameModel],
    *,
    head: Optional[int] = None,
    lazy: bool = False,
) -> pd.DataFrame:
    """Validate *df* against *schema*, printing a concise error on failure.

    Parameters
    ----------
    df : pd.DataFrame
        DataFrame to validate.
    schema : pa.DataFrameModel subclass
        One of the schema classes defined in this module.
    head : int or None, optional
        If given, validate only the first *head* rows (useful for large DFs).
    lazy : bool, optional
        If ``True``, collect ALL validation errors before raising instead of
        failing on the first one.

    Returns
    -------
    pd.DataFrame
        The (possibly coerced) validated DataFrame, unchanged if
        ``Config.coerce = False``.

    Raises
    ------
    pandera.errors.SchemaError
        If validation fails.  The error message includes the failing rows and
        the violated constraint.
    """
    target = df.head(head) if head is not None else df
    try:
        return schema.validate(target, lazy=lazy)
    except pa.errors.SchemaError as exc:
        warnings.warn(
            f"[validate_dataframe] Schema {schema.__name__} failed:\n{exc}",
            stacklevel=2,
        )
        raise
