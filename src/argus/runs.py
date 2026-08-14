"""AnalysisRunHandle — provenance-controlled writes (Phase 6 minimal + Phase 7 save_table).

# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §"AnalysisRunHandle" lines 218-230
# SPEC: ANALYSIS_OPERATIONS_v0.35.md §"AnalysisRunHandle" lines 193-208
# SPEC: DATA_ARCHITECTURE_v0.35.md §"analysis_runs.parquet" lines 606-622
# SPEC: FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md §6 line 425
#       (#9: "no modeled feature writes without valid AnalysisRun")
# SPEC: ROADMAP §5 Phase 6 lines 281, 294, 299
# SPEC: ROADMAP §5 Phase 7 line 316 ("AnalysisArtifact placeholder for
#       the binned table — full artifact support in Phase 10")

This module is the AnalysisRunHandle through Phase 7:

* ``write_features`` — writes ``entity_features`` rows to a fresh partition
  ``data/tables/entity_features/run_id=<run_id>/part-000.parquet`` and
  enforces the ``feature_class='model'`` ⇒ valid-run rule
  (:class:`~argus.errors.ProvenanceError`).
* ``save_table`` — Phase 7 placeholder mechanism for non-scalar derived
  data (ROADMAP line 316). Writes a Parquet to
  ``data/draft_artifacts/<run_id>/<rel_path>`` and tracks the call so
  ``finish()`` can emit a ``MANIFEST.json`` listing every placeholder
  with its function_id + parameters. Phase 10 will upgrade these to
  ``AnalysisArtifact`` rows in ``data/tables/analysis_artifacts.parquet``.
* ``finish`` — emits one row to ``analysis_runs.parquet`` with the
  resolved ``input_hash`` + captured environment. If any tables were
  saved via ``save_table``, also writes
  ``data/draft_artifacts/<run_id>/MANIFEST.json``.
* ``write_events`` / ``write_intervals`` — Phase 7 stubs.
* ``write_artifact`` / ``save_figure`` — Phase 10 stubs (deferred per ADR-007).
"""

from __future__ import annotations

import json
import os
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable, Optional

import pandas as pd

from .errors import ProvenanceError
from .features import EntityFeatureRow
from .provenance import (
    capture_environment,
    compute_input_hash,
    hash_parameters,
)
from .schemas import AnalysisRunsSchema, EntityFeaturesSchema

if TYPE_CHECKING:
    from .selection import Selection

__all__ = ["AnalysisRunHandle", "read_draft_artifact"]


_VALID_FEATURE_CLASSES = frozenset({"observed", "derived", "model"})
_DEFAULT_FEATURE_VERSION = "v1"

# Selection kinds are *public aliases*; entity_features.entity_kind uses the
# canonical grain. The mapping is one-way: trial/block both canonicalize to
# 'interval' (a trial is an interval of type 'trial'). Canonical kinds
# (animal, session, event, interval) pass through unchanged.
_PUBLIC_TO_CANONICAL_KIND: dict[str, str] = {
    "trial": "interval",
    "block": "interval",
}


def _canonical_entity_kind(selection_kind: str) -> str:
    return _PUBLIC_TO_CANONICAL_KIND.get(selection_kind, selection_kind)


def _is_missing(value: Any) -> bool:
    """Return True if *value* is a missing-value sentinel.

    Handles ``None``, ``pd.NA``, ``np.nan``, and pandas-nullable NA. Used
    by ``write_features`` to skip rows whose value is undefined rather
    than crash on the schema's single-value-column invariant.
    """
    if value is None:
        return True
    try:
        if pd.isna(value):
            return True
    except (TypeError, ValueError):
        pass
    return False


def _utcnow_iso() -> str:
    """Return current UTC time as ISO-8601 string."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _new_run_id() -> str:
    """Return a new ``RUN_YYYYMMDD_<short-uuid>`` identifier."""
    today = datetime.now(timezone.utc).strftime("%Y%m%d")
    return f"RUN_{today}_{uuid.uuid4().hex[:8]}"


class AnalysisRunHandle:
    """Context object for provenance-controlled writes.

    Constructed by :meth:`argus.dataset.Dataset.begin_run`. Hold-state
    while the user runs registered analysis functions; close with
    :meth:`finish`, which writes the ``analysis_runs.parquet`` row.

    After :meth:`finish`, the handle is *finalized* — subsequent calls
    to any ``write_*`` method with ``feature_class='model'`` raise
    :class:`~argus.errors.ProvenanceError` (FUNCTIONS_AND_OBJECTS_SPEC
    §6 #9). Non-model writes against a finalized handle also raise; the
    spec doesn't *require* this but a finalized run is closed, full
    stop.
    """

    def __init__(
        self,
        *,
        run_id: str,
        run_name: str,
        parameters: dict[str, Any],
        flag_policy_id: str = "default_view_v1",
        created_by: str = "argus",
        tables_root: Optional[Path] = None,
        environment: Optional[dict[str, Any]] = None,
    ) -> None:
        if not run_id:
            raise ProvenanceError(
                "AnalysisRunHandle requires a non-empty run_id "
                "(FUNCTIONS_AND_OBJECTS_SPEC:425 — modeled writes "
                "require a valid AnalysisRun)."
            )
        self.run_id = run_id
        self.run_name = run_name
        self._parameters = dict(parameters)
        self._flag_policy_id = flag_policy_id
        self._created_by = created_by
        self._tables_root = Path(tables_root) if tables_root else None
        self._environment = environment if environment is not None else capture_environment()
        self._created_at = _utcnow_iso()
        self._finalized = False
        # Track features written + their resolved versions for input_hash.
        self._written_feature_versions: dict[str, str] = {}
        # Track source IDs the run consumed (entity_kind -> set of ids).
        self._consumed_ids: dict[str, set[str]] = {}
        # Phase 7 (ROADMAP line 316): track placeholder tables written via
        # save_table. finish() emits MANIFEST.json so Phase 10's retrofit
        # has an enumerable list of placeholders with their function_id +
        # parameters (the lineage analysis_artifacts.parquet will need).
        self._saved_tables: list[dict[str, Any]] = []

    # ------------------------------------------------------------------
    # Public writes
    # ------------------------------------------------------------------

    def write_features(
        self,
        selection: "Selection",
        feature_name: str,
        values: Iterable[Any],
        *,
        feature_class: str = "derived",
        version: Optional[str] = None,
        units: Optional[str] = None,
        quality_status: str = "ok",
    ) -> str:
        """Write ``EntityFeature`` rows for *selection*.

        SPEC: FUNCTIONS_AND_OBJECTS_SPEC:223 — ``write_features(selection,
        feature_name, values, *, feature_class='derived', version=None)``.

        Parameters
        ----------
        selection
            A :class:`argus.selection.Selection` (or duck-typed object with
            ``.kind`` and ``.ids``). Determines ``entity_kind`` and
            ``entity_id`` for each row.
        feature_name
            The feature whose values we are writing. Must be registered
            in :mod:`argus.features` before write (so the schema's
            controlled vocabulary is honored), but registration is not
            enforced here — chunk 4 wires the check.
        values
            Iterable of feature values, aligned 1:1 with
            ``selection.ids``. Dispatched to ``value_num`` / ``value_text``
            / ``value_bool`` based on Python type.
        feature_class
            ``'observed'`` | ``'derived'`` | ``'model'``.
            ``'model'`` requires a valid (non-finalized) run; otherwise
            raises :class:`~argus.errors.ProvenanceError`.
        version
            If ``None``, defaults to ``'v1'``. Spec doesn't pin the
            default — Phase 6 starts feature lifetimes at ``'v1'``.

        Returns
        -------
        str
            The resolved ``feature_version`` written.
        """
        if feature_class not in _VALID_FEATURE_CLASSES:
            raise ValueError(
                f"feature_class must be one of {sorted(_VALID_FEATURE_CLASSES)}; "
                f"got {feature_class!r}."
            )

        # SPEC §6 #9: no modeled writes without a valid AnalysisRun.
        # Finalized => the run is closed; we treat that as "not valid".
        if feature_class == "model" and self._finalized:
            raise ProvenanceError(
                f"Cannot write feature {feature_name!r} with feature_class="
                f"'model' on a finalized AnalysisRun ({self.run_id!r}). "
                "Per FUNCTIONS_AND_OBJECTS_SPEC §6 #9, modeled features "
                "require an active AnalysisRun."
            )
        # Non-model writes against a finalized run also fail — the run is closed.
        if self._finalized:
            raise ProvenanceError(
                f"AnalysisRun {self.run_id!r} is finalized; no further writes allowed."
            )

        resolved_version = version if version is not None else _DEFAULT_FEATURE_VERSION

        # Registry-FK enforcement (SPEC FUNCTIONS_AND_OBJECTS_SPEC §6 #8
        # + ANALYSIS_OPERATIONS:436-454). feature_name must be in the
        # feature registry before write — silent typos (`win_stey`) would
        # otherwise write orphan rows. Callers register via
        # ``register_feature(...)`` before invoking write_features.
        from .features import is_registered

        if not is_registered(feature_name):
            raise ValueError(
                f"write_features: feature {feature_name!r} is not registered. "
                f"Call argus.features.register_feature(...) with a FeatureRecord "
                f"first. The registry is the controlled vocabulary for entity_features "
                f"(DATA_ARCHITECTURE:486 — feature_registry PK is feature_name)."
            )

        selection_kind = getattr(selection, "kind", None)
        entity_ids = list(getattr(selection, "ids", []))
        if selection_kind is None:
            raise ValueError(
                "selection must expose .kind (and .ids); got an object without .kind."
            )
        entity_kind = _canonical_entity_kind(str(selection_kind))

        values_list = list(values)
        if len(values_list) != len(entity_ids):
            raise ValueError(
                f"values has length {len(values_list)} but selection has "
                f"{len(entity_ids)} ids; they must align 1:1."
            )

        # NaN/None handling: skip rows whose value is missing rather than
        # crash on schema's single-value-column invariant. Aligns with
        # ANALYSIS_OPERATIONS:453 ("missing feature values are reported"
        # — i.e. absence means missing). Callers who want to know what
        # was skipped can compare returned row count vs input length.
        filtered_pairs = [
            (eid, val) for eid, val in zip(entity_ids, values_list)
            if not _is_missing(val)
        ]
        if not filtered_pairs:
            # Nothing to write. Still record consumed_ids so the run's
            # input_hash reflects which entities were considered.
            self._consumed_ids.setdefault(str(entity_kind), set()).update(
                str(e) for e in entity_ids
            )
            self._written_feature_versions[feature_name] = resolved_version
            return resolved_version

        rows = [
            self._build_row(
                entity_kind=str(entity_kind),
                entity_id=str(eid),
                feature_name=feature_name,
                feature_version=resolved_version,
                value=val,
                units=units,
                source_run_id=self.run_id if feature_class == "model" else None,
                quality_status=quality_status,
            )
            for eid, val in filtered_pairs
        ]

        df = self._rows_to_dataframe(rows)
        EntityFeaturesSchema.validate(df)

        self._write_partition("entity_features", df)
        self._written_feature_versions[feature_name] = resolved_version
        self._consumed_ids.setdefault(str(entity_kind), set()).update(str(e) for e in entity_ids)
        return resolved_version

    def write_events(self, events_df, *, event_type, source: str = "model-derived"):
        """**Phase 7 stub** — emits ``events.parquet`` rows.

        SPEC: FUNCTIONS_AND_OBJECTS_SPEC:224 (kwarg-only after events_df).
        Lands in Phase 7 (ROADMAP §5 Phase 7 line 314 ports remaining
        behavior metrics that may write derived events).
        """
        raise NotImplementedError(
            "AnalysisRunHandle.write_events lands in Phase 7. See "
            "docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md §5 Phase 7."
        )

    def write_intervals(self, intervals_df, *, interval_type, source: str = "model-derived"):
        """**Phase 7 stub** — emits ``intervals.parquet`` rows.

        SPEC: FUNCTIONS_AND_OBJECTS_SPEC:225. Lands in Phase 7.
        """
        raise NotImplementedError(
            "AnalysisRunHandle.write_intervals lands in Phase 7. See "
            "docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md §5 Phase 7."
        )

    def write_artifact(self, artifact_type, path, metadata):
        """**Phase 10 stub (deferred per ADR-007)** — non-scalar outputs.

        SPEC: FUNCTIONS_AND_OBJECTS_SPEC:226. Phase 10 is deferred per
        ADR-007 (revisit when artifact-level provenance is needed for
        publication).
        """
        raise NotImplementedError(
            "AnalysisRunHandle.write_artifact is a Phase 10 deliverable; "
            "Phase 10 is deferred per ADR-007. See "
            "docs/dev/ARGUS_v0.35_DECISIONS.md ADR-007."
        )

    def save_table(
        self,
        rel_path: "str | os.PathLike[str]",
        df: pd.DataFrame,
        *,
        function_id: str,
        parameters: dict[str, Any],
    ) -> Path:
        """Phase 7 placeholder mechanism for non-scalar derived data.

        SPEC: FUNCTIONS_AND_OBJECTS_SPEC:227 (``save_table(path, df)``).
        SPEC: ROADMAP §5 Phase 7 line 316 ("an ``AnalysisArtifact``
        placeholder for the binned table — full artifact support comes
        in Phase 10").

        Writes *df* as Parquet to
        ``data/draft_artifacts/<run_id>/<rel_path>`` and records the
        write so :meth:`finish` can emit a ``MANIFEST.json`` listing
        every placeholder with its ``function_id`` + ``parameters``.
        Phase 10 will upgrade these placeholders to
        :class:`AnalysisArtifact` rows in
        ``data/tables/analysis_artifacts.parquet`` and lift the file
        into ``data/artifacts/<run_id>/``.

        Parameters
        ----------
        rel_path
            Relative path under ``data/draft_artifacts/<run_id>/``. Must
            not be absolute and must not escape via ``..``.
        df
            DataFrame to persist as Parquet.
        function_id
            Identifier of the registered ARGUS function that produced
            *df*. Used by Phase 10's retrofit as the artifact row's
            ``source_function_id``.
        parameters
            Parameters that produced *df* (metric, condition, iti_params,
            etc.). Stored in ``MANIFEST.json`` so Phase 10 can recreate
            the call. Must be JSON-serializable.

        Returns
        -------
        pathlib.Path
            Absolute path of the written Parquet file.

        Raises
        ------
        argus.errors.ProvenanceError
            If the handle is finalized.
        ValueError
            If *rel_path* is absolute, escapes via ``..``, or
            *function_id* / *parameters* are missing or invalid.
        TypeError
            If *df* is not a DataFrame or *parameters* is not JSON-serializable.
        """
        if self._finalized:
            raise ProvenanceError(
                f"AnalysisRun {self.run_id!r} is finalized; "
                f"save_table is not allowed."
            )
        if not isinstance(df, pd.DataFrame):
            raise TypeError(
                f"AnalysisRunHandle.save_table: df must be pd.DataFrame, "
                f"got {type(df).__name__}."
            )
        if not isinstance(function_id, str) or not function_id:
            raise ValueError(
                "AnalysisRunHandle.save_table: function_id must be a "
                "non-empty str (used as source_function_id by Phase 10 "
                "retrofit)."
            )
        if not isinstance(parameters, dict):
            raise TypeError(
                f"AnalysisRunHandle.save_table: parameters must be dict, "
                f"got {type(parameters).__name__}."
            )
        # Parameters must be JSON-serializable so MANIFEST.json works.
        # Broad except: a non-serializable object can fail in many ways
        # (TypeError for unsupported types; arbitrary exceptions if
        # __repr__/__str__ misbehave on the default=str path). Any
        # failure here is a user-side input error.
        try:
            params_json = json.dumps(parameters, sort_keys=True, default=str)
        except Exception as exc:  # noqa: BLE001
            raise TypeError(
                f"AnalysisRunHandle.save_table: parameters must be "
                f"JSON-serializable ({type(exc).__name__}: {exc})."
            ) from exc

        # Resolve and sanitize rel_path.
        rel_path_str = os.fspath(rel_path)
        if not rel_path_str:
            raise ValueError(
                "AnalysisRunHandle.save_table: rel_path must be non-empty."
            )
        rel_path_obj = Path(rel_path_str)
        if rel_path_obj.is_absolute():
            raise ValueError(
                f"AnalysisRunHandle.save_table: rel_path {rel_path_str!r} "
                f"must be relative (writes are rooted at "
                f"data/draft_artifacts/<run_id>/)."
            )
        # Reject path escapes (../foo) — the placeholder dir is the boundary.
        if ".." in rel_path_obj.parts:
            raise ValueError(
                f"AnalysisRunHandle.save_table: rel_path {rel_path_str!r} "
                f"must not contain '..' segments."
            )

        # Choose the placeholder root. self._tables_root is data/tables/;
        # placeholders live as siblings under data/draft_artifacts/<run_id>/
        # so they don't pollute canonical table scans.
        if self._tables_root is None:
            raise ProvenanceError(
                "AnalysisRunHandle.save_table requires a tables_root to "
                "be configured on the handle (begin_run resolves this "
                "from the Dataset's data root). Phase 6 in-memory-only "
                "runs cannot save placeholder tables."
            )
        # tables_root is .../data/tables/ — go up one and into draft_artifacts.
        draft_root = self._tables_root.parent / "draft_artifacts" / self.run_id
        abs_path = (draft_root / rel_path_obj).resolve()
        # Final guard: resolve() should keep abs_path under draft_root.resolve().
        try:
            abs_path.relative_to(draft_root.resolve())
        except ValueError as exc:
            raise ValueError(
                f"AnalysisRunHandle.save_table: rel_path {rel_path_str!r} "
                f"resolved outside the draft_artifacts root."
            ) from exc

        abs_path.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(abs_path, index=False)

        # Record in manifest list. If the same rel_path is written twice
        # in one run (legal — caller may iterate parameters), replace the
        # earlier entry rather than accumulating stale records.
        rel_str = str(rel_path_obj)
        self._saved_tables = [
            entry for entry in self._saved_tables
            if entry["rel_path"] != rel_str
        ]
        self._saved_tables.append(
            {
                "rel_path": rel_str,
                "function_id": function_id,
                "parameters": parameters,
                "parameters_json": params_json,
                "created_at": _utcnow_iso(),
            }
        )
        return abs_path

    def save_figure(self, path, fig):
        """**Phase 10 stub (deferred per ADR-007)**.

        SPEC: FUNCTIONS_AND_OBJECTS_SPEC:228.
        """
        raise NotImplementedError(
            "AnalysisRunHandle.save_figure is a Phase 10 deliverable; "
            "Phase 10 is deferred per ADR-007."
        )

    def finish(self, notes: str = "") -> str:
        """Finalize the run and append a row to ``analysis_runs.parquet``.

        SPEC: FUNCTIONS_AND_OBJECTS_SPEC:229. After ``finish``, the handle
        is finalized; further writes raise
        :class:`~argus.errors.ProvenanceError`.

        Parameters
        ----------
        notes
            Optional human-readable note recorded in
            ``analysis_runs.notes``.

        Returns
        -------
        str
            The ``run_id`` of the finalized run.
        """
        if self._finalized:
            raise ProvenanceError(
                f"AnalysisRun {self.run_id!r} has already been finalized."
            )

        input_hash = compute_input_hash(
            source_ids={k: sorted(v) for k, v in self._consumed_ids.items()},
            feature_versions=dict(self._written_feature_versions),
            flag_policy_id=self._flag_policy_id,
            schema_versions={"entity_features": "v0.35"},
        )

        run_row = pd.DataFrame(
            {
                "run_id": [self.run_id],
                "run_name": [self.run_name],
                "code_version": [self._environment.get("git_commit", "") or "unknown"],
                # Phase 6 close-out audit F4 — persist the remaining
                # capture_environment() fields so the dirty flag and
                # package versions survive on disk.
                "code_dirty": [bool(self._environment.get("git_dirty", False))],
                "argus_version": [self._environment.get("argus_version", "") or "unknown"],
                "python_version": [self._environment.get("python_version", "") or "unknown"],
                "created_at": [self._created_at],
                # Nullable string columns MUST be written with the 'string'
                # extension dtype, never plain object. A run row is one
                # partition file; when a nullable column is None (e.g.
                # parent_run_id is always None until chained runs land, and
                # notes/flag_policy_id may be None), plain object serializes as
                # a pyarrow `null`-typed column. Reading the run-partitioned
                # directory then fails to unify `null` vs `string` across
                # partitions ("Unsupported cast from string to null"). Forcing
                # 'string' here keeps multi-partition reads working — the same
                # fix already applied to units/source_run_id in
                # _build_feature_frame (see comment there).
                "created_by": pd.array([self._created_by], dtype="string"),
                "parent_run_id": pd.array([None], dtype="string"),
                "parameters_json": [json.dumps(self._parameters, sort_keys=True, default=str)],
                "input_hash": [input_hash],
                "flag_policy_id": pd.array([self._flag_policy_id], dtype="string"),
                "output_kind": ["feature"],  # Phase 6 only writes features
                "notes": pd.array([notes or None], dtype="string"),
            }
        )
        AnalysisRunsSchema.validate(run_row)
        self._write_partition("analysis_runs", run_row)

        # Phase 6 deliverable per ROADMAP §5 line 284, 287: persist the
        # in-memory registry + default_view_v1 to disk so downstream
        # callers can read the canonical tables. Idempotent — overwrites
        # with the same content if nothing changed.
        #
        # Persistence failures (disk full, permission denied, schema
        # violation) MUST surface to the caller, not be swallowed. The
        # `analysis_runs` row has already been written at this point, so
        # the finalization itself succeeded; persistence errors are
        # reported via warnings.warn so the run still reports as
        # finalized but the user knows something is wrong.
        if self._tables_root is not None:
            import warnings as _warnings

            from .features import persist_registry
            from .flags import default_view_v1, persist_policies

            try:
                persist_registry(self._tables_root)
            except Exception as exc:
                _warnings.warn(
                    f"AnalysisRunHandle.finish: persist_registry failed "
                    f"({type(exc).__name__}: {exc}). Run {self.run_id!r} is "
                    f"finalized but feature_registry.parquet was not "
                    f"updated. Investigate before relying on registry reads.",
                    RuntimeWarning,
                    stacklevel=2,
                )
            try:
                persist_policies(self._tables_root, [default_view_v1()])
            except Exception as exc:
                _warnings.warn(
                    f"AnalysisRunHandle.finish: persist_policies failed "
                    f"({type(exc).__name__}: {exc}). Run {self.run_id!r} is "
                    f"finalized but flag_policies.parquet was not updated.",
                    RuntimeWarning,
                    stacklevel=2,
                )

        # Phase 7 (ROADMAP line 316): if save_table was used, persist the
        # manifest so Phase 10's retrofit has an enumerable list of
        # placeholders to lift into analysis_artifacts.parquet. Written
        # AFTER analysis_runs.parquet so a manifest is only emitted for
        # a run that successfully recorded.
        if self._saved_tables and self._tables_root is not None:
            import warnings as _warnings

            draft_root = (
                self._tables_root.parent / "draft_artifacts" / self.run_id
            )
            try:
                draft_root.mkdir(parents=True, exist_ok=True)
                manifest_path = draft_root / "MANIFEST.json"
                manifest_body = {
                    "run_id": self.run_id,
                    "run_name": self.run_name,
                    "created_at": self._created_at,
                    "finalized_at": _utcnow_iso(),
                    "saved_tables": [
                        # Strip parameters_json — it's an internal mirror.
                        {k: v for k, v in entry.items() if k != "parameters_json"}
                        for entry in self._saved_tables
                    ],
                }
                manifest_path.write_text(
                    json.dumps(manifest_body, sort_keys=True, indent=2, default=str)
                )
            except Exception as exc:
                _warnings.warn(
                    f"AnalysisRunHandle.finish: MANIFEST.json write failed "
                    f"({type(exc).__name__}: {exc}). Run {self.run_id!r} is "
                    f"finalized and entity_features/analysis_runs are on disk, "
                    f"but the placeholder manifest is missing; Phase 10 "
                    f"retrofit will need to scan the directory instead.",
                    RuntimeWarning,
                    stacklevel=2,
                )

        self._finalized = True
        return self.run_id

    # ------------------------------------------------------------------
    # Read-only introspection
    # ------------------------------------------------------------------

    @property
    def is_finalized(self) -> bool:
        return self._finalized

    @property
    def parameters(self) -> dict[str, Any]:
        return dict(self._parameters)

    @property
    def environment(self) -> dict[str, Any]:
        return dict(self._environment)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _build_row(
        self,
        *,
        entity_kind: str,
        entity_id: str,
        feature_name: str,
        feature_version: str,
        value: Any,
        units: Optional[str],
        source_run_id: Optional[str],
        quality_status: str,
    ) -> EntityFeatureRow:
        if isinstance(value, bool):
            return EntityFeatureRow(
                entity_kind=entity_kind,
                entity_id=entity_id,
                feature_name=feature_name,
                feature_version=feature_version,
                value_bool=value,
                units=units,
                source_run_id=source_run_id,
                quality_status=quality_status,
                created_at=self._created_at,
            )
        if isinstance(value, (int, float)) and not pd.isna(value):
            return EntityFeatureRow(
                entity_kind=entity_kind,
                entity_id=entity_id,
                feature_name=feature_name,
                feature_version=feature_version,
                value_num=float(value),
                units=units,
                source_run_id=source_run_id,
                quality_status=quality_status,
                created_at=self._created_at,
            )
        if isinstance(value, str):
            return EntityFeatureRow(
                entity_kind=entity_kind,
                entity_id=entity_id,
                feature_name=feature_name,
                feature_version=feature_version,
                value_text=value,
                units=units,
                source_run_id=source_run_id,
                quality_status=quality_status,
                created_at=self._created_at,
            )
        # NaN / None / pd.NA — flag as failed quality with no value column.
        # The schema requires exactly one value column, so we can't write
        # an all-null row. Raise instead and let the caller decide.
        raise ValueError(
            f"Cannot serialize value {value!r} (type {type(value).__name__}) "
            f"for feature {feature_name!r}. EntityFeatureRow requires "
            "exactly one non-null value column."
        )

    @staticmethod
    def _rows_to_dataframe(rows: list[EntityFeatureRow]) -> pd.DataFrame:
        if not rows:
            # Empty DataFrame with correct columns + dtypes.
            return pd.DataFrame(
                {
                    "entity_kind": pd.Series([], dtype="object"),
                    "entity_id": pd.Series([], dtype="object"),
                    "feature_name": pd.Series([], dtype="object"),
                    "feature_version": pd.Series([], dtype="object"),
                    "value_num": pd.array([], dtype="Float64"),
                    "value_text": pd.array([], dtype="string"),
                    "value_bool": pd.array([], dtype="boolean"),
                    "units": pd.Series([], dtype="object"),
                    "source_run_id": pd.Series([], dtype="object"),
                    "quality_status": pd.Series([], dtype="object"),
                    "created_at": pd.Series([], dtype="object"),
                }
            )
        return pd.DataFrame(
            {
                "entity_kind": [r.entity_kind for r in rows],
                "entity_id": [r.entity_id for r in rows],
                "feature_name": [r.feature_name for r in rows],
                "feature_version": [r.feature_version for r in rows],
                "value_num": pd.array(
                    [r.value_num for r in rows], dtype="Float64"
                ),
                "value_text": pd.array(
                    [r.value_text for r in rows], dtype="string"
                ),
                "value_bool": pd.array(
                    [r.value_bool for r in rows], dtype="boolean"
                ),
                # units and source_run_id MUST be 'string' dtype rather than
                # plain object: when one partition has all-None values
                # (e.g. derived features with no source_run_id) and another
                # has filled values (e.g. model features), pyarrow's dataset
                # reader infers `null` vs `string` types and can't unify them
                # on read. Forcing the string dtype here keeps multi-partition
                # reads working under EntityFeaturesSchema lines 852-853
                # (Series[str], nullable=True).
                "units": pd.array([r.units for r in rows], dtype="string"),
                "source_run_id": pd.array(
                    [r.source_run_id for r in rows], dtype="string"
                ),
                "quality_status": [r.quality_status for r in rows],
                "created_at": [r.created_at for r in rows],
            }
        )

    def _write_partition(self, table: str, df: pd.DataFrame) -> None:
        """Write *df* as a fresh ``run_id``-partitioned parquet file.

        Path layout: ``<tables_root>/<table>/run_id=<run_id>/part-NNN.parquet``,
        where ``NNN`` auto-increments based on existing files in the
        partition directory. Multiple ``write_features`` calls within
        the same run (e.g. baking five session-grain metrics in one
        AnalysisRun) each get a distinct part file rather than
        clobbering ``part-000.parquet``.

        Layout matches argus-migration.md hard rule #7
        ("Append-only, partitioned writes ... write to a fresh
        partition_kind=run_id/part-NNN.parquet file"). The single-file
        ``part-000.parquet`` shape predating this method was a Phase-6
        degenerate case — only ``compute_win_stay`` /
        ``compute_lose_switch`` shipped, each baked in its own run.
        Phase 7's session-metric bundle (2026-05-21) was the first
        flagship caller writing multiple features per run.

        Skipped when ``tables_root`` is ``None`` (in-memory mode used by
        tests that only care about the schema/validation path).

        Phase-6 close-out audit Blocker 2: the partition-key column
        (``run_id``) is dropped from the parquet body before write — it
        lives in the directory name. Hive-partition discovery on read
        reconstructs the column from the path. Keeping the column in
        both places produced a pyarrow type-merge conflict
        (``string vs dictionary<values=string, ...>``) when the table
        was read as a dataset.
        """
        if self._tables_root is None:
            return
        partition_dir = self._tables_root / table / f"run_id={self.run_id}"
        partition_dir.mkdir(parents=True, exist_ok=True)
        if "run_id" in df.columns:
            df = df.drop(columns=["run_id"])
        next_idx = len(list(partition_dir.glob("part-*.parquet")))
        df.to_parquet(
            partition_dir / f"part-{next_idx:03d}.parquet", index=False
        )


def read_draft_artifact(
    data_root: "str | os.PathLike[str]",
    run_id: str,
    rel_path: "str | os.PathLike[str]",
) -> pd.DataFrame:
    """Read a non-scalar draft artifact written via :meth:`AnalysisRunHandle.save_table`.

    Stop-gap reader for the Phase-7 ``save_table`` mechanism. The full
    artifact API (``artifact()`` / ``artifacts()`` / ``lineage()``,
    FUNCTIONS_AND_OBJECTS_SPEC §1026-1028, backed by
    ``analysis_artifacts.parquet``) is **Phase 10**, deferred per ADR-007.
    This reader resolves the existing on-disk layout
    ``<data_root>/draft_artifacts/<run_id>/<rel_path>``, validating that
    *run_id* is a recorded run and that *rel_path* is one of its saved
    tables, then reads the parquet.

    # SPEC: stop-gap for AnalysisRunHandle.save_table (runs.py); the full
    #       artifact API = Phase 10 / ADR-007. Tracked in ADR-040.

    Parameters
    ----------
    data_root
        The ARGUS data root (the directory holding ``tables/`` and
        ``draft_artifacts/``). :meth:`Dataset.read_draft_artifact` passes
        its own resolved root.
    run_id
        The ``analysis_runs.run_id`` whose artifact is read.
    rel_path
        The relative path under ``draft_artifacts/<run_id>/`` exactly as
        passed to ``save_table`` (e.g. ``"iti_binned.parquet"``). Must be
        relative and must not escape via ``..`` (mirrors the writer).

    Returns
    -------
    pd.DataFrame
        The artifact, read with :func:`pandas.read_parquet`.

    Raises
    ------
    ValueError
        If *rel_path* is empty, absolute, or contains ``..`` segments
        (mirrors ``save_table``'s sanitization).
    ProvenanceError
        If *run_id* is not present in ``analysis_runs.parquet`` — a draft
        artifact must correspond to a recorded AnalysisRun.
    FileNotFoundError
        If the run wrote no ``MANIFEST.json``, if *rel_path* is not listed
        in that manifest's ``saved_tables``, or if the parquet file is
        absent on disk.
    """
    root = Path(data_root)

    # --- sanitize rel_path (mirror AnalysisRunHandle.save_table) ---
    rel_path_str = os.fspath(rel_path)
    if not rel_path_str:
        raise ValueError("read_draft_artifact: rel_path must be non-empty.")
    rel_path_obj = Path(rel_path_str)
    if rel_path_obj.is_absolute():
        raise ValueError(
            f"read_draft_artifact: rel_path {rel_path_str!r} must be "
            f"relative (rooted at draft_artifacts/<run_id>/)."
        )
    if ".." in rel_path_obj.parts:
        raise ValueError(
            f"read_draft_artifact: rel_path {rel_path_str!r} must not "
            f"contain '..' segments."
        )
    rel_str = str(rel_path_obj)

    # --- validate run_id is a recorded run (provenance contract) ---
    from .tables import read_table

    try:
        runs = read_table(root, "analysis_runs")
    except FileNotFoundError:
        runs = None
    if (
        runs is None
        or "run_id" not in getattr(runs, "columns", [])
        or run_id not in set(runs["run_id"].astype(str))
    ):
        raise ProvenanceError(
            f"read_draft_artifact: run_id {run_id!r} is not present in "
            f"analysis_runs.parquet. A draft artifact must correspond to "
            f"a recorded AnalysisRun."
        )

    draft_root = root / "draft_artifacts" / run_id

    # --- validate rel_path is a recorded saved_table (MANIFEST.json) ---
    manifest_path = draft_root / "MANIFEST.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(
            f"read_draft_artifact: run {run_id!r} has no MANIFEST.json "
            f"(it saved no draft tables)."
        )
    manifest = json.loads(manifest_path.read_text())
    saved = {entry["rel_path"] for entry in manifest.get("saved_tables", [])}
    if rel_str not in saved:
        raise FileNotFoundError(
            f"read_draft_artifact: {rel_str!r} is not a saved table of run "
            f"{run_id!r}. Recorded tables: {sorted(saved)}."
        )

    # --- final path guard (defence in depth) + read ---
    abs_path = (draft_root / rel_path_obj).resolve()
    try:
        abs_path.relative_to(draft_root.resolve())
    except ValueError as exc:
        raise ValueError(
            f"read_draft_artifact: rel_path {rel_str!r} resolved outside "
            f"the draft_artifacts root."
        ) from exc
    if not abs_path.is_file():
        raise FileNotFoundError(
            f"read_draft_artifact: {rel_str!r} is listed in the manifest "
            f"but the parquet file is missing at {abs_path}."
        )
    return pd.read_parquet(abs_path)
