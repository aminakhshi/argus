"""Argus: agentic retrieval over governed scientific evidence.

Public objects are loaded on first access. This keeps the RAG runtime lightweight
while preserving the established scientific-data API for users who install the
``science`` extra.
"""

from __future__ import annotations

from importlib import import_module
from types import ModuleType
from typing import Any
import sys

__version__ = "1.0.0"

_EXPORTS = {
    # RAG platform
    "AgentRequest": (".agents", "AgentRequest"),
    "ArgusAgent": (".agents", "ArgusAgent"),
    "Answer": (".knowledge", "Answer"),
    "Chunk": (".knowledge", "Chunk"),
    "Citation": (".knowledge", "Citation"),
    "Document": (".knowledge", "Document"),
    "SearchHit": (".knowledge", "SearchHit"),
    "DocumentLoader": (".ingestion", "DocumentLoader"),
    "IngestionPipeline": (".ingestion", "IngestionPipeline"),
    "RecursiveChunker": (".ingestion", "RecursiveChunker"),
    "HashingEmbedder": (".embeddings", "HashingEmbedder"),
    "OpenAIEmbedder": (".embeddings", "OpenAIEmbedder"),
    "SQLiteKnowledgeStore": (".knowledge.sqlite", "SQLiteKnowledgeStore"),
    "HybridRetriever": (".retrieval", "HybridRetriever"),
    "RetrievalConfig": (".retrieval", "RetrievalConfig"),
    # Canonical data engine
    "Dataset": (".dataset", "Dataset"),
    "resolve_data_root": (".config", "resolve_data_root"),
    "ARGUS_DATA_ROOT_ENV": (".config", "ARGUS_DATA_ROOT_ENV"),
    "Selection": (".selection", "Selection"),
    "AuditReport": (".selection", "AuditReport"),
    "Grouping": (".grouping", "Grouping"),
    "TrialGrouping": (".grouping", "TrialGrouping"),
    "IntervalGrouping": (".grouping", "IntervalGrouping"),
    "EventGrouping": (".grouping", "EventGrouping"),
    "AggregatedMeasure": (".aggregate", "AggregatedMeasure"),
    "AggregatedTrace": (".aggregate", "AggregatedTrace"),
    "aggregate": (".aggregate", "aggregate"),
    "aggregate_trace": (".aggregate", "aggregate_trace"),
    "summarize_epochs": (".aggregate", "summarize_epochs"),
    "session_quality_report": (".quality", "session_quality_report"),
    "AnalysisRunHandle": (".runs", "AnalysisRunHandle"),
    "FeatureRecord": (".features", "FeatureRecord"),
    "EntityFeatureRow": (".features", "EntityFeatureRow"),
    "FlagPolicy": (".flags", "FlagPolicy"),
    "FlagRow": (".flags", "FlagRow"),
    "default_view_v1": (".flags", "default_view_v1"),
    "apply_flag_policy": (".flags", "apply_flag_policy"),
    "flag_entity": (".flags", "flag_entity"),
    "resolve_flag": (".flags", "resolve_flag"),
    "persist_policies": (".flags", "persist_policies"),
    "load_policies": (".flags", "load_policies"),
    "validate_catalog": (".catalog", "validate_catalog"),
    "ValidationReport": (".validation", "ValidationReport"),
    "validate_canonical_tables": (".validation", "validate_canonical_tables"),
    "plot_group_features": (".viz", "plot_group_features"),
    "plot_group_snippets": (".viz", "plot_group_snippets"),
}

_FEATURE_EXPORTS = (
    "WIN_STAY_REGISTRY_RECORD",
    "LOSE_SWITCH_REGISTRY_RECORD",
    "SESSION_PERFORMANCE_REGISTRY_RECORD",
    "SESSION_ENTROPY_REGISTRY_RECORD",
    "SESSION_PROB_R_REGISTRY_RECORD",
    "SESSION_PROB_WIN_STAY_REGISTRY_RECORD",
    "SESSION_PROB_LOSE_SWITCH_REGISTRY_RECORD",
    "SUBJECT_ITI_AUC_REGISTRY_RECORD",
    "SUBJECT_ITI_AUC_PCT_CHANGE_REGISTRY_RECORD",
    "SUBJECT_ITI_OBSERVED_REGISTRY_RECORD",
    "SUBJECT_ITI_PREDICTED_REGISTRY_RECORD",
    "SUBJECT_ITI_DIRECT_EFFECT_REGISTRY_RECORD",
    "register_feature",
    "get_feature",
    "is_registered",
    "list_features",
    "resolve_feature_version",
    "compute_win_stay",
    "compute_lose_switch",
    "compute_session_performance",
    "compute_session_entropy",
    "compute_session_prob_r",
    "compute_session_prob_win_stay",
    "compute_session_prob_lose_switch",
    "compute_subject_iti_auc",
    "compute_subject_iti_auc_pct_change",
    "compute_subject_iti_mediation",
    "compute_condition_iti_binned",
    "compute_condition_iti_regression",
    "persist_registry",
    "load_registry",
)
_ERROR_EXPORTS = (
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
)
_EXPORTS.update({name: (".features", name) for name in _FEATURE_EXPORTS})
_EXPORTS.update({name: (".errors", name) for name in _ERROR_EXPORTS})

__all__ = ["__version__", *_EXPORTS]


def __getattr__(name: str) -> Any:
    try:
        module_name, attribute = _EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module 'argus' has no attribute {name!r}") from exc
    value = getattr(import_module(module_name, __name__), attribute)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))


class _ArgusModule(ModuleType):
    """Keep lazy exports stable when Python also imports a same-named submodule."""

    def __getattribute__(self, name: str) -> Any:
        namespace = ModuleType.__getattribute__(self, "__dict__")
        exports = namespace.get("_EXPORTS", {})
        current = namespace.get(name)
        if name in exports and isinstance(current, ModuleType):
            module_name, attribute = exports[name]
            value = getattr(import_module(module_name, __name__), attribute)
            namespace[name] = value
            return value
        return ModuleType.__getattribute__(self, name)


sys.modules[__name__].__class__ = _ArgusModule
