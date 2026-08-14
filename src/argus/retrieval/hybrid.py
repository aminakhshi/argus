from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from argus.embeddings import Embedder
from argus.knowledge import SearchHit
from argus.knowledge.sqlite import SQLiteKnowledgeStore

from .query import QueryRewriter


@dataclass(frozen=True, slots=True)
class RetrievalConfig:
    top_k: int = 6
    candidate_k: int = 24
    dense_weight: float = 0.55
    lexical_weight: float = 0.45
    rrf_constant: int = 60
    diversity: float = 0.25
    min_score: float = 0.0

    def __post_init__(self) -> None:
        if self.top_k < 1 or self.candidate_k < self.top_k:
            raise ValueError("candidate_k must be at least top_k >= 1")
        if not 0 <= self.diversity <= 1:
            raise ValueError("diversity must be between 0 and 1")


class HybridRetriever:
    def __init__(
        self,
        *,
        store: SQLiteKnowledgeStore,
        embedder: Embedder,
        config: RetrievalConfig | None = None,
        rewriter: QueryRewriter | None = None,
    ) -> None:
        self.store = store
        self.embedder = embedder
        self.config = config or RetrievalConfig()
        self.rewriter = rewriter or QueryRewriter()

    def search(
        self,
        query: str,
        *,
        history: Sequence[str] = (),
        filters: Mapping[str, object] | None = None,
        top_k: int | None = None,
    ) -> list[SearchHit]:
        limit = top_k or self.config.top_k
        queries = self.rewriter.rewrite(query, history)
        query_vectors = self.embedder.embed(queries)
        fused: dict[str, dict[str, object]] = {}
        for rewritten, vector in zip(queries, query_vectors, strict=True):
            dense = self.store.dense_search(
                vector, limit=self.config.candidate_k, filters=filters
            )
            lexical = self.store.lexical_search(
                rewritten, limit=self.config.candidate_k, filters=filters
            )
            self._accumulate(fused, dense, "dense", self.config.dense_weight)
            self._accumulate(fused, lexical, "lexical", self.config.lexical_weight)

        ranked = [
            SearchHit(
                chunk=item["hit"].chunk,
                score=float(item["score"]),
                dense_score=float(item["dense_score"]),
                lexical_score=float(item["lexical_score"]),
            )
            for item in fused.values()
            if float(item["score"]) >= self.config.min_score
        ]
        ranked.sort(key=lambda hit: (-hit.score, hit.chunk.id))
        diversified = self._mmr(ranked, limit)
        return [replace(hit, rank=rank) for rank, hit in enumerate(diversified, start=1)]

    def _accumulate(
        self,
        fused: dict[str, dict[str, object]],
        hits: Sequence[SearchHit],
        channel: str,
        weight: float,
    ) -> None:
        for rank, hit in enumerate(hits, start=1):
            item = fused.setdefault(
                hit.chunk.id,
                {"hit": hit, "score": 0.0, "dense_score": 0.0, "lexical_score": 0.0},
            )
            item["score"] = float(item["score"]) + weight / (
                self.config.rrf_constant + rank
            )
            item[f"{channel}_score"] = max(float(item[f"{channel}_score"]), hit.score)

    def _mmr(self, candidates: Sequence[SearchHit], limit: int) -> list[SearchHit]:
        if len(candidates) <= limit or self.config.diversity == 0:
            return list(candidates[:limit])
        candidate_vectors = self.embedder.embed([hit.chunk.text for hit in candidates])
        max_score = max(hit.score for hit in candidates) or 1.0
        selected: list[int] = []
        remaining = set(range(len(candidates)))
        while remaining and len(selected) < limit:
            best_index = max(
                remaining,
                key=lambda index: (
                    (1 - self.config.diversity) * (candidates[index].score / max_score)
                    - self.config.diversity
                    * max(
                        (self._cosine(candidate_vectors[index], candidate_vectors[chosen])
                         for chosen in selected),
                        default=0.0,
                    ),
                    -index,
                ),
            )
            selected.append(best_index)
            remaining.remove(best_index)
        return [candidates[index] for index in selected]

    @staticmethod
    def _cosine(left: Sequence[float], right: Sequence[float]) -> float:
        numerator = sum(a * b for a, b in zip(left, right, strict=True))
        left_norm = math.sqrt(sum(value * value for value in left)) or 1.0
        right_norm = math.sqrt(sum(value * value for value in right)) or 1.0
        return numerator / (left_norm * right_norm)
