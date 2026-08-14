"""Regression tests for the 2026-06-18 pre-handover audit fixes that need a
built canonical data root.

``DATA_ROOT`` points at the real ``data/`` root, but ``tests/argus/conftest.py``'s
module-scoped autouse fixture transparently redirects it to a throwaway COPY, so
writing flags here never mutates the real lab data. Tests skip on a fresh clone
where the canonical layer hasn't been built.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from argus import Dataset
from argus.flags import flag_entity

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_ROOT = PROJECT_ROOT / "data"  # conftest redirects this to an isolated copy

pytestmark = pytest.mark.skipif(
    not (DATA_ROOT / "tables" / "animals.parquet").exists(),
    reason="canonical data root not built (fresh clone)",
)


def test_animal_exclude_flag_drops_that_animals_trials():
    """An animal-kind exclude flag must resolve transitively to all of that
    animal's trials in the default view (it was previously a silent no-op:
    recorded in entity_flags but never applied)."""
    ds = Dataset(DATA_ROOT)
    base = ds.view("trials", flag_policy="default_view_v1")
    assert "animal_id" in base.columns and not base.empty

    victim = base["animal_id"].value_counts().index[0]
    n_victim = int((base["animal_id"] == victim).sum())
    assert n_victim > 0

    flag_entity(
        ds,
        entity_kind="animal",
        entity_id=str(victim),
        flag_type="exclude",
        reason="test: whole-animal QC drop (misplaced fiber)",
        flagged_by="pytest",
    )
    # Flagging changes entity_flags, a freshness source for the view, so refresh
    # it (the same step a user is told to run on StaleViewError) before reading.
    ds.rebuild_view("trials")

    after = Dataset(DATA_ROOT).view("trials", flag_policy="default_view_v1")
    assert (after["animal_id"] == victim).sum() == 0, (
        "animal-kind exclude flag was not applied to the default view"
    )
    assert len(after) == len(base) - n_victim
