"""Session-store reader/writer surface.

# SPEC: DATA_ARCHITECTURE_v0.35.md §"Session store" lines 665-707
# SPEC: docs/dev/migration_horizon1/ARGUS_v0.35_ROADMAP.md Phase 8 line 336

Phase 8 introduces ``data/session_store/{animal_id}/{session_id}.h5`` as
the canonical home for aligned stream data. Notebooks and analysis code
must access streams only through :class:`SessionStoreReader` or
higher-level :class:`argus.dataset.Dataset` loaders (``snippets``,
``segments``, ``load_continuous`` per
``FUNCTIONS_AND_OBJECTS_SPEC_v0.35.md`` line 1014-1016).

Direct ``h5py.File()`` access is forbidden by
``.claude/rules/argus-migration.md`` hard rule #4. The PreToolUse hook
``.claude/hooks/argus-forbidden-patterns.sh`` enforces this at edit time;
runtime ``BackendAccessError`` enforcement is deferred (see
``docs/dev/ARGUS_v0.35_DEFERRED.md``).
"""

from argus.store.session_store import SessionStoreReader, StreamPayload

__all__ = ["SessionStoreReader", "StreamPayload"]
