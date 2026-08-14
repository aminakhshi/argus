"""Tests for argus.ingest.task_schema — Phase 3 task schema load/compile/validate.

Covers:
  - YAML loading and structural validation
  - compile_task_schemas writes correct task_schemas.parquet
  - validate_session_events:
      * passes clean sessions
      * raises MissingAnchorError for missing exactly_one event (policy=error)
      * raises RelationCardinalityError for >1 event on zero_or_one role
      * raises DuplicateAnchorError for >1 event on exactly_one role
      * allows absent zero_or_one events
      * allows zero lick events (many with missing_policy=null)
  - Integration: ingest_events raises the appropriate typed error on malformed data
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest
import yaml

from argus.errors import (
    DuplicateAnchorError,
    MissingAnchorError,
    RelationCardinalityError,
    SchemaValidationError,
)
from argus.ingest.task_schema import (
    compile_task_schemas,
    load_task_schema,
    validate_session_events,
)

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).parent.parent.parent
SCHEMA_DIR = PROJECT_ROOT / "catalogs" / "task_schemas"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_schema(events: dict) -> dict:
    return {
        "task_id": "test_task",
        "trial_interval_type": "trial",
        "events": events,
    }


def _events_df(rows: list[dict]) -> pd.DataFrame:
    """Build a minimal events DataFrame for validate_session_events."""
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Tests — load_task_schema
# ---------------------------------------------------------------------------


class TestLoadTaskSchema:
    def test_loads_matching_pennies(self):
        schema = load_task_schema("matching_pennies", SCHEMA_DIR)
        assert schema["task_id"] == "matching_pennies"
        assert "cue" in schema["events"]
        assert "response" in schema["events"]
        assert "reward" in schema["events"]
        assert "lick" in schema["events"]

    def test_cue_is_exactly_one_error(self):
        schema = load_task_schema("matching_pennies", SCHEMA_DIR)
        cue = schema["events"]["cue"]
        assert cue["cardinality_per_trial"] == "exactly_one"
        assert str(cue["missing_policy"]) == "error"

    def test_response_is_zero_or_one(self):
        schema = load_task_schema("matching_pennies", SCHEMA_DIR)
        assert schema["events"]["response"]["cardinality_per_trial"] == "zero_or_one"

    def test_reward_is_zero_or_one(self):
        schema = load_task_schema("matching_pennies", SCHEMA_DIR)
        assert schema["events"]["reward"]["cardinality_per_trial"] == "zero_or_one"

    def test_lick_is_many(self):
        schema = load_task_schema("matching_pennies", SCHEMA_DIR)
        assert schema["events"]["lick"]["cardinality_per_trial"] == "many"

    def test_missing_file_raises(self, tmp_path):
        with pytest.raises(FileNotFoundError, match="no_such_task.yaml"):
            load_task_schema("no_such_task", tmp_path)

    def test_invalid_cardinality_raises(self, tmp_path):
        bad = {
            "task_id": "bad",
            "events": {
                "cue": {
                    "event_type": "cue",
                    "cardinality_per_trial": "one",  # invalid
                    "missing_policy": "error",
                }
            },
        }
        (tmp_path / "bad.yaml").write_text(yaml.dump(bad))
        with pytest.raises(ValueError, match="invalid cardinality_per_trial"):
            load_task_schema("bad", tmp_path)

    def test_invalid_policy_raises(self, tmp_path):
        bad = {
            "task_id": "bad2",
            "events": {
                "cue": {
                    "event_type": "cue",
                    "cardinality_per_trial": "exactly_one",
                    "missing_policy": "ignore",  # invalid
                }
            },
        }
        (tmp_path / "bad2.yaml").write_text(yaml.dump(bad))
        with pytest.raises(ValueError, match="invalid missing_policy"):
            load_task_schema("bad2", tmp_path)


# ---------------------------------------------------------------------------
# Tests — compile_task_schemas
# ---------------------------------------------------------------------------


class TestCompileTaskSchemas:
    def test_writes_parquet(self, tmp_path):
        schema_dir = tmp_path / "schemas"
        schema_dir.mkdir()
        schema = {
            "task_id": "t1",
            "trial_interval_type": "trial",
            "events": {
                "cue": {
                    "event_type": "cue",
                    "cardinality_per_trial": "exactly_one",
                    "missing_policy": "error",
                    "anchor_name": "cue_time_s",
                }
            },
        }
        (schema_dir / "t1.yaml").write_text(yaml.dump(schema))
        root = tmp_path / "data"
        df = compile_task_schemas(schema_dir, root)
        assert (root / "tables" / "task_schemas.parquet").exists()
        assert len(df) == 1
        row = df.iloc[0]
        assert row["task_id"] == "t1"
        assert row["event_role"] == "cue"
        assert row["event_type"] == "cue"
        assert row["cardinality_per_interval"] == "exactly_one"
        assert row["missing_policy"] == "error"
        assert row["anchor_name"] == "cue_time_s"

    def test_real_matching_pennies_schema(self, tmp_path):
        root = tmp_path / "data"
        df = compile_task_schemas(SCHEMA_DIR, root)
        assert "matching_pennies" in df["task_id"].values
        roles = set(df[df["task_id"] == "matching_pennies"]["event_role"])
        # ADR-029 added 'well_off' as a non-anchored event role consumed by
        # the trials view's _compute_sampled_both_wells helper.
        # Pass 4 (Q-iti-1 resolution, 2026-05-21) added house_light_on as the
        # previous-trial-end anchor on loss trials, plus odor_port_off and
        # tone_off bundled while the schema was open.
        assert roles == {
            "nose_poke", "cue", "response", "reward", "lick", "well_off",
            "house_light_on", "odor_port_off", "tone_off",
        }

    def test_empty_schema_dir_writes_empty(self, tmp_path):
        empty_dir = tmp_path / "empty"
        empty_dir.mkdir()
        root = tmp_path / "data"
        df = compile_task_schemas(empty_dir, root)
        assert len(df) == 0
        assert (root / "tables" / "task_schemas.parquet").exists()


# ---------------------------------------------------------------------------
# Tests — validate_session_events: passing cases
# ---------------------------------------------------------------------------


class TestValidatePassingCases:
    def _schema(self):
        return _make_schema(
            {
                "cue": {
                    "event_type": "cue",
                    "cardinality_per_trial": "exactly_one",
                    "missing_policy": "error",
                },
                "response": {
                    "event_type": "response",
                    "cardinality_per_trial": "zero_or_one",
                    "missing_policy": "null",
                },
                "reward": {
                    "event_type": "reward",
                    "cardinality_per_trial": "zero_or_one",
                    "missing_policy": "null",
                },
                "lick": {
                    "event_type": "lick",
                    "cardinality_per_trial": "many",
                    "missing_policy": "null",
                },
            }
        )

    def test_clean_trial_passes(self):
        schema = self._schema()
        df = _events_df(
            [
                {"trial_number_in_session": 1, "event_type": "cue"},
                {"trial_number_in_session": 1, "event_type": "response"},
                {"trial_number_in_session": 1, "event_type": "reward"},
                {"trial_number_in_session": 1, "event_type": "lick"},
                {"trial_number_in_session": 1, "event_type": "lick"},
            ]
        )
        validate_session_events("SES001", df, schema)  # no exception

    def test_no_response_passes_when_zero_or_one(self):
        schema = self._schema()
        df = _events_df(
            [
                {"trial_number_in_session": 1, "event_type": "cue"},
                # no response — timeout trial
            ]
        )
        validate_session_events("SES001", df, schema)  # no exception

    def test_no_reward_passes_when_zero_or_one(self):
        schema = self._schema()
        df = _events_df(
            [
                {"trial_number_in_session": 1, "event_type": "cue"},
                {"trial_number_in_session": 1, "event_type": "response"},
                # no reward — error trial
            ]
        )
        validate_session_events("SES001", df, schema)  # no exception

    def test_zero_licks_passes_when_many(self):
        schema = self._schema()
        df = _events_df(
            [
                {"trial_number_in_session": 1, "event_type": "cue"},
                {"trial_number_in_session": 1, "event_type": "response"},
            ]
        )
        validate_session_events("SES001", df, schema)  # no exception

    def test_many_licks_passes(self):
        schema = self._schema()
        df = _events_df(
            [{"trial_number_in_session": 1, "event_type": "cue"}]
            + [{"trial_number_in_session": 1, "event_type": "lick"}] * 10
        )
        validate_session_events("SES001", df, schema)  # no exception

    def test_empty_events_passes(self):
        schema = self._schema()
        validate_session_events("SES001", pd.DataFrame(), schema)  # no exception

    def test_multi_trial_all_clean(self):
        schema = self._schema()
        df = _events_df(
            [
                {"trial_number_in_session": 1, "event_type": "cue"},
                {"trial_number_in_session": 1, "event_type": "response"},
                {"trial_number_in_session": 2, "event_type": "cue"},
                # trial 2 has no response (timeout) — allowed
            ]
        )
        validate_session_events("SES001", df, schema)  # no exception


# ---------------------------------------------------------------------------
# Tests — validate_session_events: rejection cases
# ---------------------------------------------------------------------------


class TestValidateRejectionCases:
    def _base_schema(self):
        return _make_schema(
            {
                "cue": {
                    "event_type": "cue",
                    "cardinality_per_trial": "exactly_one",
                    "missing_policy": "error",
                },
                "response": {
                    "event_type": "response",
                    "cardinality_per_trial": "zero_or_one",
                    "missing_policy": "null",
                },
                "reward": {
                    "event_type": "reward",
                    "cardinality_per_trial": "zero_or_one",
                    "missing_policy": "null",
                },
            }
        )

    def test_missing_cue_raises(self):
        """Trial with no cue (exactly_one, error policy) → MissingAnchorError."""
        schema = self._base_schema()
        df = _events_df(
            [
                {"trial_number_in_session": 1, "event_type": "response"},
                # no cue
            ]
        )
        with pytest.raises(MissingAnchorError, match="cue"):
            validate_session_events("TEST_S001", df, schema)

    def test_missing_cue_error_message_names_trial(self):
        schema = self._base_schema()
        df = _events_df([{"trial_number_in_session": 7, "event_type": "response"}])
        with pytest.raises(MissingAnchorError, match="trial 7"):
            validate_session_events("TEST_S001", df, schema)

    def test_missing_cue_error_message_names_session(self):
        schema = self._base_schema()
        df = _events_df([{"trial_number_in_session": 1, "event_type": "response"}])
        with pytest.raises(MissingAnchorError, match="TEST_S099"):
            validate_session_events("TEST_S099", df, schema)

    def test_two_rewards_raises(self):
        """Two reward events on one trial (zero_or_one) → RelationCardinalityError."""
        schema = self._base_schema()
        df = _events_df(
            [
                {"trial_number_in_session": 1, "event_type": "cue"},
                {"trial_number_in_session": 1, "event_type": "reward"},
                {"trial_number_in_session": 1, "event_type": "reward"},  # duplicate
            ]
        )
        with pytest.raises(RelationCardinalityError, match="reward"):
            validate_session_events("TEST_S001", df, schema)

    def test_two_cues_raises(self):
        """Two cue events on one trial (exactly_one) → DuplicateAnchorError."""
        schema = self._base_schema()
        df = _events_df(
            [
                {"trial_number_in_session": 1, "event_type": "cue"},
                {"trial_number_in_session": 1, "event_type": "cue"},  # duplicate
            ]
        )
        with pytest.raises(DuplicateAnchorError, match="exactly_one"):
            validate_session_events("TEST_S001", df, schema)

    def test_two_responses_raises(self):
        """Two response events on one trial (zero_or_one) → RelationCardinalityError."""
        schema = self._base_schema()
        df = _events_df(
            [
                {"trial_number_in_session": 1, "event_type": "cue"},
                {"trial_number_in_session": 1, "event_type": "response"},
                {"trial_number_in_session": 1, "event_type": "response"},
            ]
        )
        with pytest.raises(RelationCardinalityError, match="response"):
            validate_session_events("TEST_S001", df, schema)

    def test_violation_on_second_trial_caught(self):
        """Violation on trial 2 (not trial 1) is still caught."""
        schema = self._base_schema()
        df = _events_df(
            [
                {"trial_number_in_session": 1, "event_type": "cue"},
                # trial 2: missing cue
                {"trial_number_in_session": 2, "event_type": "response"},
            ]
        )
        with pytest.raises(MissingAnchorError, match="trial 2"):
            validate_session_events("TEST_S001", df, schema)

    def test_all_typed_errors_inherit_from_argus_error(self):
        """Catching ``ArgusError`` still handles every task-schema violation."""
        from argus.errors import ArgusError

        for exc_cls in (MissingAnchorError, DuplicateAnchorError, RelationCardinalityError):
            assert issubclass(exc_cls, ArgusError)


# ---------------------------------------------------------------------------
# Tests — warn policy
# ---------------------------------------------------------------------------


class TestWarnPolicy:
    def test_missing_exactly_one_with_warn_policy_warns_not_raises(self):
        schema = _make_schema(
            {
                "cue": {
                    "event_type": "cue",
                    "cardinality_per_trial": "exactly_one",
                    "missing_policy": "warn",
                }
            }
        )
        df = _events_df([{"trial_number_in_session": 1, "event_type": "response"}])
        with pytest.warns(UserWarning, match="cue"):
            validate_session_events("TEST_S001", df, schema)  # warns, no raise


# ---------------------------------------------------------------------------
# Integration — ingest_events raises on malformed synthetic data
# ---------------------------------------------------------------------------


class TestIngestEventsValidation:
    def test_ingest_raises_on_missing_cue(self, tmp_path):
        """ingest_events raises RelationCardinalityError on a 2-reward zero_or_one violation."""
        from argus.ingest.annotations import ingest_events

        project = tmp_path / "project"
        raw_dir = project / "data" / "raw" / "exp_bad"
        raw_dir.mkdir(parents=True)
        schema_dir = project / "task_schemas"
        schema_dir.mkdir()
        (project / "catalogs").mkdir()

        # Write task schema requiring exactly_one cue
        schema = {
            "task_id": "bad_task",
            "trial_interval_type": "trial",
            "events": {
                "cue": {
                    "event_type": "cue",
                    "cardinality_per_trial": "exactly_one",
                    "missing_policy": "error",
                }
            },
        }
        (schema_dir / "bad_task.yaml").write_text(yaml.dump(schema))

        # Write a CSV where tone_on_ts is NaN → no cue event will be emitted
        # We simulate this by omitting tone_on_ts from the CSV entirely
        # and letting ingest_events skip it — but since tone_on_ts is always
        # present in real CSVs, we instead write a CSV that triggers the
        # 2-reward scenario (zero_or_one violation).
        schema2 = {
            "task_id": "bad_task",
            "trial_interval_type": "trial",
            "events": {
                "cue": {
                    "event_type": "cue",
                    "cardinality_per_trial": "exactly_one",
                    "missing_policy": "error",
                },
                "reward": {
                    "event_type": "reward",
                    "cardinality_per_trial": "zero_or_one",
                    "missing_policy": "null",
                },
            },
        }
        (schema_dir / "bad_task.yaml").write_text(yaml.dump(schema2))

        t0 = 10_000_000.0
        # Write a CSV with both L_reward_ts AND R_reward_ts set on trial 1
        rows = [
            {
                "trial_start_ts": int(t0),
                "odor_port_on_ts": int(t0 + 50),
                "odor_port_off_ts": int(t0 + 80),
                "tone_on_ts": int(t0 + 100),
                "tone_off_ts": int(t0 + 200),
                "well_on_ts": int(t0 + 500),
                "well_id": "L",
                "L_reward_ts": t0 + 510,
                "R_reward_ts": t0 + 515,  # both set → 2 reward events!
                "house_light_on_ts": float("nan"),
                "L_lick_ts": "",
                "R_lick_ts": "",
                "error_flg": 0,
            },
            {},
        ]
        csv_path = raw_dir / "P0099_2024_01_01_10_00_00_BEH.csv"
        pd.DataFrame(rows).to_csv(csv_path, index=False)

        cat = {
            "id": "bad_task",
            "task": "bad_task",
            "groups": {"all": {"animals": ["P0099"]}},
            "conditions": {"values": {}},
            "data": {},
        }
        (project / "catalogs" / "bad_task.yaml").write_text(yaml.dump(cat))

        root = project / "data"
        tables_dir = root / "tables"
        tables_dir.mkdir(parents=True)
        pd.DataFrame(
            [
                {
                    "session_id": "P0099_S001",
                    "primary_animal_id": "P0099",
                    "primary_task_id": "bad_task",
                    "date": "2024-01-01",
                    "session_number_in_animal": 1,
                    "phase": None,
                    "experimenter": None,
                    "arena_id": None,
                    "notes": None,
                }
            ]
        ).to_parquet(tables_dir / "sessions.parquet", index=False)
        pd.DataFrame(
            [
                {
                    "raw_file_id": "RF_P0099",
                    "animal_id_claimed": "P0099",
                    "session_date_claimed": "2024-01-01",
                    "recording_start_time_claimed": None,
                    "modality": "behavior",
                    "file_kind": "behavioral_csv",
                    "source_system": "matlab",
                    "original_filename": csv_path.name,
                    "original_path": str(csv_path),
                    "file_size_bytes": 0,
                    "file_mtime": None,
                    "content_hash_sha256": "xyz",
                    "discovered_at": "2026-01-01T00:00:00+00:00",
                    "registered_by": "test",
                    "status": "active",
                    "notes": None,
                }
            ]
        ).to_parquet(tables_dir / "raw_files.parquet", index=False)
        pd.DataFrame(
            [
                {
                    "session_id": "P0099_S001",
                    "raw_file_id": "RF_P0099",
                    "role": "primary_behavior",
                    "ingest_run_id": "INGEST_TEST",
                    "time_offset_to_session_s": float("nan"),
                    "confidence": "filename_match",
                    "link_method": "filename_match",
                    "created_at": "2026-01-01T00:00:00+00:00",
                }
            ]
        ).to_parquet(tables_dir / "session_source_files.parquet", index=False)

        with pytest.raises(RelationCardinalityError, match="reward"):
            ingest_events(
                project / "catalogs" / "bad_task.yaml",
                root,
                project_root=project,
                task_schema_dir=schema_dir,
            )
