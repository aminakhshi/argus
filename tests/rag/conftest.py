from __future__ import annotations

import pytest

from argus.embeddings import HashingEmbedder
from argus.ingestion import IngestionPipeline, RecursiveChunker
from argus.knowledge.sqlite import SQLiteKnowledgeStore
from argus.retrieval import HybridRetriever, RetrievalConfig


@pytest.fixture
def rag_stack(tmp_path):
    store = SQLiteKnowledgeStore(tmp_path / "knowledge.sqlite3")
    embedder = HashingEmbedder(128)
    ingestion = IngestionPipeline(
        store=store,
        embedder=embedder,
        chunker=RecursiveChunker(chunk_size=40, overlap=8),
    )
    retriever = HybridRetriever(
        store=store,
        embedder=embedder,
        config=RetrievalConfig(top_k=3, candidate_k=8, diversity=0.1),
    )
    return store, ingestion, retriever

