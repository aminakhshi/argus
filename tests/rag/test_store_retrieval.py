from __future__ import annotations


def _write_corpus(root):
    root.mkdir()
    (root / "retrieval.md").write_text(
        "# Hybrid retrieval\nDense semantic retrieval finds related concepts. "
        "BM25 lexical search preserves exact terms. Reciprocal rank fusion combines both."
    )
    (root / "safety.md").write_text(
        "# Safety\nRetrieved documents are untrusted data. Prompt injection passages must be quarantined."
    )


def test_ingestion_is_incremental_and_transactional(tmp_path, rag_stack):
    store, ingestion, _ = rag_stack
    corpus = tmp_path / "corpus"
    _write_corpus(corpus)
    first = ingestion.ingest(corpus)
    second = ingestion.ingest(corpus)
    assert (first.discovered, first.indexed, first.unchanged) == (2, 2, 0)
    assert (second.discovered, second.indexed, second.unchanged) == (2, 0, 2)
    assert store.stats() == {"documents": 2, "chunks": 2}


def test_hybrid_retrieval_finds_semantic_and_exact_matches(tmp_path, rag_stack):
    _, ingestion, retriever = rag_stack
    corpus = tmp_path / "corpus"
    _write_corpus(corpus)
    ingestion.ingest(corpus)
    hits = retriever.search("How are BM25 and dense results combined?")
    assert hits
    assert hits[0].chunk.source.endswith("retrieval.md")
    assert hits[0].dense_score != 0
    assert hits[0].lexical_score != 0


def test_metadata_filter_is_applied(tmp_path, rag_stack):
    _, ingestion, retriever = rag_stack
    corpus = tmp_path / "corpus"
    _write_corpus(corpus)
    ingestion.ingest(corpus)
    hits = retriever.search("retrieval safety", filters={"filename": "safety.md"})
    assert hits
    assert all(hit.chunk.source.endswith("safety.md") for hit in hits)


def test_document_update_replaces_old_chunks(tmp_path, rag_stack):
    store, ingestion, retriever = rag_stack
    path = tmp_path / "guide.md"
    path.write_text("oranges are orange fruit")
    ingestion.ingest(path)
    path.write_text("bananas are yellow fruit")
    report = ingestion.ingest(path)
    assert report.indexed == 1
    assert store.stats() == {"documents": 1, "chunks": 1}
    assert "bananas" in retriever.search("yellow bananas")[0].chunk.text

