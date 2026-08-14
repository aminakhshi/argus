FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ARGUS_INDEX_PATH=/state/index.sqlite3 \
    ARGUS_MEMORY_PATH=/state/memory.sqlite3 \
    ARGUS_TRACE_PATH=/state/traces.jsonl \
    ARGUS_SOURCE_ROOT=/knowledge

RUN groupadd --system argus && useradd --system --gid argus --create-home argus
WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir ".[rag,api]"

RUN mkdir -p /state /knowledge && chown -R argus:argus /state /knowledge /app
USER argus

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2)"

CMD ["argus", "serve", "--host", "0.0.0.0", "--port", "8000"]
