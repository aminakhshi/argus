from __future__ import annotations

import json
import math
import re
import sqlite3
import struct
from collections.abc import Mapping, Sequence
from pathlib import Path

from .models import Chunk, Document, SearchHit

_QUERY_TOKEN = re.compile(r"[\w-]+", re.UNICODE)
_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "how",
    "in", "is", "it", "of", "on", "or", "that", "the", "this", "to", "was",
    "what", "when", "where", "which", "who", "why", "with",
}


class SQLiteKnowledgeStore:
    """Transactional hybrid index backed by SQLite and FTS5."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS documents (
                    id TEXT PRIMARY KEY,
                    source TEXT NOT NULL UNIQUE,
                    title TEXT NOT NULL,
                    media_type TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS chunks (
                    id TEXT PRIMARY KEY,
                    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                    text TEXT NOT NULL,
                    ordinal INTEGER NOT NULL,
                    start_char INTEGER NOT NULL,
                    end_char INTEGER NOT NULL,
                    token_count INTEGER NOT NULL,
                    source TEXT NOT NULL,
                    title TEXT NOT NULL,
                    section TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    embedding BLOB NOT NULL,
                    embedding_dimension INTEGER NOT NULL,
                    embedder TEXT NOT NULL,
                    UNIQUE(document_id, ordinal)
                );
                CREATE INDEX IF NOT EXISTS idx_chunks_document ON chunks(document_id);
                CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
                    chunk_id UNINDEXED, text, title, section,
                    tokenize='porter unicode61'
                );
                """
            )

    def upsert(
        self,
        document: Document,
        chunks: Sequence[Chunk],
        vectors: Sequence[Sequence[float]],
        *,
        embedder: str,
    ) -> bool:
        if len(chunks) != len(vectors):
            raise ValueError("every chunk must have one embedding")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            previous = connection.execute(
                "SELECT id, content_hash FROM documents WHERE source = ?", (document.source,)
            ).fetchone()
            if previous and previous["content_hash"] == document.content_hash:
                return False
            if previous:
                old_ids = [
                    row[0]
                    for row in connection.execute(
                        "SELECT id FROM chunks WHERE document_id = ?", (previous["id"],)
                    )
                ]
                connection.executemany(
                    "DELETE FROM chunks_fts WHERE chunk_id = ?", ((item,) for item in old_ids)
                )
                connection.execute("DELETE FROM documents WHERE id = ?", (previous["id"],))
            connection.execute(
                """INSERT INTO documents
                   (id, source, title, media_type, content_hash, metadata_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    document.id,
                    document.source,
                    document.title,
                    document.media_type,
                    document.content_hash,
                    json.dumps(dict(document.metadata), sort_keys=True, default=str),
                    document.created_at,
                ),
            )
            for chunk, vector in zip(chunks, vectors, strict=True):
                packed = struct.pack(f"<{len(vector)}f", *vector)
                connection.execute(
                    """INSERT INTO chunks
                       (id, document_id, text, ordinal, start_char, end_char,
                        token_count, source, title, section, metadata_json,
                        embedding, embedding_dimension, embedder)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        chunk.id,
                        chunk.document_id,
                        chunk.text,
                        chunk.ordinal,
                        chunk.start_char,
                        chunk.end_char,
                        chunk.token_count,
                        chunk.source,
                        chunk.title,
                        chunk.section,
                        json.dumps(dict(chunk.metadata), sort_keys=True, default=str),
                        packed,
                        len(vector),
                        embedder,
                    ),
                )
                connection.execute(
                    "INSERT INTO chunks_fts(chunk_id, text, title, section) VALUES (?, ?, ?, ?)",
                    (chunk.id, chunk.text, chunk.title, chunk.section),
                )
        return True

    def dense_search(
        self,
        vector: Sequence[float],
        *,
        limit: int,
        filters: Mapping[str, object] | None = None,
    ) -> list[SearchHit]:
        if limit < 1:
            return []
        query_norm = math.sqrt(sum(value * value for value in vector)) or 1.0
        scored: list[tuple[float, sqlite3.Row]] = []
        with self._connect() as connection:
            for row in connection.execute("SELECT * FROM chunks"):
                if row["embedding_dimension"] != len(vector) or not self._matches(row, filters):
                    continue
                values = struct.unpack(
                    f"<{row['embedding_dimension']}f", row["embedding"]
                )
                norm = math.sqrt(sum(value * value for value in values)) or 1.0
                cosine = sum(
                    left * right for left, right in zip(vector, values, strict=True)
                ) / (
                    query_norm * norm
                )
                scored.append((cosine, row))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [
            SearchHit(chunk=self._chunk(row), score=score, dense_score=score, rank=rank)
            for rank, (score, row) in enumerate(scored[:limit], start=1)
        ]

    def lexical_search(
        self,
        query: str,
        *,
        limit: int,
        filters: Mapping[str, object] | None = None,
    ) -> list[SearchHit]:
        tokens = [
            token for token in _QUERY_TOKEN.findall(query.lower())
            if token not in _STOPWORDS
        ]
        if not tokens or limit < 1:
            return []
        match_query = " OR ".join(f'"{token}"' for token in tokens[:32])
        candidates: list[sqlite3.Row] = []
        with self._connect() as connection:
            rows = connection.execute(
                """SELECT c.*, bm25(chunks_fts, 0.0, 1.0, 0.4, 0.4) AS distance
                   FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.chunk_id
                   WHERE chunks_fts MATCH ? ORDER BY distance LIMIT ?""",
                (match_query, max(limit * 4, limit)),
            )
            for row in rows:
                if self._matches(row, filters):
                    candidates.append(row)
        return [
            SearchHit(
                chunk=self._chunk(row),
                score=1.0 / rank,
                lexical_score=1.0 / rank,
                rank=rank,
            )
            for rank, row in enumerate(candidates[:limit], start=1)
        ]

    def delete_source(self, source: str) -> bool:
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT id FROM documents WHERE source = ?", (source,)).fetchone()
            if not row:
                return False
            chunk_ids = connection.execute(
                "SELECT id FROM chunks WHERE document_id = ?", (row["id"],)
            ).fetchall()
            connection.executemany(
                "DELETE FROM chunks_fts WHERE chunk_id = ?", ((item["id"],) for item in chunk_ids)
            )
            connection.execute("DELETE FROM documents WHERE id = ?", (row["id"],))
            return True

    def stats(self) -> dict[str, int]:
        with self._connect() as connection:
            documents = connection.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
            chunks = connection.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        return {"documents": int(documents), "chunks": int(chunks)}

    @staticmethod
    def _matches(row: sqlite3.Row, filters: Mapping[str, object] | None) -> bool:
        if not filters:
            return True
        metadata = json.loads(row["metadata_json"])
        fields = {"source": row["source"], "title": row["title"], **metadata}
        return all(fields.get(key) == value for key, value in filters.items())

    @staticmethod
    def _chunk(row: sqlite3.Row) -> Chunk:
        return Chunk(
            id=row["id"],
            document_id=row["document_id"],
            text=row["text"],
            ordinal=row["ordinal"],
            start_char=row["start_char"],
            end_char=row["end_char"],
            token_count=row["token_count"],
            source=row["source"],
            title=row["title"],
            section=row["section"],
            metadata=json.loads(row["metadata_json"]),
        )
