"""Run the golden set against the real pipeline and report what it found.

Live mode (default) uses the configured provider and the seeded Supabase
workspace — the same path a visitor's question takes. `--offline` swaps in the
deterministic fake model and an in-memory store; that checks the harness, not
retrieval quality, so it never reports a failure exit code.

    cd backend
    ../.venv/bin/python -m evals            # live
    ../.venv/bin/python -m evals --offline  # plumbing check, no network
"""

from __future__ import annotations

import json
import shutil
import tempfile
import time
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from evals.golden import CASES, Case, corpus_titles
from evals.metrics import (
    CaseResult,
    citation_coverage,
    matches,
    reciprocal_rank,
    summarize,
)

RESULTS_DIR = Path(__file__).resolve().parent / "results"


class HarnessError(RuntimeError):
    """The eval could not run — distinct from a case failing."""


def _live_runtime():
    from app.core.config import settings
    from app.core.llm import get_llm
    from app.core.orchestrator import AgenticOrchestrator
    from app.core.rag import RAGPipeline
    from app.db.memory_store import NullMemory
    from app.db.vector_store import PgVectorStore

    llm = get_llm()
    store = PgVectorStore(llm.embed, user_id=None, include_demo=True)
    count = store.count()
    if count == 0:
        raise HarnessError(
            "the demo workspace is empty; run `python scripts/seed_demo.py --reset` first"
        )
    pipeline = RAGPipeline(vector_store=store)
    orchestrator = AgenticOrchestrator(
        llm=llm, memory=NullMemory(), rag_pipeline=pipeline
    )
    label = f"{settings.llm_preset}/{llm.active_model} + {llm.embedding_model}"
    return orchestrator, label, count, None


def _offline_runtime():
    from app.core.devtools import FakeLLM
    from app.core.orchestrator import AgenticOrchestrator
    from app.core.rag import Document, RAGPipeline, VectorStore
    from app.db.memory_store import NullMemory
    from app.demo_data import DEMO_DOCUMENTS

    fake = FakeLLM()
    directory = tempfile.mkdtemp(prefix="rag-eval-")
    store = VectorStore(
        embed_fn=fake.embed,
        persist_dir=directory,
        embedding_model="fake-hashing",
        collection_name="eval",
    )
    pipeline = RAGPipeline(vector_store=store)
    pipeline.ingest(
        [
            Document(
                content=str(item["content"]),
                metadata={
                    "source": item["source"],
                    "title": item["title"],
                    "uri": item["uri"],
                    "occurred_at": item["occurred_at"],
                },
            )
            for item in DEMO_DOCUMENTS
        ]
    )
    orchestrator = AgenticOrchestrator(
        llm=fake, memory=NullMemory(), rag_pipeline=pipeline
    )
    return orchestrator, "fake-hashing", store.count(), directory


def _check_corpus(available: set[str]) -> list[str]:
    """Fail loudly if the seeded workspace and the golden set disagree.

    A silent mismatch looks like bad retrieval and sends the reader hunting in
    the wrong place.
    """
    missing = sorted({title for case in CASES for title in case.titles()} - available)
    return missing


def run_case(orchestrator, case: Case) -> CaseResult:
    started = time.perf_counter()
    error = None
    try:
        result = orchestrator.invoke(case.question)
    except Exception as exc:  # noqa: BLE001 - one bad case must not stop the run
        result = {}
        error = f"{type(exc).__name__}: {exc}"
    latency = time.perf_counter() - started

    retrieved = [str(source.get("title", "")) for source in result.get("sources", [])]
    answer = str(result.get("answer", ""))
    citations = len(result.get("citations", []))
    invalid = [str(marker) for marker in result.get("invalid_citations", [])]
    insufficient = bool(result.get("insufficient_evidence", False))

    return CaseResult(
        id=case.id,
        question=case.question,
        expect_refusal=case.expect_refusal,
        expected=case.titles(),
        retrieved=retrieved,
        matched=matches(case.titles(), retrieved, case.match),
        reciprocal_rank=round(reciprocal_rank(case.titles(), retrieved), 3),
        insufficient=insufficient,
        citations=citations,
        invalid_markers=invalid,
        coverage=None if insufficient else citation_coverage(answer),
        latency_s=round(latency, 2),
        error=error,
        answer=answer[:400],
        note=case.note,
    )


def _reason(result: CaseResult) -> str:
    if result.error:
        return f"error: {result.error}"
    if result.expect_refusal:
        return "answered a question the corpus cannot support" if not result.insufficient else ""
    if result.insufficient:
        return "refused an answerable question"
    if not result.matched:
        missing = [title for title in result.expected if title not in result.retrieved]
        return f"did not retrieve: {', '.join(missing) or '(none)'}"
    if not result.citations:
        return "answered without any citation"
    return ""


def _print_case(result: CaseResult) -> None:
    mark = "PASS" if result.passed else "FAIL"
    coverage = "-" if result.coverage is None else f"{result.coverage:.2f}"
    print(
        f"{mark}  {result.id:<20} rr={result.reciprocal_rank:>4.2f} "
        f"cites={result.citations:<2} cov={coverage:<5} {result.latency_s:>5.1f}s"
    )
    reason = _reason(result)
    if reason:
        print(f"      {reason}")
        if result.retrieved:
            print(f"      retrieved: {', '.join(result.retrieved)}")


def _print_summary(summary: dict, mode: str) -> None:
    print("\n" + "-" * 62)
    print(f"mode                 {mode}")
    print(f"cases                {summary['cases']} "
          f"({summary['answerable']} answerable, {summary['unanswerable']} refusals)")
    print(f"recall@k             {summary['recall_at_k']:.2f}")
    print(f"mrr                  {summary['mrr']:.2f}")
    print(f"answered             {summary['answered_rate']:.2f}")
    print(f"refusal accuracy     {summary['refusal_accuracy']:.2f}")
    print(f"citation coverage    "
          f"{'n/a' if summary['citation_coverage'] is None else format(summary['citation_coverage'], '.2f')}")
    print(f"invalid markers      {summary['invalid_markers']}")
    print(f"latency p50 / p95    {summary['latency_p50_s']}s / {summary['latency_p95_s']}s")
    print(f"passed               {summary['passed']}/{summary['cases']}")
    print("-" * 62)


def run(offline: bool = False, limit: int | None = None, only: list[str] | None = None) -> int:
    directory = None
    try:
        if offline:
            orchestrator, model, count, directory = _offline_runtime()
            mode = "offline (fake model + hashing embeddings: harness check only)"
        else:
            orchestrator, model, count, _ = _live_runtime()
            mode = f"live ({model})"

        available = corpus_titles() if offline else _demo_titles()
        missing = _check_corpus(available)
        if missing:
            raise HarnessError(
                "the seeded workspace is missing documents the golden set expects: "
                + ", ".join(missing)
                + ". Run `python scripts/seed_demo.py --reset`."
            )

        cases = [case for case in CASES if not only or case.id in only]
        if limit:
            cases = cases[:limit]
        if not cases:
            raise HarnessError("no cases selected")

        print(f"mode: {mode}")
        print(f"workspace: {count} demo chunks | {len(cases)} cases\n")

        results = []
        for case in cases:
            result = run_case(orchestrator, case)
            results.append(result)
            _print_case(result)

        summary = summarize(results, "offline" if offline else "live")
        _print_summary(summary, mode)

        payload = {
            "ran_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "mode": summary["mode"],
            "model": model,
            "corpus_chunks": count,
            "summary": summary,
            "cases": [asdict(result) for result in results],
        }
        RESULTS_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
        path = RESULTS_DIR / f"eval-{stamp}.json"
        path.write_text(json.dumps(payload, indent=2) + "\n")
        print(f"wrote {path.relative_to(RESULTS_DIR.parent.parent)}")

        if offline:
            print("\noffline run: exit code is not a quality signal")
            return 0
        return 0 if summary["passed"] == summary["cases"] and not summary["invalid_markers"] else 1
    finally:
        if directory:
            shutil.rmtree(directory, ignore_errors=True)


def _demo_titles() -> set[str]:
    from sqlalchemy import select

    from app.db.models import Chunk
    from app.db.session import read_session

    with read_session() as session:
        rows = session.execute(
            select(Chunk.meta["title"].astext).where(Chunk.user_id.is_(None)).distinct()
        )
        return {str(row[0]) for row in rows if row[0]}
