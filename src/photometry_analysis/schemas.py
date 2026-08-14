"""Pandera validation schemas for photometry data structures.

Validates DataFrames at key pipeline stages:
- Extracted signals
- Event tables
- Epoch summaries
"""

from __future__ import annotations

import warnings

import pandera as pa
from pandera import Column, DataFrameSchema, Check
import pandas as pd


# ---------------------------------------------------------------------------
# Extracted signal schema
# ---------------------------------------------------------------------------

ExtractedSignalSchema = DataFrameSchema(
    columns={
        "time_s": Column(float, Check.ge(0), nullable=False,
                         description="Photometry time in seconds"),
        "green": Column(float, nullable=True, required=False,
                        description="Green (GCaMP) signal"),
        "red_VS": Column(float, nullable=True, required=False,
                         description="Red (dopamine) ventral striatum"),
        "red_DS": Column(float, nullable=True, required=False,
                         description="Red (dopamine) dorsal striatum"),
        "control": Column(float, nullable=True, required=False,
                          description="Isosbestic control"),
    },
    strict=False,  # allow extra columns
    name="ExtractedSignalSchema",
    description="Validates signals DataFrame from extracted or preprocessed .h5",
)


# ---------------------------------------------------------------------------
# Event table schema
# ---------------------------------------------------------------------------

EventTableSchema = DataFrameSchema(
    columns={
        "trial_number": Column(int, Check.ge(1), nullable=False,
                               description="1-indexed trial number"),
        "outcome": Column(float, Check.isin([0.0, 1.0]), nullable=True,
                          description="0=win, 1=loss"),
        "animal_id": Column(str, nullable=False,
                            description="Animal identifier"),
        "session_id": Column(str, nullable=False,
                             description="Unique session identifier"),
    },
    strict=False,  # many other columns (timestamps, choice, etc.)
    name="EventTableSchema",
    description="Validates events DataFrame (must include identity columns)",
)


# ---------------------------------------------------------------------------
# Epoch summary schema
# ---------------------------------------------------------------------------

EpochSummarySchema = DataFrameSchema(
    columns={
        "trial_number": Column(int, Check.ge(1), nullable=False),
        "peak_amplitude": Column(float, nullable=False,
                                 description="Maximum signal in window"),
        "peak_latency": Column(float, nullable=False,
                               description="Time of peak (seconds)"),
        "mean_in_window": Column(float, nullable=False,
                                 description="Mean signal in window"),
        "auc": Column(float, nullable=False,
                      description="Area under curve"),
    },
    strict=False,
    name="EpochSummarySchema",
    description="Validates epoch_summary() output",
)


# ---------------------------------------------------------------------------
# Convenience wrapper
# ---------------------------------------------------------------------------

def validate_dataframe(
    df: pd.DataFrame,
    schema: DataFrameSchema,
    *,
    head: int | None = None,
    lazy: bool = False,
) -> pd.DataFrame:
    """Validate a DataFrame against a schema.

    Parameters
    ----------
    df : DataFrame
        Data to validate.
    schema : DataFrameSchema
        Pandera schema to validate against.
    head : int, optional
        Validate only the first *head* rows (for speed on large frames).
    lazy : bool
        If ``True``, collect all errors instead of failing on first.
        Default ``False``.

    Returns
    -------
    DataFrame
        The validated DataFrame (same as input if valid).

    Raises
    ------
    pandera.errors.SchemaError
        If validation fails. A warning is printed before re-raising.
    """
    target = df.head(head) if head is not None else df
    try:
        return schema.validate(target, lazy=lazy)
    except pa.errors.SchemaError as e:
        warnings.warn(
            f"Validation failed for {schema.name}: {e}",
            stacklevel=2,
        )
        raise
