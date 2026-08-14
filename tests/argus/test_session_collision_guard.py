"""Guard against cross-experiment session-ID collisions (issue C / ADR-008).

`_check_no_cross_catalog_session_collision` refuses to let a second catalog
silently overwrite another experiment's sessions when it reuses an animal_id —
session IDs are per-animal (`<animal>_S<NNN>`, ordinal within the catalog), not
experiment-scoped, so any cross-experiment reuse collides at `S001`.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from argus import CatalogValidationError
from argus.ingest.metadata import _check_no_cross_catalog_session_collision


def _seed(tmp_path: Path, *, owner_catalog: str) -> None:
    """Write an existing session+animal (P1 / P1_S001) owned by *owner_catalog*."""
    pd.DataFrame(
        {"session_id": ["P1_S001"], "primary_animal_id": ["P1"], "date": ["2024-01-01"]}
    ).to_parquet(tmp_path / "sessions.parquet", index=False)
    pd.DataFrame(
        {"animal_id": ["P1"], "group_id": [f"{owner_catalog}/all"]}
    ).to_parquet(tmp_path / "animals.parquet", index=False)


def _sessions(session_id: str, animal: str, date: str = "2024-01-01") -> pd.DataFrame:
    return pd.DataFrame(
        {"session_id": [session_id], "primary_animal_id": [animal], "date": [date]}
    )


def test_noop_when_no_existing_sessions(tmp_path: Path) -> None:
    # No sessions.parquet on disk yet -> nothing to collide with.
    _check_no_cross_catalog_session_collision(tmp_path, "expB", _sessions("P1_S001", "P1"))


def test_disjoint_animals_no_raise(tmp_path: Path) -> None:
    _seed(tmp_path, owner_catalog="expA")
    # expB uses a different animal -> different session_id -> no collision.
    _check_no_cross_catalog_session_collision(tmp_path, "expB", _sessions("P2_S001", "P2"))


def test_same_catalog_reingest_no_raise(tmp_path: Path) -> None:
    _seed(tmp_path, owner_catalog="expA")
    # Same catalog re-ingesting its own session is idempotent, not a conflict.
    _check_no_cross_catalog_session_collision(tmp_path, "expA", _sessions("P1_S001", "P1"))


def test_cross_catalog_reuse_raises(tmp_path: Path) -> None:
    _seed(tmp_path, owner_catalog="expA")
    with pytest.raises(CatalogValidationError, match="owned by another experiment"):
        _check_no_cross_catalog_session_collision(tmp_path, "expB", _sessions("P1_S001", "P1"))


def test_cross_catalog_reuse_raises_even_on_different_date(tmp_path: Path) -> None:
    _seed(tmp_path, owner_catalog="expA")  # expA's P1_S001 is 2024-01-01
    # expB's P1 on a different date still numbers to P1_S001 (per-catalog ordinal),
    # so it collides — any cross-experiment animal reuse corrupts, not just same-day.
    with pytest.raises(CatalogValidationError):
        _check_no_cross_catalog_session_collision(
            tmp_path, "expB", _sessions("P1_S001", "P1", date="2024-02-02")
        )
