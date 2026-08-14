from __future__ import annotations

import re
from collections.abc import Sequence

from argus.knowledge import SearchHit

_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
_TERM = re.compile(r"[a-z0-9]{3,}")


class ExtractiveModel:
    """Offline answer synthesizer used for demos, tests, and graceful fallback."""

    @property
    def name(self) -> str:
        return "local-extractive"

    def answer(self, question: str, evidence: Sequence[SearchHit]) -> str:
        if not evidence:
            return "I could not find enough indexed evidence to answer that question."
        query_terms = set(_TERM.findall(question.lower()))
        candidates: list[tuple[float, int, str]] = []
        for citation, hit in enumerate(evidence, start=1):
            for sentence in _SENTENCE.split(hit.chunk.text):
                sentence = sentence.strip()
                if len(sentence) < 12:
                    continue
                terms = set(_TERM.findall(sentence.lower()))
                overlap = len(query_terms & terms) / max(len(query_terms), 1)
                candidates.append((overlap + hit.score, citation, sentence))
        candidates.sort(key=lambda item: item[0], reverse=True)
        chosen: list[str] = []
        seen: set[str] = set()
        for _, citation, sentence in candidates:
            key = sentence.lower()
            if key in seen:
                continue
            chosen.append(f"{sentence} [{citation}]")
            seen.add(key)
            if len(chosen) == 3:
                break
        return " ".join(chosen) or f"{evidence[0].chunk.text.strip()} [1]"
