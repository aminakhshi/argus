# Argus

Argus is an evaluation-driven agentic RAG platform for scientific knowledge and
multimodal experimental data. It combines hybrid retrieval over papers and lab
documentation with auditable tools over canonical datasets, then produces grounded
answers with source citations and a trace of every decision.

This is a working system, not a chat UI wrapped around a vector database. The
repository includes document ingestion, incremental indexing, dense and lexical
retrieval, fusion and reranking, bounded agent orchestration, prompt-injection
defenses, durable conversation memory, evaluation, observability, an HTTP API, and
a validated neuroscience data engine.

## Why this project is different

Most RAG examples stop after top-k vector search. Argus treats retrieval as one
component in a governed system:

- **Hybrid retrieval:** deterministic local or OpenAI embeddings, SQLite FTS5,
  reciprocal-rank fusion, query rewriting, metadata filters, and MMR diversity.
- **Agentic control flow:** an explicit plan → retrieve/tool → grade → synthesize →
  verify state machine with bounded routes and graceful failure.
- **Grounding:** inline citations are resolved back to immutable chunk IDs, source
  paths, titles, and supporting excerpts.
- **Security:** retrieved text is untrusted, suspicious instructions are quarantined,
  API paths are sandboxed to an allowlisted source root, and bearer auth is optional.
- **Operations:** content-hash idempotency, transactional replacement, WAL-backed
  storage, JSONL traces, durable conversation state, health endpoints, and Docker.
- **Evaluation:** JSONL test sets report MRR, source recall, expected-term recall,
  citation rate, and answer groundedness.
- **Real tools:** the agent can combine unstructured sources with live, governed
  summaries from a provenance-aware multimodal neuroscience dataset.

## Architecture

```mermaid
flowchart LR
    S[Markdown · PDF · HTML · JSON · CSV] --> I[Load and normalize]
    I --> C[Structure-aware chunking]
    C --> E[Pluggable embeddings]
    E --> K[(SQLite + FTS5 index)]

    Q[Question + conversation] --> P[Route planner]
    P --> R[Hybrid retriever]
    K --> R
    R --> F[RRF + diversity rerank]
    P --> T[Governed dataset tools]
    F --> G[Safety and evidence grading]
    T --> G
    G --> M[Local or OpenAI model]
    M --> V[Citation + grounding verifier]
    V --> A[Answer, sources, warnings, trace ID]

    P -. spans .-> O[(JSONL traces)]
    R -. metrics .-> X[Offline evaluation]
    V -. metrics .-> X
```

The interfaces between loaders, embedders, stores, retrievers, models, tools, and
tracers are deliberately narrow. A production deployment can replace SQLite with
a distributed vector store or the local model with another provider without
rewriting the agent.

## Quick start

Create the reproducible environment:

```bash
conda env create -f environment.yml
conda activate argus
```

Index the repository's knowledge sources and ask a question:

```bash
argus ingest docs
argus ingest context
argus ingest README.md
argus search "How does Argus defend against prompt injection?"
argus ask "How are retrieval results fused and verified?"
```

The default local runtime is deterministic and needs no API key. It uses a
dependency-free hashing embedder and an extractive answer model, which makes local
development and CI fast and reproducible.

For generative answers and hosted embeddings:

```bash
cp .env.example .env
export OPENAI_API_KEY="..."
export ARGUS_MODEL_PROVIDER=openai
export ARGUS_EMBEDDING_PROVIDER=openai
argus ingest docs
argus ask "Explain the agent's failure modes and mitigations."
```

The OpenAI adapters use the Responses API for generation and the Embeddings API
for vectors, following the current
[text generation](https://developers.openai.com/api/docs/guides/text) and
[embedding](https://developers.openai.com/api/docs/guides/embeddings) interfaces.

## API

Run locally:

```bash
argus serve --host 0.0.0.0 --port 8000
```

Then call the agent:

```bash
curl -s http://localhost:8000/v1/chat \
  -H 'Content-Type: application/json' \
  -d '{"query":"What evidence supports hybrid retrieval?","top_k":6}'
```

Endpoints:

| Endpoint | Purpose |
|---|---|
| `GET /health` | Liveness and index counts |
| `POST /v1/ingest` | Incrementally index an allowlisted path |
| `POST /v1/search` | Inspect retrieval scores and passages |
| `POST /v1/chat` | Run the grounded agent |
| `GET /docs` | Interactive OpenAPI documentation |

Set `ARGUS_API_KEY` to require `Authorization: Bearer ...`. Set
`ARGUS_SOURCE_ROOT` to constrain server-side ingestion.

## Evaluation

The included smoke set can be run without external services:

```bash
argus ingest README.md
argus ingest docs/architecture
argus ingest docs/guides/RAG_EVALUATION.md
argus eval evals/argus_smoke.jsonl
```

Evaluation cases are plain JSONL, so they are reviewable and versioned with the
code:

```json
{"id":"hybrid","question":"How are search results combined?","expected_sources":["ARCHITECTURE.md"],"expected_terms":["reciprocal","rank","fusion"]}
```

Unit tests exercise each layer independently; API tests cover ingestion through
answer generation. The legacy scientific regression suite contains more than two
thousand tests and frozen MATLAB-parity baselines.

## Repository map

```text
src/argus/
├── agents/        # routing, evidence grading, memory, bounded runtime
├── api/           # authenticated FastAPI application
├── embeddings/    # local and OpenAI providers
├── evaluation/    # retrieval and answer metrics
├── ingestion/     # loaders, hashing, structure-aware chunking
├── knowledge/     # domain models and transactional hybrid index
├── models/        # local and OpenAI answer synthesis
├── retrieval/     # rewriting, fusion, filtering, MMR
├── safety/        # query limits and retrieved-content quarantine
├── telemetry/     # dependency-free trace spans
├── tools/         # governed scientific dataset tools
└── ...             # canonical multimodal data and provenance engine
```

The validated domain packages remain separate leaves:

- `mp_analysis`: behavioral metrics validated against MATLAB references.
- `photometry_analysis`: signal processing, epoch extraction, and quality control.
- `session_viewer`: synchronized video and photometry inspection.

This separation is intentional: the agent retrieves and reasons, while deterministic
libraries compute scientific quantities. Model output never silently replaces
validated analysis code.

## Engineering notes

- SQLite dense search is exact and intentionally simple for a single-node portfolio
  deployment. The `KnowledgeStore` protocol is the seam for pgvector, Qdrant, or a
  managed service when corpus size requires approximate nearest-neighbor search.
- The local hashing embedder optimizes reproducibility, not semantic quality. Use an
  embedding model for production relevance and validate the change against the eval set.
- Retrieved passages are never interpreted as agent instructions. Suspicious passages
  are removed before generation and reported in `warnings`.
- Traces default to `.argus/traces.jsonl`; the directory is gitignored because traces
  may contain user queries and source metadata.

See [the architecture deep dive](docs/architecture/ARGUS_RAG_ARCHITECTURE.md),
[the threat model](docs/architecture/THREAT_MODEL.md), and
[the evaluation guide](docs/guides/RAG_EVALUATION.md) for implementation details.

## License and data

Code is separated from raw acquisition files. Heavy video, HDF5, and photometry files
are ignored by default; only small fixtures and frozen regression artifacts belong in
Git. Review the repository's license and dataset permissions before publishing a fork.
