from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from argus.embeddings import Embedder
from argus.knowledge.sqlite import SQLiteKnowledgeStore

from .chunking import RecursiveChunker
from .loaders import DocumentLoader


@dataclass(frozen=True, slots=True)
class IngestionReport:
    discovered: int
    indexed: int
    unchanged: int
    chunks: int
    failures: tuple[str, ...] = ()


class IngestionPipeline:
    def __init__(
        self,
        *,
        store: SQLiteKnowledgeStore,
        embedder: Embedder,
        loader: DocumentLoader | None = None,
        chunker: RecursiveChunker | None = None,
    ) -> None:
        self.store = store
        self.embedder = embedder
        self.loader = loader or DocumentLoader()
        self.chunker = chunker or RecursiveChunker()

    def ingest(self, source: str | Path, *, recursive: bool = True) -> IngestionReport:
        discovered = indexed = unchanged = chunk_count = 0
        failures: list[str] = []
        try:
            documents = self.loader.load_many(source, recursive=recursive)
            for document in documents:
                discovered += 1
                try:
                    chunks = self.chunker.split(document)
                    vectors = self.embedder.embed([chunk.text for chunk in chunks])
                    changed = self.store.upsert(
                        document, chunks, vectors, embedder=self.embedder.name
                    )
                    if changed:
                        indexed += 1
                        chunk_count += len(chunks)
                    else:
                        unchanged += 1
                except Exception as exc:  # one malformed file must not abort a batch
                    failures.append(f"{document.source}: {type(exc).__name__}: {exc}")
        except Exception as exc:
            failures.append(f"{source}: {type(exc).__name__}: {exc}")
        return IngestionReport(discovered, indexed, unchanged, chunk_count, tuple(failures))

