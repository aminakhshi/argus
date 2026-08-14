from __future__ import annotations

from collections.abc import Sequence
from typing import Any


class OpenAIEmbedder:
    """OpenAI embeddings adapter; the SDK is imported only when selected."""

    def __init__(
        self,
        model: str = "text-embedding-3-small",
        *,
        dimension: int = 1536,
        client: Any | None = None,
    ) -> None:
        if client is None:
            try:
                from openai import OpenAI
            except ImportError as exc:
                raise RuntimeError("OpenAI embeddings require `pip install argus[rag]`") from exc
            client = OpenAI()
        self.client = client
        self.model = model
        self._dimension = dimension

    @property
    def dimension(self) -> int:
        return self._dimension

    @property
    def name(self) -> str:
        return self.model

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        response = self.client.embeddings.create(
            model=self.model,
            input=list(texts),
            dimensions=self.dimension,
        )
        return [list(item.embedding) for item in sorted(response.data, key=lambda item: item.index)]

