from __future__ import annotations

import re

from argus.knowledge import Chunk, Document
from argus.knowledge.models import stable_id

_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_WORD = re.compile(r"\S+")


class RecursiveChunker:
    """Split documents on structure first, then use overlapping word windows."""

    def __init__(self, chunk_size: int = 320, overlap: int = 48) -> None:
        if chunk_size < 32:
            raise ValueError("chunk_size must be at least 32 words")
        if overlap < 0 or overlap >= chunk_size:
            raise ValueError("overlap must satisfy 0 <= overlap < chunk_size")
        self.chunk_size = chunk_size
        self.overlap = overlap

    def split(self, document: Document) -> list[Chunk]:
        sections = self._sections(document.content)
        chunks: list[Chunk] = []
        search_from = 0
        for section, body in sections:
            for piece in self._windows(body):
                start = document.content.find(piece, search_from)
                if start < 0:
                    start = document.content.find(piece)
                start = max(start, 0)
                end = start + len(piece)
                ordinal = len(chunks)
                chunks.append(
                    Chunk(
                        id=stable_id("chk", document.id, ordinal, piece),
                        document_id=document.id,
                        text=piece,
                        ordinal=ordinal,
                        start_char=start,
                        end_char=end,
                        token_count=len(_WORD.findall(piece)),
                        source=document.source,
                        title=document.title,
                        section=section,
                        metadata=dict(document.metadata),
                    )
                )
                search_from = max(start, end - 256)
        return chunks

    @staticmethod
    def _sections(text: str) -> list[tuple[str, str]]:
        sections: list[tuple[str, str]] = []
        heading = ""
        body: list[str] = []
        for line in text.splitlines():
            match = _HEADING.match(line)
            if match:
                if any(part.strip() for part in body):
                    sections.append((heading, "\n".join(body).strip()))
                heading = match.group(2).strip()
                body = []
            else:
                body.append(line)
        if any(part.strip() for part in body):
            sections.append((heading, "\n".join(body).strip()))
        return sections or [("", text.strip())]

    def _windows(self, text: str) -> list[str]:
        words = list(_WORD.finditer(text))
        if len(words) <= self.chunk_size:
            return [text.strip()] if text.strip() else []
        result: list[str] = []
        step = self.chunk_size - self.overlap
        for offset in range(0, len(words), step):
            window = words[offset : offset + self.chunk_size]
            if not window:
                break
            result.append(text[window[0].start() : window[-1].end()].strip())
            if offset + self.chunk_size >= len(words):
                break
        return result
