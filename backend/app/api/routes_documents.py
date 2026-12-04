"""Document ingestion.

A user can upload text, which is chunked, embedded and stored under their own
`user_id`. Those chunks are private: `PgVectorStore._scope` only ever returns
them to their owner, plus the shared demo workspace.
"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, status

from app.api.auth import CurrentUser, CurrentUserDep
from app.api.schemas import DocumentCreate
from app.core.llm import get_llm
from app.core.rag import Document, RAGPipeline
from app.db import repository
from app.db.vector_store import PgVectorStore

router = APIRouter(prefix="/documents", tags=["documents"])


@router.get("")
def list_documents(user: CurrentUser = CurrentUserDep):
    return {"documents": repository.document_summaries(user.id)}


@router.post("", status_code=status.HTTP_201_CREATED)
def ingest_document(payload: DocumentCreate, user: CurrentUser = CurrentUserDep):
    llm = get_llm()
    store = PgVectorStore(llm.embed, user_id=user.id, include_demo=False)
    pipeline = RAGPipeline(vector_store=store)

    document = Document(
        content=payload.content,
        metadata={
            "source": payload.source,
            "title": payload.title,
            "uri": "",
            "occurred_at": datetime.now(UTC).isoformat(),
            "uploaded_by": str(user.id),
        },
    )
    chunks = pipeline.ingest([document])
    return {
        "title": payload.title,
        "chunks": chunks,
        "total_chunks": store.count(),
        "embedding_model": llm.embedding_model,
    }
