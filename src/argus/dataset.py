"""``Dataset`` — the single user-facing entry point to a ARGUS project.

Phase 1 implements only ``Dataset(root)`` + ``Dataset.table(name)``.
Phase 4 Pass 2 adds ``Dataset.view(name, assert_fresh=True)`` and
``Dataset.assert_fresh(view_name)`` per
``docs/dev/ARGUS_Design_v0.35_MD/FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` lines 116-117.
Selection, relate, aggregate, snippets, and runs land in later
phases — see ``docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md`` §5 for the per-phase rollout.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import TYPE_CHECKING, Iterable, Optional, Union

import pandas as pd

from .config import resolve_data_root
from .errors import StaleViewError
from .schemas import get_schema
from .tables import read_table

if TYPE_CHECKING:
    from .grids import GridSpec
    from .selection import Selection

__all__ = ["Dataset"]


# Canonical kind → source-table name (or special token). Trial selections
# resolve through the materialised trials view; every other kind resolves
# through a canonical Parquet table.  Mirrors
# ``argus.selection._KIND_ID_COLUMN`` (the Selection side already promises
# all 6 kinds work).
_KIND_SOURCE: dict[str, str] = {
    "trial": "__view:trials__",
    "event": "events",
    "interval": "intervals",
    "block": "intervals",  # filtered to interval_type == 'block'
    "session": "sessions",
    "animal": "animals",
}

_KIND_ID_COLUMN: dict[str, str] = {
    "trial": "trial_id",
    "event": "event_id",
    "interval": "interval_id",
    "block": "interval_id",
    "session": "session_id",
    "animal": "animal_id",
}

# Entity_relations stores all interval-typed entities under
# kind='interval'.  Map user-facing kinds to the stored kind for lookups.
_RELATIONS_KIND_NORMALIZED: dict[str, str] = {
    "trial": "interval",
    "block": "interval",
}


def _normalize_kind_for_relations(kind: str) -> str:
    return _RELATIONS_KIND_NORMALIZED.get(kind, kind)


# Cardinality vocabulary (SPEC line 130 + RelationCardinalityError docstring
# in src/argus/errors.py).
_CARDINALITY_VOCAB: set[str] = {
    "many",
    "zero_or_one",
    "one_or_more",
    "exactly_one",
}

# Relation kinds supported in this step (SPEC §"Relation operations"
# lines 309-318 enumerates 8 kinds; this step ships 3).
_SUPPORTED_RELATIONS: set[str] = {
    "child_of", "parent_of", "within", "nearest_preceding",
}


# Per-kind time-anchor columns used by `nearest_preceding`.
# Source anchor: the time at which we search "preceding".
# Target endpoint: the latest time at which a target qualifies as "preceding".
_NEAREST_SOURCE_ANCHOR: dict[str, str] = {
    "trial": "start_time_s",
    "block": "start_time_s",
    "interval": "start_time_s",
    "event": "time_s",
}
_NEAREST_TARGET_ENDPOINT: dict[str, str] = {
    "trial": "end_time_s",
    "block": "end_time_s",
    "interval": "end_time_s",
    "event": "time_s",
}

_DEFERRED_RELATIONS: dict[str, str] = {
    "nearest_following": (
        "Dataset.relate(relation='nearest_following') deferred. Trigger: "
        "first concrete caller arrives. See docs/dev/ARGUS_v0.35_DEFERRED.md."
    ),
    "contains": (
        "Dataset.relate(relation='contains') deferred — the inverse "
        "'within' is implemented in this step and covers the same data. "
        "Lift when a caller needs the forward direction."
    ),
    "overlaps": (
        "Dataset.relate(relation='overlaps') deferred. Trigger: "
        "session-state / interval-overlap analyses (Horizon 2)."
    ),
    "paired_with": (
        "Dataset.relate(relation='paired_with') deferred. Trigger: "
        "first caller arrives. See docs/dev/ARGUS_v0.35_DEFERRED.md."
    ),
}


class Dataset:
    """Open a ARGUS dataset rooted at *root*.

    A "dataset root" is the directory whose ``tables/`` subdirectory
    holds the canonical Parquet tables (``animals.parquet``,
    ``sessions.parquet``, ...). For the standard project layout, that
    is ``<repo>/data``.

    Parameters
    ----------
    root
        Path to the dataset root. Resolved to an absolute path on
        construction. Must point to an existing directory.

    Raises
    ------
    FileNotFoundError
        If *root* does not exist or is not a directory.
    """

    def __init__(self, root: Optional[Union[str, Path]] = None) -> None:
        # ADR-042: an explicit root wins; otherwise resolve via ARGUS_DATA_ROOT
        # (the cloud-compat knob), falling back to <cwd>/data. The spec opener
        # is ``Dataset(root)`` — env/default resolution is additive.
        if root is None:
            root = resolve_data_root()
        resolved = Path(root).expanduser().resolve()
        if not resolved.is_dir():
            raise FileNotFoundError(
                f"Dataset root does not exist or is not a directory: {resolved}"
            )
        self._root: Path = resolved

    @property
    def root(self) -> Path:
        """Absolute path to the dataset root."""
        return self._root

    @property
    def tables_dir(self) -> Path:
        """Absolute path to the ``tables/`` subdirectory."""
        return self._root / "tables"

    def table(
        self,
        selection_or_kind,
        ids=None,
        columns: Optional[Iterable[str]] = None,
    ) -> pd.DataFrame:
        """Read rows from a canonical source by Selection, kind, or table name.

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` line 118:
        ``table(selection_or_kind, ids=None, columns=None) -> pd.DataFrame``.

        Dispatch:

        - **Selection input** — delegate to :meth:`Selection.table`
          (returns rows in *selection order*). ``ids`` must be ``None``;
          the selection already carries the IDs.
        - **Kind string** — one of ``'trial'``, ``'event'``,
          ``'interval'``, ``'block'``, ``'session'``, ``'animal'``.
          Resolves to the canonical source (trials view for ``'trial'``,
          intervals filtered to ``interval_type='block'`` for
          ``'block'``, the matching canonical parquet table otherwise),
          then optionally filters to rows whose ID column ∈ *ids* and
          projects *columns*.
        - **Canonical table name** — any other string that names a file
          under ``tables/<name>.parquet`` (e.g. ``'entity_relations'``,
          ``'view_manifest'``, ``'tasks'``). Reads via
          :func:`argus.tables.read_table`. ``ids`` must be ``None``
          (no canonical ID column to filter on generically); *columns*
          is honored as a projection.

        This transitional shape preserves the Phase-1 callers that pass
        raw canonical-table names. Internal callers that should migrate
        to the kind path will move during Phase 7 alongside
        ``Dataset.features``.

        Parameters
        ----------
        selection_or_kind
            Selection, kind string, or canonical table name.
        ids
            Optional iterable of entity IDs (kind input only).
        columns
            Optional column projection applied to the returned DataFrame.

        Raises
        ------
        ValueError
            If ``ids`` is passed for a Selection or a canonical-table-name
            input, or if no input form matches.
        FileNotFoundError
            If a canonical-table-name input points at a missing file.
        """
        from .selection import Selection as _Selection

        # Selection branch
        if isinstance(selection_or_kind, _Selection):
            if ids is not None:
                raise ValueError(
                    "Dataset.table(selection, ids=...): pass ids only with a "
                    "kind string. A Selection already carries its IDs."
                )
            return selection_or_kind.table(columns)

        if not isinstance(selection_or_kind, str):
            raise ValueError(
                f"Dataset.table(selection_or_kind={type(selection_or_kind).__name__}): "
                f"expected a Selection, a kind string, or a canonical table name."
            )

        name = selection_or_kind

        # Kind-string branch
        if name in _KIND_SOURCE:
            rows = self._resolve_kind_rows(name)
            if ids is not None:
                id_col = _KIND_ID_COLUMN[name]
                ids_arr = list(ids)
                rows = rows.loc[rows[id_col].isin(ids_arr)]
            if columns is not None:
                rows = rows.loc[:, list(columns)]
            return rows.reset_index(drop=True)

        # Canonical-table-name branch (e.g. 'entity_relations', 'view_manifest')
        if ids is not None:
            raise ValueError(
                f"Dataset.table({name!r}, ids=...): ids is supported only for "
                f"kind strings ({sorted(_KIND_SOURCE)}). For canonical-table "
                f"names use a kind string or read the parquet via a Selection."
            )
        df = read_table(self._root, name)
        if columns is not None:
            df = df.loc[:, list(columns)]
        return df

    @property
    def views_dir(self) -> Path:
        """Absolute path to the ``views/`` subdirectory (materialized views)."""
        return self._root / "views"

    def view(
        self,
        name: str,
        *,
        assert_fresh: bool = True,
        flag_policy: str | None = "default_view_v1",
    ) -> pd.DataFrame:
        """Read a materialized view from ``data/views/<name>.parquet``.

        Implements ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` line 116:
        ``view(name, *, assert_fresh=True) -> pd.DataFrame``, extended per
        ADR-018(C) with a first-class ``flag_policy`` parameter.

        Parameters
        ----------
        name
            View name (e.g. ``"trials"``).
        assert_fresh
            When ``True`` (default), runs :meth:`assert_fresh` first and
            raises :class:`argus.errors.StaleViewError` if any source table
            has changed since the view was built. Pass ``False`` only when
            knowingly reading a stale view.
        flag_policy
            Name of a flag-resolution policy. The materialised view file is
            policy-agnostic (per ADR-018(C)); filtering happens at read
            time by dispatching each active flag's ``flag_type`` through
            :class:`~argus.flags.FlagPolicy` rules:

            - ``"default_view_v1"`` (default, DATA_ARCHITECTURE:598-604) —
              ``exclude``/``artifact`` drop, ``provisional_annotation``
              drops for inferential reads, ``low_quality`` and
              ``manual_review_required`` warn (kept). Resolved by
              :func:`~argus.flags.apply_flag_policy` against
              ``entity_flags.parquet``; rows whose own ``trial_id`` or
              whose ``session_id`` carries any drop-action flag are
              filtered out.
            - ``None`` — return the raw materialised view, all rows
              regardless of flags. Useful for diagnostics and parity
              audits against an unfiltered legacy path.

            Unknown policy names raise ``ValueError``.
        """
        if assert_fresh:
            self.assert_fresh(name)
        path = self._root / "views" / f"{name}.parquet"
        if not path.is_file():
            raise FileNotFoundError(
                f"View {name!r} not found at {path}. The canonical layer "
                f"has not been built yet — run `python scripts/build_dataset.py` "
                f"first (it rebuilds data/tables/ + data/views/ from raw)."
            )
        df = pd.read_parquet(path)
        schema = get_schema(name)
        if schema is not None:
            schema.validate(df, lazy=True)

        if flag_policy is None:
            return df
        if flag_policy == "default_view_v1":
            return self._apply_default_view_v1(df)
        raise ValueError(
            f"Unknown flag_policy {flag_policy!r}. Known policies: "
            f"'default_view_v1', None."
        )

    def _apply_default_view_v1(self, df: pd.DataFrame) -> pd.DataFrame:
        """Resolve ``default_view_v1`` against ``entity_flags.parquet``.

        Reads active flag rows, classifies each ``flag_type`` by the
        policy's action map (DATA_ARCHITECTURE:598-604), and drops view
        rows whose ``trial_id`` (interval-level flag) or whose
        ``session_id`` (session-level flag transitively) carries any
        drop-action flag. ``low_quality`` and ``manual_review_required``
        flags warn (do not drop) per spec — they are kept.
        """
        if "trial_id" not in df.columns:
            return df  # non-trial view: policy is a no-op
        flags_path = self._root / "tables" / "entity_flags.parquet"
        if not flags_path.is_file():
            return df
        flags = pd.read_parquet(flags_path)
        if flags.empty:
            return df
        from .flags import DROP, DROP_FOR_INFERENTIAL, default_view_v1
        rules = default_view_v1().rules
        # inferential=True view: drop_for_inferential resolves to drop.
        drop_types = {
            ft for ft, action in rules.items()
            if action in (DROP, DROP_FOR_INFERENTIAL)
        }
        active = flags[flags["active"].astype(bool)]
        active = active[active["flag_type"].isin(drop_types)]
        drop_trial_ids = set(
            active.loc[active["entity_kind"] == "interval", "entity_id"]
            .astype(str)
        )
        drop_session_ids = set(
            active.loc[active["entity_kind"] == "session", "entity_id"]
            .astype(str)
        )
        drop_animal_ids = set(
            active.loc[active["entity_kind"] == "animal", "entity_id"]
            .astype(str)
        )
        if not drop_trial_ids and not drop_session_ids and not drop_animal_ids:
            return df
        keep = ~df["trial_id"].astype(str).isin(drop_trial_ids)
        if drop_session_ids and "session_id" in df.columns:
            keep &= ~df["session_id"].astype(str).isin(drop_session_ids)
        # Animal-level exclusions resolve transitively to all of that animal's
        # trials (a whole-animal QC drop, e.g. "misplaced fiber, exclude P3320").
        # Without this branch an animal-kind exclude flag was recorded in
        # entity_flags but silently never applied to the view.
        if drop_animal_ids and "animal_id" in df.columns:
            keep &= ~df["animal_id"].astype(str).isin(drop_animal_ids)
        survivors = df.loc[keep].reset_index(drop=True)
        return self._recompute_iti_post_policy(survivors)

    def _recompute_iti_post_policy(self, df: pd.DataFrame) -> pd.DataFrame:
        """Recompute ``iti_s`` + ``log_iti_s`` on the post-policy survivors.

        Q-iti-2 ruling (Aaron 2026-05-22): when a flag policy drops a
        trial, the *next surviving* trial's ITI should reference the
        previous SURVIVING trial's ``reinforcement_time_s`` — not the
        flagged-and-dropped trial's reinforcement. This mirrors the
        Matlab pipeline's side-effect behaviour where dropped trials
        never participated in ITI computation. See
        ``docs/dev/migration_horizon1/ARGUS_v0.35_PROGRESS.md`` journal entry 2026-05-22 (round 4).

        The canonical on-disk view (``data/views/trials.parquet``)
        keeps the all-trials-anchored ``iti_s`` per ADR-018's
        "canonical rows immutable" principle. The policy-aware
        projection happens here at read time. ``flag_policy=None``
        skips this hook and returns the canonical iti.

        No-op when ``reinforcement_time_s`` or ``nose_poke_time_s`` is
        missing (non-trial views, or trials views built before ADR-032).
        """
        required = {"reinforcement_time_s", "nose_poke_time_s",
                    "session_id", "trial_number_in_session"}
        if not required.issubset(df.columns):
            return df
        # Local import to avoid module cycles (views.trials → dataset is OK
        # because views.trials imports Dataset only under TYPE_CHECKING).
        from .views.trials import _compute_iti_from_reinforcement
        return _compute_iti_from_reinforcement(df)

    def assert_fresh(self, view_name: str) -> None:
        """Raise :class:`argus.errors.StaleViewError` if any source table
        for *view_name* has changed since the latest view build.

        Implements ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` line 117:
        ``assert_fresh(view_name) -> None``.

        Looks up the latest row in ``data/tables/view_manifest.parquet``
        for *view_name*, parses ``source_table_hashes_json``, and
        recomputes each entry's hash against the current on-disk file.
        Any mismatch triggers :class:`StaleViewError`.

        Raises
        ------
        FileNotFoundError
            If ``view_manifest.parquet`` is absent or has no rows for
            *view_name* (no build recorded → conceptually "no view exists
            to assert stale on"; caller usually wants to invoke the
            builder).
        StaleViewError
            If any source-table hash differs from the recorded value.
        """
        manifest_path = self._root / "tables" / "view_manifest.parquet"
        if not manifest_path.is_file():
            raise FileNotFoundError(
                f"view_manifest.parquet not found at {manifest_path}; "
                f"no view {view_name!r} has been built yet — run "
                f"`python scripts/build_dataset.py` first."
            )

        manifest = pd.read_parquet(manifest_path)
        rows = manifest.loc[manifest["view_name"] == view_name]
        if rows.empty:
            raise FileNotFoundError(
                f"view_manifest has no rows for view_name={view_name!r}; "
                f"build it first with `python scripts/build_dataset.py`."
            )

        # "Latest" = last appended row for this view. The manifest is
        # append-only so this is the build the persisted parquet reflects.
        latest = rows.iloc[-1]
        recorded = json.loads(latest["source_table_hashes_json"])

        stale: list[tuple[str, str, str]] = []
        for table_name, recorded_hash in recorded.items():
            if table_name.startswith("__"):
                # Synthetic entries (e.g. __task_schema_input__) cannot be
                # verified at query time — the task_schema argument is
                # not persisted. Skip; staleness here is reported only
                # when the view is rebuilt with a different argument.
                continue
            path = self._root / "tables" / f"{table_name}.parquet"
            if not path.is_file():
                stale.append((table_name, recorded_hash, "<missing>"))
                continue
            current_hash = _sha256_file(path)
            if current_hash != recorded_hash:
                stale.append((table_name, recorded_hash, current_hash))

        # Phase 6 / ANALYSIS_OPERATIONS:593 — feature-version freshness.
        # The trials view bakes in every registered observed/derived
        # feature that has rows in entity_features. Two staleness modes:
        #   (a) recorded feature_versions disagree with current latest
        #       versions (a feature got bumped) — easy case.
        #   (b) features exist now that weren't recorded at build time —
        #       e.g. the view was built before compute_win_stay ran. The
        #       view file is missing the new column entirely; this is
        #       silent staleness if (a) is the only check.
        recorded_fv_raw = latest.get("feature_versions_json")
        recorded_fv: dict[str, str] = {}
        if recorded_fv_raw is not None and not pd.isna(recorded_fv_raw):
            recorded_fv = json.loads(recorded_fv_raw)

        bakeable = self._bakeable_feature_versions() if view_name == "trials" else {}

        # Mode (a): recorded features that drifted.
        for fname, recorded_v in recorded_fv.items():
            current_v = bakeable.get(fname, "<missing>")
            if str(current_v) != str(recorded_v):
                stale.append(
                    (f"feature:{fname}", str(recorded_v), str(current_v))
                )
        # Mode (b): features now bakeable that weren't in the recorded map.
        for fname, current_v in bakeable.items():
            if fname not in recorded_fv:
                stale.append(
                    (f"feature:{fname}", "<not-baked>", str(current_v))
                )

        if stale:
            detail = "\n".join(
                f"  {t}: recorded={r[:12]}… current={c[:12]}…"
                for t, r, c in stale
            )
            raise StaleViewError(
                f"View {view_name!r} (build_id={latest['view_build_id']!r}) "
                f"is stale: {len(stale)} source(s) changed since "
                f"build:\n{detail}\nCall ds.rebuild_view({view_name!r}) to refresh."
            )

    def _bakeable_feature_versions(self) -> dict[str, str]:
        """Return ``{feature_name: latest_version}`` for features the trials
        view *would* bake in on a rebuild — i.e., registered observed /
        derived features that currently have rows in entity_features for
        ``entity_kind='interval'``. Used by :meth:`assert_fresh` to
        detect "features written after the view was built" staleness.
        """
        from .features import (
            get_feature,
            is_registered,
            list_features,
            load_registry,
        )

        load_registry(self.tables_dir)
        registered = [
            n for n in list_features()
            if is_registered(n)
            and get_feature(n).feature_class in ("observed", "derived")
        ]
        if not registered:
            return {}
        ef_root = self.tables_dir / "entity_features"
        if not ef_root.exists():
            return {}
        partitions = sorted(ef_root.glob("run_id=*/part-*.parquet"))
        if not partitions:
            return {}
        rows = pd.concat(
            [pd.read_parquet(p) for p in partitions], ignore_index=True
        )
        rows = rows[
            rows["feature_name"].isin(registered)
            & rows["entity_kind"].eq("interval")
        ]
        if rows.empty:
            return {}
        latest = (
            rows.sort_values("created_at", kind="stable")
            .drop_duplicates(subset=["feature_name"], keep="last")
            [["feature_name", "feature_version"]]
        )
        return {str(n): str(v) for n, v in latest.itertuples(index=False, name=None)}

    def _current_feature_versions(self, feature_names) -> dict[str, str]:
        """Return ``{feature_name: latest_version}`` from entity_features partitions.

        Used by :meth:`assert_fresh` to detect feature staleness. Missing
        features get the sentinel ``'<missing>'`` so the comparison
        correctly flags "feature was in the build but the partition is
        gone now."
        """
        ef_root = self.tables_dir / "entity_features"
        if not ef_root.exists():
            return {n: "<missing>" for n in feature_names}
        partitions = sorted(ef_root.glob("run_id=*/part-*.parquet"))
        if not partitions:
            return {n: "<missing>" for n in feature_names}
        rows = pd.concat(
            [pd.read_parquet(p) for p in partitions], ignore_index=True
        )
        rows = rows[rows["feature_name"].isin(list(feature_names))]
        if rows.empty:
            return {n: "<missing>" for n in feature_names}
        # Latest version per feature by created_at.
        latest = (
            rows.sort_values("created_at", kind="stable")
            .drop_duplicates(subset=["feature_name"], keep="last")
            [["feature_name", "feature_version"]]
        )
        out = {n: "<missing>" for n in feature_names}
        for fname, fver in latest.itertuples(index=False, name=None):
            out[str(fname)] = str(fver)
        return out

    def rebuild_view(self, view_name: str, *, run=None) -> str:
        """Rebuild a materialized view from current canonical tables.

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` line 1075 —
        ``rebuild_view(ds, view_name, run)``. Phase 6 deliverable per
        DATA_ARCHITECTURE:731 step 4 ("joining scalar trial features"):
        the rebuild folds the latest registered features into the
        ``data/views/<view_name>.parquet`` file and appends a fresh row
        to ``view_manifest.parquet`` with ``feature_versions_json``
        populated.

        Parameters
        ----------
        view_name
            Currently only ``'trials'`` is supported. Other views
            (events, intervals, units) get builders in later phases.
        run
            Optional :class:`~argus.runs.AnalysisRunHandle` whose
            ``run_id`` is recorded as part of the rebuild's provenance.
            Phase 6 does not require it; passing it lets callers track
            which run triggered the rebuild.

        Returns
        -------
        str
            The newly-recorded ``view_build_id``.
        """
        if view_name != "trials":
            raise NotImplementedError(
                f"rebuild_view({view_name!r}): only 'trials' is supported in "
                f"Phase 6. Other views (events, intervals, units) get "
                f"builders in later phases per "
                f"FUNCTIONS_AND_OBJECTS_SPEC:1072-1074."
            )

        from .views.trials import build_trials_view

        # Use the same task_schema set the original build used. The
        # canonical source is task_schemas.parquet — pass all rows so the
        # builder picks the ones relevant to each session/trial.
        task_schema = self.table("task_schemas")
        build_trials_view(self, task_schema, run=run)

        # Return the latest view_build_id (the one just written).
        manifest = pd.read_parquet(self._root / "tables" / "view_manifest.parquet")
        latest = manifest.loc[manifest["view_name"] == view_name].iloc[-1]
        return str(latest["view_build_id"])

    # ---- Selection construction (SPEC lines 119-124) ----

    def select(
        self,
        kind: str,
        where: Optional[str] = None,
        *,
        view: Optional[str] = None,
        subset: Optional["Selection"] = None,
        order_by: Union[str, Iterable[str], None] = None,
        label: Optional[str] = None,
        flag_policy: str = "default_view_v1",
    ) -> "Selection":
        """Construct a :class:`~argus.selection.Selection` over canonical IDs.

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §"Dataset" line 119.

        Parameters
        ----------
        kind
            One of ``'trial'``, ``'event'``, ``'interval'``, ``'block'``,
            ``'session'``, ``'animal'``. Unknown kinds raise
            :class:`ValueError`.
        where
            Optional pandas-query string applied to the source DataFrame
            before IDs are extracted. The query language is
            ``pandas.DataFrame.query`` (e.g.
            ``"task_id == 'choice_task' and reward_delivered == True"``).
        view
            Override the source view for ``kind='trial'`` (defaults to
            ``'trials'``). Raises :class:`ValueError` for non-trial kinds
            (no materialised view exists for events/intervals today; this
            method gains a branch when one is added).
        subset
            Reserved per SPEC line 119. Not implemented in this step:
            passing a non-``None`` value raises :class:`NotImplementedError`
            until a flagship caller arrives.
        order_by
            Column name or iterable of column names. When supplied,
            stable-sorts the source rows and returns
            ``Selection(is_ordered=True, order_by=(...))``. When ``None``,
            returns the source-table natural order with
            ``is_ordered=False``.
        label
            Human-readable label for the resulting Selection.
        flag_policy
            Forwarded to the trials view (``kind='trial'`` only) and
            stored on the resulting Selection. Non-trial kinds ignore this
            parameter at source-resolution time but still record it on
            the Selection for downstream operations.
        """
        from .selection import Selection as _Selection

        if kind not in _KIND_SOURCE:
            known = sorted(_KIND_SOURCE)
            raise ValueError(
                f"Dataset.select(kind={kind!r}): unknown kind. "
                f"Known kinds: {known}."
            )

        if subset is not None:
            raise NotImplementedError(
                "Dataset.select(subset=...) lands when first caller "
                "needs it. See FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md "
                "line 119 and docs/dev/ARGUS_v0.35_DEFERRED.md."
            )

        # Source resolution
        if kind == "trial":
            view_name = view if view is not None else "trials"
            # SPEC §"Required validation checks" item 5: view freshness for
            # view-backed selections. Public Selection construction asserts
            # freshness; internal re-reads via _resolve_kind_rows /
            # _resolve_source skip the check (the same dataset cannot grow
            # stale mid-call).
            source = self.view(
                view_name, assert_fresh=True, flag_policy=flag_policy
            )
        else:
            if view is not None:
                raise ValueError(
                    f"Dataset.select(kind={kind!r}, view={view!r}): "
                    f"the view= override only applies to kind='trial' "
                    f"today (no materialised view exists for "
                    f"{kind!r} entities)."
                )
            table_name = _KIND_SOURCE[kind]
            source = self.table(table_name)
            if kind == "block":
                source = source.loc[
                    source["interval_type"] == "block"
                ].reset_index(drop=True)

        if where is not None:
            source = source.query(where).reset_index(drop=True)

        order_tuple: Optional[tuple] = None
        is_ordered = False
        if order_by is not None:
            order_tuple = (
                (order_by,)
                if isinstance(order_by, str)
                else tuple(order_by)
            )
            source = source.sort_values(
                list(order_tuple), kind="stable"
            ).reset_index(drop=True)
            is_ordered = True

        id_col = _KIND_ID_COLUMN[kind]
        ids = source[id_col].to_numpy()

        return _Selection(
            kind=kind,
            ids=ids,
            label=label or "",
            order_by=order_tuple,
            is_ordered=is_ordered,
            flag_policy=flag_policy,
            provenance={},
            _dataset=self,
        )

    def selection_from_ids(
        self,
        kind: str,
        ids,
        *,
        label: Optional[str] = None,
        order_by: Union[str, Iterable[str], None] = None,
        flag_policy: str = "default_view_v1",
    ) -> "Selection":
        """Construct a :class:`~argus.selection.Selection` from an explicit ID array.

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §"Dataset" line 121.

        This is the public form of constructing a Selection over a
        pre-computed ID set — used when the IDs come from an
        ``entity_features`` lookup, a math-layer enrichment, or a
        downstream filter that cannot be expressed as a single
        ``pandas.query`` string.

        Unknown kinds raise :class:`ValueError`. The Selection's
        ``is_ordered`` is ``True`` iff ``order_by`` is supplied; in that
        case the *caller* is responsible for the IDs being in
        ``order_by`` order — this method does not re-sort against the
        source table (that's :meth:`select` with ``order_by``).
        """
        from .selection import Selection as _Selection
        import numpy as _np

        if kind not in _KIND_SOURCE:
            known = sorted(_KIND_SOURCE)
            raise ValueError(
                f"Dataset.selection_from_ids(kind={kind!r}): unknown kind. "
                f"Known kinds: {known}."
            )

        order_tuple: Optional[tuple] = None
        if order_by is not None:
            order_tuple = (
                (order_by,)
                if isinstance(order_by, str)
                else tuple(order_by)
            )

        return _Selection(
            kind=kind,
            ids=_np.asarray(ids),
            label=label or "",
            order_by=order_tuple,
            is_ordered=order_by is not None,
            flag_policy=flag_policy,
            provenance={},
            _dataset=self,
        )

    def trials(
        self,
        task: Optional[str] = None,
        where: Optional[str] = None,
        order_by: Union[str, Iterable[str], None] = None,
        flag_policy: str = "default_view_v1",
    ) -> "Selection":
        """Convenience constructor for a trial :class:`~argus.selection.Selection`.

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §"Dataset" line 123.

        Equivalent to :meth:`select` with ``kind='trial'``. When *task* is
        supplied, an additional ``task_id == "<task>"`` predicate is
        AND-joined onto *where*; the trials view carries a ``task_id``
        column today.
        """
        composed_where = _compose_task_filter(where, task)
        return self.select(
            "trial",
            where=composed_where,
            order_by=order_by,
            flag_policy=flag_policy,
        )

    def events(
        self,
        event_type: Optional[str] = None,
        label: Optional[str] = None,
        where: Optional[str] = None,
        order_by: Union[str, Iterable[str], None] = None,
        flag_policy: str = "default_view_v1",
    ) -> "Selection":
        """Convenience constructor for an event :class:`~argus.selection.Selection`.

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §"Dataset" line 127.

        When *event_type* is supplied, an ``event_type == "<type>"``
        predicate is AND-joined onto *where*.
        """
        composed_where = _compose_equality_filter(where, "event_type", event_type)
        return self.select(
            "event",
            where=composed_where,
            order_by=order_by,
            label=label,
            flag_policy=flag_policy,
        )

    def intervals(
        self,
        task: Optional[str] = None,
        interval_type: Optional[str] = None,
        label: Optional[str] = None,
        where: Optional[str] = None,
        order_by: Union[str, Iterable[str], None] = None,
        flag_policy: str = "default_view_v1",
    ) -> "Selection":
        """Convenience constructor for an interval :class:`~argus.selection.Selection`.

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §"Dataset" line 125.

        When *interval_type* is supplied, an
        ``interval_type == "<type>"`` predicate is AND-joined onto
        *where*. The *task* kwarg is reserved by the spec; if supplied
        and the intervals table has no ``task_id`` column, raises
        :class:`KeyError` with a hint (matches the trials-view path,
        where ``task_id`` *is* present).
        """
        composed_where = _compose_equality_filter(where, "interval_type", interval_type)
        if task is not None:
            intervals_df = self.table("intervals")
            if "task_id" not in intervals_df.columns:
                raise KeyError(
                    "Dataset.intervals(task=...): intervals.parquet does not "
                    "carry a task_id column today. Pass task only when "
                    "task_id is materialised on intervals (post-Phase-6)."
                )
            composed_where = _compose_task_filter(composed_where, task)
        return self.select(
            "interval",
            where=composed_where,
            order_by=order_by,
            label=label,
            flag_policy=flag_policy,
        )

    # ---- Cross-grain relations (SPEC lines 129-130) ----

    def relate(
        self,
        source: "Selection",
        target_kind: str,
        relation: str,
        *,
        where: Optional[str] = None,
        target_selection: Optional["Selection"] = None,
        cardinality: str = "many",
        label: Optional[str] = None,
    ) -> "Selection":
        """Cross-grain relation lookup against ``entity_relations``.

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §"Dataset" lines 129-130.
        Implementation lives in :mod:`argus.relations` per ROADMAP §5
        Phase 5 line 251; this method is a thin delegator.

        Parameters
        ----------
        source
            Selection whose entities anchor the lookup.
        target_kind
            Kind of the returned Selection. Must be one of the 6 canonical
            kinds (``'trial'``, ``'event'``, ``'interval'``, ``'block'``,
            ``'session'``, ``'animal'``).
        relation
            One of ``'child_of'``, ``'parent_of'``, ``'within'``,
            ``'nearest_preceding'``. ``'nearest_following'``,
            ``'contains'``, ``'overlaps'``, ``'paired_with'`` raise
            :class:`NotImplementedError` — see
            ``docs/dev/ARGUS_v0.35_DEFERRED.md`` rows 7-10.
        where
            Pandas-query string applied to the target table after the
            relation lookup. E.g. ``"event_type == 'reward'"``.
        target_selection
            Optional Selection restricting the target ID set. Must have
            ``target_selection.kind == target_kind``; otherwise raises
            :class:`~argus.errors.GrainMismatchError`.
        cardinality
            One of ``'many'`` (default; no check), ``'zero_or_one'``,
            ``'one_or_more'``, ``'exactly_one'``. Violations raise
            :class:`~argus.errors.RelationCardinalityError`. Unknown
            values raise :class:`ValueError`.
        label
            Stored on the returned Selection.

        Returns
        -------
        Selection
            ``kind=target_kind``, ``flag_policy=source.flag_policy``
            (inherited), ``is_ordered=False``. IDs are deduplicated; the
            first appearance in the filtered ``entity_relations`` rows
            wins.
        """
        from .relations import relate as _relate
        return _relate(
            self,
            source,
            target_kind,
            relation,
            where=where,
            target_selection=target_selection,
            cardinality=cardinality,
            label=label,
        )

    def _resolve_kind_rows(self, kind: str) -> pd.DataFrame:
        """Resolve a kind to its source DataFrame (raw, no flag-policy filter)."""
        if kind == "trial":
            return self.view("trials", assert_fresh=False, flag_policy=None)
        if kind == "event":
            return self.table("events")
        if kind == "interval":
            return self.table("intervals")
        if kind == "block":
            iv = self.table("intervals")
            return iv.loc[iv["interval_type"] == "block"].reset_index(drop=True)
        if kind == "session":
            return self.table("sessions")
        if kind == "animal":
            return self.table("animals")
        raise ValueError(f"Unknown kind {kind!r}")

    # ---- Aggregate (SPEC lines 136-137) ----

    def aggregate(
        self,
        selection_or_grouping,
        metric,
        *,
        by: Union[str, Iterable[str]] = "animal",
        hierarchy: Optional[Iterable[str]] = None,
        missing: str = "drop",
        flag_policy: str = "default_view_v1",
    ):
        """Hierarchical group statistics over a Selection or Grouping.

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §"Dataset" line
        136-137 — ``aggregate(selection_or_grouping, metric, *, by='animal',
        hierarchy=None, missing='drop', flag_policy='default_view_v1') ->
        AggregatedMeasure``.

        Thin wrapper around :func:`argus.aggregate.aggregate`; the
        signature here mirrors SPEC verbatim so ``help(ds.aggregate)``
        and IDE autocomplete surface the SPEC parameter list. See that
        function's docstring for parameter semantics, hierarchy
        restrictions (Phase 5 supports ``None`` and
        ``['trial','session','animal']`` only), and return shape.
        """
        from .aggregate import aggregate as _aggregate
        return _aggregate(
            selection_or_grouping,
            metric,
            by=by,
            hierarchy=hierarchy,
            missing=missing,
            flag_policy=flag_policy,
        )

    # ---- Aggregate trace (SPEC line 1042; Phase 9.5 S4 / gap G2) ----

    def aggregate_trace(
        self,
        batch,
        *,
        by: Union[str, Iterable[str]] = "animal",
        hierarchy: Optional[Iterable[str]] = None,
        reducer: str = "group_mean",
        flag_policy: str = "default_view_v1",
    ):
        """Hierarchical group reduction of a photometry SnippetBatch to a trace.

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` line 1042 —
        ``aggregate_trace(ds, batch, by, hierarchy, reducer, policy=None)``.

        Thin wrapper around :func:`argus.aggregate.aggregate_trace`; passes
        ``self`` as ``dataset`` so ``by='animal'`` can resolve ``animal_id``
        from the ``sessions`` table. See that function for semantics, the
        baseline-free contract, and the reducer/hierarchy restrictions.
        """
        from .aggregate import aggregate_trace as _aggregate_trace

        return _aggregate_trace(
            batch,
            by=by,
            hierarchy=hierarchy,
            reducer=reducer,
            flag_policy=flag_policy,
            dataset=self,
        )

    def summarize_epochs(self, batch, *, window=None):
        """Per-trial scalar epoch metrics from a SnippetBatch (Phase 9.5 S4b).

        SPEC: ``docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md`` §5 line 80 (``epoch_summary`` ->
        scalar ``ds.aggregate`` ``by='trial'``). Thin wrapper around
        :func:`argus.aggregate.summarize_epochs`; the scalar counterpart to
        :meth:`aggregate_trace` (peak/latency/mean/auc per trial). See that
        function for the baseline-free contract and return columns.
        """
        from .aggregate import summarize_epochs as _summarize_epochs

        return _summarize_epochs(batch, window=window)

    # ---- Photometry quality report (Phase 9.5 S6 / gap G4) ----

    def quality_report(self, session_id: str) -> dict:
        """Photometry quality report for one session, through ARGUS (S6 / gap G4).

        SPEC: ``ARGUS_BOUNDARY.md`` §QC — the QC math stays in
        ``photometry_analysis.quality`` (hard rule #1); this accessor feeds it
        canonical session-store + ``session_alignment`` data. Thin wrapper
        around :func:`argus.quality.session_quality_report`; see it for the
        returned fields and the alignment-residual augmentation.
        """
        from .quality import session_quality_report

        return session_quality_report(self, session_id)

    # ---- Cross-modal: event -> parent-trial features (Phase 9.5 S7 / gap G5) ----

    def event_trial_features(self, events, feature_names, *, require_one: bool = True):
        """Attach each event's parent-trial behavioral feature(s) by typed ID.

        SPEC: hard rule #3 (no ``trial_number`` joins) + ``ROADMAP §5`` line 83
        (the relate-based replacement for ``enrich_events``). Thin wrapper around
        :func:`argus.relations.event_trial_features`; resolves the parent trial via
        ``entity_relations`` (``child_of``) and joins trial features on the typed
        ``trial_id``. Use it to split/correlate a photometry ``SnippetBatch`` by a
        behavioral label (e.g. ``win_stay``) without a ``trial_number`` merge.
        """
        from .relations import event_trial_features as _event_trial_features

        return _event_trial_features(
            self, events, feature_names, require_one=require_one
        )

    # ---- Phase-5 surface stubs (SPEC lines 131-141) ----
    #
    # ROADMAP §5 Phase 5 line 248 names the *full* Dataset method list
    # as the public-API-core surface. Methods whose implementations live
    # in later phases ship as typed-NotImplementedError stubs here so
    # introspection (``dir(ds)``), IDE autocomplete, and ``help(...)``
    # surface them with a phase pointer instead of raising
    # ``AttributeError`` at call time. See ``docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md``
    # §5 for the owning phase of each method.

    def read_draft_artifact(self, run_id: str, rel_path: str) -> pd.DataFrame:
        """Read a non-scalar draft artifact written via an AnalysisRun's ``save_table``.

        Stop-gap reader for the Phase-7 ``save_table`` mechanism: resolves
        ``<root>/draft_artifacts/<run_id>/<rel_path>``, validating *run_id*
        against ``analysis_runs`` and *rel_path* against that run's
        ``MANIFEST.json`` ``saved_tables``. The full artifact API
        (``artifact()`` / ``artifacts()`` / ``lineage()``,
        FUNCTIONS_AND_OBJECTS_SPEC §1026-1028, backed by
        ``analysis_artifacts.parquet``) is **Phase 10**, deferred per
        ADR-007; this reader is the explicitly-scoped pre-Phase-10
        stop-gap (tracked in ADR-040), not that table.

        Parameters
        ----------
        run_id
            The ``analysis_runs.run_id`` whose artifact to read.
        rel_path
            The relative path passed to ``save_table`` (e.g.
            ``"iti_binned.parquet"``).

        Returns
        -------
        pd.DataFrame
            The artifact.

        See Also
        --------
        argus.runs.read_draft_artifact : the underlying reader.
        """
        from .runs import read_draft_artifact as _read_draft_artifact

        return _read_draft_artifact(self._root, run_id, rel_path)

    def features(
        self,
        selection: "Selection",
        names,
        *,
        version=None,
    ) -> pd.DataFrame:
        """Resolve scalar features for a Selection.

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §"Dataset" line 131
        + ``ANALYSIS_OPERATIONS_v0.35.md`` §"Features" lines 436-454.

        Scans ``data/tables/entity_features/run_id=*/part-*.parquet``
        partitions, filters to (entity_kind, entity_id, feature_name)
        tuples that match *selection* and *names*, resolves the latest
        ``feature_version`` per (entity_id, feature_name) unless a
        version is pinned, and returns a wide DataFrame.

        Selection kinds are canonicalized (``trial`` → ``interval``) for
        the lookup; the returned DataFrame keys rows by ``entity_id``
        (which equals the public-facing trial_id / interval_id).

        Missing entities (no row written for that ``(entity_id,
        feature_name)`` pair) appear as ``NaN`` so callers can apply
        boolean filters like ``where(win_stay=True)`` and have undefined
        trials drop out by definition (ANALYSIS_OPERATIONS:453).

        Parameters
        ----------
        selection
            The :class:`~argus.selection.Selection` whose entity_ids we
            resolve features for.
        names
            Feature name (``str``) or iterable of names to look up.
        version
            ``None`` — resolve latest version per feature.
            ``str`` — pin every requested feature to this single version.
            ``dict[str, str]`` — pin per-feature versions; features absent
            from the dict resolve to latest.

            *SPEC note (S13/CORE-04):* the canonical spec's default is
            ``version='approved'``; ARGUS currently defaults to ``None`` =
            latest. ``'approved'`` is not a recognized sentinel here — until
            a feature-approval lifecycle exists (Horizon 3), ``None``/latest
            is the resolved behaviour, and passing the literal string
            ``'approved'`` would look up a feature_version named that.

        Returns
        -------
        pd.DataFrame
            One row per ``selection.ids`` entry (in selection order),
            with columns ``entity_id`` + one column per requested name.
        """
        # Local imports — runs.py also imports from dataset.py during
        # AnalysisRunHandle construction; cycle broken by deferring imports
        # until call time.
        import warnings as _warnings

        from .features import is_registered, list_features, load_registry
        from .runs import _canonical_entity_kind

        name_list = [names] if isinstance(names, str) else list(names)
        canonical_kind = _canonical_entity_kind(str(selection.kind))
        selected_ids = [str(i) for i in selection.ids]

        # Make persisted registry entries visible. Idempotent and additive
        # (existing in-memory entries preserved).
        load_registry(self.tables_dir)

        empty = pd.DataFrame(
            {"entity_id": selected_ids, **{n: [pd.NA] * len(selected_ids) for n in name_list}}
        )

        # Registry FK pre-check: catch unregistered names BEFORE the
        # partition scan, so a typo with empty data still fails fast.
        # See the post-scan rule below for the warn/raise classification.
        from .errors import FeatureVersionError as _FeatureVersionError

        ef_root = self.tables_dir / "entity_features"
        partitions = (
            sorted(ef_root.glob("run_id=*/part-*.parquet"))
            if ef_root.exists() else []
        )
        if not partitions:
            unknown = [n for n in name_list if not is_registered(n)]
            if unknown:
                known = list_features()[:10]
                raise _FeatureVersionError(
                    f"Dataset.features: feature name(s) {unknown!r} are not in "
                    f"feature_registry and no entity_features partitions exist. "
                    f"Check for typos or register the feature first. "
                    f"Known registered features: {known}"
                )
            return empty

        rows = pd.concat(
            [pd.read_parquet(p) for p in partitions], ignore_index=True
        )
        rows = rows[
            rows["feature_name"].isin(name_list)
            & rows["entity_kind"].eq(canonical_kind)
            & rows["entity_id"].astype(str).isin(set(selected_ids))
        ].copy()

        # Registry FK enforcement on read (SPEC FUNCTIONS_AND_OBJECTS_SPEC
        # §6 #8 + ANALYSIS_OPERATIONS:438 "features are accessed through
        # the registry"). Three cases per requested name:
        #
        #   1. Name in registry → proceed (rows may be empty → NaN frame).
        #   2. Name NOT in registry AND rows exist → orphan data; warn,
        #      proceed (the data is real even if registry is missing).
        #   3. Name NOT in registry AND no rows → unknown feature; raise
        #      FeatureVersionError (IMPLEMENTATION_CONTRACT:144). Catches
        #      typos like `ds.features(sel, 'win_stey')` that previously
        #      returned NaN silently.
        from .errors import FeatureVersionError as _FeatureVersionError

        present_names = set(rows["feature_name"].astype(str).tolist())
        unknown: list[str] = []
        for n in name_list:
            if not is_registered(n):
                if n in present_names:
                    _warnings.warn(
                        f"Dataset.features: {n!r} has rows in entity_features "
                        f"but no feature_registry entry. Proceeding, but the "
                        f"feature should be registered for canonical lookup.",
                        UserWarning,
                        stacklevel=2,
                    )
                else:
                    unknown.append(n)
        if unknown:
            known = list_features()[:10]
            raise _FeatureVersionError(
                f"Dataset.features: feature name(s) {unknown!r} are not in "
                f"feature_registry and have no rows in entity_features. "
                f"Check for typos or register the feature first. "
                f"Known registered features: {known}"
            )

        if rows.empty:
            return empty

        # Version resolution
        if version is None:
            rows = rows.sort_values("created_at", kind="stable").drop_duplicates(
                subset=["entity_id", "feature_name"], keep="last"
            )
        elif isinstance(version, str):
            rows = rows[rows["feature_version"].astype(str) == version]
        else:  # dict
            keep_mask = pd.Series(False, index=rows.index)
            for fname in name_list:
                pinned = version.get(fname)
                if pinned is None:
                    # Latest for this name.
                    name_rows = rows[rows["feature_name"] == fname]
                    if name_rows.empty:
                        continue
                    latest = name_rows.sort_values("created_at", kind="stable").drop_duplicates(
                        subset=["entity_id"], keep="last"
                    )
                    keep_mask.loc[latest.index] = True
                else:
                    keep_mask |= (
                        (rows["feature_name"] == fname)
                        & (rows["feature_version"].astype(str) == pinned)
                    )
            rows = rows[keep_mask]

        # Collapse the three value columns into one ``value`` series.
        # Cast each to `object` dtype before combine_first to avoid the
        # pandas FutureWarning about empty-array concatenation with
        # mixed nullable dtypes (Float64 / boolean / string masked arrays).
        rows["value"] = (
            rows["value_num"]
            .astype(object)
            .combine_first(rows["value_bool"].astype(object))
            .combine_first(rows["value_text"].astype(object))
        )

        wide = rows.pivot_table(
            index="entity_id",
            columns="feature_name",
            values="value",
            aggfunc="first",
        )

        result = pd.DataFrame({"entity_id": selected_ids}).set_index("entity_id")
        result = result.join(wide).reset_index()
        for n in name_list:
            if n not in result.columns:
                result[n] = pd.NA
        return result[["entity_id"] + name_list]

    def snippets(
        self,
        selection: "Selection",
        streams,
        *,
        anchor: str = "self",
        window=(-1.0, 1.0),
        grid=None,
        sample_rate_hz=None,
        alignment_policy: str = "approved_only",
    ):
        """Load fixed-shape signal snippets for entities in *selection*.

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §"Dataset" lines
        132-133 + ``ANALYSIS_OPERATIONS_v0.35.md`` §"Snippets" lines
        354-372 + §"SnippetBatch" (canonical 12-field shape, ADR-024).

        Output is fixed-shape with a ``valid_mask`` (never a shorter
        vector for short trials), preserves input selection order
        exactly, and refuses to load on
        ``session_alignment.status='failed'``
        (:class:`~argus.errors.AlignmentNotApprovedError`).

        Pass a registered ``grid`` (a ``grid_id`` string or
        :class:`~argus.grids.GridSpec`) to anchor the output on a named,
        content-hashed time axis instead of the ad-hoc ``window``; the grid
        carries the window, sample rate, and fixed length, and its
        ``grid_id`` is stamped on the returned batch (ADR-035). The grid's
        rate must match the stream's native rate or
        :class:`~argus.errors.ProjectionRequiredError` is raised (resampling
        onto a different-rate grid is the next Phase-8 step). ``grid`` and a
        non-default ``window`` are mutually exclusive.

        Phase 8 v1 ships event-anchored windows + named ``sampled_time_axis``
        grids; projections, interval/trial anchors, cache, and the
        :class:`~argus.loaders.PolicySet` bundle remain deferred — see
        :mod:`argus.loaders` for the subtract-pass scope.
        """
        from .loaders import _snippets_impl

        return _snippets_impl(
            self,
            selection,
            streams,
            anchor=anchor,
            window=tuple(window),
            grid=grid,
            sample_rate_hz=sample_rate_hz,
            alignment_policy=alignment_policy,
        )

    def raw_files(
        self,
        *,
        session_id: Optional[str] = None,
        animal_id: Optional[str] = None,
        modality: Optional[str] = None,
    ) -> pd.DataFrame:
        """Return ``raw_files.parquet`` rows, optionally scoped by session/animal/modality.

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` line 527. See
        :func:`argus.provenance_accessors.raw_files`.
        """
        from .provenance_accessors import raw_files as _impl

        return _impl(
            self, session_id=session_id, animal_id=animal_id, modality=modality
        )

    def source_files(self, session_id: str, *, role: Optional[str] = None) -> pd.DataFrame:
        """Return the raw files that produced *session_id* (+ link metadata).

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` line 528. See
        :func:`argus.provenance_accessors.source_files`.
        """
        from .provenance_accessors import source_files as _impl

        return _impl(self, session_id, role=role)

    def source_map(self, selection: "Selection", streams=None) -> pd.DataFrame:
        """Per-entity (× per-stream) source lineage for *selection*.

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` line 529;
        ``ANALYSIS_OPERATIONS_v0.35.md`` line 161. See
        :func:`argus.provenance_accessors.source_map`.
        """
        from .provenance_accessors import source_map as _impl

        return _impl(self, selection, streams=streams)

    def trace_entity(self, entity_id: str) -> dict:
        """Trace a canonical entity back to its session, animal, and source file.

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` line 530. Entity-level
        analog of :meth:`trace_sample`. See
        :func:`argus.provenance_accessors.trace_entity`.
        """
        from .provenance_accessors import trace_entity as _impl

        return _impl(self, entity_id)

    def interval_at(
        self, session_id: str, time_s: float, *, interval_type: str
    ) -> "Selection":
        """Return the *interval_type* interval of *session_id* containing *time_s*.

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` line 532;
        ``CODE_EXAMPLES_v0.35.md`` lines 790-797. Half-open ``[start, end)``.
        See :func:`argus.provenance_accessors.interval_at`.
        """
        from .provenance_accessors import interval_at as _impl

        return _impl(self, session_id, time_s, interval_type=interval_type)

    def trace_sample(
        self,
        batch,
        *,
        entity_index: int,
        stream,
        time_index: int,
    ) -> dict:
        """Trace one snippet sample back to its source files and IDs.

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` line 531 (method) +
        line 960 (functional API); ``CODE_EXAMPLES_v0.35.md`` lines 777-788
        ("Expected contents"); ``IMPLEMENTATION_CONTRACT_v0.35.md`` lines
        364, 367 (Traceability tests #1, #4).

        For the ``(entity_index, stream, time_index)`` cell of *batch*,
        return a dict of typed IDs — never folder paths (hard rules #3, #4) —
        that names the entity, stream, session, animal, absolute session
        time, anchor event, grid, projection, source photometry file, source
        behavior file, alignment, and clock transform. The key set is the
        union of the two canonical lists (they do not contradict). See
        :func:`argus.trace.trace_sample` for the resolution sources and the
        Phase-8 subtract-pass scope.
        """
        from .trace import trace_sample as _trace_sample_impl

        return _trace_sample_impl(
            self,
            batch,
            entity_index=entity_index,
            stream=stream,
            time_index=time_index,
        )

    def segments(
        self,
        selection: "Selection",
        streams,
        *,
        resample_to=None,
        alignment_policy: str = "approved_only",
    ):
        """Load ragged / variable-length signal segments over interval selections.

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §"Dataset" lines
        134-135 + ``ANALYSIS_OPERATIONS_v0.35.md`` §"Segments" lines
        374-386 + §"SegmentBatch" lines 163-176.

        Use when intervals define full variable-length windows. Each interval
        ``[start, end)`` is sliced from the session store at the stream's native
        rate, producing a :class:`~argus.loaders.SegmentBatch` whose ``data`` is
        a ragged list (one ``(n_streams, n_samples_i)`` array per interval) —
        raggedness is advertised explicitly (never padded). Refuses to load on
        ``session_alignment.status='failed'``
        (:class:`~argus.errors.AlignmentNotApprovedError`).

        Phase-8 v1 ships **native mode only** (``resample_to=None``) over
        ``interval``/``block`` selections; ``resample_to`` requires the deferred
        resampling-projection layer and raises
        :class:`~argus.errors.ProjectionRequiredError` (DEFERRED #25).
        """
        from .loaders import _segments_impl

        return _segments_impl(
            self,
            selection,
            streams,
            resample_to=resample_to,
            alignment_policy=alignment_policy,
        )

    def grid(self, grid_id: str) -> "GridSpec":
        """Return the registered :class:`~argus.grids.GridSpec` for *grid_id*.

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §"Dataset" line 534.

        The returned spec is fully materialized (``time_axis_s`` populated) and
        its axis is verified against the stored ``time_axis_hash``. Raises
        ``ValueError`` if no grid with that id is registered. Phase-8 scope:
        only ``sampled_time_axis`` grids are materialized (ADR-035;
        docs/dev/ARGUS_v0.35_DEFERRED.md #23).
        """
        from .grids import _grid_impl

        return _grid_impl(self, grid_id)

    def register_grid(self, spec: "GridSpec", *, run_id: str) -> str:
        """Register *spec* into ``analysis_grids.parquet``; return its ``grid_id``.

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §"Dataset" line 536
        (``register_grid(self, spec, *, run_id) -> str``).

        ``run_id`` must come from an open ``ds.begin_run(...)`` — registration
        is a run-recorded act (hard rule #5). Re-registering a ``grid_id``
        replaces its row (grids are content-hashed, so a same-parameter
        re-register is a value no-op). Phase-8 scope: ``sampled_time_axis``
        only (ADR-035). To register the three lab defaults at once, use
        :func:`argus.grids.register_default_grids`.
        """
        from .grids import _register_grid_impl

        return _register_grid_impl(self, spec, run_id=run_id)

    def begin_run(
        self,
        name: str,
        parameters: dict,
        flag_policy: str = "default_view_v1",
        *,
        created_by: str = "argus",
    ):
        """Open an :class:`~argus.runs.AnalysisRunHandle`.

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §"Dataset" line 138
        + §"AnalysisRunHandle" lines 218-230. Phase 6 deliverable per
        ROADMAP §5 Phase 6 lines 274-307.

        The returned handle captures the current environment (git commit
        + dirty flag + argus/python versions) and stays open until the
        caller invokes :meth:`~argus.runs.AnalysisRunHandle.finish`.
        Modeled features written through this handle persist with a
        valid ``source_run_id``; modeled writes against a finalized
        handle raise :class:`~argus.errors.ProvenanceError`
        (FUNCTIONS_AND_OBJECTS_SPEC §6 #9).

        Partitioned writes land under ``self.tables_dir`` at
        ``<table>/run_id=<run_id>/part-000.parquet``.
        """
        from .runs import AnalysisRunHandle, _new_run_id

        return AnalysisRunHandle(
            run_id=_new_run_id(),
            run_name=name,
            parameters=parameters,
            flag_policy_id=flag_policy,
            created_by=created_by,
            tables_root=self.tables_dir,
        )

    def build_feature_matrix(self, spec):
        """Build a :class:`FeatureMatrix` artifact from a spec. **Phase 10 (deferred).**

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §"Dataset" line 139
        + §"FeatureMatrixSpec" lines 275-287 + §"FeatureMatrix" lines
        205-216.

        **Phase 10 is deferred per ADR-007** (revisit when artifact-level
        provenance becomes a concrete need, typically: publication of an
        analysis that requires artifact lineage). Until then, this stub
        documents the public surface.
        """
        raise NotImplementedError(
            "Dataset.build_feature_matrix(...) is a Phase 10 deliverable; "
            "Phase 10 is deferred per ADR-007 (artifact-level provenance "
            "deferred until concrete publication need). See "
            "docs/dev/ARGUS_v0.35_DECISIONS.md ADR-007 and "
            "docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md §5 Phase 10."
        )

    def fit_model(self, spec):
        """Fit a :class:`ModelSpec` against a Selection. **Phase 10 (deferred).**

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §"Dataset" line 140
        + §"ModelSpec" lines 248-266
        + ``ANALYSIS_OPERATIONS_v0.35.md`` §"Modeling and residualization"
        lines 503-537.

        **Phase 10 is deferred per ADR-007.** Until then, modeling math
        continues to live in ``mp_analysis.modeling`` /
        ``mp_analysis.iti_analysis`` and is called directly from
        analysis code without the spec-object wrapper. This stub
        documents the public surface.
        """
        raise NotImplementedError(
            "Dataset.fit_model(...) is a Phase 10 deliverable; Phase 10 "
            "is deferred per ADR-007. Until then, call into "
            "mp_analysis.modeling / mp_analysis.iti_analysis directly. "
            "See docs/dev/ARGUS_v0.35_DECISIONS.md ADR-007."
        )

    def fit_residual_model(self, spec):
        """Fit a :class:`ResidualModelSpec`. **Phase 10 (deferred).**

        SPEC: ``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §"Dataset" line 141
        + §"ResidualModelSpec" lines 267-273
        + ``ANALYSIS_OPERATIONS_v0.35.md`` §"Modeling and residualization".

        **Phase 10 is deferred per ADR-007.** Until then,
        ``mp_analysis.iti_analysis.iti_mediated_effect`` remains the
        canonical residual-modeling entry point. This stub documents the
        public surface.
        """
        raise NotImplementedError(
            "Dataset.fit_residual_model(...) is a Phase 10 deliverable; "
            "Phase 10 is deferred per ADR-007. Until then, call "
            "mp_analysis.iti_analysis.iti_mediated_effect directly. "
            "See docs/dev/ARGUS_v0.35_DECISIONS.md ADR-007."
        )

    def __repr__(self) -> str:
        return f"Dataset(root={str(self._root)!r})"


def _compose_task_filter(where: Optional[str], task: Optional[str]) -> Optional[str]:
    """AND-join a ``task_id == "<task>"`` predicate onto an existing
    pandas-query string.

    - ``where=None, task=None`` → ``None``.
    - ``where=None, task="t"`` → ``"task_id == 't'"``.
    - ``where="x == 1", task=None`` → ``"x == 1"``.
    - ``where="x == 1", task="t"`` → ``"(x == 1) and (task_id == 't')"``.
    """
    return _compose_equality_filter(where, "task_id", task)


def _compose_equality_filter(
    where: Optional[str], column: str, value: Optional[str]
) -> Optional[str]:
    """AND-join ``{column} == "<value>"`` onto an existing query string."""
    if value is None:
        return where
    pred = f"{column} == {value!r}"
    if where is None or where.strip() == "":
        return pred
    return f"({where}) and ({pred})"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()
