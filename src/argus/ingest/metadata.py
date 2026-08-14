"""Catalog YAML → canonical metadata Parquet tables (Phase 2).

:func:`ingest_catalog` reads a ARGUS catalog YAML and appends (with
deduplication) into:

- ``groups.parquet``
- ``animals.parquet``
- ``tasks.parquet``
- ``sessions.parquet``
- ``interventions.parquet``
- ``session_subjects.parquet``
- ``entity_flags.parquet`` (catalog-excluded animals only; ADR-021)
- ``dataset_manifest.json``

under ``<root>/tables/``.  Multiple catalogs may be ingested into the same
root; each call is idempotent (re-running the same catalog does not
duplicate rows).

**group_id namespacing (ADR-008):** ``group_id`` is written as
``"{catalog_id}/{group_name}"`` (e.g. ``"clonidine_pilot/all"``) to
guarantee global uniqueness across experiments that would otherwise both
define a group called ``"all"``.

Column layout follows ``DATA_ARCHITECTURE_v0.35.md`` §"Tables".

Usage::

    from argus.ingest.metadata import ingest_catalog
    tables = ingest_catalog("catalogs/clonidine_pilot.yaml", "data")
    # tables["groups"], tables["animals"], etc. — same rows appended to disk
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import pandas as pd
import yaml

from argus.catalog import resolve_same_day_policy, validate_same_day_policy
from argus.errors import CatalogValidationError
from argus.ids import format_session_id
from argus.ingest._paths import data_subpath
from argus.schemas import conform_to_schema

__all__ = ["ingest_catalog", "parse_session_stem"]

_TASK_FAMILY: dict[str, str] = {
    "matching_pennies": "operant",
    "open_field": "free_behavior",
    "fear_cue": "pavlovian",
    "sleep": "sleep",
    "social_interaction": "social",
}

# Filename patterns for (animal_id, date) extraction.
_RE_BEH = re.compile(r"^([A-Z][A-Za-z0-9]*\d+)_(\d{4})_(\d{2})_(\d{2})_")
_RE_PHOT = re.compile(r"^([A-Z][A-Za-z0-9]*\d+)_(\d{4})(\d{2})(\d{2})$")

# Behavioral file/folder pattern with HH_MM_SS recording-time component.
_RE_BEH_TIME = re.compile(
    r"^([A-Z][A-Za-z0-9]*\d+)_(\d{4})_(\d{2})_(\d{2})_(\d{2})_(\d{2})_(\d{2})"
)


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def ingest_catalog(
    yaml_path: str | Path,
    root: str | Path,
    *,
    project_root: Optional[str | Path] = None,
    dataset_id: str = "gruber_lab_argus",
) -> dict[str, pd.DataFrame]:
    """Compile *yaml_path* catalog into canonical Parquet tables under *root*.

    Appends to existing tables with deduplication rather than overwriting,
    so multiple catalogs may share one root (ADR-008).

    Parameters
    ----------
    yaml_path
        Path to the experiment YAML catalog.
    root
        Dataset root directory.  Tables live at ``<root>/tables/``;
        manifest at ``<root>/dataset_manifest.json``.
    project_root
        Root of the whole project (parent of ``catalogs/``).  Needed when
        conditions carry no explicit dates and sessions are discovered from
        data files.  Defaults to ``yaml_path.parent.parent``.

    Returns
    -------
    dict[str, pd.DataFrame]
        The new rows added in this call (not the full on-disk tables).
    """
    yaml_path = Path(yaml_path)
    root = Path(root)
    if project_root is None:
        project_root = yaml_path.parent.parent
    project_root = Path(project_root)

    with open(yaml_path) as fh:
        catalog: dict = yaml.safe_load(fh)

    # Every experiment must define at least one condition: ingest assigns each
    # session a condition from ``conditions.values`` (and the photometry-catalog
    # leaf loader does NOT require it, so a validator-passing photometry catalog
    # can otherwise reach the hard subscripts below and KeyError). Fail with a
    # plain message instead — run ``scripts/validate_catalog.py`` to catch it at
    # authoring time (B-CAT-1).
    _cond_values = (catalog.get("conditions") or {}).get("values")
    if not isinstance(_cond_values, dict) or not _cond_values:
        raise ValueError(
            f"Catalog '{yaml_path.name}' has no `conditions.values` mapping; "
            f"every experiment must define at least one condition. See the "
            f"catalog template's CONDITIONS section, or run "
            f"`python scripts/validate_catalog.py {yaml_path}`."
        )

    # ADR-026: surface malformed same-day-policy blocks before any tables
    # are built. No-op for catalogs that don't declare a `sessions:` block.
    validate_same_day_policy(catalog)

    catalog_id: str = catalog["id"]
    tables_dir = root / "tables"
    tables_dir.mkdir(parents=True, exist_ok=True)

    groups_df = _build_groups(catalog, catalog_id)
    animals_df = _build_animals(catalog, catalog_id)
    tasks_df = _build_tasks(catalog)
    sessions_df = _build_sessions(catalog, tasks_df, root)
    interventions_df = _build_interventions(catalog, sessions_df)
    session_subjects_df = _build_session_subjects(sessions_df)
    entity_flags_df = _build_animal_exclusion_flags(
        catalog, set(animals_df["animal_id"])
    )

    new_rows: dict[str, pd.DataFrame] = {
        "groups": groups_df,
        "animals": animals_df,
        "tasks": tasks_df,
        "sessions": sessions_df,
        "interventions": interventions_df,
        "session_subjects": session_subjects_df,
        "entity_flags": entity_flags_df,
    }

    # Deduplication primary keys (ADR-008; entity_flags PK per ADR-018/021).
    _PKS: dict[str, str | list[str]] = {
        "groups": "group_id",
        "animals": "animal_id",
        "tasks": "task_id",
        "sessions": "session_id",
        "interventions": "intervention_id",
        "session_subjects": ["session_id", "animal_id"],
        "entity_flags": "flag_id",
    }

    # Guard: refuse to silently overwrite another experiment's session.
    # Session identity is global per (animal, date) with no experiment namespace
    # (ADR-008); a second catalog reusing an animal on the same date would
    # otherwise collapse onto the first's session_id and clobber it. Runs before
    # the write loop so it reads the PRE-overwrite animals ownership.
    _check_no_cross_catalog_session_collision(tables_dir, catalog_id, sessions_df)

    table_hashes: dict[str, str] = {}
    for name, df in new_rows.items():
        path = tables_dir / f"{name}.parquet"
        pk = _PKS[name]
        df = _append_dedup(path, df, pk)
        df = conform_to_schema(df, name)
        df.to_parquet(path, index=False)
        table_hashes[name] = _sha256(path)

    _update_manifest(root, catalog_id, table_hashes, dataset_id=dataset_id)

    return new_rows


# ---------------------------------------------------------------------------
# Table builders
# ---------------------------------------------------------------------------


def _build_groups(catalog: dict, catalog_id: str) -> pd.DataFrame:
    rows = []
    for group_name, group_info in catalog["groups"].items():
        rows.append(
            {
                "group_id": f"{catalog_id}/{group_name}",
                "group_name": group_name,
                "treatment_description": group_info.get("description") or None,
                "treatment_route": None,
                "notes": None,
            }
        )
    return pd.DataFrame(rows)


def _build_animals(catalog: dict, catalog_id: str) -> pd.DataFrame:
    seen: set[str] = set()
    rows = []
    for group_name, group_info in catalog["groups"].items():
        group_id = f"{catalog_id}/{group_name}"
        for animal_id in group_info.get("animals", []):
            if animal_id in seen:
                continue
            seen.add(animal_id)
            rows.append(
                {
                    "animal_id": animal_id,
                    "group_id": group_id,
                    "species": catalog.get("species", "rat"),
                    "sex": catalog.get("sex") or None,
                    "date_of_birth": None,
                    "age_at_start_days": None,
                    "weight_at_start_g": None,
                    "genotype": None,
                    "surgery_date": None,
                    "notes": None,
                }
            )
    df = pd.DataFrame(rows)
    for col in ("age_at_start_days", "weight_at_start_g"):
        df[col] = df[col].astype(float)
    return df


def _build_animal_exclusion_flags(
    catalog: dict, animals_in_groups: set[str]
) -> pd.DataFrame:
    """Emit ``entity_flags`` rows for catalog-excluded animals (ADR-021).

    Per ``DATA_ARCHITECTURE_v0.35.md`` §"animals.parquet" line 22 ("Canonical
    rows are not deleted to exclude data; analyses use named flag policies"),
    excluded animals stay in ``animals.parquet`` and an ``entity_flags`` row
    expresses the exclusion. Supersedes ADR-012.

    Scope: only animals that are *both* enrolled in a group *and* listed in
    ``exclusions.animals`` get an exclusion flag here. Exclusions-only
    animals (never in any group, e.g. P1111 dummy/test) are still filtered
    out before reaching ``animals.parquet`` — those represent
    "not a real subject" rather than "subject excluded from analyses."
    """
    excluded = catalog.get("exclusions", {}).get("animals", []) or []
    now = datetime.now(timezone.utc).isoformat()
    rows: list[dict] = []
    for entry in excluded:
        animal_id = entry["id"]
        if animal_id not in animals_in_groups:
            continue
        reason = entry.get("reason", "excluded")
        flag_subtype = "catalog_exclusion"
        h = hashlib.sha1(f"{animal_id}__{flag_subtype}".encode()).hexdigest()[:16]
        rows.append(
            {
                "flag_id": f"FLAG_{h}",
                "entity_kind": "animal",
                "entity_id": animal_id,
                "flag_type": "exclude",
                "flag_subtype": flag_subtype,
                "severity": "info",
                "active": True,
                "reason": reason,
                "flagged_by": "argus.ingest.metadata",
                "source_run_id": None,
                "created_at": now,
                "resolved_at": None,
            }
        )
    columns = [
        "flag_id", "entity_kind", "entity_id", "flag_type", "flag_subtype",
        "severity", "active", "reason", "flagged_by", "source_run_id",
        "created_at", "resolved_at",
    ]
    if rows:
        df = pd.DataFrame(rows, columns=columns)
        df["active"] = df["active"].astype(bool)
        return df
    return pd.DataFrame({c: pd.Series(dtype="object") for c in columns})


def _build_tasks(catalog: dict) -> pd.DataFrame:
    task_name: str = catalog.get("task", "unknown")
    return pd.DataFrame(
        [
            {
                "task_id": task_name,
                "task_name": task_name,
                "task_family": _TASK_FAMILY.get(task_name, "operant"),
                "description": None,
            }
        ]
    )


def _active_dates(catalog: dict) -> list[str]:
    dates: set[str] = set()
    for cond_info in catalog["conditions"]["values"].values():
        dates.update(cond_info.get("dates", []))
    return sorted(dates)


def _build_sessions(
    catalog: dict,
    tasks_df: pd.DataFrame,
    data_root: Path,
) -> pd.DataFrame:
    """Build the sessions table for one catalog.

    For date-driven catalogs (clonidine pattern), ``session_number_in_animal``
    counts distinct calendar dates the animal was recorded on (ADR-025), not
    individual acquisition files. Same-day doubles share a session number;
    when more than one acquisition exists for a date, each row's ``session_id``
    carries a lowercase letter suffix (``a``, ``b``, …) ordered by
    ``recording_start_time`` so the primary key stays unique. Single-acquisition
    days keep the clean unsuffixed form. ``recording_start_time`` is populated
    as ``HH:MM:SS`` so downstream linkage can bind raw files to the correct
    session_id.
    """
    task_id = tasks_df["task_id"].iloc[0] if len(tasks_df) else None
    active_dates = _active_dates(catalog)

    # Photometry experiments store one folder per real acquisition and are often
    # UNBALANCED (different animals recorded on different dates). The date-based
    # path below emits a placeholder row for every (animal × active date) with no
    # on-disk file — the ADR-025 cross-animal day-N alignment built for the
    # balanced within-subject clonidine pattern. For an unbalanced photometry
    # design that fabricates phantom sessions, so route folder-per-session
    # photometry catalogs to file-based discovery, which creates only real
    # sessions; it still labels `condition` from the catalog's date→condition map
    # (see _discover_sessions_from_files), so the medium/long split is preserved.
    if not active_dates or "photometry" in catalog:
        return _discover_sessions_from_files(catalog, task_id, data_root)

    # ADR-028: condition label per session, sourced from the catalog's
    # date→condition mapping. Sessions whose date is unlisted carry NULL.
    date_to_cond: dict[str, str] = {
        d: cond_name
        for cond_name, cond_info in catalog["conditions"]["values"].items()
        for d in cond_info.get("dates", [])
    }

    seen: set[str] = set()
    animals: list[str] = []
    for group_info in catalog["groups"].values():
        for a in group_info.get("animals", []):
            if a not in seen:
                seen.add(a)
                animals.append(a)

    acquisitions = _discover_acquisitions(catalog, animals, data_root)

    rows = []
    for animal_id in animals:
        # `session_number_in_animal` counts distinct dates within the animal's
        # primary task (ADR-025). The animal's date list is the intersection
        # of catalog-declared active dates and the dates this animal actually
        # appears on in some form — but per legacy behaviour we keep the union
        # (placeholder rows for missing days), so every animal's session
        # numbers cover the same calendar dates and cross-animal day-N
        # alignment holds.
        for session_num, date_str in enumerate(active_dates, start=1):
            cond = date_to_cond.get(date_str)
            times = sorted(acquisitions.get((animal_id, date_str), []))
            if not times:
                # No on-disk file for this date — emit a placeholder session
                # with no recording_start_time (preserves pre-split behavior
                # for animals with missing days, e.g. P3316 / 2024-05-16). It
                # holds the session_number slot for ADR-025 cross-animal day-N
                # alignment but asserts no experimental fact: `has_recording`
                # is False, so it spawns no intervention and no session_subjects
                # row (ADR-045).
                rows.append(
                    _session_row(
                        animal_id=animal_id,
                        session_num=session_num,
                        suffix=None,
                        task_id=task_id,
                        date_str=date_str,
                        rec_time=None,
                        condition=cond,
                        has_recording=False,
                    )
                )
                continue
            # ≥1 on-disk acquisitions for this date. Single acquisition → no
            # suffix, no policy consultation needed. ≥2 acquisitions →
            # consult the catalog's same-day policy (ADR-026):
            #   - 'separate' → emit one row per acquisition with letter suffix
            #     per ADR-025, ordered by recording_start_time.
            #   - 'merge'    → one merged sessions row, no suffix (ADR-026 item 3).
            if len(times) == 1:
                rows.append(
                    _session_row(
                        animal_id=animal_id,
                        session_num=session_num,
                        suffix=None,
                        task_id=task_id,
                        date_str=date_str,
                        rec_time=times[0],
                        condition=cond,
                    )
                )
            else:
                policy = resolve_same_day_policy(catalog, animal_id, date_str)
                if policy == "separate":
                    for i, t in enumerate(times):
                        rows.append(
                            _session_row(
                                animal_id=animal_id,
                                session_num=session_num,
                                suffix=chr(ord("a") + i),
                                task_id=task_id,
                                date_str=date_str,
                                rec_time=t,
                                condition=cond,
                            )
                        )
                elif policy == "merge":
                    # ADR-026 §"Decision" item (3): one sessions.parquet row
                    # per merged pair, no suffix, recording_start_time = earliest
                    # CSV's time. Downstream trial/event/source-record ingest
                    # handle the merged session (Pass E2/E3/E4 landed).
                    rows.append(
                        _session_row(
                            animal_id=animal_id,
                            session_num=session_num,
                            suffix=None,
                            task_id=task_id,
                            date_str=date_str,
                            rec_time=times[0],
                            condition=cond,
                        )
                    )
                else:  # pragma: no cover — guarded by validate_same_day_policy
                    raise AssertionError(
                        f"resolve_same_day_policy returned unexpected value "
                        f"{policy!r}; validation should have caught this."
                    )
    return pd.DataFrame(rows)


def _session_row(
    *,
    animal_id: str,
    session_num: int,
    suffix: Optional[str],
    task_id: Optional[str],
    date_str: str,
    rec_time: Optional[str],
    condition: Optional[str] = None,
    has_recording: bool = True,
) -> dict:
    return {
        "session_id": format_session_id(animal_id, session_num, suffix=suffix),
        "primary_animal_id": animal_id,
        "primary_task_id": task_id,
        "date": date_str,
        "recording_start_time": rec_time,
        "session_number_in_animal": session_num,
        "phase": None,
        "condition": condition,
        # False for a placeholder session: a numbering slot held for an animal
        # that did not record on a catalog active-date (ADR-025 cross-animal
        # day-N alignment). A placeholder asserts no experimental fact — it
        # spawns no intervention and no session_subjects row (ADR-045). The
        # `condition` date-label (ADR-028) is retained for the date grid.
        "has_recording": has_recording,
        "experimenter": None,
        "arena_id": None,
        "notes": None,
    }


def _discover_acquisitions(
    catalog: dict,
    enrolled: list[str],
    data_root: Path,
) -> dict[tuple[str, str], list[str]]:
    """Return ``{(animal_id, date): [HH:MM:SS, ...]}`` from the raw data dir.

    Scans both folder names and immediate children for the canonical lab
    naming convention (``RatID_YYYY_MM_DD_HH_MM_SS_*``, see ADR-010). Files
    or folders that lack a parsable HH:MM:SS time component are ignored —
    such inputs do not contribute to the same-day-double detection.
    """
    data_block = catalog.get("data", {})
    raw_path = data_block.get("path")
    if not raw_path:
        return {}
    base = data_subpath(data_root, raw_path)
    if not base.is_dir():
        return {}

    enrolled_set = set(enrolled)
    seen: dict[tuple[str, str], set[str]] = {}

    def _record(stem: str) -> None:
        m = _RE_BEH_TIME.match(stem)
        if m is None:
            return
        animal_id = m.group(1)
        if animal_id not in enrolled_set:
            return
        date_str = f"{m.group(2)}-{m.group(3)}-{m.group(4)}"
        time_str = f"{m.group(5)}:{m.group(6)}:{m.group(7)}"
        seen.setdefault((animal_id, date_str), set()).add(time_str)

    for entry in base.iterdir():
        if entry.is_dir():
            _record(entry.name)
            for child in entry.iterdir():
                if child.is_file():
                    _record(child.stem)
        elif entry.is_file():
            _record(entry.stem)

    return {k: sorted(v) for k, v in seen.items()}


def _discover_sessions_from_files(
    catalog: dict,
    task_id: Optional[str],
    data_root: Path,
) -> pd.DataFrame:
    """Discover sessions by scanning data files (photometry catalog pattern).

    Prefers the canonical **raw** directory (``data.source_path``) over the
    legacy extract directory (``data.sessions_path``): session identity comes
    from the raw ``.doric`` session folders, so a from-scratch ingest no longer
    depends on the legacy ``photometry_sessions/`` extracts existing
    (DEFERRED #31/#32 — discovery decoupled from the legacy path). Falls back to
    ``sessions_path``/``path`` when no raw directory is present, preserving the
    legacy behaviour. Output is identical for the pilot: the raw folders parse
    to the same ``(animal_id, date)`` set as the extracts.

    # SPEC: DATA_ARCHITECTURE_v0.35.md §"File layout" — raw at
    #       ``raw/{experiment_id}`` is canonical; ``session_store`` /
    #       ``photometry_sessions`` are derived (principle #9). Discovery keys
    #       off the canonical raw layer, not a disposable extract.
    """
    data_block = catalog.get("data", {})
    enrolled: set[str] = {
        a for g in catalog["groups"].values() for a in g.get("animals", [])
    }

    scan_dir: Optional[Path] = None
    for key in ("source_path", "sessions_path", "path"):
        raw = data_block.get(key)
        if raw:
            candidate = data_subpath(data_root, raw)
            if candidate.is_dir():
                scan_dir = candidate
                break

    if scan_dir is None:
        return pd.DataFrame(
            columns=[
                "session_id", "primary_animal_id", "primary_task_id",
                "date", "recording_start_time", "session_number_in_animal",
                "phase", "condition", "has_recording", "experimenter",
                "arena_id", "notes",
            ]
        )

    # ADR-028: condition label per session, from catalog date→condition map.
    date_to_cond: dict[str, str] = {
        d: cond_name
        for cond_name, cond_info in catalog["conditions"]["values"].items()
        for d in cond_info.get("dates", [])
    }

    # Scan one level deep so both layouts resolve: the raw dir holds one
    # per-session *folder* (``RatID_YYYY_MM_DD_..._Long/`` containing the
    # ``.doric`` + behavioral CSV), while the legacy extract dir holds flat
    # ``.h5`` files. ``parse_session_stem`` accepts both the full
    # (``P7763_2026_03_20_15_17_59...``) and compact (``P7763_20260320``) forms.
    pairs: set[tuple[str, str]] = set()

    def _collect(stem: str) -> None:
        parsed = parse_session_stem(stem)
        if parsed and parsed[0] in enrolled:
            pairs.add(parsed)

    for entry in scan_dir.iterdir():
        if entry.is_dir():
            _collect(entry.name)
            for child in entry.iterdir():
                if child.is_file():
                    _collect(child.stem)
        elif entry.is_file():
            _collect(entry.stem)

    animal_counter: dict[str, int] = {}
    rows = []
    for animal_id, date_str in sorted(pairs):
        n = animal_counter.get(animal_id, 0) + 1
        animal_counter[animal_id] = n
        rows.append(
            {
                "session_id": format_session_id(animal_id, n),
                "primary_animal_id": animal_id,
                "primary_task_id": task_id,
                "date": date_str,
                "recording_start_time": None,
                "session_number_in_animal": n,
                "phase": None,
                "condition": date_to_cond.get(date_str),
                # File-discovered sessions always correspond to a real
                # acquisition on disk (ADR-045).
                "has_recording": True,
                "experimenter": None,
                "arena_id": None,
                "notes": None,
            }
        )
    return pd.DataFrame(rows)


def _build_interventions(catalog: dict, sessions_df: pd.DataFrame) -> pd.DataFrame:
    _EMPTY = pd.DataFrame(
        columns=[
            "intervention_id", "animal_id", "session_id", "intervention_type",
            "agent", "dose", "dose_units", "route", "target_structure",
            "start_time_s", "end_time_s", "source_run_id", "notes",
        ]
    ).astype({"dose": float, "start_time_s": float, "end_time_s": float})

    if sessions_df.empty:
        return _EMPTY

    conditions = catalog["conditions"]["values"]
    date_to_cond: dict[str, str] = {
        d: cond_name
        for cond_name, cond_info in conditions.items()
        for d in cond_info.get("dates", [])
    }
    _NO_DRUG = {"none", "baseline", "vehicle", "saline", "control"}

    # Optional explicit scoping: a between-subject or once-before-test design can
    # declare WHICH group(s) and condition(s) actually receive the intervention,
    # so the table never asserts that control animals (vehicle/saline) or a
    # pre-injection phase (e.g. training) were treated. Absent → current behavior
    # (every non-baseline condition, all groups), so within-subject drug designs
    # like clonidine are unchanged.
    _spec = catalog.get("intervention") or {}
    _treated_groups = set(_spec.get("groups") or [])
    _treated_conditions = set(_spec.get("conditions") or [])
    _animal_to_group = {
        a: g
        for g, gi in (catalog.get("groups") or {}).items()
        for a in (gi.get("animals") or [])
    }

    rows = []
    for _, srow in sessions_df.iterrows():
        # A placeholder session (no on-disk recording) asserts no experimental
        # fact — never synthesize a drug administration for it (ADR-045).
        if not srow.get("has_recording", True):
            continue
        cond = date_to_cond.get(srow["date"])
        if cond is None or cond.lower() in _NO_DRUG:
            continue
        # Explicit-scoping filters — no-op when the catalog declares neither.
        if _treated_conditions and cond not in _treated_conditions:
            continue
        if _treated_groups and _animal_to_group.get(srow["primary_animal_id"]) not in _treated_groups:
            continue
        cond_info = conditions[cond]
        animal_id = srow["primary_animal_id"]
        session_id = srow["session_id"]
        rows.append(
            {
                # Deterministic, globally unique ID (ADR-008).
                "intervention_id": f"INTV_{session_id}_{cond}",
                "animal_id": animal_id,
                "session_id": session_id,
                "intervention_type": catalog.get("intervention_type", "pharmacological"),
                "agent": cond,
                "dose": None,
                "dose_units": None,
                "route": None,
                "target_structure": catalog.get("brain_region") or None,
                "start_time_s": None,
                "end_time_s": None,
                "source_run_id": None,
                "notes": cond_info.get("description") or None,
            }
        )

    if not rows:
        return _EMPTY

    df = pd.DataFrame(rows)
    for col in ("dose", "start_time_s", "end_time_s"):
        df[col] = df[col].astype(float)
    return df


def _build_session_subjects(sessions_df: pd.DataFrame) -> pd.DataFrame:
    # A placeholder session (no on-disk recording) has a subject on paper but
    # no data; excluding it keeps session_subjects a roster of sessions that
    # actually happened, so subject/session counts off this table are exact
    # (ADR-045). The placeholder row still lives in sessions.parquet to hold
    # its session_number slot for ADR-025 cross-animal alignment.
    rows = [
        {
            "session_id": row["session_id"],
            "animal_id": row["primary_animal_id"],
            "subject_role": "primary",
            "tracking_label": None,
            "notes": None,
        }
        for _, row in sessions_df.iterrows()
        if row.get("has_recording", True)
    ]
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Append-with-deduplication helper
# ---------------------------------------------------------------------------


def _append_dedup(
    path: Path,
    new_df: pd.DataFrame,
    pk: str | list[str],
) -> pd.DataFrame:
    """Return ``new_df`` merged with any existing rows at *path*, deduped on *pk*."""
    if not path.is_file():
        return new_df
    existing = pd.read_parquet(path)
    if new_df.empty:
        return existing  # nothing new — preserve what's already on disk
    if existing.empty:
        return new_df

    if isinstance(pk, str):
        mask = existing[pk].isin(set(new_df[pk]))
    else:
        new_keys = set(zip(*(new_df[c] for c in pk)))
        mask = pd.Series(
            [tuple(r[c] for c in pk) in new_keys for _, r in existing.iterrows()],
            index=existing.index,
        )

    kept_existing = existing[~mask]
    return pd.concat([kept_existing, new_df], ignore_index=True)


def _check_no_cross_catalog_session_collision(
    tables_dir: Path, catalog_id: str, sessions_df: pd.DataFrame
) -> None:
    """Raise if this catalog's sessions would silently overwrite another
    experiment's sessions.

    Session identity is NOT experiment-scoped (ADR-008): ``session_id`` is
    ``<animal>_S<NNN>`` where ``NNN`` is the date's ordinal among that animal's
    dates *within its catalog*. So any catalog that reuses an ``animal_id``
    already owned by another catalog produces colliding ``session_id``s (both
    start at ``S001``), which ``_append_dedup`` would silently overwrite —
    destroying the first experiment's session rows and provenance. Reusing an
    animal across experiments is therefore unsupported; fail loudly instead of
    corrupting data.

    The existing session's owner is the owning catalog of its primary animal,
    read from ``animals.parquet`` BEFORE this catalog overwrites it (``group_id``
    is ``"<catalog_id>/<group_name>"``). Idempotent re-ingest of the same catalog
    (owner == this catalog) never trips. Experiment-scoped session identity
    (which would supersede ADR-008) is tracked in ``docs/dev/ARGUS_v0.35_DEFERRED.md``.
    """
    sessions_path = tables_dir / "sessions.parquet"
    if sessions_df.empty or not sessions_path.is_file():
        return
    existing = pd.read_parquet(sessions_path)
    if existing.empty:
        return
    collisions = sessions_df[
        sessions_df["session_id"].isin(set(existing["session_id"]))
    ]
    if collisions.empty:
        return

    # Owning catalog per animal, from the PRE-overwrite animals table.
    owner: dict[str, str] = {}
    animals_path = tables_dir / "animals.parquet"
    if animals_path.is_file():
        a = pd.read_parquet(animals_path)
        owner = {
            str(r["animal_id"]): str(r["group_id"]).split("/", 1)[0]
            for _, r in a.iterrows()
        }

    conflicts = [
        f"{s['session_id']} (animal={s['primary_animal_id']}, date={s['date']}) "
        f"already owned by catalog '{owner[s['primary_animal_id']]}'"
        for _, s in collisions.iterrows()
        if owner.get(s["primary_animal_id"], catalog_id) != catalog_id
    ]
    if conflicts:
        raise CatalogValidationError(
            f"Catalog '{catalog_id}' reuses an animal already owned by another "
            f"experiment; session IDs are per-animal and not experiment-scoped "
            f"(ADR-008), so they collide and would silently overwrite the prior "
            f"experiment's sessions:\n  "
            + "\n  ".join(conflicts)
            + "\nGive each experiment distinct animal IDs, or remove the "
            "conflicting catalog."
        )


# ---------------------------------------------------------------------------
# Manifest
# ---------------------------------------------------------------------------


def _update_manifest(
    root: Path,
    catalog_id: str,
    table_hashes: dict,
    *,
    dataset_id: str = "gruber_lab_argus",
) -> None:
    # Spec File layout (DATA_ARCHITECTURE_v0.35.md §"File layout"): the manifest
    # is a sibling of tables/ at the data root, not inside tables/ (ADR-011).
    manifest_path = root / "dataset_manifest.json"
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text())
        manifest.setdefault("dataset_id", dataset_id)
        manifest.setdefault("ingested_catalogs", [])
        if catalog_id not in manifest["ingested_catalogs"]:
            manifest["ingested_catalogs"].append(catalog_id)
        manifest["table_hashes"].update(table_hashes)
        manifest["last_built_at"] = datetime.now(timezone.utc).isoformat()
    else:
        manifest = {
            "dataset_id": dataset_id,
            "schema_version": "0.35",
            "ingested_catalogs": [catalog_id],
            "created_at": datetime.now(timezone.utc).isoformat(),
            "last_built_at": datetime.now(timezone.utc).isoformat(),
            "table_hashes": table_hashes,
            "software_version": "argus-0.35-phase-2",
        }
    manifest_path.write_text(json.dumps(manifest, indent=2))


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def parse_session_stem(stem: str) -> Optional[tuple[str, str]]:
    """Extract ``(animal_id, "YYYY-MM-DD")`` from a raw-file stem, or ``None``.

    Handles two filename conventions:

    - Behavioral: ``P3316_2024_05_13_14_12_19``
    - Photometry: ``P7763_20260320``
    """
    m = _RE_BEH.match(stem)
    if m:
        return m.group(1), f"{m.group(2)}-{m.group(3)}-{m.group(4)}"
    m = _RE_PHOT.match(stem)
    if m:
        return m.group(1), f"{m.group(2)}-{m.group(3)}-{m.group(4)}"
    return None


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()
