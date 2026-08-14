"""ARGUS error hierarchy.

Every operation in ARGUS raises a typed subclass of :class:`ArgusError`
rather than a vague ``ValueError``. Catch ``ArgusError`` to handle any
ARGUS-originated failure; catch a specific subclass when the recovery
path depends on what went wrong.

The canonical class list is fixed in
``docs/dev/ARGUS_Design_v0.35_MD/FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` §7.
The fire conditions in each docstring below trace back to that spec
and to ``IMPLEMENTATION_CONTRACT_v0.35.md`` §"Required error behavior".
"""

from __future__ import annotations

__all__ = [
    "ArgusError",
    "SchemaValidationError",
    "GrainMismatchError",
    "RelationCardinalityError",
    "MissingAnchorError",
    "DuplicateAnchorError",
    "AlignmentNotApprovedError",
    "ProjectionRequiredError",
    "StaleViewError",
    "FeatureVersionError",
    "FlagPolicyError",
    "ProvenanceError",
    "OrderedSelectionRequiredError",
    "BackendAccessError",
    "CatalogValidationError",
]


class ArgusError(Exception):
    """Base class for every error raised by ARGUS.

    Catch this to handle any ARGUS-originated failure uniformly. Prefer
    catching a specific subclass when the recovery action depends on the
    failure mode.
    """


class SchemaValidationError(ArgusError):
    """A canonical table failed its pandera schema check.

    Raised by :mod:`argus.tables` and :mod:`argus.validation` when a
    Parquet file does not match the schema declared in
    :mod:`argus.schemas` (wrong dtype, null in a non-null column,
    cross-column constraint violation, etc.).
    """


class GrainMismatchError(ArgusError):
    """A cross-grain merge or set operation was attempted without a
    relation.

    Two ``Selection`` objects of different ``kind`` (e.g. trials and
    events) cannot be combined directly. The caller must route through
    :func:`argus.relations.relate` (or its placeholder). See
    ``IMPLEMENTATION_CONTRACT_v0.35.md`` §"Required error behavior".
    """


class RelationCardinalityError(ArgusError):
    """A relation produced an unexpected number of children per parent.

    Raised when a declared relation cardinality (``exactly_one``,
    ``at_most_one``, ``one_or_more``) is violated at runtime — for
    example, a trial that was supposed to have exactly one ``reward``
    event was found to have two, or none.
    """


class MissingAnchorError(ArgusError):
    """A required anchor event is absent from an interval.

    Each task schema declares per-event-role anchors that must exist
    inside every trial (e.g. ``cue`` is ``exactly_one``). Raised by
    Phase 3 ingest when a session contains a trial that lacks a
    declared-required anchor and the schema's missing-data policy is
    not ``allow``.
    """


class DuplicateAnchorError(ArgusError):
    """An ``exactly_one`` or ``at_most_one`` anchor appeared twice.

    Distinct from :class:`RelationCardinalityError`: this fires at
    ingest time when a task schema declares an anchor as singular and
    the source data contains a duplicate, before any relation table is
    written.
    """


class AlignmentNotApprovedError(ArgusError):
    """A photometry session whose alignment quality is below the
    inferential threshold was used in a downstream inferential analysis.

    Sessions whose clock-alignment residuals exceed
    ``alignment.max_residual_ms`` are not blocked from being inspected,
    but they are blocked from contributing to inferential results. The
    pilot/inferential gate is enforced in Phase 8 photometry loaders.
    """


class ProjectionRequiredError(ArgusError):
    """A named grid was requested at a sample rate that differs from the
    stream's native rate, so a resampling projection is required.

    ``snippets(..., grid=g)`` slices native samples directly when
    ``g.sample_rate_hz`` equals the stream's native ``sample_rate_hz``. When
    they differ, going onto the grid means resampling (e.g. downsampling
    100→50 Hz), which the spec forbids doing silently — it must declare a
    filtering/anti-aliasing policy via a ``ProjectionSpec``
    (``DATA_ARCHITECTURE_v0.35.md`` line 1133; ``IMPLEMENTATION_CONTRACT_v0.35.md``
    §"Grid and projection tests" test 5). Raised until the projection step
    ships; the fix is to pass a matching-rate grid or a ``projection=``.
    """


class StaleViewError(ArgusError):
    """A materialized view was read after its source tables changed.

    Each view records ``view_build_id`` plus the SHA-256 of every source
    table at build time. ``Dataset.assert_fresh(name)`` recomputes those
    hashes and raises this if any source has drifted. Re-running the
    view builder clears the staleness.
    """


class FeatureVersionError(ArgusError):
    """A requested feature version cannot be resolved.

    Features are versioned in ``feature_registry.parquet``. Raised when
    a caller pins ``win_stay@v3`` but only ``v1`` and ``v2`` are
    registered, or when version resolution would be ambiguous.
    """


class FlagPolicyError(ArgusError):
    """The active flag policy is missing, malformed, or absent for a
    requested operation.

    Aggregations consult an ``entity_flag_policy`` (e.g.
    ``default_view_v1``) to decide which flagged entities to
    drop and which to warn about. Missing/invalid policies fail loudly
    rather than silently letting flagged data through.
    """


class ProvenanceError(ArgusError):
    """A modeled or derived value was written without a valid
    :class:`AnalysisRun`.

    Modeled features (kind=``model``) and any value that lands in
    ``entity_features.parquet`` must be written through an active run
    with captured input-IDs hash, parameters hash, environment hash,
    and git commit. Raised by the Phase 6 feature-writer when run
    context is missing or incomplete.
    """


class OrderedSelectionRequiredError(ArgusError):
    """An order-sensitive operation was requested on an unordered
    :class:`Selection`.

    Operations such as ``Selection.nth_within(...)`` or
    ``Selection.bucket_consecutive(...)`` require an explicit
    ``order_by``. Raised when the selection has no order recorded and
    the caller did not supply one.
    """


class BackendAccessError(ArgusError):
    """Notebook or analysis code attempted to read a backend file
    directly.

    All access to ``data/tables/*.parquet`` and HDF5 session files must
    go through :class:`Dataset` and the public loaders. Raised by the
    public-API guardrails when ``h5py.File(...)`` or
    ``pd.read_parquet(...)`` is called against a ARGUS-managed path.
    The guardrail is documented in
    ``.claude/rules/argus-migration.md`` hard rule #4.
    """


class CatalogValidationError(ArgusError):
    """A catalog YAML's structure is malformed.

    Raised by :mod:`argus.catalog` accessors and validators when a catalog
    file declares an optional block but with the wrong shape — e.g.
    ``sessions.same_day_default`` set to an unknown policy name,
    ``sessions.same_day_overrides`` containing an entry that omits
    ``animal_id`` or ``date``, or two override entries declaring conflicting
    policies for the same ``(animal_id, date)`` pair.
    """
