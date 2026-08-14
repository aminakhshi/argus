from __future__ import annotations

from fastapi.testclient import TestClient

from argus.api import create_app
from argus.bootstrap import build_runtime
from argus.settings import Settings


def test_health_ingest_search_and_chat(tmp_path):
    settings = Settings(
        index_path=tmp_path / "index.sqlite3",
        trace_path=tmp_path / "traces.jsonl",
        memory_path=tmp_path / "memory.sqlite3",
        source_root=tmp_path,
        data_root=tmp_path / "missing-data",
    )
    runtime = build_runtime(settings)
    client = TestClient(create_app(runtime=runtime))
    source = tmp_path / "facts.md"
    source.write_text("Argus produces answers supported by inline citations.")

    assert client.get("/health").json()["status"] == "ok"
    ingested = client.post("/v1/ingest", json={"path": str(source)}).json()
    assert ingested["indexed"] == 1
    search = client.post("/v1/search", json={"query": "inline citations"}).json()
    assert search["hits"][0]["source"] == str(source)
    answer = client.post("/v1/chat", json={"query": "What does Argus produce?"}).json()
    assert answer["citations"]
    assert answer["trace_id"].startswith("trace_")


def test_api_key_and_source_root_are_enforced(tmp_path):
    settings = Settings(
        index_path=tmp_path / "index.sqlite3",
        trace_path=tmp_path / "traces.jsonl",
        memory_path=tmp_path / "memory.sqlite3",
        source_root=tmp_path / "allowed",
        data_root=tmp_path / "missing-data",
        api_key="secret",
    )
    runtime = build_runtime(settings)
    client = TestClient(create_app(runtime=runtime))
    response = client.post("/v1/search", json={"query": "anything"})
    assert response.status_code == 401
    response = client.post(
        "/v1/ingest",
        headers={"Authorization": "Bearer secret"},
        json={"path": str(tmp_path)},
    )
    assert response.status_code == 403

