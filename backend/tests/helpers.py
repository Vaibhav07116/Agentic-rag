"""Shared test fixtures.

Every orchestrator test gets a *temporary* vector store. That is not tidiness:
the real store lives in `./data/chroma`, and a test that reads it would answer
differently depending on what the developer happened to ingest that morning.
"""

from __future__ import annotations

import os

from app.core.devtools import FakeLLM
from app.core.memory import MemoryManager
from app.core.orchestrator import AgenticOrchestrator
from app.core.rag import Document, RAGPipeline, VectorStore


def make_orchestrator(
    tmp_path,
    *,
    documents: list[tuple[str, dict]] | None = None,
    answer: str | None = None,
) -> tuple[AgenticOrchestrator, FakeLLM]:
    """Build an orchestrator wired to a throwaway Chroma collection.

    `documents` is a list of (text, metadata) pairs; each is ingested before
    the graph runs, so tests can prove vector retrieval reaches the answer.
    """
    fake = FakeLLM(answer=answer)
    store = VectorStore(
        embed_fn=fake.embed,
        persist_dir=os.path.join(str(tmp_path), "chroma"),
        embedding_model="fake-hashing",
    )
    pipeline = RAGPipeline(vector_store=store)
    if documents:
        pipeline.ingest([Document(text, metadata=dict(meta)) for text, meta in documents])

    orchestrator = AgenticOrchestrator(
        llm=fake,
        memory=MemoryManager(long_db_path=os.path.join(str(tmp_path), "memory.json")),
        rag_pipeline=pipeline,
    )
    return orchestrator, fake
