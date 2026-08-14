"""Tests for mp_analysis.catalog.

All tests use the real catalogs/clonidine_pilot.yaml so they also serve as a
smoke-test that the YAML itself is well-formed and contains the expected data.
"""

from __future__ import annotations

import datetime
from pathlib import Path

import pytest

from mp_analysis.catalog import (
    get_analysis_defaults,
    get_animals,
    get_condition_for_date,
    get_excluded_animals,
    load_catalog,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).parent.parent.parent
CATALOG_PATH = PROJECT_ROOT / "catalogs" / "clonidine_pilot.yaml"


@pytest.fixture(scope="module")
def catalog() -> dict:
    """Load the clonidine_pilot catalog once for the whole module."""
    return load_catalog(CATALOG_PATH)


# ---------------------------------------------------------------------------
# load_catalog
# ---------------------------------------------------------------------------


class TestLoadCatalog:
    def test_loads_successfully(self, catalog):
        assert isinstance(catalog, dict)

    def test_required_keys_present(self, catalog):
        for key in ("id", "conditions", "groups", "analysis", "data"):
            assert key in catalog, f"Missing required key: {key}"

    def test_id_is_correct(self, catalog):
        assert catalog["id"] == "clonidine_pilot"

    def test_missing_file_raises(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            load_catalog(tmp_path / "nonexistent.yaml")

    def test_empty_file_raises(self, tmp_path):
        empty = tmp_path / "empty.yaml"
        empty.write_text("")
        with pytest.raises(ValueError, match="empty"):
            load_catalog(empty)

    def test_missing_required_key_raises(self, tmp_path):
        # YAML with 'id' and 'conditions' but nothing else
        partial = tmp_path / "partial.yaml"
        partial.write_text("id: test\nconditions: {}\n")
        with pytest.raises(ValueError, match="missing required"):
            load_catalog(partial)

    def test_accepts_path_object(self):
        result = load_catalog(CATALOG_PATH)
        assert result["id"] == "clonidine_pilot"

    def test_accepts_string_path(self):
        result = load_catalog(str(CATALOG_PATH))
        assert result["id"] == "clonidine_pilot"


# ---------------------------------------------------------------------------
# get_condition_for_date
# ---------------------------------------------------------------------------


class TestGetConditionForDate:
    def test_clonidine_injection_day_1(self, catalog):
        assert get_condition_for_date(catalog, "2024-05-16") == "clon"

    def test_clonidine_injection_day_2(self, catalog):
        assert get_condition_for_date(catalog, "2024-05-19") == "clon"

    def test_baseline_day_1(self, catalog):
        assert get_condition_for_date(catalog, "2024-05-13") == "none"

    def test_baseline_day_2(self, catalog):
        assert get_condition_for_date(catalog, "2024-05-14") == "none"

    def test_washout_day(self, catalog):
        assert get_condition_for_date(catalog, "2024-05-17") == "none"

    def test_remote_monitoring_returns_none(self, catalog):
        # 2024-05-21 is unlisted (remote monitoring) — should be excluded
        assert get_condition_for_date(catalog, "2024-05-21") is None

    def test_remote_monitoring_day2_returns_none(self, catalog):
        assert get_condition_for_date(catalog, "2024-05-22") is None

    def test_arbitrary_unknown_date_returns_none(self, catalog):
        assert get_condition_for_date(catalog, "1999-01-01") is None

    def test_accepts_datetime_date_object(self, catalog):
        d = datetime.date(2024, 5, 16)
        assert get_condition_for_date(catalog, d) == "clon"

    def test_accepts_datetime_date_none_case(self, catalog):
        d = datetime.date(2024, 5, 21)
        assert get_condition_for_date(catalog, d) is None


# ---------------------------------------------------------------------------
# get_analysis_defaults
# ---------------------------------------------------------------------------


class TestGetAnalysisDefaults:
    def test_returns_dict(self, catalog):
        defaults = get_analysis_defaults(catalog)
        assert isinstance(defaults, dict)

    def test_min_trials_per_session(self, catalog):
        defaults = get_analysis_defaults(catalog)
        assert defaults["min_trials_per_session"] == 80

    def test_wsls_variant(self, catalog):
        defaults = get_analysis_defaults(catalog)
        assert defaults["wsls_variant"] == "NoMultWellResp"

    def test_entropy_window(self, catalog):
        defaults = get_analysis_defaults(catalog)
        assert defaults["entropy_window"] == 4

    def test_trial_bin_size(self, catalog):
        defaults = get_analysis_defaults(catalog)
        assert defaults["trial_bin_size"] == 20

    def test_iti_block_present(self, catalog):
        defaults = get_analysis_defaults(catalog)
        assert "iti" in defaults

    def test_lose_switch_poly_order_is_linear(self, catalog):
        defaults = get_analysis_defaults(catalog)
        assert defaults["iti"]["lose_switch"]["poly_order"] == 1

    def test_win_stay_poly_order_is_quadratic(self, catalog):
        defaults = get_analysis_defaults(catalog)
        assert defaults["iti"]["win_stay"]["poly_order"] == 2

    def test_lose_switch_bin_step(self, catalog):
        defaults = get_analysis_defaults(catalog)
        assert defaults["iti"]["lose_switch"]["bin_step_ms"] == 700

    def test_win_stay_bin_step(self, catalog):
        defaults = get_analysis_defaults(catalog)
        assert defaults["iti"]["win_stay"]["bin_step_ms"] == 1800

    def test_returns_independent_copy(self, catalog):
        # Mutating the returned dict must not affect the catalog
        defaults = get_analysis_defaults(catalog)
        defaults["min_trials_per_session"] = 9999
        assert catalog["analysis"]["min_trials_per_session"] == 80


# ---------------------------------------------------------------------------
# get_animals
# ---------------------------------------------------------------------------


class TestGetAnimals:
    def test_default_group_all(self, catalog):
        animals = get_animals(catalog)
        assert sorted(animals) == sorted(["P3316", "P3317", "P3318", "P3319", "P3332"])

    def test_explicit_group_all(self, catalog):
        animals = get_animals(catalog, group="all")
        assert len(animals) == 5

    def test_returns_strings(self, catalog):
        animals = get_animals(catalog)
        assert all(isinstance(a, str) for a in animals)

    def test_unknown_group_raises(self, catalog):
        with pytest.raises(KeyError, match="lesion"):
            get_animals(catalog, group="lesion")

    def test_error_message_lists_available_groups(self, catalog):
        with pytest.raises(KeyError, match="all"):
            get_animals(catalog, group="nonexistent_group")

    # -- between-subject fallback: default "all" unions named groups -----------

    def test_default_all_unions_named_groups_when_no_all_group(self):
        # A between-subject catalog declares named groups and NO literal "all"
        # group; get_animals(catalog) must still return every animal, not crash.
        cat = {
            "id": "lps_like",
            "groups": {
                "LPS": {"animals": ["P01", "P02"]},
                "control": {"animals": ["P03", "P04"]},
            },
        }
        assert get_animals(cat) == ["P01", "P02", "P03", "P04"]
        assert get_animals(cat, group="all") == ["P01", "P02", "P03", "P04"]

    def test_all_union_dedups_and_preserves_order(self):
        cat = {
            "id": "x",
            "groups": {
                "g1": {"animals": ["P01", "P02"]},
                "g2": {"animals": ["P02", "P03"]},  # P02 shared across groups
            },
        }
        assert get_animals(cat) == ["P01", "P02", "P03"]

    def test_named_group_still_resolves_in_between_subject(self):
        cat = {
            "id": "x",
            "groups": {
                "LPS": {"animals": ["P01", "P02"]},
                "control": {"animals": ["P03"]},
            },
        }
        assert get_animals(cat, group="LPS") == ["P01", "P02"]

    def test_missing_named_group_still_raises(self):
        # The fallback only applies to the default "all"; a real typo'd group name
        # must still raise (no silent empty / wrong result).
        cat = {"id": "x", "groups": {"LPS": {"animals": ["P01"]}}}
        with pytest.raises(KeyError, match="control"):
            get_animals(cat, group="control")


# ---------------------------------------------------------------------------
# get_excluded_animals
# ---------------------------------------------------------------------------


class TestGetExcludedAnimals:
    def test_returns_p1111(self, catalog):
        excluded = get_excluded_animals(catalog)
        assert "P1111" in excluded

    def test_returns_list(self, catalog):
        excluded = get_excluded_animals(catalog)
        assert isinstance(excluded, list)

    def test_returns_strings(self, catalog):
        excluded = get_excluded_animals(catalog)
        assert all(isinstance(a, str) for a in excluded)

    def test_exact_exclusion_list(self, catalog):
        excluded = get_excluded_animals(catalog)
        assert excluded == ["P1111"]

    def test_catalog_without_exclusions_returns_empty(self):
        # A minimal catalog with no exclusions key at all
        minimal = {
            "id": "test",
            "conditions": {},
            "groups": {},
            "analysis": {},
            "data": {},
        }
        assert get_excluded_animals(minimal) == []

    def test_catalog_with_empty_animals_list_returns_empty(self):
        minimal = {
            "id": "test",
            "conditions": {},
            "groups": {},
            "analysis": {},
            "data": {},
            "exclusions": {"animals": []},
        }
        assert get_excluded_animals(minimal) == []
