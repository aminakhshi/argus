from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from argus.knowledge import SearchHit


class LanguageModel(Protocol):
    @property
    def name(self) -> str: ...

    def answer(self, question: str, evidence: Sequence[SearchHit]) -> str: ...

