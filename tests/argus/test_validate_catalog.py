"""Tests for argus.catalog.validate_catalog — the authoring-time catalog validator.

The validator is a thin coordination check: it calls the leaf loaders for
required-key validation and adds ARGUS-layer shape checks (ISO dates, id ==
filename) on top, reporting all problems together. Happy-path tests run against
the real shipped catalogs; failure-mode tests use synthetic temp catalogs.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from argus import CatalogValidationError, validate_catalog

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CATALOGS = PROJECT_ROOT / "catalogs"


def _write(tmp_path: Path, stem: str, catalog: dict) -> Path:
    p = tmp_path / f"{stem}.yaml"
    p.write_text(yaml.safe_dump(catalog), encoding="utf-8")
    return p


def _minimal_behavioral(stem: str) -> dict:
    """A minimal catalog that satisfies the behavioral leaf loader + checks."""
    return {
        "id": stem,
        "conditions": {"values": {"baseline": {"dates": ["2024-05-13"]}}},
        "groups": {"all": {"animals": ["P0001", "P0002"]}},
        "analysis": {"trial_bin_size": 20},
        "data": {"path": f"data/raw/{stem}"},
    }


# ---- happy path against the real shipped catalogs ----------------------------


def test_valid_behavioral_example() -> None:
    summary = validate_catalog(CATALOGS / "clonidine_pilot.yaml")
    assert summary["modality"] == "behavioral"
    assert summary["id"] == "clonidine_pilot"
    assert summary["n_animals"] >= 4
    assert summary["n_conditions"] >= 2
    assert summary["n_channels"] == 0


def test_valid_photometry_example() -> None:
    summary = validate_catalog(CATALOGS / "photometry_mp_pilot.yaml")
    assert summary["modality"] == "photometry"
    assert summary["id"] == "photometry_mp_pilot"
    # 4 animals after the 2026-03 pilot top-up (P7757, P7760, P7761, P7763).
    assert summary["n_animals"] == 4
    assert summary["n_channels"] == 4


def test_minimal_behavioral_passes(tmp_path: Path) -> None:
    p = _write(tmp_path, "myexp", _minimal_behavioral("myexp"))
    summary = validate_catalog(p)
    assert summary["modality"] == "behavioral"
    assert summary["n_animals"] == 2
    assert summary["n_conditions"] == 1


# ---- failure modes -----------------------------------------------------------


def test_missing_required_key_raises(tmp_path: Path) -> None:
    cat = _minimal_behavioral("myexp")
    del cat["data"]  # required by the behavioral leaf loader
    p = _write(tmp_path, "myexp", cat)
    with pytest.raises(CatalogValidationError, match="data"):
        validate_catalog(p)


def test_bad_date_format_raises(tmp_path: Path) -> None:
    cat = _minimal_behavioral("myexp")
    cat["conditions"]["values"]["baseline"]["dates"] = ["2024/05/13"]  # wrong sep
    p = _write(tmp_path, "myexp", cat)
    with pytest.raises(CatalogValidationError, match="ISO date"):
        validate_catalog(p)


# ---- optional intervention: scoping block (between-subject group-blindness) --


def _between_subject(stem: str) -> dict:
    """A between-subject catalog with a valid `intervention:` scoping block."""
    cat = _minimal_behavioral(stem)
    cat["conditions"]["values"] = {
        "training": {"dates": ["2024-05-13"]},
        "post_lps": {"dates": ["2024-05-20"]},
    }
    cat["groups"] = {
        "LPS": {"animals": ["P0001", "P0002"]},
        "control": {"animals": ["P0003", "P0004"]},
    }
    cat["intervention"] = {"groups": ["LPS"], "conditions": ["post_lps"]}
    return cat


def test_valid_intervention_scoping_passes(tmp_path: Path) -> None:
    p = _write(tmp_path, "myexp", _between_subject("myexp"))
    summary = validate_catalog(p)
    assert summary["n_animals"] == 4


def test_intervention_groups_typo_raises(tmp_path: Path) -> None:
    # A typo in intervention.groups would silently empty the interventions table
    # (the filter matches zero sessions) — the validator must catch it.
    cat = _between_subject("myexp")
    cat["intervention"]["groups"] = ["LPSS"]  # typo vs declared LPS / control
    p = _write(tmp_path, "myexp", cat)
    with pytest.raises(CatalogValidationError, match="intervention.groups"):
        validate_catalog(p)


def test_intervention_conditions_typo_raises(tmp_path: Path) -> None:
    cat = _between_subject("myexp")
    cat["intervention"]["conditions"] = ["postt"]  # typo vs declared post_lps
    p = _write(tmp_path, "myexp", cat)
    with pytest.raises(CatalogValidationError, match="intervention.conditions"):
        validate_catalog(p)


def test_id_filename_mismatch_raises(tmp_path: Path) -> None:
    cat = _minimal_behavioral("not_the_stem")  # id != filename
    p = _write(tmp_path, "myexp", cat)
    with pytest.raises(CatalogValidationError, match="filename stem"):
        validate_catalog(p)


def test_multiple_problems_all_reported(tmp_path: Path) -> None:
    cat = _minimal_behavioral("wrong_id")  # id mismatch
    del cat["analysis"]  # missing required key
    cat["conditions"]["values"]["baseline"]["dates"] = ["bad-date"]  # bad date
    p = _write(tmp_path, "myexp", cat)
    with pytest.raises(CatalogValidationError) as exc:
        validate_catalog(p)
    msg = str(exc.value)
    assert "problem(s)" in msg
    assert "filename stem" in msg
    assert "ISO date" in msg


def test_missing_conditions_values_raises(tmp_path: Path) -> None:
    """A photometry catalog with no `conditions` block passes the photometry
    leaf loader (which doesn't require it) but would KeyError deep in
    build_dataset — the validator must reject it up front (B-CAT-1)."""
    cat = {
        "id": "phot_noconds",
        "groups": {"all": {"animals": ["P001"]}},
        "photometry": {
            "channels": {
                "green": {"indicator": "GCaMP", "measures": "calcium", "region": "VS"},
                "control": {"type": "isosbestic", "wavelength_nm": 425},
            },
            "sync": {"digital_channel": "DIO02", "behavioral_event": "tone_on_ts"},
        },
        "data": {"source_path": "data/raw/phot_noconds"},
    }
    p = _write(tmp_path, "phot_noconds", cat)
    with pytest.raises(CatalogValidationError, match="conditions"):
        validate_catalog(p)


def test_bad_wsls_variant_raises(tmp_path: Path) -> None:
    """A typo in the WSLS vocabulary fails at the friendly validation step,
    not deep in the build (B-CAT-7)."""
    cat = _minimal_behavioral("myexp")
    cat["analysis"]["wsls_variant"] = "NoMultiWellResp"  # typo: extra 'i'
    p = _write(tmp_path, "myexp", cat)
    with pytest.raises(CatalogValidationError, match="wsls_variant"):
        validate_catalog(p)


def test_bad_sex_raises(tmp_path: Path) -> None:
    cat = _minimal_behavioral("myexp")
    cat["sex"] = "M"  # not one of male/female/mixed
    p = _write(tmp_path, "myexp", cat)
    with pytest.raises(CatalogValidationError, match="sex"):
        validate_catalog(p)


def test_file_not_found_raises() -> None:
    with pytest.raises(CatalogValidationError, match="not found"):
        validate_catalog(CATALOGS / "does_not_exist_xyz.yaml")


def test_exports_available() -> None:
    import argus

    assert hasattr(argus, "validate_catalog")
    assert hasattr(argus, "CatalogValidationError")
