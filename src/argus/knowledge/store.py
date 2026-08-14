from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Protocol

from .models import Chunk, Document, SearchHit


class KnowledgeStore(Protocol):
    def upsert(self, document: Document, chunks: Sequence[Chunk], vectors: Sequence[Sequence[float]], *, embedder: str) -> bool: ...

    def dense_search(self, vector: Sequence[float], *, limit: int, filters: Mapping[str, object] | None = None) -> list[SearchHit]: ...

    def lexical_search(self, query: str, *, limit: int, filters: Mapping[str, object] | None = None) -> list[SearchHit]: ...

    def stats(self) -> dict[str, int]: ...

