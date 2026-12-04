"""Small shared helpers.

Not a junk drawer: only things `main.py` and the self-test actually use.

The previous version had two real defects, both fixed here:
  * `test_system_components()` referenced `Document` without importing it, so
    the RAG "test" always raised NameError.
  * That test wrote a junk document into the *real* Chroma collection. All
    self-tests now run against temporary directories.
"""

from __future__ import annotations

import logging
import os
import tempfile
from datetime import datetime
from typing import Any

from app.core.config import settings

log = logging.getLogger(__name__)


def ensure_directories() -> None:
    """Create the data directories the system writes to."""
    for path in (os.path.dirname(settings.long_term_db_path), settings.chroma_dir):
        if path:
            os.makedirs(path, exist_ok=True)


def format_timestamp() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def validate_query(query: str) -> bool:
    """A query must be a string of at least 3 visible characters."""
    return isinstance(query, str) and len(query.strip()) >= 3


def config_summary() -> dict[str, Any]:
    """Safe-to-print view of settings. Never returns the API key."""
    key = settings.llm_api_key
    return {
        "preset": settings.llm_preset,
        "model": settings.llm_model or "(preset default)",
        "api_key": f"set ({len(key)} chars)" if key else "MISSING",
        "reasoning_effort": settings.reasoning_effort,
        "sources": settings.enabled_sources,
        "chroma_dir": settings.chroma_dir,
        "memory_path": settings.long_term_db_path,
    }


def print_banner() -> None:
    print("=" * 62)
    print("  Agentic RAG over live data + memory")
    print("=" * 62)
    for key, value in config_summary().items():
        print(f"  {key:<17} {value}")
    print("=" * 62)


# ── Self-test ────────────────────────────────────────────────────────

def run_selftest(check_llm: bool = False) -> dict[str, str]:
    """Exercise every component without touching real data or, by default,
    the network. Returns {component: "ok" | "fail: reason"}.
    """
    results: dict[str, str] = {}

    def record(name: str, fn) -> None:
        try:
            fn()
            results[name] = "ok"
        except Exception as exc:  # noqa: BLE001 - a self-test reports, never raises
            results[name] = f"fail: {type(exc).__name__}: {exc}"

    record("config", lambda: _check_config())
    record("evidence", _check_evidence)
    record("memory", _check_memory)
    record("vector_store", _check_vector_store)
    record("graph", _check_graph)
    record("llm", (lambda: _check_llm()) if check_llm else (lambda: None))

    if not check_llm:
        results["llm"] = "skipped (pass --llm to test the API)"

    return results


def _check_config() -> None:
    if settings.llm_preset != "ollama" and not settings.llm_api_key:
        raise RuntimeError("LLM_API_KEY is empty — copy .env.example to .env and add a key")
    ensure_directories()


def _check_evidence() -> None:
    from app.core.evidence import EvidenceManager

    manager = EvidenceManager()
    first = manager.add_evidence("jira:1", "Status is blocked", 0.9, "jira_mcp",
                                 {"occurred_at": "2026-11-01T00:00:00Z"})
    duplicate = manager.add_evidence("jira:1", "Status is blocked", 0.9, "jira_mcp")
    manager.add_evidence("gmail:1", "Decision: scope confirmed", 0.8, "gmail_mcp",
                         {"occurred_at": "2026-10-01T00:00:00Z"})

    assert first is not None
    assert duplicate is None, "identical evidence must be deduplicated"
    assert len(manager) == 2

    numbered = manager.numbered()
    assert [item.source for _, item in numbered] == ["jira", "gmail"], "sources must interleave"


def _check_memory() -> None:
    from app.core.memory import MemoryManager

    with tempfile.TemporaryDirectory() as tmp:
        manager = MemoryManager(short_limit=2, long_db_path=os.path.join(tmp, "m.json"))
        manager.add_message("user", "hello")
        manager.add_message("assistant", "hi")
        manager.add_message("user", "third")
        assert len(manager.short_term.get_recent()) == 2, "short-term window not enforced"

        manager.add_fact("project.alpha.jira_key", "PROJ", source="manual", importance=0.9)
        assert manager.get_fact("PROJECT.ALPHA.JIRA_KEY")["value"] == "PROJ"
        assert "PROJ" in manager.get_full_context(), "long-term facts missing from context"

        # Persistence round-trip.
        reloaded = MemoryManager(long_db_path=os.path.join(tmp, "m.json"))
        assert reloaded.get_fact("project.alpha.jira_key") is not None


def _check_vector_store() -> None:
    from app.core.llm import HashingEmbedder
    from app.core.rag import Document, VectorStore, chunk_text

    assert len(chunk_text("word " * 500, 1000, 200)) > 1

    with tempfile.TemporaryDirectory() as tmp:
        store = VectorStore(
            embed_fn=HashingEmbedder().embed,
            persist_dir=tmp,
            embedding_model="hashing",
        )
        store.add_documents([
            Document("The alpha project deadline moved to April 15."),
            Document("Quarterly goals for the beta programme."),
            Document("Lunch menu for the cafeteria."),
        ])
        hits = store.similarity_search("when is the alpha deadline", k=2)
        assert hits, "vector search returned nothing"
        assert "alpha" in hits[0][0].content.lower(), f"wrong top hit: {hits[0][0].content!r}"
        assert 0.0 <= hits[0][1] <= 1.0


def _check_graph() -> None:
    """Run the full LangGraph pipeline against a deterministic fake model.

    The vector store is a temporary directory on purpose: the self-test must
    never read or write the collection the user is actually working with.
    """
    from app.core.devtools import FakeLLM
    from app.core.memory import MemoryManager
    from app.core.orchestrator import AgenticOrchestrator
    from app.core.rag import Document, RAGPipeline, VectorStore

    with tempfile.TemporaryDirectory() as tmp:
        fake = FakeLLM()
        store = VectorStore(
            embed_fn=fake.embed,
            persist_dir=os.path.join(tmp, "chroma"),
            embedding_model="fake-hashing",
        )
        pipeline = RAGPipeline(vector_store=store)
        pipeline.ingest(
            [
                Document(
                    "The alpha milestone moved to April 15; the beta rollout stays in Q4.",
                    metadata={"source": "notes", "path": "notes.md"},
                )
            ]
        )
        orchestrator = AgenticOrchestrator(
            llm=fake,
            memory=MemoryManager(long_db_path=os.path.join(tmp, "m.json")),
            rag_pipeline=pipeline,
        )
        result = orchestrator.invoke("When is the alpha milestone now?")

    assert result["citations"], "graph produced no citations"
    assert result["report"]["total_evidence_items"] == 9, "ingested document did not become evidence"
    assert result["documents_retrieved"] == 1, "vector retrieval node returned nothing"
    assert result["report"]["evidence_by_source"]["notes"] == 1
    assert result["invalid_citations"] == ["[99]"], "bogus citation marker was not rejected"
    assert {item["source"] for item in result["citations"]} == {"gmail", "notion", "jira"}


def _check_llm() -> None:
    from app.core.llm import get_llm

    health = get_llm().health()
    if not health.get("ok"):
        raise RuntimeError(health.get("error", "unknown LLM failure"))
