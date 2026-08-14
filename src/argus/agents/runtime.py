from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

from argus.knowledge import Answer, Chunk, Citation, SearchHit
from argus.knowledge.models import stable_id
from argus.models import LanguageModel
from argus.retrieval import HybridRetriever
from argus.safety import Guardrail
from argus.telemetry.tracing import NullTracer, Tracer
from argus.tools import ToolRegistry

from .grading import EvidenceGrader
from .memory import ConversationStore
from .planning import Route, RoutePlanner

_CITATION = re.compile(r"\[(\d+)]")


@dataclass(frozen=True, slots=True)
class AgentRequest:
    question: str
    conversation_id: str = ""
    filters: Mapping[str, object] | None = None
    top_k: int | None = None


class ArgusAgent:
    """A bounded state machine: plan, retrieve/tool, grade, synthesize, verify."""

    def __init__(
        self,
        *,
        retriever: HybridRetriever,
        model: LanguageModel,
        tools: ToolRegistry | None = None,
        guardrail: Guardrail | None = None,
        planner: RoutePlanner | None = None,
        grader: EvidenceGrader | None = None,
        tracer: Tracer | None = None,
        memory: ConversationStore | None = None,
        minimum_relevance: float = 0.2,
    ) -> None:
        self.retriever = retriever
        self.model = model
        self.tools = tools or ToolRegistry()
        self.guardrail = guardrail or Guardrail()
        self.planner = planner or RoutePlanner()
        self.grader = grader or EvidenceGrader()
        self.tracer = tracer or NullTracer()
        self.memory = memory
        self.minimum_relevance = minimum_relevance

    def ask(self, request: AgentRequest | str) -> Answer:
        if isinstance(request, str):
            request = AgentRequest(request)
        trace_id = self.tracer.new_trace_id()
        warnings: list[str] = []
        check = self.guardrail.inspect_query(request.question)
        if not check.safe:
            return Answer(check.reason, (), trace_id, "refused", 0.0, (check.reason,))

        history = (
            self.memory.history(request.conversation_id)
            if self.memory and request.conversation_id
            else []
        )
        with self.tracer.span(trace_id, "plan") as span:
            route = self.planner.plan(
                request.question,
                dataset_tool_available="dataset_summary" in self.tools.names(),
            )
            span.attributes["route"] = route.value

        if route is Route.DIRECT:
            text = (
                "I can search indexed research, cite the supporting passages, and combine "
                "that evidence with governed summaries from an Argus scientific dataset."
            )
            return self._finish(request, Answer(text, (), trace_id, route.value, 1.0))

        with self.tracer.span(trace_id, "retrieve", top_k=request.top_k or 0) as span:
            evidence = self.retriever.search(
                request.question,
                history=history,
                filters=request.filters,
                top_k=request.top_k,
            )
            span.attributes["hits"] = len(evidence)

        if route is Route.HYBRID:
            with self.tracer.span(trace_id, "tool.dataset_summary") as span:
                result = self.tools.run("dataset_summary", {})
                if result.error:
                    warnings.append(f"dataset tool unavailable: {result.error}")
                    span.error = result.error
                else:
                    evidence.insert(0, self._tool_hit(result.content, result.metadata))

        evidence, safety_warnings = self.guardrail.filter_evidence(evidence)
        warnings.extend(safety_warnings)
        relevance = self.grader.relevance(request.question, evidence)
        if relevance < self.minimum_relevance:
            warnings.append(
                f"retrieved evidence has low query coverage ({relevance:.2f}); answer may be incomplete"
            )
        if not evidence:
            answer = Answer(
                "I could not find safe, relevant evidence in the current index.",
                (),
                trace_id,
                route.value,
                0.0,
                tuple(warnings),
            )
            return self._finish(request, answer)

        with self.tracer.span(
            trace_id, "generate", provider=self.model.name, evidence_count=len(evidence)
        ):
            text = self.model.answer(request.question, evidence)
        citations = self._citations(text, evidence)
        groundedness = self.grader.groundedness(text, evidence)
        if not citations and any(char.isalpha() for char in text):
            warnings.append("answer did not contain inline citation markers")
        answer = Answer(
            text,
            citations,
            trace_id,
            route.value,
            groundedness,
            tuple(warnings),
        )
        return self._finish(request, answer)

    def _finish(self, request: AgentRequest, answer: Answer) -> Answer:
        if self.memory and request.conversation_id:
            self.memory.append(
                request.conversation_id, "user", request.question, answer.trace_id
            )
            self.memory.append(
                request.conversation_id, "assistant", answer.text, answer.trace_id
            )
        return answer

    @staticmethod
    def _tool_hit(content: str, metadata: Mapping[str, object]) -> SearchHit:
        chunk = Chunk(
            id=stable_id("tool", "dataset_summary", content),
            document_id="tool_dataset_summary",
            text=content,
            ordinal=0,
            start_char=0,
            end_char=len(content),
            token_count=len(content.split()),
            source="tool://dataset/summary",
            title="Canonical dataset summary",
            section="live tool result",
            metadata=dict(metadata),
        )
        return SearchHit(chunk, score=1.0, dense_score=1.0, rank=1)

    @staticmethod
    def _citations(text: str, evidence: list[SearchHit]) -> tuple[Citation, ...]:
        used = sorted({int(value) for value in _CITATION.findall(text)})
        citations: list[Citation] = []
        for number in used:
            if not 1 <= number <= len(evidence):
                continue
            hit = evidence[number - 1]
            quote = " ".join(hit.chunk.text.split())[:280]
            citations.append(
                Citation(hit.chunk.id, hit.chunk.source, hit.chunk.title, quote, hit.score)
            )
        return tuple(citations)

