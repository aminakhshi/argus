# Contributing to Argus

Create a focused branch and install the editable development environment:

```bash
python -m pip install -e ".[rag,api,science,dev]"
make lint
make test-rag
make eval
```

Changes to chunking, embeddings, fusion, reranking, prompts, citations, or guardrails
must include an evaluation comparison. Add cases for newly supported behavior and for
the failure mode that motivated the change.

Provider integrations should implement an existing protocol rather than introduce
vendor objects into agent state. Keep an offline test double and never require an API
key in CI.

Scientific changes must preserve the `Dataset` boundary and frozen parity baselines.
Do not update a baseline merely to make a changed result pass; document and review the
scientific reason first.

Pull requests should describe:

- the user-visible outcome;
- the architecture or threat-model impact;
- tests and evaluation metrics before/after;
- migration or rollback requirements;
- any new data, secret, cost, or latency implications.

