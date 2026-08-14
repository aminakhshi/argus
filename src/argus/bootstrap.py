from __future__ import annotations

from dataclasses import dataclass

from argus.agents import ArgusAgent
from argus.agents.memory import ConversationStore
from argus.embeddings import HashingEmbedder, OpenAIEmbedder
from argus.ingestion import IngestionPipeline
from argus.knowledge.sqlite import SQLiteKnowledgeStore
from argus.models import ExtractiveModel, OpenAIResponsesModel
from argus.retrieval import HybridRetriever
from argus.settings import Settings
from argus.telemetry import JsonlTracer
from argus.tools import ToolRegistry


@dataclass(slots=True)
class Runtime:
    settings: Settings
    store: SQLiteKnowledgeStore
    ingestion: IngestionPipeline
    retriever: HybridRetriever
    agent: ArgusAgent


def build_runtime(settings: Settings | None = None) -> Runtime:
    settings = settings or Settings.from_env()
    if settings.embedding_provider == "openai":
        embedder = OpenAIEmbedder(settings.embedding_model)
    elif settings.embedding_provider == "local":
        embedder = HashingEmbedder()
    else:
        raise ValueError(f"unknown embedding provider: {settings.embedding_provider}")

    if settings.model_provider == "openai":
        model = OpenAIResponsesModel(settings.chat_model)
    elif settings.model_provider == "local":
        model = ExtractiveModel()
    else:
        raise ValueError(f"unknown model provider: {settings.model_provider}")

    store = SQLiteKnowledgeStore(settings.index_path)
    ingestion = IngestionPipeline(store=store, embedder=embedder)
    retriever = HybridRetriever(store=store, embedder=embedder)
    tools = ToolRegistry()
    if settings.data_root.expanduser().is_dir():
        try:
            from argus.tools.dataset import DatasetSummaryTool
        except ModuleNotFoundError as exc:
            # The scientific engine is optional for a lightweight RAG install.
            # Its tools become available when the `science` extra is installed.
            optional_packages = {"duckdb", "numpy", "pandas", "pandera", "pyarrow"}
            if (exc.name or "").split(".", 1)[0] not in optional_packages:
                raise
        else:
            tools.register(DatasetSummaryTool(settings.data_root))
    agent = ArgusAgent(
        retriever=retriever,
        model=model,
        tools=tools,
        tracer=JsonlTracer(settings.trace_path),
        memory=ConversationStore(settings.memory_path),
    )
    return Runtime(settings, store, ingestion, retriever, agent)
