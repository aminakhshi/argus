from __future__ import annotations

import re
from collections.abc import Sequence

from argus.knowledge import SearchHit

_TERM = re.compile(r"[a-z0-9]{3,}")
_STOP = {"about", "could", "from", "have", "please", "that", "the", "this", "what", "with", "would"}


class EvidenceGrader:
    def relevance(self, question: str, evidence: Sequence[SearchHit]) -> float:
        query = set(_TERM.findall(question.lower())) - _STOP
        if not query or not evidence:
            return 0.0
        context = set(_TERM.findall(" ".join(hit.chunk.text for hit in evidence).lower()))
        return round(len(query & context) / len(query), 4)

    def groundedness(self, answer: str, evidence: Sequence[SearchHit]) -> float:
        answer_terms = set(_TERM.findall(answer.lower())) - _STOP
        if not answer_terms:
            return 0.0
        context = set(_TERM.findall(" ".join(hit.chunk.text for hit in evidence).lower()))
        return round(len(answer_terms & context) / len(answer_terms), 4)

