from __future__ import annotations

import sqlite3
from pathlib import Path


class ConversationStore:
    """Minimal durable conversation history for multi-turn retrieval rewriting."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.path) as connection:
            connection.execute(
                """CREATE TABLE IF NOT EXISTS turns (
                    conversation_id TEXT NOT NULL,
                    ordinal INTEGER NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    trace_id TEXT NOT NULL,
                    PRIMARY KEY (conversation_id, ordinal)
                )"""
            )

    def history(self, conversation_id: str, *, limit: int = 8) -> list[str]:
        with sqlite3.connect(self.path) as connection:
            rows = connection.execute(
                """SELECT content FROM turns WHERE conversation_id = ?
                   ORDER BY ordinal DESC LIMIT ?""",
                (conversation_id, limit),
            ).fetchall()
        return [row[0] for row in reversed(rows)]

    def append(self, conversation_id: str, role: str, content: str, trace_id: str) -> None:
        with sqlite3.connect(self.path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            ordinal = connection.execute(
                "SELECT COALESCE(MAX(ordinal), -1) + 1 FROM turns WHERE conversation_id = ?",
                (conversation_id,),
            ).fetchone()[0]
            connection.execute(
                "INSERT INTO turns VALUES (?, ?, ?, ?, ?)",
                (conversation_id, ordinal, role, content, trace_id),
            )
