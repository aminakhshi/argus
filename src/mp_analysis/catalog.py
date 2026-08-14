"""
Experiment catalog loader for matching pennies experiments.

Reads YAML files from catalogs/ to provide the semantic layer: which sessions
map to which conditions, which animals are in which groups, and what analysis
parameters to use. Parameters are never hardcoded — always read from the catalog.

The catalog is scientist-facing YAML. Column names, timestamp formulas, and
derived-field logic live in the data dictionary (context/DATA_DICTIONARY.md)
and the analysis modules — NOT here.
"""

from __future__ import annotations

import datetime
from pathlib import Path
from typing import Any

import yaml


# ---------------------------------------------------------------------------
# Required top-level keys every catalog YAML must contain.
# ---------------------------------------------------------------------------
_REQUIRED_KEYS: tuple[str, ...] = ("id", "conditions", "groups", "analysis", "data")


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def load_catalog(yaml_path: str | Path) -> dict[str, Any]:
    """Load and validate an experiment catalog YAML file.

    Parameters
    ----------
    yaml_path : str or Path
        Path to the catalog YAML file (e.g., ``catalogs/clonidine_pilot.yaml``).

    Returns
    -------
    dict
        Parsed catalog as a plain Python dict.

    Raises
    ------
    FileNotFoundError
        If ``yaml_path`` does not exist.
    ValueError
        If any required top-level key is absent from the catalog.
    """
    path = Path(yaml_path)
    if not path.exists():
        raise FileNotFoundError(f"Catalog file not found: {path}")

    with path.open("r", encoding="utf-8") as fh:
        catalog = yaml.safe_load(fh)

    if catalog is None:
        raise ValueError(f"Catalog file is empty: {path}")

    missing = [k for k in _REQUIRED_KEYS if k not in catalog]
    if missing:
        raise ValueError(
            f"Catalog '{path.name}' is missing required top-level "
            f"key(s): {missing}. "
            f"Required keys are: {list(_REQUIRED_KEYS)}"
        )

    return catalog


def get_condition_for_date(
    catalog: dict[str, Any],
    date: str | datetime.date,
) -> str | None:
    """Return the condition label for a given session date.

    Looks up the date in ``catalog['conditions']['values']``. Returns ``None``
    if the date is not listed under any condition, meaning the session should
    be excluded from analysis.

    Parameters
    ----------
    catalog : dict
        Loaded catalog dict (from :func:`load_catalog`).
    date : str or datetime.date
        Session date as ``"YYYY-MM-DD"`` string or a :class:`datetime.date`.

    Returns
    -------
    str or None
        Condition label (e.g., ``"clon"``, ``"none"``), or ``None`` if the
        date is not listed under any condition.
    """
    date_str = date.isoformat() if isinstance(date, datetime.date) else str(date)

    conditions_values: dict = catalog["conditions"]["values"]
    for label, cond_info in conditions_values.items():
        dates_for_condition: list[str] = cond_info.get("dates", [])
        if date_str in dates_for_condition:
            return label

    return None


def get_analysis_defaults(catalog: dict[str, Any]) -> dict[str, Any]:
    """Return the analysis parameter block from the catalog.

    The returned dict is suitable for passing directly to analysis functions
    as ``**kwargs`` or for inspecting individual keys.

    Parameters
    ----------
    catalog : dict
        Loaded catalog dict (from :func:`load_catalog`).

    Returns
    -------
    dict
        Contents of ``catalog['analysis']``, e.g.::

            {
                "min_trials_per_session": 80,
                "wsls_variant": "NoMultWellResp",
                "entropy_window": 4,
                "iti": {
                    "lose_switch": {"bin_step_ms": 700, "poly_order": 1, ...},
                    "win_stay":    {"bin_step_ms": 1800, "poly_order": 2, ...},
                },
                ...
            }
    """
    return dict(catalog["analysis"])


def get_animals(catalog: dict[str, Any], group: str = "all") -> list[str]:
    """Return animal IDs for the specified group.

    Parameters
    ----------
    catalog : dict
        Loaded catalog dict (from :func:`load_catalog`).
    group : str, optional
        Group name as defined under ``catalog['groups']``. Defaults to
        ``"all"``. For within-subject experiments ``"all"`` is the conventional
        single-group name; for between-subject experiments that declare named
        groups instead (e.g. ``LPS`` / ``control``) and have no literal ``"all"``
        group, the default unions every group so ``get_animals(catalog)`` still
        returns every animal.

    Returns
    -------
    list of str
        Animal IDs, e.g. ``["P3316", "P3317", ...]``.

    Raises
    ------
    KeyError
        If a named group other than the default ``"all"`` is requested and does
        not exist in the catalog.
    """
    groups: dict = catalog["groups"]
    if group not in groups:
        # Convenience: the default group "all" means "every animal in the
        # experiment" even for between-subject catalogs that declare named
        # groups (e.g. LPS / control) instead of a literal "all" group. Union
        # across every declared group, preserving declaration order and
        # de-duplicating, so `get_animals(catalog)` is safe for any design.
        # Any OTHER explicitly-requested missing group is still an error.
        if group == "all":
            seen: dict[str, None] = {}
            for _g in groups.values():
                for a in _g["animals"]:
                    seen.setdefault(str(a), None)
            return list(seen)
        available = list(groups.keys())
        raise KeyError(
            f"Group '{group}' not found in catalog '{catalog.get('id', '?')}'. "
            f"Available groups: {available}"
        )
    return [str(a) for a in groups[group]["animals"]]


def get_excluded_animals(catalog: dict[str, Any]) -> list[str]:
    """Return animal IDs listed under catalog exclusions.

    Parameters
    ----------
    catalog : dict
        Loaded catalog dict (from :func:`load_catalog`).

    Returns
    -------
    list of str
        Animal IDs to exclude (may be empty if no exclusions are defined).
    """
    exclusions: dict = catalog.get("exclusions", {})
    animal_entries: list[dict] = exclusions.get("animals", []) or []
    return [str(entry["id"]) for entry in animal_entries]
