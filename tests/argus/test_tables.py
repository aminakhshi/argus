"""Tests for :mod:`argus.tables` — Parquet reader + schema enforcement."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from argus.errors import SchemaValidationError
from argus.tables import read_table, table_path


def test_table_path_layout(tmp_path: Path):
    assert table_path(tmp_path, "animals") == tmp_path / "tables" / "animals.parquet"


def test_read_table_returns_dataframe(dataset_root: Path):
    df = read_table(dataset_root, "animals")
    assert isinstance(df, pd.DataFrame)
    assert list(df["animal_id"]) == ["P3316", "P3317", "P3318"]


def test_read_table_raises_filenotfound_for_missing_table(dataset_root: Path):
    with pytest.raises(FileNotFoundError, match="sessions"):
        read_table(dataset_root, "sessions")


def test_read_table_raises_schema_error_for_bad_data(
    tmp_path: Path, animals_df: pd.DataFrame
):
    bad = animals_df.copy()
    bad.loc[0, "animal_id"] = "not-an-id"
    tables = tmp_path / "tables"
    tables.mkdir()
    bad.to_parquet(tables / "animals.parquet", index=False)
    with pytest.raises(SchemaValidationError, match="animals"):
        read_table(tmp_path, "animals")


def test_read_table_skips_validation_when_no_schema_registered(
    tmp_path: Path,
):
    """Tables without a registered schema are returned without validation.

    During the migration, only some tables have schemas; readers must not
    fail just because a schema hasn't been written yet.
    """
    df = pd.DataFrame({"foo": [1, 2, 3], "bar": ["a", "b", "c"]})
    tables = tmp_path / "tables"
    tables.mkdir()
    df.to_parquet(tables / "no_schema_yet.parquet", index=False)

    out = read_table(tmp_path, "no_schema_yet")
    assert list(out["foo"]) == [1, 2, 3]
