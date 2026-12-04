"""End-to-end API tests against the real Supabase database.

Skipped unless RUN_DB_TESTS=1, so the default suite stays offline and free:

    RUN_DB_TESTS=1 .venv/bin/python -m pytest tests/test_api_integration.py -v

The LLM is replaced with the deterministic `FakeLLM`, but everything else is
real: Postgres, pgvector, SQLAlchemy, the FastAPI stack, SSE serialisation.
That is the point — the SQL is what most often breaks, and mocking it away
would hide exactly the bugs worth catching.

Each run creates one throwaway user and deletes it (cascade) afterwards.
"""

from __future__ import annotations

import json
import os
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app.api import auth as auth_module
from app.core.config import settings
from app.core.devtools import FakeLLM
from app.core.orchestrator import AgenticOrchestrator
from app.core.rag import Document, RAGPipeline
from app.db import repository
from app.db.memory_store import NullMemory, ThreadMemory
from app.db.models import Chunk, Profile
from app.db.session import session_scope
from app.db.vector_store import PgVectorStore
from app.main import app

pytestmark = pytest.mark.skipif(
    os.getenv("RUN_DB_TESTS") != "1",
    reason="integration test: set RUN_DB_TESTS=1 (needs Supabase credentials)",
)

USER_ID = uuid.UUID("11111111-1111-4111-8111-111111111111")
QUESTION = "When is the alpha milestone now?"


def parse_sse(body: str) -> list[dict]:
    return [
        json.loads(line[len("data: ") :])
        for line in body.splitlines()
        if line.startswith("data: ")
    ]


def cleanup() -> None:
    with session_scope() as session:
        session.execute(delete(Chunk).where(Chunk.user_id == USER_ID))
        session.execute(delete(Profile).where(Profile.id == USER_ID))
    repository.forget_profile(USER_ID)


@pytest.fixture
def client(monkeypatch):
    cleanup()
    fake = FakeLLM(answer="The alpha milestone moved to April 15 [1].")

    def fake_orchestrator(user_id, thread_id=None):
        store = PgVectorStore(fake.embed, user_id=user_id, include_demo=True)
        pipeline = RAGPipeline(vector_store=store)
        memory = ThreadMemory(user_id, thread_id) if thread_id else NullMemory()
        return AgenticOrchestrator(llm=fake, memory=memory, rag_pipeline=pipeline)

    monkeypatch.setattr("app.api.routes_ask.build_orchestrator", fake_orchestrator)

    # The profile must exist before private chunks can reference it.
    repository.ensure_profile(USER_ID)

    # Seed one private chunk so retrieval has something real to find.
    store = PgVectorStore(fake.embed, user_id=USER_ID, include_demo=False)
    store.add_documents(
        [
            Document(
                "The alpha milestone moved from March 1 to April 15 because the "
                "vendor delivered the authentication module three weeks late.",
                metadata={"source": "notes", "title": "Project X status"},
            )
        ]
    )

    app.dependency_overrides[auth_module.get_current_user] = lambda: auth_module.CurrentUser(
        id=USER_ID, email=None, is_anonymous=True
    )
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()
        cleanup()


def test_health_reports_database_and_llm(client):
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["database"]["ok"] is True
    assert body["database"]["chunks"] >= 1


def test_ask_streams_sources_tokens_and_verified_citations(client):
    response = client.post("/api/ask", json={"question": QUESTION})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")

    events = parse_sse(response.text)
    kinds = [event["type"] for event in events]

    assert kinds[0] == "thread"
    assert kinds[1] == "sources"
    assert "token" in kinds
    assert kinds[-1] == "done"

    thread_id = events[0]["thread_id"]
    done = events[-1]["result"]
    streamed = "".join(event["text"] for event in events if event["type"] == "token")

    assert done["answer"].startswith(streamed)
    assert done["citations"], "no citation was verified"
    assert done["confidence"] > 0

    # The turn was persisted with its citations, in one transaction.
    history = client.get(f"/api/threads/{thread_id}").json()
    roles = [message["role"] for message in history["messages"]]
    assert roles == ["user", "assistant"]
    assert history["messages"][1]["citations"]


def test_thread_is_titled_from_the_question_and_listed(client):
    client.post("/api/ask", json={"question": QUESTION})

    threads = client.get("/api/threads").json()["threads"]
    assert len(threads) == 1
    assert threads[0]["title"] == QUESTION


def test_asking_in_an_existing_thread_keeps_one_conversation(client):
    first = parse_sse(client.post("/api/ask", json={"question": QUESTION}).text)
    thread_id = first[0]["thread_id"]

    second = client.post("/api/ask", json={"question": QUESTION, "thread_id": thread_id})
    assert second.status_code == 200

    history = client.get(f"/api/threads/{thread_id}").json()
    assert len(history["messages"]) == 4


def test_unknown_thread_returns_404(client):
    response = client.post(
        "/api/ask",
        json={"question": QUESTION, "thread_id": str(uuid.uuid4())},
    )
    assert response.status_code == 404


def test_memory_crud(client):
    created = client.post(
        "/api/memory",
        json={"key": "Project.Alpha", "value": "Milestone moved to April 15", "importance": 0.9},
    )
    assert created.status_code == 201
    assert created.json()["key"] == "project.alpha", "keys must be normalised"

    facts = client.get("/api/memory").json()["facts"]
    assert [fact["key"] for fact in facts] == ["project.alpha"]

    # Upsert, not duplicate.
    client.post("/api/memory", json={"key": "project.alpha", "value": "April 20"})
    facts = client.get("/api/memory").json()["facts"]
    assert len(facts) == 1
    assert facts[0]["value"] == "April 20"

    assert client.delete("/api/memory/project.alpha").status_code == 204
    assert client.get("/api/memory").json()["facts"] == []


def test_quota_blocks_the_second_question(client, monkeypatch):
    monkeypatch.setattr(settings, "daily_query_limit", 1)

    first = client.post("/api/ask", json={"question": QUESTION})
    assert first.status_code == 200

    second = client.post("/api/ask", json={"question": QUESTION})
    assert second.status_code == 429
    assert "limit" in second.json()["detail"].lower()


def test_missing_token_is_rejected():
    app.dependency_overrides.clear()
    anonymous_client = TestClient(app)

    response = anonymous_client.post("/api/ask", json={"question": QUESTION})
    assert response.status_code == 401
    assert "bearer" in response.json()["detail"].lower()


def test_documents_are_ingested_and_listed(client):
    response = client.post(
        "/api/documents",
        json={"title": "Launch checklist", "content": "Freeze the release branch on Friday."},
    )
    assert response.status_code == 201
    assert response.json()["chunks"] >= 1

    documents = client.get("/api/documents").json()["documents"]
    titles = {document["title"] for document in documents}
    assert "Launch checklist" in titles
    assert "Project X status" in titles
