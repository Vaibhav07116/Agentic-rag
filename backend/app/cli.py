"""Command-line entry point.

    python main.py selftest [--llm]      offline checks; --llm adds a real API call
    python main.py health                verify provider + model + embeddings
    python main.py ask "question"        one-shot question
    python main.py chat                  interactive session (memory carries over)
    python main.py search "query"        inspect vector retrieval directly
    python main.py ingest FILE           add text to the vector store
    python main.py memory list|search|add|delete

Nothing imports the API client until a command actually needs it, so
`--help`, `memory list`, and `selftest` work without a key.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from typing import Any

from app.core.config import settings
from app.core.utils import (
    ensure_directories,
    print_banner,
    run_selftest,
    validate_query,
)


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose or settings.debug_mode else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
    )


def _print_result(result: dict[str, Any], show_logs: bool) -> None:
    from app.core.orchestrator import render_result

    print()
    print(render_result(result))
    if show_logs:
        print("\nRun log")
        for line in result["logs"]:
            print(f"  · {line}")
        for line in result["errors"]:
            print(f"  ! {line}")


# ── Commands ─────────────────────────────────────────────────────────

def cmd_selftest(args: argparse.Namespace) -> int:
    print_banner()
    print()
    results = run_selftest(check_llm=args.llm)

    width = max(len(name) for name in results)
    failures = 0
    for name, status in results.items():
        mark = "PASS" if status == "ok" else ("SKIP" if status.startswith("skipped") else "FAIL")
        print(f"  [{mark}] {name:<{width}}  {status if mark != 'PASS' else ''}")
        failures += mark == "FAIL"

    print()
    if failures:
        print(f"{failures} component(s) failed.")
        return 1
    print("All checked components passed.")
    return 0


def cmd_health(args: argparse.Namespace) -> int:
    from app.core.llm import get_llm

    health = get_llm().health()
    print(json.dumps(health, indent=2))
    return 0 if health.get("ok") else 1


def cmd_ask(args: argparse.Namespace) -> int:
    if not validate_query(args.query):
        print("Query must be at least 3 characters.", file=sys.stderr)
        return 2

    from app.core.orchestrator import get_orchestrator

    result = get_orchestrator().invoke(args.query)

    if args.json:
        print(json.dumps(result, indent=2, default=str))
    else:
        _print_result(result, args.logs)

    return 0 if result["answer"] else 1


def cmd_chat(args: argparse.Namespace) -> int:
    from app.core.orchestrator import get_orchestrator

    orchestrator = get_orchestrator()
    print_banner()
    print("\nType a question. 'exit' or Ctrl-D to quit.\n")

    while True:
        try:
            question = input("you > ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0

        if question.lower() in {"exit", "quit", ":q"}:
            return 0
        if not validate_query(question):
            print("(too short)")
            continue

        result = orchestrator.invoke(question)
        print()
        print(orchestrator.render(result))
        if args.logs:
            for line in result["logs"] + result["errors"]:
                print(f"  · {line}")
        print()


def cmd_search(args: argparse.Namespace) -> int:
    from app.core.llm import get_llm
    from app.core.rag import RAGPipeline

    pipeline = RAGPipeline(embed_fn=get_llm().embed)
    result = pipeline.query(args.query, k=args.k)

    if not result["sources"]:
        print("No documents in the vector store. Try: python main.py ingest FILE")
        return 1

    print(f"\n{result['chars_used']} chars packed from {len(result['sources'])} chunks\n")
    for index, source in enumerate(result["sources"], start=1):
        metadata = source.get("metadata", {})
        print(f"[{index}] score={source['score']:.3f}  source={metadata.get('source', '?')}")
        print(f"    {source['preview'][:100]}...")
    return 0


def cmd_ingest(args: argparse.Namespace) -> int:
    from app.core.llm import get_llm
    from app.core.rag import Document, RAGPipeline

    try:
        with open(args.path, encoding="utf-8") as handle:
            text = handle.read()
    except OSError as exc:
        print(f"Could not read {args.path}: {exc}", file=sys.stderr)
        return 1

    if not text.strip():
        print(f"{args.path} is empty.", file=sys.stderr)
        return 1

    pipeline = RAGPipeline(embed_fn=get_llm().embed)
    count = pipeline.ingest(
        [Document(text, metadata={"source": args.source, "path": args.path})],
        chunk=not args.no_chunk,
    )
    print(f"Ingested {args.path} as {count} chunk(s) into {pipeline.vector_store.collection_name}")
    return 0


def cmd_memory(args: argparse.Namespace) -> int:
    from app.core.memory import MemoryManager

    manager = MemoryManager()

    if args.action == "list":
        facts = manager.long_term.list_facts()
        if not facts:
            print("(long-term memory is empty)")
            return 0
        for fact in facts:
            print(f"- {fact['key']}: {fact['value']}  (importance {fact.get('importance', 0)})")
        return 0

    if args.action == "search":
        matches = manager.search_facts(args.value or "")
        for fact in matches:
            print(f"- {fact['key']}: {fact['value']}")
        if not matches:
            print("(no matches)")
        return 0

    if args.action == "add":
        if not args.key or not args.value:
            print("usage: main.py memory add KEY VALUE", file=sys.stderr)
            return 2
        manager.add_fact(args.key, args.value, source="cli", importance=0.8)
        print(f"Stored: {args.key}")
        return 0

    if args.action == "delete":
        if not args.key:
            print("usage: main.py memory delete KEY", file=sys.stderr)
            return 2
        removed = manager.long_term.delete_fact(args.key)
        print("Deleted." if removed else "Not found.")
        return 0 if removed else 1

    return 2


# ── Parser ───────────────────────────────────────────────────────────

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="main.py",
        description="Agentic RAG over live data + memory",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    sub = parser.add_subparsers(dest="command")

    selftest = sub.add_parser("selftest", help="run offline component checks")
    selftest.add_argument("--llm", action="store_true", help="also call the live model")
    selftest.set_defaults(func=cmd_selftest)

    health = sub.add_parser("health", help="check the LLM provider")
    health.set_defaults(func=cmd_health)

    ask = sub.add_parser("ask", help="answer a single question")
    ask.add_argument("query")
    ask.add_argument("--json", action="store_true", help="print the raw result")
    ask.add_argument("--logs", action="store_true", help="show the run log")
    ask.set_defaults(func=cmd_ask)

    chat = sub.add_parser("chat", help="interactive session")
    chat.add_argument("--logs", action="store_true")
    chat.set_defaults(func=cmd_chat)

    search = sub.add_parser("search", help="query the vector store")
    search.add_argument("query")
    search.add_argument("-k", type=int, default=5)
    search.set_defaults(func=cmd_search)

    ingest = sub.add_parser("ingest", help="add a text file to the vector store")
    ingest.add_argument("path")
    ingest.add_argument("--source", default="file")
    ingest.add_argument("--no-chunk", action="store_true")
    ingest.set_defaults(func=cmd_ingest)

    memory = sub.add_parser("memory", help="inspect long-term memory")
    memory.add_argument("action", choices=["list", "search", "add", "delete"])
    memory.add_argument("key", nargs="?")
    memory.add_argument("value", nargs="?")
    memory.set_defaults(func=cmd_memory)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if not getattr(args, "command", None):
        parser.print_help()
        return 0

    _setup_logging(args.verbose)
    ensure_directories()

    try:
        return args.func(args)
    except KeyboardInterrupt:
        print("\nInterrupted.")
        return 130
    except Exception as exc:
        logging.getLogger("main").debug("command failed", exc_info=True)
        print(f"\nError: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
