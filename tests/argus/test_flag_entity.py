"""Tests for :func:`argus.flags.flag_entity` and :func:`resolve_flag`.

# SPEC: OPEN_QUESTIONS.md Q4 / FW-2 (Aaron, 2026-05-07) — experimenter-
#       triggered exclusion mechanism, deferred to Phase 6+.
# SPEC: DATA_ARCHITECTURE_v0.35.md §"entity_flags.parquet" lines 567-582.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from argus import Dataset
from argus.flags import flag_entity, resolve_flag
from argus.schemas import EntityFlagsSchema


@pytest.fixture
def ds(tmp_path: Path) -> Dataset:
    tables = tmp_path / "tables"
    tables.mkdir()
    pd.DataFrame(
        {
            "animal_id": ["P3316"],
            "group_id": ["test/exp"],
            "species": ["rat"],
            "sex": ["male"],
            "date_of_birth": ["2023-06-01"],
            "age_at_start_days": [180.0],
            "weight_at_start_g": [320.0],
            "genotype": [None],
            "surgery_date": [None],
            "notes": [None],
        }
    ).to_parquet(tables / "animals.parquet", index=False)
    return Dataset(tmp_path)


def test_flag_entity_creates_entity_flags_parquet_if_absent(ds: Dataset):
    assert not (ds.tables_dir / "entity_flags.parquet").exists()
    fid = flag_entity(
        ds,
        entity_kind="interval",
        entity_id="I42",
        flag_type="exclude",
        reason="post-hoc artifact",
        flagged_by="navid",
    )
    assert fid.startswith("FLAG_")
    df = pd.read_parquet(ds.tables_dir / "entity_flags.parquet")
    EntityFlagsSchema.validate(df)
    assert len(df) == 1
    assert df["entity_id"].iloc[0] == "I42"
    assert df["active"].iloc[0] is True or df["active"].iloc[0] == True
    assert df["flag_type"].iloc[0] == "exclude"


def test_flag_entity_appends_to_existing_file(ds: Dataset):
    flag_entity(ds, entity_kind="interval", entity_id="I1",
                flag_type="exclude", reason="r1", flagged_by="navid")
    flag_entity(ds, entity_kind="interval", entity_id="I2",
                flag_type="artifact", reason="r2", flagged_by="navid")
    df = pd.read_parquet(ds.tables_dir / "entity_flags.parquet")
    assert len(df) == 2
    assert set(df["entity_id"]) == {"I1", "I2"}


def test_flag_entity_generates_unique_flag_ids(ds: Dataset):
    a = flag_entity(ds, entity_kind="interval", entity_id="I1",
                    flag_type="exclude", reason="r", flagged_by="navid")
    b = flag_entity(ds, entity_kind="interval", entity_id="I2",
                    flag_type="exclude", reason="r", flagged_by="navid")
    assert a != b


def test_flag_entity_rejects_unknown_flag_type(ds: Dataset):
    """EntityFlagsSchema.isin enforces controlled vocab."""
    import pandera.errors as pa_errors

    with pytest.raises(pa_errors.SchemaError):
        flag_entity(ds, entity_kind="interval", entity_id="I1",
                    flag_type="totally_made_up", reason="r", flagged_by="x")


def test_resolve_flag_sets_active_false_and_resolved_at(ds: Dataset):
    fid = flag_entity(ds, entity_kind="interval", entity_id="I1",
                      flag_type="exclude", reason="r", flagged_by="navid")
    resolve_flag(ds, flag_id=fid, resolved_by="navid")
    df = pd.read_parquet(ds.tables_dir / "entity_flags.parquet")
    row = df[df["flag_id"] == fid].iloc[0]
    assert bool(row["active"]) is False
    assert row["resolved_at"] is not None


def test_resolve_flag_raises_for_unknown_flag_id(ds: Dataset):
    flag_entity(ds, entity_kind="interval", entity_id="I1",
                flag_type="exclude", reason="r", flagged_by="navid")
    with pytest.raises(KeyError, match="not found"):
        resolve_flag(ds, flag_id="FLAG_does_not_exist", resolved_by="navid")


def test_flag_entity_with_source_run_id_records_provenance(ds: Dataset):
    fid = flag_entity(
        ds,
        entity_kind="interval",
        entity_id="I1",
        flag_type="exclude",
        reason="auto-detected outlier",
        flagged_by="qc_pipeline_v3",
        source_run_id="RUN_20260519_abc123",
    )
    df = pd.read_parquet(ds.tables_dir / "entity_flags.parquet")
    row = df[df["flag_id"] == fid].iloc[0]
    assert row["source_run_id"] == "RUN_20260519_abc123"
    assert row["flagged_by"] == "qc_pipeline_v3"


def test_flag_entity_then_aggregate_drops_the_entity(ds: Dataset, tmp_path: Path):
    """End-to-end: post-hoc flagging integrates with aggregate's policy reporting."""
    import numpy as np

    from argus import Selection
    from argus.aggregate import aggregate

    # Build intervals.parquet
    pd.DataFrame(
        {
            "interval_id": ["I1", "I2", "I3"],
            "interval_type": ["trial"] * 3,
            "label": [None] * 3,
            "session_id": ["S1"] * 3,
            "animal_id": ["P3316"] * 3,
            "start_time_s": [0.0, 1.0, 2.0],
            "end_time_s": [0.9, 1.9, 2.9],
            "source": ["test"] * 3,
            "source_ref": [None] * 3,
            "annotation_status": ["approved"] * 3,
            "notes": [None] * 3,
            "metric": [1.0, 2.0, 3.0],
        }
    ).to_parquet(ds.tables_dir / "intervals.parquet", index=False)

    # Post-hoc flag I2 as exclude
    flag_entity(ds, entity_kind="interval", entity_id="I2",
                flag_type="exclude", reason="experimenter noticed artifact",
                flagged_by="navid")

    sel = Selection(kind="interval", ids=np.array(["I1", "I2", "I3"]),
                    label="all", _dataset=ds)
    result = aggregate(sel, "metric", by="animal_id")

    assert int(result.dropped["n_dropped"].sum()) == 1
    assert float(result.data["mean"].iloc[0]) == pytest.approx(2.0)  # mean(1,3) = 2
