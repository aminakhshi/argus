"""Tests for photometry_analysis.catalog."""

import numpy as np
import pytest
import yaml

from photometry_analysis.catalog import (
    get_alignment_params,
    get_analysis_defaults,
    get_animals,
    get_data_paths,
    get_excluded_animals,
    get_photometry_channels,
    get_preprocessing_params,
    load_photometry_catalog,
)


# ---------------------------------------------------------------------------
# Fixture: minimal valid catalog
# ---------------------------------------------------------------------------

_MINIMAL_CATALOG = {
    "id": "test_phot",
    "groups": {
        "all": {"description": "All", "animals": ["P001", "P002"]},
    },
    "photometry": {
        "channels": {
            "green": {"indicator": "GCaMP", "measures": "calcium", "region": "VS"},
            "control": {"type": "isosbestic", "wavelength_nm": 425},
        },
        "sync": {
            "digital_channel": "DIO02",
            "behavioral_event": "tone_on_ts",
        },
    },
    "data": {
        "source_path": "data/source",
        "sessions_path": "data/sessions",
    },
}


@pytest.fixture
def catalog_file(tmp_path):
    """Write a minimal valid catalog YAML."""
    path = tmp_path / "test.yaml"
    with open(path, "w") as f:
        yaml.dump(_MINIMAL_CATALOG, f)
    return path


@pytest.fixture
def catalog(catalog_file):
    return load_photometry_catalog(catalog_file)


# ---------------------------------------------------------------------------
# Tests: load_photometry_catalog
# ---------------------------------------------------------------------------

class TestLoadPhotometryCatalog:

    def test_loads_successfully(self, catalog_file):
        cat = load_photometry_catalog(catalog_file)
        assert cat["id"] == "test_phot"

    def test_file_not_found(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            load_photometry_catalog(tmp_path / "missing.yaml")

    def test_empty_file(self, tmp_path):
        path = tmp_path / "empty.yaml"
        path.write_text("")
        with pytest.raises(ValueError, match="empty"):
            load_photometry_catalog(path)

    def test_missing_required_key(self, tmp_path):
        bad = {k: v for k, v in _MINIMAL_CATALOG.items() if k != "photometry"}
        path = tmp_path / "bad.yaml"
        with open(path, "w") as f:
            yaml.dump(bad, f)
        with pytest.raises(ValueError, match="photometry"):
            load_photometry_catalog(path)

    def test_missing_photometry_subkey(self, tmp_path):
        bad = _MINIMAL_CATALOG.copy()
        bad["photometry"] = {"channels": {"green": {}}}  # missing sync
        path = tmp_path / "bad.yaml"
        with open(path, "w") as f:
            yaml.dump(bad, f)
        with pytest.raises(ValueError, match="sync"):
            load_photometry_catalog(path)

    def test_real_catalog(self):
        """Load the actual pilot catalog."""
        from pathlib import Path
        real = Path("catalogs/photometry_mp_pilot.yaml")
        if real.exists():
            cat = load_photometry_catalog(real)
            assert cat["id"] == "photometry_mp_pilot"
            assert "green" in cat["photometry"]["channels"]


# ---------------------------------------------------------------------------
# Tests: accessor functions
# ---------------------------------------------------------------------------

class TestGetPhotometryChannels:

    def test_returns_channels(self, catalog):
        channels = get_photometry_channels(catalog)
        assert "green" in channels
        assert "control" in channels

    def test_channel_has_indicator(self, catalog):
        channels = get_photometry_channels(catalog)
        assert channels["green"]["indicator"] == "GCaMP"


class TestGetPreprocessingParams:

    def test_defaults_when_absent(self, catalog):
        params = get_preprocessing_params(catalog)
        assert params["method"] == "isosbestic_dff"
        assert params["lowpass_cutoff_hz"] == 2.0

    def test_reads_from_catalog(self, tmp_path):
        cat = _MINIMAL_CATALOG.copy()
        cat["analysis"] = {
            "preprocessing": {"method": "moving_avg_zscore", "scalemax": 3.0}
        }
        path = tmp_path / "custom.yaml"
        with open(path, "w") as f:
            yaml.dump(cat, f)
        loaded = load_photometry_catalog(path)
        params = get_preprocessing_params(loaded)
        assert params["method"] == "moving_avg_zscore"
        assert params["scalemax"] == 3.0


class TestGetAlignmentParams:

    def test_returns_sync_params(self, catalog):
        params = get_alignment_params(catalog)
        assert params["digital_channel"] == "DIO02"
        assert params["behavioral_event"] == "tone_on_ts"
        assert params["gap_threshold_s"] is None


class TestGetAnalysisDefaults:

    def test_returns_defaults(self, catalog):
        defaults = get_analysis_defaults(catalog)
        assert defaults["default_channel"] == "green"
        assert defaults["peth_window"] == (-5, 10)
        assert defaults["baseline_window"] == (-5, -1)


class TestGetDataPaths:

    def test_returns_paths(self, catalog):
        paths = get_data_paths(catalog)
        assert "source_path" in paths
        assert "sessions_path" in paths
        assert "extracted_path" not in paths


class TestGetAnimals:

    def test_returns_animal_list(self, catalog):
        animals = get_animals(catalog, "all")
        assert animals == ["P001", "P002"]

    def test_unknown_group_raises(self, catalog):
        with pytest.raises(KeyError, match="missing_group"):
            get_animals(catalog, "missing_group")


class TestGetExcludedAnimals:

    def test_empty_when_no_exclusions(self, catalog):
        assert get_excluded_animals(catalog) == []

    def test_returns_excluded(self, tmp_path):
        cat = _MINIMAL_CATALOG.copy()
        cat["exclusions"] = {"animals": ["P001"]}
        path = tmp_path / "excl.yaml"
        with open(path, "w") as f:
            yaml.dump(cat, f)
        loaded = load_photometry_catalog(path)
        assert get_excluded_animals(loaded) == ["P001"]
