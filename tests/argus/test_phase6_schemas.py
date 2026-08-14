"""Tests for the four Phase 6 schemas added to :mod:`argus.schemas`.

# SPEC: DATA_ARCHITECTURE_v0.35.md §"feature_registry.parquet" lines 480-495
# SPEC: DATA_ARCHITECTURE_v0.35.md §"entity_features.parquet" lines 497-515
# SPEC: DATA_ARCHITECTURE_v0.35.md §"flag_policies.parquet" lines 584-604
# SPEC: DATA_ARCHITECTURE_v0.35.md §"analysis_runs.parquet" lines 606-622
"""

from __future__ import annotations

import pandas as pd
import pandera.pandas as pa
import pytest

from argus.schemas import (
    SCHEMA_REGISTRY,
    AnalysisRunsSchema,
    EntityFeaturesSchema,
    FeatureRegistrySchema,
    FlagPoliciesSchema,
    get_schema,
)


# ---------------------------------------------------------------------------
# feature_registry.parquet
# ---------------------------------------------------------------------------


def _feature_registry_row() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "feature_name": ["win_stay"],
            "entity_kind": ["interval"],
            "public_alias_kind": ["trial"],
            "feature_class": ["observed"],
            "dtype": ["bool"],
            "units": [None],
            "description": ["Animal repeats prior choice after a win."],
            "default_view": ["default_view_v1"],
            "requires_run_record": [False],
            "active": [True],
        }
    )


def test_feature_registry_accepts_valid_row():
    FeatureRegistrySchema.validate(_feature_registry_row())


def test_feature_registry_in_registry():
    assert "feature_registry" in SCHEMA_REGISTRY
    assert get_schema("feature_registry") is FeatureRegistrySchema


def test_feature_registry_rejects_duplicate_feature_name():
    df = pd.concat([_feature_registry_row(), _feature_registry_row()], ignore_index=True)
    with pytest.raises(pa.errors.SchemaError):
        FeatureRegistrySchema.validate(df)


def test_feature_registry_rejects_unknown_feature_class():
    df = _feature_registry_row()
    df.loc[0, "feature_class"] = "metaphysical"  # not in {observed, derived, model}
    with pytest.raises(pa.errors.SchemaError):
        FeatureRegistrySchema.validate(df)


def test_feature_registry_rejects_unknown_dtype():
    df = _feature_registry_row()
    df.loc[0, "dtype"] = "complex"  # not in {float, int, bool, text}
    with pytest.raises(pa.errors.SchemaError):
        FeatureRegistrySchema.validate(df)


# ---------------------------------------------------------------------------
# entity_features.parquet — single-value-column invariant
# ---------------------------------------------------------------------------


def _entity_features_row(*, value_num=None, value_text=None, value_bool=None) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "entity_kind": ["interval"],
            "entity_id": ["INT_2026_001"],
            "feature_name": ["win_stay"],
            "feature_version": ["v1"],
            "value_num": pd.array([value_num], dtype="Float64"),
            "value_text": pd.array([value_text], dtype="string"),
            "value_bool": pd.array([value_bool], dtype="boolean"),
            "units": [None],
            "source_run_id": [None],
            "quality_status": ["ok"],
            "created_at": ["2026-05-19T12:00:00Z"],
        }
    )


def test_entity_features_accepts_value_bool_only():
    EntityFeaturesSchema.validate(_entity_features_row(value_bool=True))


def test_entity_features_accepts_value_num_only():
    EntityFeaturesSchema.validate(_entity_features_row(value_num=0.5))


def test_entity_features_accepts_value_text_only():
    EntityFeaturesSchema.validate(_entity_features_row(value_text="left"))


def test_entity_features_rejects_two_value_columns_populated():
    """SPEC DATA_ARCHITECTURE:515 — exactly one value column per row."""
    df = _entity_features_row(value_bool=True, value_num=1.0)
    with pytest.raises(pa.errors.SchemaError):
        EntityFeaturesSchema.validate(df)


def test_entity_features_rejects_all_value_columns_null():
    """SPEC DATA_ARCHITECTURE:515 — exactly one value column per row."""
    df = _entity_features_row()  # all three value columns left null
    with pytest.raises(pa.errors.SchemaError):
        EntityFeaturesSchema.validate(df)


def test_entity_features_in_registry():
    assert "entity_features" in SCHEMA_REGISTRY
    assert get_schema("entity_features") is EntityFeaturesSchema


def test_entity_features_rejects_unknown_quality_status():
    df = _entity_features_row(value_bool=True)
    df.loc[0, "quality_status"] = "broken"  # not in {ok, warning, failed}
    with pytest.raises(pa.errors.SchemaError):
        EntityFeaturesSchema.validate(df)


def test_entity_features_rejects_unknown_entity_kind():
    df = _entity_features_row(value_bool=True)
    df.loc[0, "entity_kind"] = "trial"  # 'trial' is a public alias, not a canonical kind
    with pytest.raises(pa.errors.SchemaError):
        EntityFeaturesSchema.validate(df)


# ---------------------------------------------------------------------------
# flag_policies.parquet
# ---------------------------------------------------------------------------


def _flag_policy_row() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "policy_id": ["default_view_v1"],
            "description": ["Default policy for inferential outputs."],
            "rules_json": [
                '{"exclude": "drop", "artifact": "drop", '
                '"low_quality": "warn", "manual_review_required": "warn", '
                '"provisional_annotation": "drop_for_inferential"}'
            ],
            "created_at": ["2026-05-19T12:00:00Z"],
            "active": [True],
        }
    )


def test_flag_policies_accepts_valid_row():
    FlagPoliciesSchema.validate(_flag_policy_row())


def test_flag_policies_in_registry():
    assert "flag_policies" in SCHEMA_REGISTRY
    assert get_schema("flag_policies") is FlagPoliciesSchema


def test_flag_policies_rejects_duplicate_policy_id():
    df = pd.concat([_flag_policy_row(), _flag_policy_row()], ignore_index=True)
    with pytest.raises(pa.errors.SchemaError):
        FlagPoliciesSchema.validate(df)


def test_flag_policies_rejects_null_rules_json():
    df = _flag_policy_row()
    df.loc[0, "rules_json"] = None
    with pytest.raises(pa.errors.SchemaError):
        FlagPoliciesSchema.validate(df)


# ---------------------------------------------------------------------------
# analysis_runs.parquet
# ---------------------------------------------------------------------------


def _analysis_run_row() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "run_id": ["RUN_2026_001"],
            "run_name": ["compute_win_stay smoke"],
            "code_version": ["abc1234"],
            "code_dirty": [False],
            "argus_version": ["0.35.0"],
            "python_version": ["3.13.9"],
            "created_at": ["2026-05-19T12:00:00Z"],
            "created_by": ["navid"],
            "parent_run_id": [None],
            "parameters_json": ['{"selection": "trials_clonidine"}'],
            "input_hash": ["sha256:deadbeef"],
            "flag_policy_id": ["default_view_v1"],
            "output_kind": ["feature"],
            "notes": [None],
        }
    )


def test_analysis_runs_accepts_valid_row():
    AnalysisRunsSchema.validate(_analysis_run_row())


def test_analysis_runs_in_registry():
    assert "analysis_runs" in SCHEMA_REGISTRY
    assert get_schema("analysis_runs") is AnalysisRunsSchema


def test_analysis_runs_rejects_duplicate_run_id():
    df = pd.concat([_analysis_run_row(), _analysis_run_row()], ignore_index=True)
    with pytest.raises(pa.errors.SchemaError):
        AnalysisRunsSchema.validate(df)


def test_analysis_runs_rejects_unknown_output_kind():
    df = _analysis_run_row()
    df.loc[0, "output_kind"] = "guess"  # not in canonical enum
    with pytest.raises(pa.errors.SchemaError):
        AnalysisRunsSchema.validate(df)


def test_analysis_runs_rejects_null_input_hash():
    df = _analysis_run_row()
    df.loc[0, "input_hash"] = None
    with pytest.raises(pa.errors.SchemaError):
        AnalysisRunsSchema.validate(df)
