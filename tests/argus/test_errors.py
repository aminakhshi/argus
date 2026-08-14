"""Tests for the SPEC §7 error-class hierarchy.

SPEC: ``docs/dev/ARGUS_Design_v0.35_MD/FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §7
(lines 432-448) declares 13 typed error classes. The hierarchy contract
in ``src/argus/errors.py:3-5`` is that callers can ``except ArgusError``
to handle *any* ARGUS failure — this pins that contract for every
documented subclass.

Without this matrix, the "catch ArgusError" promise was untested for
8 of the 13 classes (none were raised in any Phase-5 test).
"""

from __future__ import annotations

import pytest

from argus.errors import (
    AlignmentNotApprovedError,
    BackendAccessError,
    CatalogValidationError,
    DuplicateAnchorError,
    FeatureVersionError,
    FlagPolicyError,
    ArgusError,
    GrainMismatchError,
    MissingAnchorError,
    OrderedSelectionRequiredError,
    ProvenanceError,
    RelationCardinalityError,
    SchemaValidationError,
    StaleViewError,
)


# The 13 SPEC-declared subclasses (plus the project-added
# CatalogValidationError, which also inherits from ArgusError per
# errors.py:172).
_ARGUS_ERROR_SUBCLASSES = [
    SchemaValidationError,
    GrainMismatchError,
    RelationCardinalityError,
    MissingAnchorError,
    DuplicateAnchorError,
    AlignmentNotApprovedError,
    StaleViewError,
    FeatureVersionError,
    FlagPolicyError,
    ProvenanceError,
    OrderedSelectionRequiredError,
    BackendAccessError,
    CatalogValidationError,
]


@pytest.mark.parametrize("err_cls", _ARGUS_ERROR_SUBCLASSES)
def test_subclass_inherits_from_argus_error(err_cls):
    """Every typed error must inherit from :class:`ArgusError`."""
    assert issubclass(err_cls, ArgusError), (
        f"{err_cls.__name__} does not inherit from ArgusError; the "
        f"'except ArgusError catches any ARGUS failure' contract is broken."
    )


@pytest.mark.parametrize("err_cls", _ARGUS_ERROR_SUBCLASSES)
def test_subclass_caught_by_argus_error(err_cls):
    """``except ArgusError`` catches every raised typed subclass."""
    try:
        raise err_cls("test message")
    except ArgusError as exc:
        assert isinstance(exc, err_cls)
        assert "test message" in str(exc)


@pytest.mark.parametrize("err_cls", _ARGUS_ERROR_SUBCLASSES)
def test_subclass_is_exception(err_cls):
    """Every typed error is also a plain Python :class:`Exception`."""
    assert issubclass(err_cls, Exception)


def test_spec_required_thirteen_classes_present():
    """SPEC §7 names 13 classes — confirm the set matches what we export."""
    # FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §7 lines 432-448.
    spec_required = {
        "ArgusError",
        "SchemaValidationError",
        "GrainMismatchError",
        "RelationCardinalityError",
        "MissingAnchorError",
        "DuplicateAnchorError",
        "AlignmentNotApprovedError",
        "StaleViewError",
        "FeatureVersionError",
        "FlagPolicyError",
        "ProvenanceError",
        "OrderedSelectionRequiredError",
        "BackendAccessError",
    }
    import argus.errors as errors_module
    exported = set(errors_module.__all__)
    missing = spec_required - exported
    assert not missing, (
        f"SPEC §7 names these error classes but they're not exported from "
        f"argus.errors: {sorted(missing)}"
    )
