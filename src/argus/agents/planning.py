from __future__ import annotations

import re
from enum import Enum


class Route(str, Enum):
    DIRECT = "direct"
    KNOWLEDGE = "knowledge"
    HYBRID = "hybrid"


class RoutePlanner:
    _greeting = re.compile(r"^\s*(hi|hello|hey|help|what can you do)[?!.\s]*$", re.I)
    _data_terms = re.compile(
        r"\b(dataset|experiment|animal|session|trial|table|column|photometry|behavior)\b",
        re.I,
    )

    def plan(self, question: str, *, dataset_tool_available: bool) -> Route:
        if self._greeting.match(question):
            return Route.DIRECT
        if dataset_tool_available and self._data_terms.search(question):
            return Route.HYBRID
        return Route.KNOWLEDGE

