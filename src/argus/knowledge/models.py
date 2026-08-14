from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


def stable_id(prefix: str, *parts: object) -> str:
    material = "\x1f".join(str(part) for part in parts)
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()[:24]
    return f"{prefix}_{digest}"


@dataclass(frozen=True, slots=True)
class Document:
    id: str
    source: str
    content: str
    title: str = ""
    media_type: str = "text/plain"
    metadata: Mapping[str, Any] = field(default_factory=dict)
    content_hash: str = ""
    created_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )

    def __post_init__(self) -> None:
        if not self.content.strip():
            raise ValueError("document content cannot be empty")
        if not self.content_hash:
            digest = hashlib.sha256(self.content.encode("utf-8")).hexdigest()
            object.__setattr__(self, "content_hash", digest)

    @classmethod
    def create(
        cls,
        *,
        source: str,
        content: str,
        title: str = "",
        media_type: str = "text/plain",
        metadata: Mapping[str, Any] | None = None,
    ) -> Document:
        return cls(
            id=stable_id("doc", source),
            source=source,
            content=content,
            title=title,
            media_type=media_type,
            metadata=dict(metadata or {}),
        )


@dataclass(frozen=True, slots=True)
class Chunk:
    id: str
    document_id: str
    text: str
    ordinal: int
    start_char: int
    end_char: int
    token_count: int
    source: str
    title: str = ""
    section: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class SearchHit:
    chunk: Chunk
    score: float
    dense_score: float = 0.0
    lexical_score: float = 0.0
    rank: int = 0


@dataclass(frozen=True, slots=True)
class Citation:
    chunk_id: str
    source: str
    title: str
    quote: str
    score: float


@dataclass(frozen=True, slots=True)
class Answer:
    text: str
    citations: tuple[Citation, ...]
    trace_id: str
    route: str
    groundedness: float
    warnings: tuple[str, ...] = ()

