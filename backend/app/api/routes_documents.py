"""Document ingestion.

A user can upload text, which is chunked, embedded and stored under their own
`user_id`. Those chunks are private: `PgVectorStore._scope` only ever returns
them to their owner, plus the shared demo workspace.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, status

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

    # A stable id groups the chunks of one upload, so a document can be listed
    # and deleted as a unit. It lives in the existing JSONB metadata; no new
    # table and no migration.
    doc_id = str(uuid.uuid4())
    document = Document(
        content=payload.content,
        metadata={
            "doc_id": doc_id,
            "source": payload.source,
            "title": payload.title,
            "uri": "",
            "occurred_at": datetime.now(UTC).isoformat(),
            "uploaded_by": str(user.id),
        },
    )
    chunks = pipeline.ingest([document])
    return {
        "doc_id": doc_id,
        "title": payload.title,
        "chunks": chunks,
        "total_chunks": store.count(),
        "embedding_model": llm.embedding_model,
    }


@router.delete("/{doc_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(doc_id: str, user: CurrentUser = CurrentUserDep):
    """Delete one upload. The store scope guarantees it belongs to this user."""
    store = PgVectorStore(get_llm().embed, user_id=user.id, include_demo=False)
    if store.delete_document(doc_id) == 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")

