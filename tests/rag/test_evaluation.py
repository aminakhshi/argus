from __future__ import annotations

import json

from argus.agents import ArgusAgent
from argus.evaluation import Evaluator, load_cases
from argus.models import ExtractiveModel


def test_evaluation_reports_retrieval_answer_and_citation_metrics(tmp_path, rag_stack):
    _, ingestion, retriever = rag_stack
    source = tmp_path / "architecture.md"
    source.write_text("Hybrid retrieval combines dense and lexical search using rank fusion.")
    ingestion.ingest(source)
    cases_path = tmp_path / "cases.jsonl"
    cases_path.write_text(
        json.dumps(
            {
                "id": "retrieval",
                "question": "What does hybrid retrieval combine?",
                "expected_sources": ["architecture.md"],
                "expected_terms": ["dense", "lexical"],
            }
        )
        + "\n"
    )
    cases = load_cases(cases_path)
    report = Evaluator(
        retriever=retriever,
        agent=ArgusAgent(retriever=retriever, model=ExtractiveModel()),
    ).run(cases)
    assert report.cases == 1
    assert report.mean_reciprocal_rank == 1
    assert report.mean_source_recall == 1
    assert report.mean_term_recall == 1
    assert report.citation_rate == 1

