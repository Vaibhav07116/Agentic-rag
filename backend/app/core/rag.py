"""Retrieval layer: chunking + an in-process vector store.

Postgres/pgvector is the durable store used by the API (`db/vector_store.py`).
The `VectorStore` here is a dependency-free fallback for tests, the offline
eval and the self-test: it keeps documents in memory and ranks them by cosine
similarity. Production traffic never uses it, so it does not need persistence
or a server.

Embeddings come from `LLMClient.embed`, so this layer does not care whether
vectors come from Gemini, Ollama, or the offline hashing fallback.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from app.core.config import settings as default_settings

# ── Documents & chunking ─────────────────────────────────────────────

@dataclass
class Document:
    """A unit of text with provenance metadata."""

    content: str
    metadata: dict[str, Any] = field(default_factory=dict)
    id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.content, str):
            raise TypeError(f"Document.content must be str, got {type(self.content).__name__}")
        if self.id is None:
            digest = hashlib.sha256(self.content.encode("utf-8")).hexdigest()[:16]
            source = str(self.metadata.get("source", ""))
            self.id = f"{source}:{digest}" if source else digest

    def __repr__(self) -> str:
        preview = self.content[:60] + "..." if len(self.content) > 60 else self.content
        return f"Document(id={self.id!r}, {preview!r})"


_SENTENCE_END = re.compile(r"[.!?](?=\s|$)")


def _preferred_boundary(text: str, start: int, end: int) -> int:
    """The best place to end a chunk before `end`, or `end` if there is none.

    Paragraphs are the strongest semantic unit, sentences next, words last.
    A boundary is only used past the halfway point of the window: cutting a
    chunk in half to honour a distant full stop wastes the chunk budget.
    """
    floor = start + max(1, (end - start) // 2)

    paragraph = text.rfind("\n\n", floor, end)
    if paragraph != -1:
        return paragraph + 2

    sentences = [
        match.end()
        for match in _SENTENCE_END.finditer(text, floor, end)
    ]
    if sentences:
        return sentences[-1]

    word = text.rfind(" ", floor, end)
    return word if word != -1 else end


def chunk_text(text: str, chunk_size: int = 1000, overlap: int = 200) -> list[str]:
    """Split text into overlapping character windows at semantic boundaries.

    Character windows (not token windows) keep this dependency-free and
    predictable. Within the window we prefer a paragraph break, then a
    sentence, then a word break, so a chunk rarely starts or ends mid-thought.
    """
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")
    if overlap >= chunk_size:
        raise ValueError("overlap must be smaller than chunk_size")

    text = text.strip()
    if len(text) <= chunk_size:
        return [text] if text else []

    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = min(start + chunk_size, len(text))
        if end < len(text):
            end = _preferred_boundary(text, start, end)
        chunk = text[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= len(text):
            break
        # A short chunk (semantic boundary just past halfway) can be smaller
        # than `overlap`; without this guard the window would not advance.
        start = max(end - overlap, start + 1)
    return chunks


# ── Vector store ─────────────────────────────────────────────────────

def _cosine(left: Sequence[float], right: Sequence[float]) -> float:
    """Cosine similarity, or 0 when either vector has no direction."""
    dot = sum(a * b for a, b in zip(left, right, strict=False))
    left_norm = math.sqrt(sum(a * a for a in left))
    right_norm = math.sqrt(sum(b * b for b in right))
    if not left_norm or not right_norm:
        return 0.0
    return dot / (left_norm * right_norm)


class VectorStore:
    """Process-local cosine store for tests, evals and the self-test.

    The constructor keeps `persist_dir` so existing callers do not break, but
    nothing is written to disk: durable retrieval is `PgVectorStore`'s job.
    """

    def __init__(
        self,
        embed_fn: Callable[[Sequence[str]], list[list[float]]],
        *,
        collection_name: str | None = None,
        persist_dir: str | None = None,
        embedding_model: str = "default",
    ):
        self.embed = embed_fn
        self.persist_dir = persist_dir
        self.embedding_model = embedding_model
        self.collection_name = collection_name or embedding_model
        self._documents: dict[str, tuple[Document, list[float]]] = {}

    def add_documents(self, documents: Sequence[Document]) -> list[str]:
        """Upsert documents. Returns the ids written."""
        documents = [d for d in documents if d.content and d.content.strip()]
        if not documents:
            return []

        texts = [d.content for d in documents]
        embeddings = self.embed(texts)
        if len(embeddings) != len(texts):
            raise RuntimeError(
                f"Embedding count mismatch: {len(embeddings)} vectors for {len(texts)} texts"
            )

        ids: list[str] = []
        for document, embedding in zip(documents, embeddings, strict=True):
            chunk_id = document.id or ""
            ids.append(chunk_id)
            self._documents[chunk_id] = (document, [float(value) for value in embedding])
        return ids

    def similarity_search(
        self,
        query: str,
        k: int | None = None,
        where: dict[str, Any] | None = None,
    ) -> list[tuple[Document, float]]:
        """Return (document, similarity in 0..1) pairs, best first."""
        k = k or default_settings.top_k_retrieval
        if not query or not query.strip():
            return []

        query_vector = self.embed([query])[0]
        hits: list[tuple[Document, float]] = []
        for document, embedding in self._documents.values():
            if any(
                str(document.metadata.get(key)) != str(value)
                for key, value in (where or {}).items()
            ):
                continue
            similarity = max(0.0, min(1.0, _cosine(query_vector, embedding)))
            hits.append((document, similarity))

        hits.sort(key=lambda pair: (-pair[1], pair[0].id or ""))
        return hits[:k]

    def count(self) -> int:
        return len(self._documents)

    def stats(self) -> dict[str, Any]:
        return {
            "collection": self.collection_name,
            "documents": self.count(),
            "embedding_model": self.embedding_model,
        }

    def reset(self) -> None:
        """Drop every document (used by tests / re-ingest)."""
        self._documents.clear()


# ── Pipeline ─────────────────────────────────────────────────────────

class RAGPipeline:
    """retrieve → rank → pack context, within a character budget."""

    def __init__(
        self,
        vector_store: VectorStore | None = None,
        embed_fn: Callable | None = None,
        embedding_model: str | None = None,
    ):
        if vector_store is None:
            if embed_fn is None:
                # Imported lazily so `import rag` never requires an API key.
                from app.core.llm import get_llm

                client = get_llm()
                embed_fn = client.embed
                embedding_model = embedding_model or client.embedding_model or "hashing"
            elif embedding_model is None:
                # Derive the label from the bound method's owner (LLMClient,
                # FakeLLM, ...). Using a constant "custom" here would make two
                # different embedding providers share one collection, mixing
                # incompatible vectors and breaking retrieval silently.
                owner = getattr(embed_fn, "__self__", None)
                embedding_model = getattr(owner, "embedding_model", None) or "custom"
            vector_store = VectorStore(embed_fn=embed_fn, embedding_model=embedding_model)
        self.vector_store = vector_store

    def ingest(self, documents: Sequence[Document], chunk: bool = True) -> int:
        """Chunk (optionally) and store documents. Returns chunk count."""
        prepared: list[Document] = []
        for doc in documents:
            if not chunk:
                prepared.append(doc)
                continue
            for index, piece in enumerate(
                chunk_text(doc.content, default_settings.chunk_size, default_settings.chunk_overlap)
            ):
                metadata = dict(doc.metadata)
                metadata.update({"chunk_index": index, "parent_id": doc.id or ""})
                prepared.append(Document(content=piece, metadata=metadata))

        self.vector_store.add_documents(prepared)
        return len(prepared)

    def query(self, user_query: str, k: int | None = None) -> dict[str, Any]:
        """Full pipeline: retrieve → rank → pack."""
        hits = self.vector_store.similarity_search(user_query, k=k or default_settings.top_k_retrieval)
        return self.organize(hits)

    def organize(self, hits: list[tuple[Document, float]]) -> dict[str, Any]:
        """Pack hits into a bounded context string plus structured sources."""
        budget = default_settings.max_context_chars
        parts: list[str] = []
        sources: list[dict[str, Any]] = []
        used = 0

        for document, score in hits:
            if used >= budget:
                break
            remaining = budget - used
            text = document.content[:remaining].strip()
            if not text:
                continue
            parts.append(text)
            used += len(text)
            sources.append(
                {
                    "id": document.id,
                    "score": round(score, 3),
                    "metadata": document.metadata,
                    "preview": text[:120],
                }
            )

        return {
            "context": "\n\n".join(parts),
            "sources": sources,
            "chars_used": used,
        }
