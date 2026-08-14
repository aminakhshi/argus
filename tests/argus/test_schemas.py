"""Tests for :mod:`argus.schemas` — Phase 1 covers the ``animals`` schema."""

from __future__ import annotations

import pandas as pd
import pandera.pandas as pa
import pytest

from argus.schemas import AnimalsSchema, SCHEMA_REGISTRY, get_schema


def test_registry_has_animals():
    assert "animals" in SCHEMA_REGISTRY
    assert get_schema("animals") is AnimalsSchema


def test_registry_returns_none_for_unknown_table():
    assert get_schema("does_not_exist") is None


def test_animals_schema_accepts_valid_fixture(animals_df: pd.DataFrame):
    AnimalsSchema.validate(animals_df)


def test_extra_columns_are_allowed(animals_df: pd.DataFrame):
    df = animals_df.copy()
    df["lab_specific_extra"] = "x"
    AnimalsSchema.validate(df)


def test_animals_schema_rejects_duplicate_animal_id(animals_df: pd.DataFrame):
    df = animals_df.copy()
    df.loc[1, "animal_id"] = df.loc[0, "animal_id"]
    with pytest.raises(pa.errors.SchemaError):
        AnimalsSchema.validate(df)


def test_animals_schema_rejects_null_in_required_column(animals_df: pd.DataFrame):
    df = animals_df.copy()
    df.loc[0, "group_id"] = None
    with pytest.raises(pa.errors.SchemaError):
        AnimalsSchema.validate(df)


def test_animals_schema_rejects_malformed_animal_id(animals_df: pd.DataFrame):
    df = animals_df.copy()
    df.loc[0, "animal_id"] = "not-an-id"
    with pytest.raises(pa.errors.SchemaError):
        AnimalsSchema.validate(df)


def test_animals_schema_rejects_invalid_sex(animals_df: pd.DataFrame):
    df = animals_df.copy()
    df.loc[0, "sex"] = "M"  # not in controlled vocab
    with pytest.raises(pa.errors.SchemaError):
        AnimalsSchema.validate(df)


def test_animals_schema_rejects_negative_age(animals_df: pd.DataFrame):
    df = animals_df.copy()
    df.loc[0, "age_at_start_days"] = -1.0
    with pytest.raises(pa.errors.SchemaError):
        AnimalsSchema.validate(df)


def test_animals_schema_rejects_malformed_dob(animals_df: pd.DataFrame):
    df = animals_df.copy()
    df.loc[0, "date_of_birth"] = "06/01/2023"
    with pytest.raises(pa.errors.SchemaError):
        AnimalsSchema.validate(df)
