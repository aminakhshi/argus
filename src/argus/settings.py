from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _project_env() -> dict[str, str]:
    cwd = Path.cwd().resolve()
    for directory in (cwd, *cwd.parents):
        path = directory / ".env"
        if not path.is_file():
            continue
        values: dict[str, str] = {}
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip('"').strip("'")
        return values
    return {}


@dataclass(frozen=True, slots=True)
class Settings:
    index_path: Path = Path(".argus/index.sqlite3")
    trace_path: Path = Path(".argus/traces.jsonl")
    memory_path: Path = Path(".argus/memory.sqlite3")
    model_provider: str = "local"
    chat_model: str = "gpt-5-mini"
    embedding_provider: str = "local"
    embedding_model: str = "text-embedding-3-small"
    api_key: str = ""
    data_root: Path = Path("data")
    source_root: Path = Path(".")

    @classmethod
    def from_env(cls) -> "Settings":
        dotenv = _project_env()

        def value(key: str, default: str) -> str:
            return os.environ.get(key, dotenv.get(key, default))

        return cls(
            index_path=Path(value("ARGUS_INDEX_PATH", ".argus/index.sqlite3")),
            trace_path=Path(value("ARGUS_TRACE_PATH", ".argus/traces.jsonl")),
            memory_path=Path(value("ARGUS_MEMORY_PATH", ".argus/memory.sqlite3")),
            model_provider=value("ARGUS_MODEL_PROVIDER", "local").lower(),
            chat_model=value("ARGUS_CHAT_MODEL", "gpt-5-mini"),
            embedding_provider=value("ARGUS_EMBEDDING_PROVIDER", "local").lower(),
            embedding_model=value(
                "ARGUS_EMBEDDING_MODEL", "text-embedding-3-small"
            ),
            api_key=value("ARGUS_API_KEY", ""),
            data_root=Path(value("ARGUS_DATA_ROOT", "data")),
            source_root=Path(value("ARGUS_SOURCE_ROOT", ".")),
        )
