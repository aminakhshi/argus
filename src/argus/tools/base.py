from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True, slots=True)
class ToolResult:
    name: str
    content: str
    metadata: Mapping[str, Any]
    error: str = ""


class AgentTool(Protocol):
    name: str
    description: str

    def run(self, arguments: Mapping[str, Any]) -> ToolResult: ...


class ToolRegistry:
    def __init__(self, tools: list[AgentTool] | None = None) -> None:
        self._tools = {tool.name: tool for tool in tools or []}

    def register(self, tool: AgentTool) -> None:
        if tool.name in self._tools:
            raise ValueError(f"tool already registered: {tool.name}")
        self._tools[tool.name] = tool

    def run(self, name: str, arguments: Mapping[str, Any]) -> ToolResult:
        try:
            tool = self._tools[name]
        except KeyError as exc:
            raise KeyError(f"unknown tool: {name}") from exc
        return tool.run(arguments)

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._tools))

