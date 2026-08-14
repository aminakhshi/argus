"""ARGUS catalog accessors — typed reads over the catalog YAML dict.

Parallels :mod:`mp_analysis.catalog` and :mod:`photometry_analysis.catalog`,
but for ARGUS-owned catalog extensions (currently: ADR-026's same-day
acquisition policy block).

Catalog dicts are produced by ``yaml.safe_load(...)`` in the ingest layer.
This module does not load YAML itself; it reads the parsed dict.

The ADR-026 schema for the optional top-level ``sessions:`` block::

    sessions:
      same_day_default: separate           # or "merge"; defaults to "separate"
      same_day_overrides:                   # optional; defaults to []
        - animal_id: P3319
          date: 2024-05-16
          policy: merge                     # "merge" or "separate"
          reason: "hardware reset between trials 121 and 122"   # optional

Both keys are optional; absence is not an error. Accessors return the
declared value or a documented default.
"""

from __future__ import annotations

import datetime
import re
from pathlib import Path
from typing import Any

import yaml

from argus.errors import CatalogValidationError

__all__ = [
    "get_same_day_default",
    "get_same_day_overrides",
    "resolve_same_day_policy",
    "validate_catalog",
    "validate_same_day_policy",
]

_VALID_POLICIES: frozenset[str] = frozenset({"merge", "separate"})
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_REQUIRED_OVERRIDE_KEYS: frozenset[str] = frozenset({"animal_id", "date", "policy"})
_OPTIONAL_OVERRIDE_KEYS: frozenset[str] = frozenset({"reason"})


def get_same_day_default(catalog: dict[str, Any]) -> str:
    """Return the catalog-wide default for same-day double acquisitions.

    Returns ``"separate"`` if the catalog does not declare a default — per
    Aaron's 2026-05-11 chat answer (*"default is no merge"*) and ADR-026.
    The returned value is one of ``{"merge", "separate"}``.

    Raises :class:`CatalogValidationError` if the declared default is not
    a recognized policy name.
    """
    sessions_block: dict[str, Any] = catalog.get("sessions") or {}
    declared = sessions_block.get("same_day_default")
    if declared is None:
        return "separate"
    if declared not in _VALID_POLICIES:
        raise CatalogValidationError(
            f"sessions.same_day_default must be one of "
            f"{sorted(_VALID_POLICIES)}, got {declared!r}."
        )
    return declared


def get_same_day_overrides(catalog: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the list of per-pair same-day policy overrides.

    Each entry is a dict with keys ``animal_id`` (str), ``date`` (str,
    ISO ``YYYY-MM-DD``), ``policy`` (one of ``{"merge", "separate"}``),
    and an optional ``reason`` (str). Returns ``[]`` if the catalog
    declares no overrides.

    Entries are normalized: ``animal_id`` and ``policy`` are coerced to
    strings; ``date`` is left as-is (a string in the YAML, validated by
    :func:`validate_same_day_policy`).

    Raises :class:`CatalogValidationError` via the underlying validator
    if any entry is malformed.
    """
    validate_same_day_policy(catalog)
    sessions_block: dict[str, Any] = catalog.get("sessions") or {}
    raw_entries = sessions_block.get("same_day_overrides") or []
    return [
        {
            "animal_id": str(entry["animal_id"]),
            "date": str(entry["date"]),
            "policy": str(entry["policy"]),
            "reason": entry.get("reason"),
        }
        for entry in raw_entries
    ]


def resolve_same_day_policy(
    catalog: dict[str, Any], animal_id: str, date: str
) -> str:
    """Return ``'merge'`` or ``'separate'`` for the given ``(animal_id, date)``.

    Implements ADR-026's resolution rule:

    1. If ``sessions.same_day_overrides`` contains an entry matching
       ``(animal_id, date)``, return that entry's ``policy``.
    2. Otherwise return ``sessions.same_day_default`` (or ``"separate"`` if
       absent, per Aaron's 2026-05-11 ruling).

    The function is a pure scan — it does *not* check whether the animal
    actually had a same-day double on that date. Callers (ingest) decide
    when to consult the resolver; the resolver only declares the policy
    the catalog has assigned.

    Raises :class:`CatalogValidationError` via the underlying accessors if
    the catalog's ``sessions:`` block is malformed.
    """
    for entry in get_same_day_overrides(catalog):
        if entry["animal_id"] == animal_id and entry["date"] == date:
            return entry["policy"]
    return get_same_day_default(catalog)


def validate_same_day_policy(catalog: dict[str, Any]) -> None:
    """Validate the structure of the catalog's optional ``sessions:`` block.

    Checked invariants:

    1. ``sessions.same_day_default``, if present, is one of ``{"merge", "separate"}``.
    2. ``sessions.same_day_overrides``, if present, is a list of dicts.
    3. Each override entry carries ``animal_id``, ``date``, and ``policy``.
    4. The ``date`` is ISO-formatted (``YYYY-MM-DD``).
    5. The ``policy`` is one of ``{"merge", "separate"}``.
    6. No two override entries declare the same ``(animal_id, date)`` pair.
    7. Only the documented keys (``animal_id``, ``date``, ``policy``, ``reason``)
       appear in each entry — unknown keys are a structural error so typos
       (e.g. ``policy_kind:`` instead of ``policy:``) don't pass silently.

    A catalog that does not declare ``sessions:`` passes trivially.

    Raises :class:`CatalogValidationError` on the first failure, with a
    message that names the offending entry.
    """
    sessions_block = catalog.get("sessions")
    if sessions_block is None:
        return
    if not isinstance(sessions_block, dict):
        raise CatalogValidationError(
            f"Top-level 'sessions' must be a mapping, got {type(sessions_block).__name__}."
        )

    # (1) Default
    declared_default = sessions_block.get("same_day_default")
    if declared_default is not None and declared_default not in _VALID_POLICIES:
        raise CatalogValidationError(
            f"sessions.same_day_default must be one of "
            f"{sorted(_VALID_POLICIES)}, got {declared_default!r}."
        )

    # (2) Overrides — list of dicts
    raw_entries = sessions_block.get("same_day_overrides")
    if raw_entries is None:
        return
    if not isinstance(raw_entries, list):
        raise CatalogValidationError(
            f"sessions.same_day_overrides must be a list, got "
            f"{type(raw_entries).__name__}."
        )

    seen: set[tuple[str, str]] = set()
    allowed_keys = _REQUIRED_OVERRIDE_KEYS | _OPTIONAL_OVERRIDE_KEYS
    for i, entry in enumerate(raw_entries):
        if not isinstance(entry, dict):
            raise CatalogValidationError(
                f"sessions.same_day_overrides[{i}] must be a mapping, got "
                f"{type(entry).__name__}."
            )

        # (3) Required keys present
        missing = _REQUIRED_OVERRIDE_KEYS - entry.keys()
        if missing:
            raise CatalogValidationError(
                f"sessions.same_day_overrides[{i}] is missing required "
                f"key(s): {sorted(missing)}."
            )

        # (7) No unknown keys
        unknown = entry.keys() - allowed_keys
        if unknown:
            raise CatalogValidationError(
                f"sessions.same_day_overrides[{i}] has unknown key(s): "
                f"{sorted(unknown)}. Allowed: {sorted(allowed_keys)}."
            )

        # (4) Date format
        date_str = str(entry["date"])
        if not _DATE_RE.fullmatch(date_str):
            raise CatalogValidationError(
                f"sessions.same_day_overrides[{i}].date must be ISO "
                f"YYYY-MM-DD, got {date_str!r}."
            )

        # (5) Policy value
        policy = entry["policy"]
        if policy not in _VALID_POLICIES:
            raise CatalogValidationError(
                f"sessions.same_day_overrides[{i}].policy must be one of "
                f"{sorted(_VALID_POLICIES)}, got {policy!r}."
            )

        # (6) Duplicate (animal_id, date)
        animal_id = str(entry["animal_id"])
        key = (animal_id, date_str)
        if key in seen:
            raise CatalogValidationError(
                f"sessions.same_day_overrides has duplicate entry for "
                f"(animal_id={animal_id!r}, date={date_str!r}). Each "
                f"(animal_id, date) pair may declare at most one policy."
            )
        seen.add(key)


# ---------------------------------------------------------------------------
# Authoring-time catalog validation (used by the `onboard` skill)
# ---------------------------------------------------------------------------


def validate_catalog(yaml_path: str | Path) -> dict[str, Any]:
    """Validate an experiment catalog YAML and return a friendly summary.

    Authoring-time safety check (used by the ``onboard`` skill): a mis-authored
    catalog fails LOUDLY here with a plain-English message instead of surfacing
    as wrong numbers later.

    This is a thin *coordination* check, not a reimplementation of the leaf
    loaders' parsing. It dispatches on the presence of a top-level
    ``photometry:`` section, calls the owning leaf loader
    (:func:`mp_analysis.catalog.load_catalog` or
    :func:`photometry_analysis.catalog.load_photometry_catalog`) and folds any
    ``ValueError`` they raise into a :class:`CatalogValidationError`. On top of
    the leaf required-key checks it adds the ARGUS data-contract shape checks the
    leaves do not cover — ISO ``YYYY-MM-DD`` dates and ``id`` matching the file
    stem — and runs :func:`validate_same_day_policy` for the optional ADR-026
    ``sessions:`` block. All problems are reported together, one per line.

    Parameters
    ----------
    yaml_path : str or Path
        Path to the catalog YAML (e.g. ``catalogs/clonidine_pilot.yaml``).

    Returns
    -------
    dict
        Summary with keys ``id``, ``modality`` (``"behavioral"`` |
        ``"photometry"``), ``n_animals``, ``n_conditions`` and ``n_channels``
        (``0`` for behavioral catalogs).

    Raises
    ------
    CatalogValidationError
        If the file is missing/empty/unparseable or any check fails. The message
        lists every problem found, one per numbered line.
    """
    path = Path(yaml_path)
    if not path.exists():
        raise CatalogValidationError(f"Catalog file not found: {path}")
    try:
        with path.open("r", encoding="utf-8") as fh:
            catalog = yaml.safe_load(fh)
    except yaml.YAMLError as exc:
        raise CatalogValidationError(
            f"Catalog '{path.name}' is not valid YAML: {exc}"
        ) from exc
    if not isinstance(catalog, dict):
        raise CatalogValidationError(
            f"Catalog '{path.name}' is empty or not a YAML mapping."
        )

    is_photometry = "photometry" in catalog
    problems: list[str] = []

    # (1) Required-key / structural validation — delegated to the owning leaf
    #     loader. ARGUS coordinates; it does not reimplement catalog parsing.
    if is_photometry:
        from photometry_analysis.catalog import (
            load_photometry_catalog as _leaf_load,
        )
    else:
        from mp_analysis.catalog import load_catalog as _leaf_load
    try:
        _leaf_load(path)
    except ValueError as exc:
        problems.append(str(exc))

    # (2) ARGUS data-contract shape checks the leaf loaders do not cover.
    declared_id = catalog.get("id")
    if declared_id is not None and str(declared_id) != path.stem:
        problems.append(
            f"catalog id {str(declared_id)!r} does not match the filename stem "
            f"{path.stem!r}; they must match so the experiment is addressable "
            f"by id."
        )
    for location, value in _iter_catalog_dates(catalog):
        if not _is_iso_date(value):
            problems.append(
                f"{location} must be an ISO date (YYYY-MM-DD), got {value!r}."
            )

    # (2b) ARGUS ingest requires a non-empty ``conditions.values`` mapping for
    #      BOTH modalities — it assigns every session a condition from here.
    #      The behavioral leaf requires the ``conditions`` key but not its
    #      ``values``; the photometry leaf does not require ``conditions`` at
    #      all. Enforce it here, the single gate, instead of letting a
    #      validator-passing catalog KeyError deep in build_dataset (B-CAT-1).
    cond_values = (catalog.get("conditions") or {}).get("values")
    if not isinstance(cond_values, dict) or not cond_values:
        problems.append(
            "missing a non-empty `conditions.values` mapping; every experiment "
            "must define at least one condition (build_dataset assigns each "
            "session a condition from here). See the catalog template's "
            "CONDITIONS section."
        )

    # (2c) Friendly closed-vocabulary checks for the fields a non-coder most
    #      often typos. These are enforced authoritatively deep in the build
    #      (features.py for WSLS); catching them here fails at the friendly
    #      validation step instead of mid-build (B-CAT-7).
    from argus.features import _VALID_WS_VARIANTS  # canonical WSLS vocabulary

    wsls_variant = (catalog.get("analysis") or {}).get("wsls_variant")
    if wsls_variant is not None and wsls_variant not in _VALID_WS_VARIANTS:
        problems.append(
            f"analysis.wsls_variant {wsls_variant!r} is not one of "
            f"{sorted(_VALID_WS_VARIANTS)}."
        )
    sex = catalog.get("sex")
    if sex is not None and str(sex) not in {"male", "female", "mixed"}:
        problems.append(
            f"sex {sex!r} must be one of ['female', 'male', 'mixed']."
        )

    # (2d) Optional ``intervention:`` scoping block (used by between-subject /
    #      once-before-test designs to say WHICH group(s)/condition(s) actually
    #      receive the intervention). Its names must reference DECLARED entities:
    #      a typo (e.g. groups:[LPSS]) silently matches zero sessions, emptying
    #      the interventions table and defeating the group-blindness safeguard
    #      (control animals would otherwise be mislabeled as treated). Validate
    #      here so the typo fails at the friendly step, not as silent data loss.
    intervention = catalog.get("intervention")
    if isinstance(intervention, dict):
        declared_groups = set((catalog.get("groups") or {}).keys())
        for g in intervention.get("groups") or []:
            if str(g) not in declared_groups:
                problems.append(
                    f"intervention.groups references {g!r}, which is not a declared "
                    f"group (declared: {sorted(declared_groups)}). A typo here would "
                    f"silently empty the interventions table."
                )
        declared_conditions = (
            set(cond_values.keys()) if isinstance(cond_values, dict) else set()
        )
        for c in intervention.get("conditions") or []:
            if str(c) not in declared_conditions:
                problems.append(
                    f"intervention.conditions references {c!r}, which is not a "
                    f"declared condition (declared: {sorted(declared_conditions)}). "
                    f"A typo here would silently empty the interventions table."
                )

    # (3) Optional ADR-026 same-day acquisition block.
    try:
        validate_same_day_policy(catalog)
    except CatalogValidationError as exc:
        problems.append(str(exc))

    if problems:
        listed = "\n".join(f"  {i}. {p}" for i, p in enumerate(problems, 1))
        raise CatalogValidationError(
            f"Catalog '{path.name}' has {len(problems)} problem(s):\n{listed}"
        )

    conditions = (catalog.get("conditions") or {}).get("values") or {}
    channels = (catalog.get("photometry") or {}).get("channels") or {}
    return {
        "id": declared_id,
        "modality": "photometry" if is_photometry else "behavioral",
        "n_animals": _count_animals(catalog),
        "n_conditions": len(conditions) if isinstance(conditions, dict) else 0,
        "n_channels": (
            len(channels) if (is_photometry and isinstance(channels, dict)) else 0
        ),
    }


def _is_iso_date(value: Any) -> bool:
    """True if *value* is an ISO ``YYYY-MM-DD`` date string or a date object.

    Unquoted ``YYYY-MM-DD`` in YAML parses to a :class:`datetime.date`, which is
    well-formed by construction; a quoted value arrives as a string and is
    format-checked against ``YYYY-MM-DD``.
    """
    if isinstance(value, datetime.date):
        return True
    return isinstance(value, str) and _DATE_RE.fullmatch(value) is not None


def _iter_catalog_dates(catalog: dict[str, Any]):
    """Yield ``(location, value)`` for each date the catalog declares.

    Covers ``conditions.values.<name>.dates[]`` and ``session_timeline[].date``.
    The ADR-026 ``sessions:`` dates are validated by validate_same_day_policy.
    """
    values = (catalog.get("conditions") or {}).get("values") or {}
    if isinstance(values, dict):
        for name, body in values.items():
            dates = body.get("dates") if isinstance(body, dict) else None
            for d in dates or []:
                yield (f"conditions.values.{name}.dates entry", d)
    timeline = catalog.get("session_timeline") or []
    if isinstance(timeline, list):
        for i, row in enumerate(timeline):
            if isinstance(row, dict) and "date" in row:
                yield (f"session_timeline[{i}].date", row["date"])


def _count_animals(catalog: dict[str, Any]) -> int:
    """Count unique animal IDs declared across all groups."""
    groups = catalog.get("groups") or {}
    animals: set[str] = set()
    if isinstance(groups, dict):
        for body in groups.values():
            members = body.get("animals", []) if isinstance(body, dict) else []
            for a in members or []:
                animals.add(str(a))
    return len(animals)
