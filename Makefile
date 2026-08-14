.PHONY: install test test-rag lint eval serve

install:
	python -m pip install -e ".[rag,api,science,dev]"

test:
	python -m pytest -q

test-rag:
	python -m pytest tests/rag -q

lint:
	python -m ruff check src/argus/agents src/argus/api src/argus/embeddings \
		src/argus/evaluation src/argus/ingestion src/argus/knowledge \
		src/argus/models src/argus/retrieval src/argus/safety src/argus/telemetry \
		src/argus/tools tests/rag

eval:
	argus ingest README.md
	argus ingest docs/architecture
	argus ingest docs/guides/RAG_EVALUATION.md
	argus eval evals/argus_smoke.jsonl --min-source-recall 0.9 \
		--min-term-recall 0.6 --min-citation-rate 1.0

serve:
	argus serve --host 0.0.0.0 --port 8000
