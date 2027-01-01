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
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.api import auth as auth_module
from app.core.config import settings
from app.core.devtools import FakeLLM
from app.core.orchestrator import AgenticOrchestrator
from app.core.rag import Document, RAGPipeline
from app.db import repository
from app.db.memory_store import NullMemory, ThreadMemory
from app.db.models import Chunk, Profile
from app.db.session import read_session, session_scope
from app.db.vector_store import PgVectorStore
from app.main import app

pytestmark = pytest.mark.skipif(
    os.getenv("RUN_DB_TESTS") != "1",
    reason="integration test: set RUN_DB_TESTS=1 (needs Supabase credentials)",
)

# Each test run owns a fresh profile. A fixed UUID could collide with a real
# account, and cleanup() deletes the profile row and its dependent data.
USER_ID = uuid.uuid4()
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

    def fake_orchestrator(user_id, thread_id=None, *, timezone="UTC"):
        del timezone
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


def test_refund_quota_returns_one_and_never_goes_negative(client):
    assert repository.refund_quota(USER_ID) == 0
    assert repository.quota_used(USER_ID) == 0

    repository.consume_quota(USER_ID, 10)
    assert repository.quota_used(USER_ID) == 1

    assert repository.refund_quota(USER_ID) == 0
    assert repository.quota_used(USER_ID) == 0
    assert repository.refund_quota(USER_ID) == 0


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


def test_documents_are_scoped_to_their_thread(client):
    first = client.post(
        "/api/documents",
        json={"title": "Thread A notes", "content": "Only thread A should see this."},
    ).json()
    second = client.post(
        "/api/documents",
        json={"title": "Thread B notes", "content": "Only thread B should see this."},
    ).json()
    assert first["thread_id"] != second["thread_id"]

    in_a = client.get(f"/api/documents?thread_id={first['thread_id']}").json()["documents"]
    in_b = client.get(f"/api/documents?thread_id={second['thread_id']}").json()["documents"]
    titles_a = {document["title"] for document in in_a}
    titles_b = {document["title"] for document in in_b}

    assert "Thread A notes" in titles_a
    assert "Thread B notes" not in titles_a
    assert "Thread B notes" in titles_b
    assert "Thread A notes" not in titles_b


def test_deleting_a_thread_removes_its_files(client):
    created = client.post(
        "/api/documents",
        json={"title": "Ephemeral notes", "content": "Deleted with the conversation."},
    ).json()
    thread_id = created["thread_id"]

    assert client.delete(f"/api/threads/{thread_id}").status_code == 204
    remaining = client.get(f"/api/documents?thread_id={thread_id}").json()["documents"]
    assert remaining == []


def test_retrieval_cannot_cross_conversations(client):
    fake = FakeLLM()
    thread_a = uuid.uuid4()
    thread_b = uuid.uuid4()

    store_a = PgVectorStore(
        fake.embed, user_id=USER_ID, include_demo=False, thread_id=thread_a
    )
    store_a.add_documents(
        [
            Document(
                "The zebra migration crosses the Serengeti in July.",
                metadata={
                    "source": "upload",
                    "title": "Zebra notes",
                    "thread_id": str(thread_a),
                },
            )
        ]
    )

    from_a = store_a.similarity_search("zebra migration", k=5)
    assert [document.metadata["title"] for document, _ in from_a] == ["Zebra notes"]

    store_b = PgVectorStore(
        fake.embed, user_id=USER_ID, include_demo=False, thread_id=thread_b
    )
    assert store_b.similarity_search("zebra migration", k=5) == []


def test_identical_uploads_belong_to_their_owner(client):
    other_id = uuid.uuid4()
    repository.ensure_profile(other_id)
    fake = FakeLLM()
    text = "Identical text uploaded by two different guests."
    thread_a = uuid.uuid4()
    thread_b = uuid.uuid4()

    store_a = PgVectorStore(
        fake.embed, user_id=USER_ID, include_demo=False, thread_id=thread_a
    )
    store_b = PgVectorStore(
        fake.embed, user_id=other_id, include_demo=False, thread_id=thread_b
    )
    store_a.add_documents(
        [
            Document(
                text,
                metadata={
                    "source": "upload",
                    "title": "Same text",
                    "thread_id": str(thread_a),
                },
            )
        ]
    )
    store_b.add_documents(
        [
            Document(
                text,
                metadata={
                    "source": "upload",
                    "title": "Same text",
                    "thread_id": str(thread_b),
                },
            )
        ]
    )

    try:
        assert store_a.count() == 1
        assert store_b.count() == 1
        assert [document.content for document, _ in store_a.similarity_search(text, k=3)] == [text]
        assert [document.content for document, _ in store_b.similarity_search(text, k=3)] == [text]
    finally:
        with session_scope() as session:
            session.execute(delete(Chunk).where(Chunk.user_id == other_id))
            session.execute(delete(Profile).where(Profile.id == other_id))


def test_deleting_one_owners_upload_keeps_the_other(client):
    other_id = uuid.uuid4()
    repository.ensure_profile(other_id)
    fake = FakeLLM()
    text = "The shared release checklist for both accounts."
    thread_a = uuid.uuid4()
    thread_b = uuid.uuid4()

    store_a = PgVectorStore(
        fake.embed, user_id=USER_ID, include_demo=False, thread_id=thread_a
    )
    store_b = PgVectorStore(
        fake.embed, user_id=other_id, include_demo=False, thread_id=thread_b
    )
    store_a.add_documents(
        [
            Document(
                text,
                metadata={
                    "source": "upload",
                    "title": "Owner A notes",
                    "doc_id": "doc-a",
                    "thread_id": str(thread_a),
                },
            )
        ]
    )
    store_b.add_documents(
        [
            Document(
                text,
                metadata={
                    "source": "upload",
                    "title": "Owner B notes",
                    "doc_id": "doc-b",
                    "thread_id": str(thread_b),
                },
            )
        ]
    )

    try:
        assert store_a.delete_document("doc-a") == 1
        assert store_a.count() == 0
        assert store_b.count() == 1
        assert [document.metadata["title"] for document, _ in store_b.similarity_search(text, k=3)] == [
            "Owner B notes"
        ]
    finally:
        with session_scope() as session:
            session.execute(delete(Chunk).where(Chunk.user_id == other_id))
            session.execute(delete(Profile).where(Profile.id == other_id))


def test_private_copy_of_demo_text_does_not_touch_the_shared_row(client):
    fake = FakeLLM()
    with read_session() as session:
        demo = session.execute(
            select(Chunk).where(Chunk.user_id.is_(None)).limit(1)
        ).scalar_one()
        demo_id = demo.id
        demo_meta = dict(demo.meta)

    store = PgVectorStore(fake.embed, user_id=USER_ID, include_demo=False)
    store.add_documents(
        [
            Document(
                demo.content,
                metadata={
                    "source": str(demo_meta.get("source", "")),
                    "title": "Private copy of a demo document",
                },
            )
        ]
    )

    with read_session() as session:
        shared = session.get(Chunk, demo_id)
        assert shared is not None
        assert shared.user_id is None
        assert shared.meta == demo_meta

        private = session.execute(
            select(Chunk).where(
                Chunk.user_id == USER_ID,
                Chunk.meta["title"].astext == "Private copy of a demo document",
            )
        ).scalar_one()
        assert private.id != demo_id
        assert private.content == demo.content


def test_oauth_credential_is_upserted_and_deleted(client):
    repository.save_oauth_credential(
        user_id=USER_ID,
        provider="gmail",
        account_email="first@example.com",
        scopes="gmail.readonly",
        encrypted_token="ciphertext-one",  # noqa: S106
    )
    first = repository.get_oauth_credential(USER_ID, "gmail")
    assert first is not None
    assert first["account_email"] == "first@example.com"
    assert first["encrypted_refresh_token"] == "ciphertext-one"  # noqa: S105
    assert repository.has_oauth_credential(USER_ID, "gmail")

    repository.save_oauth_credential(
        user_id=USER_ID,
        provider="gmail",
        account_email="second@example.com",
        scopes="gmail.readonly email",
        encrypted_token="ciphertext-two",  # noqa: S106
    )
    second = repository.get_oauth_credential(USER_ID, "gmail")
    assert second is not None
    assert second["account_email"] == "second@example.com"
    assert second["encrypted_refresh_token"] == "ciphertext-two"  # noqa: S105

    assert repository.delete_oauth_credential(USER_ID, "gmail")
    assert repository.get_oauth_credential(USER_ID, "gmail") is None


def test_oauth_state_is_single_use_and_browser_bound(client):
    state_hash = uuid.uuid4().hex
    binding_hash = uuid.uuid4().hex
    repository.create_oauth_state(
        user_id=USER_ID,
        state_hash=state_hash,
        binding_hash=binding_hash,
        expires_at=datetime.now(UTC) + timedelta(minutes=10),
    )

    assert repository.consume_oauth_state(
        state_hash=state_hash, binding_hash=uuid.uuid4().hex
    ) is None
    assert repository.consume_oauth_state(
        state_hash=state_hash, binding_hash=binding_hash
    ) == USER_ID
    # Replay.
    assert repository.consume_oauth_state(
        state_hash=state_hash, binding_hash=binding_hash
    ) is None


def test_expired_oauth_state_is_rejected(client):
    state_hash = uuid.uuid4().hex
    binding_hash = uuid.uuid4().hex
    repository.create_oauth_state(
        user_id=USER_ID,
        state_hash=state_hash,
        binding_hash=binding_hash,
        expires_at=datetime.now(UTC) - timedelta(seconds=1),
    )
    assert repository.consume_oauth_state(
        state_hash=state_hash, binding_hash=binding_hash
    ) is None
