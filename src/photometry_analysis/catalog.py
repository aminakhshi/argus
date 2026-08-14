"""Photometry experiment catalog loader and validator.

Reads YAML catalog files that include a ``photometry:`` section with
channel definitions, sync parameters, preprocessing method, and data
paths. Extends the mp_analysis catalog pattern for photometry-specific
metadata.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml


# Required top-level keys for a photometry catalog.
_REQUIRED_KEYS = ("id", "groups", "photometry", "data")

# Required keys within the photometry section.
_REQUIRED_PHOTOMETRY_KEYS = ("channels", "sync")


def load_photometry_catalog(yaml_path: str | Path) -> dict[str, Any]:
    """Load and validate a photometry experiment catalog.

    Parameters
    ----------
    yaml_path : str or Path
        Path to the catalog YAML file.

    Returns
    -------
    dict
        Parsed catalog.

    Raises
    ------
    FileNotFoundError
        If *yaml_path* does not exist.
    ValueError
        If required keys are missing.
    """
    path = Path(yaml_path)
    if not path.exists():
        raise FileNotFoundError(f"Catalog file not found: {path}")

    with path.open("r", encoding="utf-8") as fh:
        catalog = yaml.safe_load(fh)

    if catalog is None:
        raise ValueError(f"Catalog file is empty: {path}")

    # Validate top-level keys
    missing = [k for k in _REQUIRED_KEYS if k not in catalog]
    if missing:
        raise ValueError(
            f"Catalog '{path.name}' missing required keys: {missing}"
        )

    # Validate photometry section
    phot = catalog["photometry"]
    if not phot:
        raise ValueError(
            f"Catalog '{path.name}' has an empty `photometry:` section; either add "
            f"the required keys ({_REQUIRED_PHOTOMETRY_KEYS}) or remove the section "
            f"entirely (the section's presence is what routes the experiment to the "
            f"photometry pipeline)."
        )
    missing_phot = [k for k in _REQUIRED_PHOTOMETRY_KEYS if k not in phot]
    if missing_phot:
        raise ValueError(
            f"Catalog '{path.name}' photometry section missing: {missing_phot}"
        )

    return catalog


def get_photometry_channels(catalog: dict) -> dict[str, dict]:
    """Return channel definitions from the catalog.

    Parameters
    ----------
    catalog : dict
        Parsed catalog from :func:`load_photometry_catalog`.

    Returns
    -------
    dict
        Channel name -> channel info dict. Each channel has keys like
        ``indicator``, ``measures``, ``region``, or ``type``.
    """
    return catalog["photometry"]["channels"]


def get_preprocessing_params(catalog: dict) -> dict:
    """Return preprocessing method and parameters from the catalog.

    Parameters
    ----------
    catalog : dict
        Parsed catalog.

    Returns
    -------
    dict
        At minimum ``method`` (str). May also include
        ``lowpass_cutoff_hz``, ``isosbestic_method``, ``normalization``,
        etc. Returns defaults if ``analysis.preprocessing`` is absent.
    """
    analysis = catalog.get("analysis", {})
    preproc = analysis.get("preprocessing", {})

    # Defaults
    return {
        "method": preproc.get("method", "isosbestic_dff"),
        "lowpass_cutoff_hz": preproc.get("lowpass_cutoff_hz", 2.0),
        "isosbestic_method": preproc.get("isosbestic_method", "irls"),
        "normalization": preproc.get("normalization", "dff"),
        **{k: v for k, v in preproc.items()
           if k not in ("method", "lowpass_cutoff_hz",
                        "isosbestic_method", "normalization")},
    }


def get_alignment_params(catalog: dict) -> dict:
    """Return sync/alignment parameters from the catalog.

    Parameters
    ----------
    catalog : dict
        Parsed catalog.

    Returns
    -------
    dict
        ``digital_channel`` : str — digital channel name for sync.
        ``behavioral_event`` : str — behavioral CSV column for sync.
        ``gap_threshold_s`` : float or None — burst gap threshold.
    """
    sync = catalog["photometry"]["sync"]
    return {
        "digital_channel": sync.get("digital_channel", "DIO02"),
        "behavioral_event": sync.get("behavioral_event", "tone_on_ts"),
        "gap_threshold_s": sync.get("gap_threshold_s", None),
    }


def get_analysis_defaults(catalog: dict) -> dict:
    """Return default analysis parameters from the catalog.

    Parameters
    ----------
    catalog : dict
        Parsed catalog.

    Returns
    -------
    dict
        Keys may include ``default_channel``, ``default_event``,
        ``peth_window``, ``baseline_window``, ``waterfall_sort``.
    """
    analysis = catalog.get("analysis", {})
    return {
        "default_channel": analysis.get("default_channel", "green"),
        "default_event": analysis.get("default_event", "tone_on_s"),
        "peth_window": tuple(analysis.get("peth_window", [-5, 10])),
        "baseline_window": tuple(analysis.get("baseline_window", [-5, -1])),
        "waterfall_sort": analysis.get("waterfall_sort", "trial_order"),
    }


def get_data_paths(catalog: dict) -> dict:
    """Return data directory paths from the catalog.

    Parameters
    ----------
    catalog : dict
        Parsed catalog.

    Returns
    -------
    dict
        ``source_path`` (raw .doric + behavioral CSVs) and
        ``sessions_path`` (extracted .h5 files — one per session,
        input to :func:`photometry_analysis.io.load_session`).
    """
    data = catalog["data"]
    return {
        "source_path": data.get("source_path", "data/photometry_source"),
        "sessions_path": data.get("sessions_path", "data/photometry_sessions"),
    }


def get_animals(catalog: dict, group: str = "all") -> list[str]:
    """Return animal IDs for a given group.

    Parameters
    ----------
    catalog : dict
        Parsed catalog.
    group : str
        Group name. Default ``"all"``.

    Returns
    -------
    list of str

    Raises
    ------
    KeyError
        If *group* is not defined in the catalog.
    """
    groups = catalog.get("groups", {})
    if group not in groups:
        raise KeyError(
            f"Group '{group}' not found. Available: {list(groups.keys())}"
        )
    return list(groups[group].get("animals", []))


def get_excluded_animals(catalog: dict) -> list[str]:
    """Return excluded animal IDs.

    Parameters
    ----------
    catalog : dict
        Parsed catalog.

    Returns
    -------
    list of str
        Empty list if no exclusions defined.
    """
    exclusions = catalog.get("exclusions", {})
    return list(exclusions.get("animals", []))
