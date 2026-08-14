"""Tests for schema-driven dtype conformance (``argus.schemas``).

# SPEC: MIGRATION_PLAN_v0.35 §Stage A line 383 — "trial view rebuilds
#       deterministically from intervals/events/features". An empty canonical
#       table (no exclusion flags, no blocks, ...) must still conform to its
#       pandera schema, or the view-build read-back validation fails. These
#       helpers make every canonical write conform by construction.
"""

from __future__ import annotations

import pandas as pd
import pytest

from argus.schemas import (
    SCHEMA_REGISTRY,
    EntityFlagsSchema,
    conform_to_schema,
    empty_table,
)


class TestEmptyTable:
    def test_empty_entity_flags_active_is_bool(self):
        ef = empty_table("entity_flags")
        assert ef is not None
        assert len(ef) == 0
        assert ef["active"].dtype == bool
        EntityFlagsSchema.validate(ef)  # the bug: object dtype used to fail here

    def test_every_registered_empty_table_passes_its_own_schema(self):
        # The class of bug: any empty strict-typed table that doesn't conform
        # breaks a from-scratch build. Every registered table must round-trip.
        for name, model in SCHEMA_REGISTRY.items():
            et = empty_table(name)
            assert et is not None, name
            model.validate(et)  # must not raise for an empty frame

    def test_empty_table_survives_parquet_roundtrip(self, tmp_path):
        ef = empty_table("entity_flags")
        path = tmp_path / "entity_flags.parquet"
        ef.to_parquet(path, index=False)
        # The real failure path: dtype must survive a parquet round-trip.
        EntityFlagsSchema.validate(pd.read_parquet(path))

    def test_unknown_table_returns_none(self):
        assert empty_table("not_a_canonical_table") is None


class TestConformToSchema:
    def test_fixes_object_dtype_empty_bool_column(self):
        cols = list(empty_table("entity_flags").columns)
        bad = pd.DataFrame({c: pd.Series(dtype="object") for c in cols})
        assert bad["active"].dtype == object  # the bug, reproduced
        fixed = conform_to_schema(bad, "entity_flags")
        assert fixed["active"].dtype == bool
        EntityFlagsSchema.validate(fixed)

    def test_preserves_nonempty_values(self):
        cols = list(empty_table("entity_flags").columns)
        row = {c: "x" for c in cols}
        row["active"] = True
        out = conform_to_schema(pd.DataFrame([row]), "entity_flags")
        assert out["active"].dtype == bool
        assert bool(out["active"].iloc[0]) is True
        assert out["flag_id"].iloc[0] == "x"  # string columns untouched

    def test_preserves_extra_columns_on_empty(self):
        cols = list(empty_table("entity_flags").columns)
        bad = pd.DataFrame({c: pd.Series(dtype="object") for c in cols})
        bad["x_extra"] = pd.Series(dtype="object")  # schemas are strict=False
        out = conform_to_schema(bad, "entity_flags")
        assert "x_extra" in out.columns
        assert out["active"].dtype == bool

    def test_unknown_table_is_noop(self):
        df = pd.DataFrame({"a": [1, 2], "b": ["x", "y"]})
        pd.testing.assert_frame_equal(conform_to_schema(df, "not_a_table"), df)

    def test_nonempty_nullable_numeric_with_nulls_not_corrupted(self):
        # A non-empty frame whose nullable numeric column carries a null must
        # not be force-cast (would raise / corrupt). Conform leaves it as-is.
        import numpy as np

        df = pd.DataFrame(
            {
                "animal_id": ["A1", "A2"],
                "group_id": ["G1", "G1"],
                "species": ["rat", "rat"],
                "sex": ["M", "F"],
                "age_at_start_days": [90.0, np.nan],  # nullable float with a null
            }
        )
        out = conform_to_schema(df, "animals")  # must not raise
        assert pd.isna(out["age_at_start_days"].iloc[1])
        assert out["animal_id"].iloc[0] == "A1"


class TestIntTruncationGuard:
    # SPEC: the canonical spec is silent on conform_to_schema; this enforces
    #       the migration invariant "make silently wrong answers structurally
    #       impossible" — a fractional value in an integer-declared column is a
    #       data/ingest bug to surface, not something to round away.
    def test_fractional_float_into_int_column_raises(self):
        # sessions.session_number_in_animal is Series[int] (schemas.py:231).
        df = pd.DataFrame({"session_number_in_animal": [1.5, 2.5]})
        with pytest.raises(ValueError, match="refusing to truncate"):
            conform_to_schema(df, "sessions")

    def test_integral_float_into_int_column_coerces_cleanly(self):
        # Integral floats (1.0, 2.0) are not corruption — coerce silently.
        df = pd.DataFrame({"session_number_in_animal": [1.0, 2.0]})
        out = conform_to_schema(df, "sessions")
        assert pd.api.types.is_integer_dtype(out["session_number_in_animal"])
        assert list(out["session_number_in_animal"]) == [1, 2]
