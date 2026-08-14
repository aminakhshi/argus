"""Tests for argus.catalog — ADR-026 same-day acquisition policy accessors.

Each test cites the contract it locks in (per ADR-020):

  SPEC: docs/dev/ARGUS_v0.35_DECISIONS.md §"ADR-026 — Catalog-driven
  `same_day_overrides:` policy" §"Decision" item (1) — schema shape +
  default direction (Aaron, 2026-05-11: "default is no merge").
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from argus.catalog import (
    get_same_day_default,
    get_same_day_overrides,
    resolve_same_day_policy,
    validate_same_day_policy,
)
from argus.errors import CatalogValidationError


# ---------------------------------------------------------------------------
# get_same_day_default
# ---------------------------------------------------------------------------


class TestSameDayDefault:
    """SPEC: ADR-026 §"Decision" item (1) — default = 'separate' when absent."""

    def test_returns_separate_when_sessions_block_absent(self):
        assert get_same_day_default({}) == "separate"

    def test_returns_separate_when_sessions_block_empty(self):
        assert get_same_day_default({"sessions": {}}) == "separate"

    def test_returns_separate_when_explicit_none(self):
        # YAML `sessions: ~` parses to None — must still return the default.
        assert get_same_day_default({"sessions": None}) == "separate"

    def test_returns_declared_separate(self):
        cat = {"sessions": {"same_day_default": "separate"}}
        assert get_same_day_default(cat) == "separate"

    def test_returns_declared_merge(self):
        cat = {"sessions": {"same_day_default": "merge"}}
        assert get_same_day_default(cat) == "merge"

    def test_rejects_unknown_default(self):
        cat = {"sessions": {"same_day_default": "split"}}
        with pytest.raises(CatalogValidationError, match="same_day_default"):
            get_same_day_default(cat)


# ---------------------------------------------------------------------------
# get_same_day_overrides
# ---------------------------------------------------------------------------


class TestSameDayOverrides:
    """SPEC: ADR-026 §"Decision" item (1) — override list schema."""

    def test_returns_empty_when_absent(self):
        assert get_same_day_overrides({}) == []

    def test_returns_empty_when_sessions_block_empty(self):
        assert get_same_day_overrides({"sessions": {}}) == []

    def test_returns_normalized_entry(self):
        cat = {
            "sessions": {
                "same_day_overrides": [
                    {
                        "animal_id": "P3319",
                        "date": "2024-05-16",
                        "policy": "merge",
                        "reason": "hardware reset",
                    },
                ],
            },
        }
        assert get_same_day_overrides(cat) == [
            {
                "animal_id": "P3319",
                "date": "2024-05-16",
                "policy": "merge",
                "reason": "hardware reset",
            },
        ]

    def test_reason_optional(self):
        cat = {
            "sessions": {
                "same_day_overrides": [
                    {"animal_id": "P3319", "date": "2024-05-16", "policy": "merge"},
                ],
            },
        }
        entry = get_same_day_overrides(cat)[0]
        assert entry["reason"] is None

    def test_animal_id_coerced_to_string(self):
        # YAML may emit ints if the animal_id is purely numeric.
        cat = {
            "sessions": {
                "same_day_overrides": [
                    {"animal_id": 3319, "date": "2024-05-16", "policy": "merge"},
                ],
            },
        }
        assert get_same_day_overrides(cat)[0]["animal_id"] == "3319"


# ---------------------------------------------------------------------------
# validate_same_day_policy
# ---------------------------------------------------------------------------


class TestValidateSameDayPolicy:
    """SPEC: ADR-026 §"Decision" item (1) — structural invariants."""

    def test_passes_empty_catalog(self):
        validate_same_day_policy({})  # does not raise

    def test_passes_block_with_only_default(self):
        validate_same_day_policy({"sessions": {"same_day_default": "merge"}})

    def test_passes_empty_overrides_list(self):
        validate_same_day_policy({"sessions": {"same_day_overrides": []}})

    def test_rejects_non_dict_sessions(self):
        with pytest.raises(CatalogValidationError, match="'sessions' must be a mapping"):
            validate_same_day_policy({"sessions": [1, 2, 3]})

    def test_rejects_non_list_overrides(self):
        cat = {"sessions": {"same_day_overrides": {"animal_id": "P3319"}}}
        with pytest.raises(CatalogValidationError, match="must be a list"):
            validate_same_day_policy(cat)

    def test_rejects_non_dict_entry(self):
        cat = {"sessions": {"same_day_overrides": ["P3319"]}}
        with pytest.raises(CatalogValidationError, match=r"\[0\] must be a mapping"):
            validate_same_day_policy(cat)

    def test_rejects_missing_animal_id(self):
        cat = {
            "sessions": {
                "same_day_overrides": [{"date": "2024-05-16", "policy": "merge"}]
            }
        }
        with pytest.raises(CatalogValidationError, match="missing required key.*animal_id"):
            validate_same_day_policy(cat)

    def test_rejects_missing_date(self):
        cat = {
            "sessions": {
                "same_day_overrides": [{"animal_id": "P3319", "policy": "merge"}]
            }
        }
        with pytest.raises(CatalogValidationError, match="missing required key.*date"):
            validate_same_day_policy(cat)

    def test_rejects_missing_policy(self):
        cat = {
            "sessions": {
                "same_day_overrides": [{"animal_id": "P3319", "date": "2024-05-16"}]
            }
        }
        with pytest.raises(CatalogValidationError, match="missing required key.*policy"):
            validate_same_day_policy(cat)

    def test_rejects_unknown_key_in_entry(self):
        cat = {
            "sessions": {
                "same_day_overrides": [
                    {
                        "animal_id": "P3319",
                        "date": "2024-05-16",
                        "policy": "merge",
                        "policy_kind": "merge",  # typo for `policy`
                    }
                ]
            }
        }
        with pytest.raises(CatalogValidationError, match="unknown key"):
            validate_same_day_policy(cat)

    def test_rejects_malformed_date(self):
        cat = {
            "sessions": {
                "same_day_overrides": [
                    {"animal_id": "P3319", "date": "5/16/2024", "policy": "merge"}
                ]
            }
        }
        with pytest.raises(CatalogValidationError, match="ISO YYYY-MM-DD"):
            validate_same_day_policy(cat)

    def test_rejects_unknown_policy(self):
        cat = {
            "sessions": {
                "same_day_overrides": [
                    {"animal_id": "P3319", "date": "2024-05-16", "policy": "split"}
                ]
            }
        }
        with pytest.raises(CatalogValidationError, match="policy must be one of"):
            validate_same_day_policy(cat)

    def test_rejects_duplicate_animal_date_pair(self):
        cat = {
            "sessions": {
                "same_day_overrides": [
                    {"animal_id": "P3319", "date": "2024-05-16", "policy": "merge"},
                    {"animal_id": "P3319", "date": "2024-05-16", "policy": "separate"},
                ]
            }
        }
        with pytest.raises(CatalogValidationError, match="duplicate entry"):
            validate_same_day_policy(cat)

    def test_get_overrides_propagates_validation_error(self):
        # Accessors run validation, so malformed catalogs fail loudly at read time.
        cat = {
            "sessions": {
                "same_day_overrides": [{"animal_id": "P3319", "date": "bad", "policy": "merge"}]
            }
        }
        with pytest.raises(CatalogValidationError):
            get_same_day_overrides(cat)


# ---------------------------------------------------------------------------
# resolve_same_day_policy
# ---------------------------------------------------------------------------


class TestResolveSameDayPolicy:
    """SPEC: ADR-026 §"Decision" item (2) — override beats default; default
    beats project-wide fallback (= 'separate')."""

    def test_returns_separate_for_empty_catalog(self):
        assert resolve_same_day_policy({}, "P3319", "2024-05-16") == "separate"

    def test_falls_back_to_declared_default_when_no_overrides(self):
        cat = {"sessions": {"same_day_default": "merge"}}
        # Any (animal, date) returns the declared default because there are
        # no overrides to consult.
        assert resolve_same_day_policy(cat, "P3319", "2024-05-16") == "merge"
        assert resolve_same_day_policy(cat, "P9999", "2099-01-01") == "merge"

    def test_override_returned_for_matching_pair(self):
        cat = {
            "sessions": {
                "same_day_default": "separate",
                "same_day_overrides": [
                    {"animal_id": "P3319", "date": "2024-05-16", "policy": "merge"},
                ],
            }
        }
        assert resolve_same_day_policy(cat, "P3319", "2024-05-16") == "merge"

    def test_falls_back_to_default_for_non_matching_pair(self):
        cat = {
            "sessions": {
                "same_day_default": "separate",
                "same_day_overrides": [
                    {"animal_id": "P3319", "date": "2024-05-16", "policy": "merge"},
                ],
            }
        }
        # Different animal, same date.
        assert resolve_same_day_policy(cat, "P3320", "2024-05-16") == "separate"
        # Same animal, different date.
        assert resolve_same_day_policy(cat, "P3319", "2024-05-17") == "separate"

    def test_override_wins_when_it_contradicts_default(self):
        # default = 'merge' but the pair has an explicit 'separate' override.
        cat = {
            "sessions": {
                "same_day_default": "merge",
                "same_day_overrides": [
                    {"animal_id": "P3319", "date": "2024-05-16", "policy": "separate"},
                ],
            }
        }
        assert resolve_same_day_policy(cat, "P3319", "2024-05-16") == "separate"
        # Other pairs still get the default 'merge'.
        assert resolve_same_day_policy(cat, "P3320", "2024-05-16") == "merge"


# ---------------------------------------------------------------------------
# Real-catalog round-trip
# ---------------------------------------------------------------------------


CATALOG_DIR = Path(__file__).parent.parent.parent / "catalogs"


class TestRealCatalogRoundTrip:
    """SPEC: ADR-026 — after Pass F, the clonidine catalog declares a
    `sessions:` block with a `merge` override for P3319 / 2024-05-16 (the
    hardware-reset same-day double). Default direction remains `separate`."""

    @pytest.fixture(scope="class")
    def clonidine_catalog(self) -> dict:
        path = CATALOG_DIR / "clonidine_pilot.yaml"
        if not path.is_file():
            pytest.skip("clonidine_pilot.yaml not found")
        with path.open() as fh:
            return yaml.safe_load(fh)

    def test_clonidine_has_sessions_block(self, clonidine_catalog):
        assert "sessions" in clonidine_catalog

    def test_clonidine_default_is_separate(self, clonidine_catalog):
        assert get_same_day_default(clonidine_catalog) == "separate"

    def test_clonidine_has_p3319_merge_override(self, clonidine_catalog):
        overrides = get_same_day_overrides(clonidine_catalog)
        assert len(overrides) == 1
        entry = overrides[0]
        assert entry["animal_id"] == "P3319"
        assert entry["date"] == "2024-05-16"
        assert entry["policy"] == "merge"

    def test_clonidine_validates(self, clonidine_catalog):
        validate_same_day_policy(clonidine_catalog)  # does not raise
