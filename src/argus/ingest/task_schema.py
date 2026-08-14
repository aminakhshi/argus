"""Task schema — load, compile, and validate behavioral annotation schemas.

A task schema (``task_schemas/<task_id>.yaml``) declares what event roles
each trial must carry, their cardinalities, and how violations are handled.
It is the contract that makes silently wrong trials structurally impossible.

Public API
----------
load_task_schema(task_id, schema_dir)
    Load a schema YAML into a dict.

compile_task_schemas(schema_dir, root)
    Compile all YAML files under *schema_dir* into
    ``<root>/tables/task_schemas.parquet``.

validate_session_events(session_id, events_df, schema)
    Raise :exc:`argus.errors.SchemaValidationError` if any trial in
    *events_df* violates the schema's cardinality or missing-data rules.

Cardinality vocabulary
----------------------
``exactly_one``   — exactly 1 event of this type per trial.
``zero_or_one``   — 0 or 1 per trial; >1 is still an error.
``many``          — any count (0 included) per trial; only checked for >1
                    if reduction is ``None``.

Missing-policy vocabulary
-------------------------
``error``         — raise SchemaValidationError when the role is absent.
``null``          — silently allow absence (anchor column left NULL).
``warn``          — log a UserWarning and allow absence.
"""

from __future__ import annotations

import warnings
from pathlib import Path
from typing import Optional

import pandas as pd
import yaml

from argus.errors import (
    DuplicateAnchorError,
    MissingAnchorError,
    RelationCardinalityError,
    SchemaValidationError,
)
from argus.schemas import conform_to_schema

__all__ = [
    "load_task_schema",
    "compile_task_schemas",
    "validate_session_events",
]

_VALID_CARDINALITIES = {"exactly_one", "zero_or_one", "many"}
_VALID_POLICIES = {"error", "null", "warn"}


# ---------------------------------------------------------------------------
# Load
# ---------------------------------------------------------------------------


def load_task_schema(
    task_id: str,
    schema_dir: str | Path = "catalogs/task_schemas",
) -> dict:
    """Load ``<schema_dir>/<task_id>.yaml`` and return the parsed dict.

    Raises
    ------
    FileNotFoundError
        If the YAML file does not exist.
    ValueError
        If required keys are missing or cardinality / policy values are invalid.
    """
    path = Path(schema_dir) / f"{task_id}.yaml"
    if not path.exists():
        raise FileNotFoundError(
            f"Task schema not found: {path}. "
            f"Create task_schemas/{task_id}.yaml to define the schema."
        )
    with open(path) as fh:
        schema: dict = yaml.safe_load(fh)

    _validate_schema_structure(schema, path)
    return schema


def _validate_schema_structure(schema: dict, path: Path) -> None:
    if "task_id" not in schema:
        raise ValueError(f"{path}: missing 'task_id'")
    if "events" not in schema:
        raise ValueError(f"{path}: missing 'events' block")
    for role, spec in schema["events"].items():
        card = spec.get("cardinality_per_trial")
        if card not in _VALID_CARDINALITIES:
            raise ValueError(
                f"{path}: event role '{role}' has invalid "
                f"cardinality_per_trial={card!r}. "
                f"Must be one of {sorted(_VALID_CARDINALITIES)}"
            )
        policy = spec.get("missing_policy", "null")
        if str(policy) not in _VALID_POLICIES:
            raise ValueError(
                f"{path}: event role '{role}' has invalid "
                f"missing_policy={policy!r}. "
                f"Must be one of {sorted(_VALID_POLICIES)}"
            )


# ---------------------------------------------------------------------------
# Compile
# ---------------------------------------------------------------------------


def compile_task_schemas(
    schema_dir: str | Path = "catalogs/task_schemas",
    root: str | Path = "data",
) -> pd.DataFrame:
    """Compile all YAML files in *schema_dir* into ``task_schemas.parquet``.

    Each event role becomes one row.  The table is written to
    ``<root>/tables/task_schemas.parquet`` and returned.

    Parameters
    ----------
    schema_dir
        Directory containing ``<task_id>.yaml`` files.
    root
        Dataset root; table written to ``<root>/tables/``.

    Returns
    -------
    pd.DataFrame
        The compiled table (all schemas combined).
    """
    schema_dir = Path(schema_dir)
    root = Path(root)
    tables_dir = root / "tables"
    tables_dir.mkdir(parents=True, exist_ok=True)

    rows: list[dict] = []
    for yaml_path in sorted(schema_dir.glob("*.yaml")):
        schema = load_task_schema(yaml_path.stem, schema_dir)
        task_id = schema["task_id"]
        trial_interval_type = schema.get("trial_interval_type", "trial")

        for role, spec in schema["events"].items():
            rows.append(
                {
                    "task_id": task_id,
                    "trial_interval_type": trial_interval_type,
                    "event_role": role,
                    "event_type": spec["event_type"],
                    "cardinality_per_interval": spec["cardinality_per_trial"],
                    "missing_policy": str(spec.get("missing_policy", "null")),
                    "reduction": spec.get("reduction") or None,
                    "anchor_name": spec.get("anchor_name") or None,
                }
            )

    if not rows:
        df = pd.DataFrame(
            columns=[
                "task_id", "trial_interval_type", "event_role", "event_type",
                "cardinality_per_interval", "missing_policy", "reduction",
                "anchor_name",
            ]
        )
    else:
        df = pd.DataFrame(rows)

    path = tables_dir / "task_schemas.parquet"
    df = conform_to_schema(df, "task_schemas")
    df.to_parquet(path, index=False)
    # Avoid a circular import — annotations.py imports from this module.
    from argus.ingest.annotations import update_manifest_table_hash
    update_manifest_table_hash(root, "task_schemas")
    return df


# ---------------------------------------------------------------------------
# Validate
# ---------------------------------------------------------------------------


def validate_session_events(
    session_id: str,
    events_df: pd.DataFrame,
    schema: dict,
) -> None:
    """Validate *events_df* against *schema* for one session.

    Checks every trial against the cardinality and missing-data rules
    declared in *schema*.  Raises :exc:`SchemaValidationError` on the
    **first** violated trial so that the caller knows exactly which trial
    is malformed.

    Parameters
    ----------
    session_id
        Used only for error messages.
    events_df
        Subset of ``events.parquet`` for this session (all trials).
        Must have columns: ``trial_number_in_session``, ``event_type``.
    schema
        Dict returned by :func:`load_task_schema`.

    Raises
    ------
    MissingAnchorError
        If a trial lacks a required ``exactly_one`` anchor event whose
        ``missing_policy`` is ``error``.
    DuplicateAnchorError
        If a trial has more than one event for an ``exactly_one`` role
        (the role declares the event as singular but the source data
        contains duplicates).
    RelationCardinalityError
        If a trial has more than one event for a ``zero_or_one`` role
        (cardinality violated by an extra event).

    Notes
    -----
    These three classes correspond to the
    ``IMPLEMENTATION_CONTRACT_v0.35.md`` acceptance-test-matrix entries
    "Missing anchor", "Duplicate anchor" (singular role with extras), and
    "Relation cardinality" (at-most-one role with extras). All three
    inherit from :class:`SchemaValidationError`-compatible
    :class:`ArgusError`, so a caller wanting to catch any task-schema
    violation can still ``except ArgusError`` (or pre-existing
    ``except SchemaValidationError`` blocks can be widened).
    """
    event_rules = schema.get("events", {})
    if events_df.empty:
        return

    by_trial = events_df.groupby("trial_number_in_session")

    for trial_num, trial_events in by_trial:
        counts: dict[str, int] = trial_events["event_type"].value_counts().to_dict()

        for role, spec in event_rules.items():
            etype = spec["event_type"]
            card = spec["cardinality_per_trial"]
            policy = str(spec.get("missing_policy", "null"))
            n = counts.get(etype, 0)

            if card == "exactly_one":
                if n == 0:
                    if policy == "error":
                        raise MissingAnchorError(
                            f"Session {session_id}, trial {trial_num}: "
                            f"event role '{role}' (event_type='{etype}') is "
                            f"required (exactly_one) but absent. "
                            f"missing_policy=error → rejecting session."
                        )
                    elif policy == "warn":
                        warnings.warn(
                            f"Session {session_id}, trial {trial_num}: "
                            f"role '{role}' absent (exactly_one, warn policy).",
                            stacklevel=3,
                        )
                elif n > 1:
                    raise DuplicateAnchorError(
                        f"Session {session_id}, trial {trial_num}: "
                        f"event role '{role}' (event_type='{etype}') has "
                        f"{n} events but cardinality is exactly_one. "
                        f"Duplicate events violate the schema."
                    )

            elif card == "zero_or_one":
                if n > 1:
                    raise RelationCardinalityError(
                        f"Session {session_id}, trial {trial_num}: "
                        f"event role '{role}' (event_type='{etype}') has "
                        f"{n} events but cardinality is zero_or_one. "
                        f"At most one is allowed."
                    )
