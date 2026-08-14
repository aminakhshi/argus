from __future__ import annotations

import json
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol


@dataclass(slots=True)
class Span:
    trace_id: str
    name: str
    started_at: float
    ended_at: float = 0.0
    attributes: dict[str, Any] = field(default_factory=dict)
    error: str = ""

    @property
    def duration_ms(self) -> float:
        end = self.ended_at or time.time()
        return round((end - self.started_at) * 1000, 3)


class Tracer(Protocol):
    def new_trace_id(self) -> str: ...
    def span(self, trace_id: str, name: str, **attributes: Any) -> Any: ...


class JsonlTracer:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def new_trace_id(self) -> str:
        return f"trace_{uuid.uuid4().hex}"

    @contextmanager
    def span(self, trace_id: str, name: str, **attributes: Any) -> Iterator[Span]:
        span = Span(trace_id, name, time.time(), attributes=attributes)
        try:
            yield span
        except Exception as exc:
            span.error = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            span.ended_at = time.time()
            payload = {**asdict(span), "duration_ms": span.duration_ms}
            with self._lock, self.path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(payload, sort_keys=True, default=str) + "\n")


class NullTracer:
    def new_trace_id(self) -> str:
        return f"trace_{uuid.uuid4().hex}"

    @contextmanager
    def span(self, trace_id: str, name: str, **attributes: Any) -> Iterator[Span]:
        yield Span(trace_id, name, time.time(), attributes=attributes)

