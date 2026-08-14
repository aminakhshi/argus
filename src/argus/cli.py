from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from typing import Sequence

from argus.agents import AgentRequest
from argus.bootstrap import build_runtime
from argus.evaluation import Evaluator, load_cases


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="argus", description="Argus agentic RAG platform")
    commands = parser.add_subparsers(dest="command", required=True)

    ingest = commands.add_parser("ingest", help="index a file or directory")
    ingest.add_argument("path")
    ingest.add_argument("--no-recursive", action="store_true")

    search = commands.add_parser("search", help="inspect hybrid retrieval results")
    search.add_argument("query")
    search.add_argument("--top-k", type=int, default=6)

    ask = commands.add_parser("ask", help="run the grounded agent")
    ask.add_argument("question")
    ask.add_argument("--conversation", default="")
    ask.add_argument("--top-k", type=int, default=6)

    evaluate = commands.add_parser("eval", help="run an offline JSONL evaluation set")
    evaluate.add_argument("dataset")
    evaluate.add_argument("--top-k", type=int, default=6)
    evaluate.add_argument("--min-source-recall", type=float, default=0.0)
    evaluate.add_argument("--min-term-recall", type=float, default=0.0)
    evaluate.add_argument("--min-citation-rate", type=float, default=0.0)

    serve = commands.add_parser("serve", help="start the HTTP API")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    runtime = build_runtime()
    if args.command == "ingest":
        output = asdict(runtime.ingestion.ingest(args.path, recursive=not args.no_recursive))
    elif args.command == "search":
        output = [
            {
                "rank": hit.rank,
                "score": hit.score,
                "source": hit.chunk.source,
                "section": hit.chunk.section,
                "text": hit.chunk.text,
            }
            for hit in runtime.retriever.search(args.query, top_k=args.top_k)
        ]
    elif args.command == "ask":
        output = asdict(
            runtime.agent.ask(
                AgentRequest(
                    args.question,
                    conversation_id=args.conversation,
                    top_k=args.top_k,
                )
            )
        )
    elif args.command == "eval":
        report = Evaluator(retriever=runtime.retriever, agent=runtime.agent).run(
            load_cases(args.dataset), top_k=args.top_k
        )
        output = asdict(report)
        quality_failed = (
            report.mean_source_recall < args.min_source_recall
            or report.mean_term_recall < args.min_term_recall
            or report.citation_rate < args.min_citation_rate
        )
    else:
        try:
            import uvicorn
        except ImportError as exc:
            raise RuntimeError("Serving requires `pip install argus[api]`") from exc
        uvicorn.run("argus.api:create_app", factory=True, host=args.host, port=args.port)
        return 0
    print(json.dumps(output, indent=2, default=str))
    return 2 if args.command == "eval" and quality_failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
