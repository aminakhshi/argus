"""Materialized views over canonical tables.

Phase 4 introduces the trials view — a friendly trial-level table built from
``intervals`` (trial rows) joined with schema-pivoted ``events`` via
``entity_relations``, plus block columns from contains-relations and a small
set of derived counters and time deltas.

Public API
----------
:func:`argus.views.trials.build_trials_view`
    Build ``data/views/trials.parquet`` from canonical tables.
"""

from argus.views.trials import build_trials_view

__all__ = ["build_trials_view"]
