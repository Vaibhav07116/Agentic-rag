"""Wiring shared by the routes.

Everything that touches the outside world (the LLM, the vector store, the
memory adapter) is constructed here, once per request, from the authenticated
user's id. Keeping that in one function is what makes the routes testable: a
test can monkeypatch `build_orchestrator` and never touch a provider.
"""

from __future__ import annotations

import uuid

from app.core.config import settings
from app.core.llm import get_llm
from app.core.orchestrator import AgenticOrchestrator
from app.core.rag import RAGPipeline
from app.db.memory_store import NullMemory, ThreadMemory
from app.db.vector_store import PgVectorStore


def build_orchestrator(
    user_id: uuid.UUID, thread_id: uuid.UUID | None = None
) -> AgenticOrchestrator:
    """An orchestrator scoped to one user and one conversation.

    `include_demo=True` means the shared demo workspace (rows with a NULL
    user_id) is visible to everyone, while private chunks stay private.
    """
    llm = get_llm()
    store = PgVectorStore(llm.embed, user_id=user_id, include_demo=True)
    pipeline = RAGPipeline(vector_store=store)
    memory = ThreadMemory(user_id, thread_id) if thread_id else NullMemory()

    return AgenticOrchestrator(llm=llm, memory=memory, rag_pipeline=pipeline)


def limits() -> dict:
    return {
        "daily_per_user": settings.daily_query_limit,
        "daily_per_ip": settings.demo_ip_daily_limit,
    }
