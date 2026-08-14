from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from argus.knowledge import SearchHit

_INJECTION_PATTERNS = (
    re.compile(r"ignore (?:all |the )?(?:previous|prior|above) instructions", re.I),
    re.compile(r"(?:follow|obey|replace).{0,24}(?:system|developer) instructions", re.I),
    re.compile(r"reveal (?:your|the) (?:prompt|instructions|secrets?)", re.I),
    re.compile(r"act as (?:the )?system", re.I),
    re.compile(r"<\s*(?:system|assistant|tool)\s*>", re.I),
)


@dataclass(frozen=True, slots=True)
class GuardrailResult:
    safe: bool
    reason: str = ""


class Guardrail:
    def inspect_query(self, query: str) -> GuardrailResult:
        if not query.strip():
            return GuardrailResult(False, "empty query")
        if len(query) > 20_000:
            return GuardrailResult(False, "query exceeds the 20,000 character limit")
        return GuardrailResult(True)

    def filter_evidence(
        self, hits: Iterable[SearchHit]
    ) -> tuple[list[SearchHit], list[str]]:
        safe: list[SearchHit] = []
        warnings: list[str] = []
        for hit in hits:
            if any(pattern.search(hit.chunk.text) for pattern in _INJECTION_PATTERNS):
                warnings.append(f"quarantined possible prompt injection in {hit.chunk.id}")
            else:
                safe.append(hit)
        return safe, warnings
