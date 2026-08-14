from __future__ import annotations

import re
from collections.abc import Sequence

_SPACE = re.compile(r"\s+")
_PRONOUN = re.compile(r"\b(it|that|those|they|this|these)\b", re.IGNORECASE)


class QueryRewriter:
    """Create bounded retrieval queries without spending an LLM call."""

    def rewrite(self, query: str, history: Sequence[str] = ()) -> list[str]:
        cleaned = _SPACE.sub(" ", query).strip()
        if not cleaned:
            raise ValueError("query cannot be empty")
        queries = [cleaned]
        if history and _PRONOUN.search(cleaned):
            context = _SPACE.sub(" ", history[-1]).strip()
            if context:
                queries.append(f"{context} {cleaned}")
        without_filler = re.sub(
            r"\b(please|could you|would you|tell me|explain|what is|what are)\b",
            " ",
            cleaned,
            flags=re.IGNORECASE,
        )
        without_filler = _SPACE.sub(" ", without_filler).strip(" ?.!")
        if without_filler and without_filler.lower() != cleaned.lower():
            queries.append(without_filler)
        return list(dict.fromkeys(queries))[:3]

