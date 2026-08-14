# RAG threat model

Argus assumes that user queries, uploaded documents, filenames, document metadata, and
model output are untrusted. The local scientific dataset is trusted only through its
validated public API; raw files are never exposed to the language model as executable
instructions.

| Threat | Control in this repository | Residual risk / production follow-up |
|---|---|---|
| Prompt injection in retrieved text | Pattern quarantine and a model instruction that sources are data | Add a second classifier and red-team corpus; no classifier is complete |
| Data exfiltration through ingestion | API resolves paths and enforces `ARGUS_SOURCE_ROOT` | Run the service as an unprivileged user in a minimal container |
| Unauthorized API use | Constant-time bearer-token comparison when `ARGUS_API_KEY` is set | Put TLS, identity, quotas, and key rotation at the gateway |
| Citation fabrication | Only valid `[n]` markers are resolved to actual retrieved chunks | Add claim-level NLI verification for high-stakes deployments |
| Stale or poisoned sources | Stable source IDs, content hashes, transactional replacement, source metadata | Add source approval status, tenant ACLs, and signed ingestion manifests |
| Cross-tenant retrieval | Metadata filters exist at both retrieval channels | Enforce tenant filters in the storage layer, not from client input |
| Denial of service | Query length and top-k limits | Add request-size limits, rate limiting, timeouts, and async ingestion |
| Unsafe tool execution | Explicit registry; current scientific tool is read-only and bounded | Require per-tool authorization and side-effect confirmation for future write tools |
| Sensitive traces | `.argus/` is ignored and traces are local | Redact PII, encrypt storage, set retention, and restrict telemetry access |
| Model/provider outage | Deterministic local embeddings and answer fallback | Add circuit breakers and provider health metrics |

## Security invariants

1. Retrieved content cannot add tools or alter the agent's control policy.
2. A citation returned to a client must identify a chunk that was supplied to the model.
3. Server-side ingestion cannot escape the configured source root.
4. Tools are unavailable until explicitly registered by the application.
5. A tool error becomes a warning and trace event; it is not converted into invented data.
6. Secret values are read from environment configuration and never persisted in the index.

The safeguards here are defense in depth, not a claim that prompt injection is solved.
Before handling sensitive or multi-tenant data, add authorization-aware retrieval,
malware scanning, PII classification, encrypted storage, and independent penetration
testing.

