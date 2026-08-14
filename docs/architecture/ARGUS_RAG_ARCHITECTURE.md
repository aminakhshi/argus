# Argus RAG architecture

## Design goals

Argus is designed around four properties that are easy to lose in prototype RAG
systems: evidence remains attributable, control flow remains bounded, offline behavior
is reproducible, and every provider is replaceable behind a small interface.

The local configuration is intentionally useful rather than a mock. It performs real
hybrid retrieval and produces extractive cited answers. Hosted embeddings and a
generative model improve recall and synthesis, but do not change the storage,
retrieval, citation, or evaluation contracts.

## Indexing path

1. `DocumentLoader` normalizes Markdown, text, HTML, JSON, CSV, and PDF inputs.
2. Every source receives a stable ID; content receives a SHA-256 digest.
3. `RecursiveChunker` respects Markdown headings before applying overlapping word
   windows. Each chunk records source offsets, section, ordinal, and inherited metadata.
4. An `Embedder` produces a vector for each chunk. The offline implementation uses
   signed feature hashing; the hosted adapter batches OpenAI Embeddings API calls.
5. `SQLiteKnowledgeStore.upsert` replaces a changed document and all of its chunks in
   one transaction. Unchanged hashes are skipped. Vectors and FTS rows cannot drift
   independently.

SQLite runs in WAL mode so reads are not blocked by ordinary indexing operations. FTS5
uses the Porter tokenizer. Dense search is exact cosine similarity, which provides a
correct and debuggable baseline for corpora that fit on one node.

## Retrieval path

`HybridRetriever` generates at most three query variants, embeds them in a batch, and
runs dense and lexical retrieval for each variant. It fuses ranked lists with weighted
reciprocal-rank fusion:

```text
score(document) = Σ channel_weight / (rrf_constant + rank)
```

RRF is used instead of directly averaging cosine and BM25 values because those scores
have unrelated scales. Metadata filters are applied in both channels. A final
maximal-marginal-relevance pass trades a configurable amount of relevance for passage
diversity, reducing repeated chunks from one source.

The index deliberately exposes both channel scores in search responses. When an eval
regresses, an engineer can determine whether the failure came from dense retrieval,
lexical retrieval, fusion, filtering, or reranking.

## Agent state machine

The runtime has an explicit, finite workflow:

The bounded agent executes validate, plan, retrieve, tool, grade, synthesize, and
verify stages. Each stage has one responsibility and produces inspectable state.

```text
validate query
    ↓
plan route ─── direct help response
    ↓
retrieve knowledge ─┐
                    ├─ hybrid route → run governed dataset tool
                    ↓
quarantine unsafe retrieved passages
    ↓
grade evidence coverage
    ↓
synthesize from numbered sources
    ↓
resolve citations + score groundedness + persist conversation
```

The planner does not grant the model arbitrary code execution. Tools are registered by
name, accept typed mappings, and return structured `ToolResult` values. The initial
dataset tool is read-only and uses the canonical `Dataset` boundary, including its flag
policies and provenance rules.

Agent warnings are part of the answer contract. A low-coverage retrieval, unavailable
tool, quarantined passage, or uncited generated answer is visible to clients instead of
being buried in server logs.

## Provider boundaries

| Interface | Local implementation | Hosted seam |
|---|---|---|
| `Embedder` | `HashingEmbedder` | `OpenAIEmbedder`, sentence transformer |
| `KnowledgeStore` | SQLite + FTS5 | pgvector, Qdrant, managed vector search |
| `LanguageModel` | `ExtractiveModel` | `OpenAIResponsesModel`, other provider |
| `Tracer` | JSONL spans | OpenTelemetry exporter |
| `AgentTool` | canonical dataset summary | search, SQL, service APIs |

There is no framework-specific object graph in persisted data. Documents, chunks,
vectors, conversations, and traces can be inspected with ordinary SQLite and JSON
tools.

## Reliability and operations

- Index writes are atomic per document and idempotent by content hash.
- API ingestion is constrained to `ARGUS_SOURCE_ROOT`.
- Conversation writes use monotonically increasing ordinals per conversation.
- Every agent request receives a trace ID and timed spans for plan, retrieve, tool, and
  generation stages.
- The offline path makes CI independent of network access, API quota, and model drift.
- A health endpoint reports both liveness and index cardinality.

## Scaling plan

The exact dense scan is the first component to replace when the corpus grows beyond a
single-node working set. That migration should implement `KnowledgeStore`, preserve
chunk IDs and metadata filters, and run the same evaluation set before rollout.

For higher request volume, move conversation state to Postgres or Redis, export spans
through OpenTelemetry, run ingestion as an asynchronous job, and add a queue-backed
dead-letter path. These are operational substitutions; the agent and evaluation
contracts do not change.
