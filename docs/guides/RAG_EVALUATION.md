# Evaluating Argus

RAG quality has at least two distinct failure surfaces: retrieval may miss the evidence,
or generation may mishandle evidence that was retrieved. Argus reports both.

## Case format

Evaluation data is JSONL with one reviewable case per line:

```json
{
  "id": "rrf-definition",
  "question": "Why does Argus use reciprocal-rank fusion?",
  "expected_sources": ["ARGUS_RAG_ARCHITECTURE.md"],
  "expected_terms": ["unrelated scales", "rank"]
}
```

`expected_sources` uses substrings so cases remain portable across machines. Expected
terms are deliberately sparse: they catch answer omissions without prescribing exact
wording.

## Metrics

- **MRR:** rank of the first expected source. This exposes ranking quality.
- **Source recall:** fraction of expected sources present in top-k.
- **Term recall:** fraction of required answer concepts present.
- **Citation rate:** fraction of answers with at least one resolvable citation.
- **Groundedness:** answer terms supported by retrieved evidence. This local lexical
  metric is fast and deterministic; a production system can add an NLI or model grader.

## Workflow

```bash
argus ingest docs/architecture
argus ingest docs/guides/RAG_EVALUATION.md
argus eval evals/argus_smoke.jsonl --top-k 6
```

Keep the evaluation corpus fixed and separate from documentation that contains demo
queries. Indexing those examples leaks benchmark wording into retrieval and can hide
real ranking regressions.

When changing chunk size, embedding model, fusion weights, prompts, or reranking,
compare the same frozen set before and after. Inspect individual failures; a higher
average can hide a regression on an important slice.

Recommended production slices include source type, language, query length, multi-hop
questions, temporal questions, acronym-heavy queries, prompt injections, absent answers,
and questions that require a structured-data tool.
