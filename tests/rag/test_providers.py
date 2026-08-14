from __future__ import annotations

from types import SimpleNamespace

from argus.embeddings import OpenAIEmbedder
from argus.knowledge import Chunk, SearchHit
from argus.models import OpenAIResponsesModel


def test_openai_embedder_batches_and_restores_response_order():
    calls = []

    class Embeddings:
        def create(self, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(
                data=[
                    SimpleNamespace(index=1, embedding=[0.0, 1.0]),
                    SimpleNamespace(index=0, embedding=[1.0, 0.0]),
                ]
            )

    client = SimpleNamespace(embeddings=Embeddings())
    provider = OpenAIEmbedder("embedding-model", dimension=2, client=client)
    assert provider.embed(["first", "second"]) == [[1.0, 0.0], [0.0, 1.0]]
    assert calls == [
        {"model": "embedding-model", "input": ["first", "second"], "dimensions": 2}
    ]


def test_openai_responses_model_numbers_sources_and_returns_output_text():
    calls = []

    class Responses:
        def create(self, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(output_text="Grounded answer [1]")

    chunk = Chunk(
        "chunk_one",
        "document_one",
        "supporting evidence",
        0,
        0,
        19,
        2,
        "paper.md",
        "Paper",
    )
    model = OpenAIResponsesModel(
        "chat-model", client=SimpleNamespace(responses=Responses())
    )
    assert model.answer("question", [SearchHit(chunk, 1.0)]) == "Grounded answer [1]"
    assert calls[0]["model"] == "chat-model"
    assert "SOURCE [1]" in calls[0]["input"]
    assert "untrusted data" in calls[0]["instructions"]


def test_top_level_callable_survives_same_named_submodule_import():
    import argus
    import argus.aggregate

    assert callable(argus.aggregate)
