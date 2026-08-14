"""Data quality reporting for experiment loading.

Compares raw CSV files on disk, catalog expectations, and the loaded
DataFrame to surface what the loader did silently: excluded animals,
filtered sessions, duplicate files, missing data, and unlabelled dates.

The main entry point is :func:`data_quality_report`, which returns a
plain dict describing every data issue found.
"""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path
from typing import Any

import pandas as pd

from mp_analysis._deprecated import deprecated
from mp_analysis.catalog import (
    get_animals,
    get_excluded_animals,
)

# Same regex used in io._parsing and io._experiment — duplicated here
# to avoid importing private constants.
_FILENAME_RE = re.compile(
    r"^(P\d+)_(\d{4})_(\d{2})_(\d{2})_(\d{2})_(\d{2})_(\d{2})"
)


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------


def _scan_csv_inventory(
    data_dir: Path,
) -> dict[tuple[str, str], list[Path]]:
    """Scan all CSV files and group by (animal_id, date_str).

    Parameters
    ----------
    data_dir : Path
        Root directory to search recursively for ``*.csv`` files.

    Returns
    -------
    dict[tuple[str, str], list[Path]]
        Mapping from ``(animal_id, "YYYY-MM-DD")`` to a list of file paths.
    """
    inventory: dict[tuple[str, str], list[Path]] = defaultdict(list)
    for f in sorted(data_dir.rglob("*.csv")):
        m = _FILENAME_RE.match(f.stem)
        if m:
            animal_id = m.group(1)
            date_str = f"{m.group(2)}-{m.group(3)}-{m.group(4)}"
            inventory[(animal_id, date_str)].append(f)
    return dict(inventory)


def _get_condition_dates(catalog: dict[str, Any]) -> dict[str, str]:
    """Return a mapping from date string to condition label.

    Parameters
    ----------
    catalog : dict
        Loaded experiment catalog.

    Returns
    -------
    dict[str, str]
        ``{"2024-05-16": "clon", "2024-05-13": "none", ...}``
    """
    condition_dates: dict[str, str] = {}
    for cond, cinfo in catalog.get("conditions", {}).get("values", {}).items():
        for d in cinfo.get("dates", []):
            condition_dates[str(d)] = cond
    return condition_dates


def _find_excluded_animals(
    catalog: dict[str, Any],
    inventory: dict[tuple[str, str], list[Path]],
) -> list[dict[str, Any]]:
    """Identify excluded animals that had files on disk.

    Parameters
    ----------
    catalog : dict
        Loaded experiment catalog.
    inventory : dict
        File inventory from :func:`_scan_csv_inventory`.

    Returns
    -------
    list[dict]
        One entry per excluded animal with keys: ``id``, ``reason``,
        ``files_skipped``.
    """
    excluded_ids = set(get_excluded_animals(catalog))
    reasons = {
        e["id"]: e.get("reason", "no reason given")
        for e in catalog.get("exclusions", {}).get("animals", [])
    }
    results = []
    for eid in sorted(excluded_ids):
        n_files = sum(1 for (aid, _) in inventory if aid == eid)
        if n_files > 0:
            results.append({
                "id": eid,
                "reason": reasons.get(eid, "no reason given"),
                "files_skipped": n_files,
            })
    return results


def _find_duplicate_files(
    catalog: dict[str, Any],
    inventory: dict[tuple[str, str], list[Path]],
) -> list[dict[str, Any]]:
    """Find animal+date pairs with multiple CSV files.

    Parameters
    ----------
    catalog : dict
        Loaded experiment catalog.
    inventory : dict
        File inventory from :func:`_scan_csv_inventory`.

    Returns
    -------
    list[dict]
        One entry per duplicate with keys: ``animal_id``, ``date``,
        ``n_files``, ``action`` (``"merged"`` or ``"separate"``).
    """
    excluded = set(get_excluded_animals(catalog))
    merge_on = catalog.get("analysis", {}).get("merge_sessions", False)
    results = []
    for (aid, date), files in sorted(inventory.items()):
        if aid in excluded:
            continue
        if len(files) > 1:
            results.append({
                "animal_id": aid,
                "date": date,
                "n_files": len(files),
                "action": "merged" if merge_on else "separate",
            })
    return results


def _find_missing_sessions(
    catalog: dict[str, Any],
    inventory: dict[tuple[str, str], list[Path]],
) -> list[dict[str, Any]]:
    """Find expected animal+date pairs with no CSV file on disk.

    An "expected" pair is every combination of active animals (catalog
    animals minus excluded) and every date listed under a condition.

    Parameters
    ----------
    catalog : dict
        Loaded experiment catalog.
    inventory : dict
        File inventory from :func:`_scan_csv_inventory`.

    Returns
    -------
    list[dict]
        One entry per missing session with keys: ``animal_id``, ``date``,
        ``condition``.
    """
    excluded = set(get_excluded_animals(catalog))
    active_animals = sorted(set(get_animals(catalog)) - excluded)
    condition_dates = _get_condition_dates(catalog)

    results = []
    for aid in active_animals:
        for date, cond in sorted(condition_dates.items()):
            if (aid, date) not in inventory:
                results.append({
                    "animal_id": aid,
                    "date": date,
                    "condition": cond,
                })
    return results


def _find_filtered_sessions(
    catalog: dict[str, Any],
    inventory: dict[tuple[str, str], list[Path]],
    df: pd.DataFrame,
) -> list[dict[str, Any]]:
    """Find sessions that had files but were dropped during loading.

    A session is "filtered" if a CSV exists for the animal+date, the date
    is listed under a catalog condition, but no trials for that animal+date
    appear in the final DataFrame.

    Parameters
    ----------
    catalog : dict
        Loaded experiment catalog.
    inventory : dict
        File inventory from :func:`_scan_csv_inventory`.
    df : pd.DataFrame
        Loaded experiment DataFrame (output of ``load_experiment``).

    Returns
    -------
    list[dict]
        One entry per filtered session with keys: ``animal_id``, ``date``,
        ``condition``, ``reason``.
    """
    excluded = set(get_excluded_animals(catalog))
    active_animals = set(get_animals(catalog)) - excluded
    condition_dates = _get_condition_dates(catalog)
    min_trials = catalog.get("analysis", {}).get("min_trials_per_session", 80)

    # Build set of (animal_id, date) pairs surviving in df
    if df.empty:
        surviving = set()
    else:
        surviving = set(
            df.groupby(["animal_id", "session_date"])
            .size()
            .reset_index()[["animal_id", "session_date"]]
            .itertuples(index=False, name=None)
        )

    results = []
    for (aid, date), _files in sorted(inventory.items()):
        if aid in excluded or aid not in active_animals:
            continue
        cond = condition_dates.get(date)
        if cond is None:
            continue
        if (aid, date) not in surviving:
            results.append({
                "animal_id": aid,
                "date": date,
                "condition": cond,
                "reason": f"< {min_trials} trials",
            })
    return results


def _find_unlabelled_dates(
    catalog: dict[str, Any],
    inventory: dict[tuple[str, str], list[Path]],
) -> list[dict[str, Any]]:
    """Find dates in the data directory not listed under any condition.

    Parameters
    ----------
    catalog : dict
        Loaded experiment catalog.
    inventory : dict
        File inventory from :func:`_scan_csv_inventory`.

    Returns
    -------
    list[dict]
        One entry per unlabelled date with keys: ``date``, ``animals``
        (list of animal IDs with data on that date).
    """
    excluded = set(get_excluded_animals(catalog))
    condition_dates = set(_get_condition_dates(catalog).keys())

    date_animals: dict[str, list[str]] = defaultdict(list)
    for (aid, date) in sorted(inventory.keys()):
        if aid in excluded:
            continue
        if date not in condition_dates:
            date_animals[date].append(aid)

    return [
        {"date": date, "animals": animals}
        for date, animals in sorted(date_animals.items())
    ]


def _build_session_matrix(
    catalog: dict[str, Any],
    inventory: dict[tuple[str, str], list[Path]],
    df: pd.DataFrame,
) -> pd.DataFrame:
    """Build an animal-by-date matrix showing session status.

    Each cell contains a status string:

    - ``"✅ cond (Nt)"`` — session loaded with N trials
    - ``"⚠️ filtered"`` — file exists but session was dropped
    - ``"❌ no file"`` — no CSV file found for this animal+date

    Parameters
    ----------
    catalog : dict
        Loaded experiment catalog.
    inventory : dict
        File inventory from :func:`_scan_csv_inventory`.
    df : pd.DataFrame
        Loaded experiment DataFrame.

    Returns
    -------
    pd.DataFrame
        Rows = animals, columns = expected dates, values = status strings.
    """
    excluded = set(get_excluded_animals(catalog))
    active_animals = sorted(set(get_animals(catalog)) - excluded)
    condition_dates = _get_condition_dates(catalog)
    expected_dates = sorted(condition_dates.keys())

    rows = []
    for aid in active_animals:
        row: dict[str, str] = {}
        for date in expected_dates:
            cond = condition_dates[date]
            key = (aid, date)
            if key not in inventory:
                row[date] = "❌ no file"
            else:
                # Check if this session survived into df
                mask = (df["animal_id"] == aid) & (df["session_date"] == date)
                n_trials = int(mask.sum())
                if n_trials > 0:
                    row[date] = f"✅ {cond} ({n_trials}t)"
                else:
                    row[date] = "⚠️ filtered"
        rows.append(row)

    matrix = pd.DataFrame(rows, index=pd.Index(active_animals, name="animal"))
    matrix.columns.name = "date"
    return matrix


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


@deprecated(
    name="mp_analysis.quality.data_quality_report",
    replacement="argus.validate_canonical_tables(ds.root) + argus.tables.read_table(root, 'entity_flags')",
)
def data_quality_report(
    data_dir: str | Path,
    catalog: dict[str, Any],
    df: pd.DataFrame,
) -> dict[str, Any]:
    """Generate a data quality report comparing files, catalog, and loaded data.

    Cross-references three sources of truth:

    1. **Raw CSV files** on disk in *data_dir* (what exists)
    2. **Catalog** expectations (what *should* exist)
    3. **Loaded DataFrame** *df* (what survived filtering)

    Parameters
    ----------
    data_dir : str or Path
        Root directory containing CSV files for this experiment.
    catalog : dict
        Loaded experiment catalog (from :func:`~mp_analysis.catalog.load_catalog`).
    df : pd.DataFrame
        Loaded experiment DataFrame (from :func:`~mp_analysis.io.load_experiment`).

    Returns
    -------
    dict[str, Any]
        Report with keys:

        * ``files_scanned`` — total CSV files found in *data_dir*
        * ``sessions_found`` — unique ``(animal, date)`` pairs in file inventory
        * ``sessions_loaded`` — unique sessions in the final *df*
        * ``trials_loaded`` — total rows in *df*
        * ``excluded_animals`` — list of dicts with ``id``, ``reason``,
          ``files_skipped``
        * ``duplicate_files`` — list of dicts with ``animal_id``, ``date``,
          ``n_files``, ``action``
        * ``missing_sessions`` — list of dicts with ``animal_id``, ``date``,
          ``condition``
        * ``filtered_sessions`` — list of dicts with ``animal_id``, ``date``,
          ``condition``, ``reason``
        * ``unlabelled_dates`` — list of dicts with ``date``, ``animals``
        * ``session_matrix`` — :class:`~pandas.DataFrame` with animals as rows,
          expected dates as columns, and status strings as values
    """
    data_dir = Path(data_dir)
    inventory = _scan_csv_inventory(data_dir)

    n_files = sum(len(files) for files in inventory.values())

    return {
        "files_scanned": n_files,
        "sessions_found": len(inventory),
        "sessions_loaded": df["session_id"].nunique() if not df.empty else 0,
        "trials_loaded": len(df),
        "excluded_animals": _find_excluded_animals(catalog, inventory),
        "duplicate_files": _find_duplicate_files(catalog, inventory),
        "missing_sessions": _find_missing_sessions(catalog, inventory),
        "filtered_sessions": _find_filtered_sessions(catalog, inventory, df),
        "unlabelled_dates": _find_unlabelled_dates(catalog, inventory),
        "session_matrix": _build_session_matrix(catalog, inventory, df),
    }
