from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from statistics import mean

from argus.agents import AgentRequest, ArgusAgent
from argus.retrieval import HybridRetriever


@dataclass(frozen=True, slots=True)
class EvalCase:
    id: str
    question: str
    expected_sources: tuple[str, ...] = ()
    expected_terms: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class CaseResult:
    id: str
    reciprocal_rank: float
    source_recall: float
    term_recall: float
    citation_count: int
    groundedness: float


@dataclass(frozen=True, slots=True)
class EvalReport:
    cases: int
    mean_reciprocal_rank: float
    mean_source_recall: float
    mean_term_recall: float
    mean_groundedness: float
    citation_rate: float
    results: tuple[CaseResult, ...]


def load_cases(path: str | Path) -> list[EvalCase]:
    cases: list[EvalCase] = []
    with Path(path).open(encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, start=1):
            if not line.strip():
                continue
            payload = json.loads(line)
            try:
                cases.append(
                    EvalCase(
                        id=str(payload["id"]),
                        question=str(payload["question"]),
                        expected_sources=tuple(payload.get("expected_sources", ())),
                        expected_terms=tuple(payload.get("expected_terms", ())),
                    )
                )
            except KeyError as exc:
                raise ValueError(f"missing {exc} on JSONL line {line_number}") from exc
    return cases


class Evaluator:
    def __init__(self, *, retriever: HybridRetriever, agent: ArgusAgent) -> None:
        self.retriever = retriever
        self.agent = agent

    def run(self, cases: Iterable[EvalCase], *, top_k: int = 6) -> EvalReport:
        results: list[CaseResult] = []
        for case in cases:
            hits = self.retriever.search(case.question, top_k=top_k)
            sources = [hit.chunk.source for hit in hits]
            relevant_ranks = [
                rank
                for rank, source in enumerate(sources, start=1)
                if any(expected in source for expected in case.expected_sources)
            ]
            reciprocal_rank = 1.0 / min(relevant_ranks) if relevant_ranks else 0.0
            found_sources = sum(
                any(expected in source for source in sources)
                for expected in case.expected_sources
            )
            source_recall = found_sources / max(len(case.expected_sources), 1)
            answer = self.agent.ask(AgentRequest(case.question, top_k=top_k))
            lowered = answer.text.lower()
            found_terms = sum(term.lower() in lowered for term in case.expected_terms)
            term_recall = found_terms / max(len(case.expected_terms), 1)
            results.append(
                CaseResult(
                    case.id,
                    reciprocal_rank,
                    source_recall,
                    term_recall,
                    len(answer.citations),
                    answer.groundedness,
                )
            )
        if not results:
            return EvalReport(0, 0.0, 0.0, 0.0, 0.0, 0.0, ())
        return EvalReport(
            len(results),
            mean(item.reciprocal_rank for item in results),
            mean(item.source_recall for item in results),
            mean(item.term_recall for item in results),
            mean(item.groundedness for item in results),
            mean(item.citation_count > 0 for item in results),
            tuple(results),
        )

