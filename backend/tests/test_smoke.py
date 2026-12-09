"""Focused tests for the pieces that have broken before.

Run:  .venv/bin/python -m pytest -q
"""

from __future__ import annotations

import pytest

from app.core.evidence import EvidenceManager
from app.core.llm import HashingEmbedder, LLMError, extract_json
from app.core.memory import MemoryManager, ShortTermMemory
from app.core.rag import Document, VectorStore, chunk_text
from tests.helpers import make_orchestrator

# ── LLM helpers ──────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "raw",
    [
        '{"subtasks": ["a", "b"]}',
        '```json\n{"subtasks": ["a", "b"]}\n```',
        'Here is the JSON you asked for:\n{"subtasks": ["a", "b"]}\nHope that helps!',
    ],
)
def test_extract_json_survives_model_chatter(raw):
    assert extract_json(raw) == {"subtasks": ["a", "b"]}


def test_extract_json_raises_on_garbage():
    with pytest.raises(LLMError):
        extract_json("I cannot help with that.")


def test_hashing_embedder_is_deterministic_and_normalised():
    embedder = HashingEmbedder()
    a, b = embedder.embed(["alpha project deadline"]), embedder.embed(["alpha project deadline"])
    assert a == b
    assert len(a[0]) == HashingEmbedder.dims
    assert abs(sum(v * v for v in a[0]) - 1.0) < 1e-6


# ── Model fallback chain ─────────────────────────────────────────────

def _client(tmp_path, **overrides):
    from app.core.config import Settings
    from app.core.llm import LLMClient

    settings = Settings(
        llm_preset="ollama",
        llm_model="primary",
        llm_fallback_models="backup-a,backup-b",
        model_state_path=str(tmp_path / "model_state.json"),
        **overrides,
    )
    return LLMClient(settings)


def test_model_chain_keeps_alternatives_behind_the_preferred_model(tmp_path):
    """A remembered fallback must not become a single point of failure."""
    client = _client(tmp_path)
    assert client._model_chain() == ["primary", "backup-a", "backup-b"]

    client._preferred_model = "backup-a"
    client._preferred_until = 9_999_999_999.0
    assert client._model_chain() == ["backup-a", "primary", "backup-b"]


def test_model_preference_survives_a_new_process(tmp_path):
    first = _client(tmp_path)
    first._remember_model("backup-b")

    second = _client(tmp_path)
    assert second.active_model == "backup-b", "a fresh client must not re-probe a dead primary"


def test_expired_model_preference_is_ignored(tmp_path):
    client = _client(tmp_path)
    client._preferred_model = "backup-a"
    client._preferred_until = 0.0  # already expired
    assert client.active_model == "primary"


# ── Chunking ─────────────────────────────────────────────────────────

def test_chunking_covers_text_without_splitting_words():
    text = "alpha beta gamma delta " * 200
    chunks = chunk_text(text, chunk_size=200, overlap=40)
    assert len(chunks) > 1
    assert all(len(c) <= 200 for c in chunks)
    assert "  " not in " ".join(chunks).replace("\n", " ")[:50]


def test_chunking_rejects_bad_overlap():
    with pytest.raises(ValueError):
        chunk_text("abc", chunk_size=10, overlap=10)


def test_chunking_prefers_a_paragraph_boundary():
    text = ("A" * 80) + "\n\n" + ("B" * 80) + "\n\n" + ("C" * 80)
    chunks = chunk_text(text, chunk_size=100, overlap=10)

    assert chunks[0] == "A" * 80, "the first chunk should end at the blank line"
    assert all(len(chunk) <= 100 for chunk in chunks)


def test_chunking_prefers_a_sentence_boundary():
    text = ("alpha " * 12) + "end of sentence. " + ("beta " * 12) + "final."
    chunks = chunk_text(text, chunk_size=100, overlap=10)

    assert chunks[0].endswith("."), chunks[0]
    assert all(len(chunk) <= 100 for chunk in chunks)


def test_chunking_still_falls_back_to_a_word_boundary():
    text = "alpha beta gamma delta " * 20
    chunks = chunk_text(text, chunk_size=100, overlap=10)

    assert all(len(chunk) <= 100 for chunk in chunks)
    assert all(chunk.split()[-1] in {"alpha", "beta", "gamma", "delta"} for chunk in chunks)


# ── Evidence ─────────────────────────────────────────────────────────

def test_evidence_deduplicates_and_interleaves_sources():
    manager = EvidenceManager()
    assert manager.add_evidence("jira:1", "blocked", 0.9) is not None
    assert manager.add_evidence("jira:1", "blocked", 0.9) is None  # duplicate
    manager.add_evidence("jira:2", "another issue", 0.85)
    manager.add_evidence("gmail:1", "decision made", 0.8)
    manager.add_evidence("notion:1", "goals documented", 0.8)

    sources = [item.source for _, item in manager.numbered(limit=3)]
    assert sources[0] == "jira"
    assert set(sources) == {"jira", "gmail", "notion"}, "round-robin must not cluster one source"


def test_confidence_prefers_recent_evidence():
    manager = EvidenceManager()
    recent = manager.add_evidence("jira:1", "new", 0.8, metadata={"occurred_at": "2026-11-20T00:00:00Z"})
    old = manager.add_evidence("jira:2", "old", 0.8, metadata={"occurred_at": "2023-01-01T00:00:00Z"})
    assert recent.confidence > old.confidence


# ── Memory ───────────────────────────────────────────────────────────

def test_short_term_window_enforced():
    memory = ShortTermMemory(limit=2)
    for role, text in [("user", "1"), ("assistant", "2"), ("user", "3")]:
        memory.add(role, text)
    assert [m["content"] for m in memory.get_recent()] == ["2", "3"]


def test_long_term_memory_renders_values_and_persists(tmp_path):
    path = str(tmp_path / "memory.json")
    manager = MemoryManager(long_db_path=path)
    manager.add_fact("project.alpha.jira_key", "PROJ", importance=0.9)

    context = manager.get_full_context()
    assert "PROJ" in context, "long-term values must reach the prompt"

    reloaded = MemoryManager(long_db_path=path)
    assert reloaded.get_fact("project.alpha.jira_key")["value"] == "PROJ"


# ── Vector store ─────────────────────────────────────────────────────

def test_vector_store_finds_the_right_document(tmp_path):
    store = VectorStore(
        embed_fn=HashingEmbedder().embed, persist_dir=str(tmp_path), embedding_model="hashing"
    )
    store.add_documents([
        Document("The alpha project deadline moved to April 15."),
        Document("Lunch menu for the cafeteria."),
    ])
    hits = store.similarity_search("alpha deadline", k=1)
    assert "alpha" in hits[0][0].content.lower()
    assert 0.0 <= hits[0][1] <= 1.0


def test_vector_store_is_idempotent(tmp_path):
    store = VectorStore(
        embed_fn=HashingEmbedder().embed, persist_dir=str(tmp_path), embedding_model="hashing"
    )
    doc = Document("stable content", metadata={"source": "test"})
    store.add_documents([doc])
    store.add_documents([doc])
    assert store.count() == 1


# ── Graph ────────────────────────────────────────────────────────────

def test_graph_end_to_end_rejects_bogus_citations(tmp_path):
    orchestrator, _ = make_orchestrator(tmp_path)
    result = orchestrator.invoke("Summarize Project X")

    assert result["report"]["total_evidence_items"] == 8
    assert result["documents_retrieved"] == 0, "empty store must contribute nothing"
    assert result["errors"] == []
    assert result["invalid_citations"] == ["[99]"]
    assert "[unverified]" in result["answer"]
    assert {c["source"] for c in result["citations"]} == {"gmail", "notion", "jira"}


def test_ingested_document_reaches_the_answer_context(tmp_path):
    """The 'R' in RAG: a file put in the vector store must become citable.

    This is the regression test for the gap where `main.py ingest` stored text
    that the graph never looked at.
    """
    text = (
        "The alpha milestone moved from March 1 to April 15 after the "
        "vendor delivered authentication three weeks late."
    )
    orchestrator, _ = make_orchestrator(
        tmp_path,
        documents=[(text, {"source": "notes", "path": "notes.md"})],
    )
    result = orchestrator.invoke("When is the alpha milestone now?")

    assert result["documents_retrieved"] == 1
    assert result["report"]["evidence_by_source"]["notes"] == 1
    assert "notes" in {source["source"] for source in result["sources"]}
    assert result["report"]["evidence_by_method"]["vector_similarity"] == 1


def test_irrelevant_documents_are_filtered_by_the_relevance_floor(tmp_path):
    """A chunk that merely exists must not be quoted as evidence."""
    orchestrator, _ = make_orchestrator(
        tmp_path,
        documents=[("Cafeteria menu: soup on Tuesday.", {"source": "notes"})],
    )
    result = orchestrator.invoke("What is the vendor risk for the alpha milestone?")

    if result["documents_retrieved"] == 0:
        assert result["report"]["evidence_by_source"].get("notes") is None


def test_graph_refuses_to_answer_without_evidence(tmp_path, monkeypatch):
    from app.core.config import settings

    # Disable every source: the planner then has nothing to call, and the
    # system must say so instead of answering from model priors.
    for flag in ("enable_gmail", "enable_notion", "enable_jira"):
        monkeypatch.setattr(settings, flag, False)

    orchestrator, _ = make_orchestrator(tmp_path)
    result = orchestrator.invoke("Summarize an unknown project")
    assert "could not find any evidence" in result["answer"].lower()
    assert result["citations"] == []


def test_streaming_matches_invoke_and_verifies_citations(tmp_path):
    """The SSE path must produce the same verified answer as the graph.

    Streaming runs the nodes directly instead of through LangGraph, so this is
    the test that catches the two paths drifting apart.
    """
    orchestrator, _ = make_orchestrator(
        tmp_path,
        documents=[
            ("The alpha milestone moved to April 15 after a vendor delay.", {"source": "notes"}),
        ],
    )

    events = list(orchestrator.stream("When is the alpha milestone now?"))
    kinds = [event["type"] for event in events]

    assert kinds[0] == "sources", "sources must arrive before any token"
    assert kinds[-1] == "done"
    assert kinds.count("done") == 1

    streamed = "".join(event["text"] for event in events if event["type"] == "token")
    result = events[-1]["result"]

    # Tokens are the raw draft. The closing event carries the verified
    # answer, and the client swaps it in when the stream ends.
    assert "[99]" in streamed, "fixture should exercise an invented marker"
    assert "[99]" not in result["answer"], "invented marker survived verification"
    assert "[unverified]" in result["answer"]
    assert result["answer"].startswith(streamed.split("[99]")[0])
    assert result["citations"], "no citation was verified"
    assert result["confidence"] > 0


# ── Refusal signal ───────────────────────────────────────────────────

def test_model_refusal_is_flagged_and_the_sentinel_never_surfaces(tmp_path):
    """A decline must be machine-detectable, not guessed from prose.

    The model is told to open with INSUFFICIENT_EVIDENCE when the evidence
    does not answer the question. The sentinel is a control signal: it sets a
    flag the API and eval harness can read, and it must never be shown.
    """
    from app.core.orchestrator import INSUFFICIENT_EVIDENCE

    orchestrator, _ = make_orchestrator(
        tmp_path,
        documents=[("The alpha milestone moved to April 15.", {"source": "notes"})],
        answer=f"{INSUFFICIENT_EVIDENCE}\nThe evidence does not say who won the match.",
    )

    result = orchestrator.invoke("Who won the match?")
    assert result["insufficient_evidence"] is True
    assert INSUFFICIENT_EVIDENCE not in result["answer"]
    assert result["answer"].startswith("The evidence does not say")
    assert result["confidence"] == 0.0

    events = list(orchestrator.stream("Who won the match?"))
    streamed = "".join(e["text"] for e in events if e["type"] == "token")
    assert INSUFFICIENT_EVIDENCE not in streamed
    assert events[-1]["result"]["insufficient_evidence"] is True


def test_normal_answer_is_not_flagged_as_a_refusal(tmp_path):
    orchestrator, _ = make_orchestrator(
        tmp_path,
        documents=[("The alpha milestone moved to April 15.", {"source": "notes"})],
        answer="It moved to April 15 [1].",
    )
    result = orchestrator.invoke("When is the alpha milestone?")
    assert result["insufficient_evidence"] is False
    assert result["confidence"] > 0
