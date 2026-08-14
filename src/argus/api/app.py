import hmac
from dataclasses import asdict
from pathlib import Path

from argus.agents import AgentRequest
from argus.bootstrap import Runtime, build_runtime
from argus.settings import Settings


def create_app(settings: Settings | None = None, *, runtime: Runtime | None = None):
    try:
        from fastapi import Depends, FastAPI, Header, HTTPException
        from pydantic import BaseModel, Field
    except ImportError as exc:
        raise RuntimeError("The API requires `pip install argus[api]`") from exc

    runtime = runtime or build_runtime(settings)
    config = runtime.settings

    class IngestBody(BaseModel):
        path: str
        recursive: bool = True

    class SearchBody(BaseModel):
        query: str = Field(min_length=1, max_length=20_000)
        top_k: int = Field(default=6, ge=1, le=30)
        filters: dict[str, object] | None = None

    class ChatBody(SearchBody):
        conversation_id: str = Field(default="", max_length=128)

    def authenticate(authorization: str | None = Header(default=None)) -> None:
        if not config.api_key:
            return
        expected = f"Bearer {config.api_key}"
        if authorization is None or not hmac.compare_digest(authorization, expected):
            raise HTTPException(status_code=401, detail="invalid API key")

    app = FastAPI(
        title="Argus Agentic RAG API",
        version="1.0.0",
        description="Grounded retrieval and governed scientific-data tools.",
    )

    @app.get("/health")
    def health() -> dict[str, object]:
        return {"status": "ok", "index": runtime.store.stats()}

    @app.post("/v1/ingest", dependencies=[Depends(authenticate)])
    def ingest(body: IngestBody) -> dict[str, object]:
        source = Path(body.path).expanduser().resolve()
        allowed = config.source_root.expanduser().resolve()
        if not source.is_relative_to(allowed):
            raise HTTPException(status_code=403, detail="path is outside ARGUS_SOURCE_ROOT")
        return asdict(runtime.ingestion.ingest(source, recursive=body.recursive))

    @app.post("/v1/search", dependencies=[Depends(authenticate)])
    def search(body: SearchBody) -> dict[str, object]:
        hits = runtime.retriever.search(
            body.query, top_k=body.top_k, filters=body.filters
        )
        return {
            "hits": [
                {
                    "chunk_id": hit.chunk.id,
                    "source": hit.chunk.source,
                    "title": hit.chunk.title,
                    "section": hit.chunk.section,
                    "text": hit.chunk.text,
                    "score": hit.score,
                    "dense_score": hit.dense_score,
                    "lexical_score": hit.lexical_score,
                }
                for hit in hits
            ]
        }

    @app.post("/v1/chat", dependencies=[Depends(authenticate)])
    def chat(body: ChatBody) -> dict[str, object]:
        answer = runtime.agent.ask(
            AgentRequest(
                body.query,
                conversation_id=body.conversation_id,
                filters=body.filters,
                top_k=body.top_k,
            )
        )
        return asdict(answer)

    return app
