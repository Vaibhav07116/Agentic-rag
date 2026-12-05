"""Document ingestion.

A user can upload text or a PDF, which is chunked, embedded and stored under
their own `user_id`. Those chunks are private: `PgVectorStore._scope` only ever
returns them to their owner, plus the shared demo workspace.

PDFs are parsed server-side with pypdf. Pages without a text layer are OCR'd
with Tesseract (installed in the Docker image). The browser sends the file, not
`file.text()` — decoding PDF bytes as UTF-8 produces mojibake, which embeds
into meaningless vectors.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile, status
from starlette.concurrency import run_in_threadpool

from app.api.auth import CurrentUser, CurrentUserDep
from app.api.schemas import DocumentCreate
from app.core.llm import get_llm
from app.core.pdf import PdfTextError, extract_text
from app.core.rag import Document, RAGPipeline
from app.db import repository
from app.db.vector_store import PgVectorStore

router = APIRouter(prefix="/documents", tags=["documents"])

MAX_PDF_BYTES = 20 * 1024 * 1024
MAX_PDF_CHARS = 400_000


def _ingest_text(*, title: str, content: str, source: str, user_id: uuid.UUID) -> dict:
    llm = get_llm()
    store = PgVectorStore(llm.embed, user_id=user_id, include_demo=False)
    pipeline = RAGPipeline(vector_store=store)

    # A stable id groups the chunks of one upload, so a document can be listed
    # and deleted as a unit. It lives in the existing JSONB metadata; no new
    # table and no migration.
    doc_id = str(uuid.uuid4())
    document = Document(
        content=content,
        metadata={
            "doc_id": doc_id,
            "source": source,
            "title": title,
            "uri": "",
            "occurred_at": datetime.now(UTC).isoformat(),
            "uploaded_by": str(user_id),
        },
    )
    chunks = pipeline.ingest([document])
    return {
        "doc_id": doc_id,
        "title": title,
        "chunks": chunks,
        "total_chunks": store.count(),
        "embedding_model": llm.embedding_model,
    }


@router.get("")
def list_documents(user: CurrentUser = CurrentUserDep):
    return {"documents": repository.document_summaries(user.id)}


@router.post("", status_code=status.HTTP_201_CREATED)
def ingest_document(payload: DocumentCreate, user: CurrentUser = CurrentUserDep):
    return _ingest_text(
        title=payload.title,
        content=payload.content,
        source=payload.source,
        user_id=user.id,
    )


@router.post("/pdf", status_code=status.HTTP_201_CREATED)
async def ingest_pdf(
    file: UploadFile = File(...),  # noqa: B008 - FastAPI dependency default
    title: str = Form(""),
    source: str = Form("upload"),
    user: CurrentUser = CurrentUserDep,
):
    filename = (file.filename or "document.pdf").strip()
    is_pdf = filename.lower().endswith(".pdf") or file.content_type in {
        "application/pdf",
        "application/octet-stream",
    }
    if not is_pdf:
        raise HTTPException(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail="Upload a PDF file.")

    # Read one byte past the limit so an oversized upload is rejected without
    # buffering the whole thing in memory.
    data = await file.read(MAX_PDF_BYTES + 1)
    if len(data) > MAX_PDF_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="PDF is larger than 20 MB.",
        )

    try:
        # pypdf extraction and OCR are CPU-bound; keep the event loop free.
        content = await run_in_threadpool(extract_text, data)
    except PdfTextError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    if len(content) > MAX_PDF_CHARS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"Extracted text is {len(content):,} characters; the limit is "
                f"{MAX_PDF_CHARS:,}. Split the PDF or upload the relevant chapters."
            ),
        )

    final_title = (title.strip() or Path(filename).stem)[:200]
    return _ingest_text(
        title=final_title,
        content=content,
        source=(source.strip() or "upload")[:50],
        user_id=user.id,
    )


@router.delete("/{doc_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(doc_id: str, user: CurrentUser = CurrentUserDep):
    """Delete one upload. The store scope guarantees it belongs to this user."""
    store = PgVectorStore(get_llm().embed, user_id=user.id, include_demo=False)
    if store.delete_document(doc_id) == 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
