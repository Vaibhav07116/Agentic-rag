"""Retrieval layer: chunking + a persistent vector store.

ChromaDB runs embedded (no server), which is all this project needs at its
current size. Embeddings come from `LLMClient.embed`, so the vector store
does not care whether vectors come from Gemini, Ollama, or the offline
hashing fallback.

Fixes vs. the first version:
  * `time` is imported (it was used but never imported).
  * `RAGPipeline.query` referenced an undefined `query` variable.
  * The collection is created with **cosine** space; the old code assumed
    cosine but Chroma defaults to L2, which produced meaningless scores.
  * Collection name is derived from the embedding model, so switching
    embedding providers cannot mix incompatible vector dimensions.
  * Metadata is sanitized to Chroma's allowed scalar types.
  * Writes are `upsert`, so re-ingesting the same document is idempotent.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

import chromadb

from app.core.config import settings as default_settings

log = logging.getLogger(__name__)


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

def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")[:40] or "default"


def _clean_metadata(metadata: dict[str, Any] | None) -> dict[str, str | int | float | bool] | None:
    """Chroma only accepts scalar metadata values; drop/stringify the rest."""
    if not metadata:
        return None
    cleaned: dict[str, str | int | float | bool] = {}
    for key, value in metadata.items():
        if value is None:
            continue
        if isinstance(value, (str, int, float, bool)):
            cleaned[str(key)] = value
        else:
            cleaned[str(key)] = str(value)
    return cleaned or None


class VectorStore:
    """Embedded ChromaDB collection using cosine distance."""

    def __init__(
        self,
        embed_fn: Callable[[Sequence[str]], list[list[float]]],
        *,
        collection_name: str | None = None,
        persist_dir: str | None = None,
        embedding_model: str = "default",
    ):
        self.embed = embed_fn
        self.persist_dir = persist_dir or default_settings.chroma_dir
        base = collection_name or default_settings.chroma_collection
        # Tie the collection to the embedding model: vectors from different
        # models have different dimensions and are not comparable.
        self.collection_name = f"{base}__{_slug(embedding_model)}"

        self.client = chromadb.PersistentClient(path=self.persist_dir)
        self.collection = self._get_collection(self.collection_name)

    def _get_collection(self, name: str) -> Any:
        """Create/get a cosine collection, across Chroma API versions."""
        try:
            return self.client.get_or_create_collection(
                name=name,
                configuration={"hnsw": {"space": "cosine"}},
            )
        except (TypeError, ValueError):
            # Older Chroma versions take the space via collection metadata.
            return self.client.get_or_create_collection(
                name=name,
                metadata={"hnsw:space": "cosine"},
            )

    def add_documents(self, documents: Sequence[Document]) -> list[str]:
        """Upsert documents. Returns the ids written."""
        documents = [d for d in documents if d.content and d.content.strip()]
        if not documents:
            return []

        ids = [d.id or "" for d in documents]
        texts = [d.content for d in documents]
        embeddings = self.embed(texts)
        if len(embeddings) != len(texts):
            raise RuntimeError(
                f"Embedding count mismatch: {len(embeddings)} vectors for {len(texts)} texts"
            )

        self.collection.upsert(
            ids=ids,
            embeddings=embeddings,
            documents=texts,
            metadatas=[_clean_metadata(d.metadata) for d in documents],
        )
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
        results = self.collection.query(
            query_embeddings=[query_vector],
            n_results=k,
            where=where or None,
        )

        documents = (results.get("documents") or [[]])[0]
        distances = (results.get("distances") or [[]])[0]
        metadatas = (results.get("metadatas") or [[]])[0]
        ids = (results.get("ids") or [[]])[0]

        hits: list[tuple[Document, float]] = []
        for doc_id, text, distance, metadata in zip(ids, documents, distances, metadatas, strict=False):
            # Chroma cosine distance is 1 - cosine_similarity, so this maps
            # back to a 0..1 similarity.
            similarity = max(0.0, min(1.0, 1.0 - float(distance)))
            hits.append(
                (Document(content=text, metadata=dict(metadata or {}), id=doc_id), similarity)
            )

        hits.sort(key=lambda pair: pair[1], reverse=True)
        return hits

    def count(self) -> int:
        return self.collection.count()

    def stats(self) -> dict[str, Any]:
        return {
            "collection": self.collection_name,
            "documents": self.count(),
            "persist_dir": self.persist_dir,
        }

    def reset(self) -> None:
        """Delete and recreate the collection (used by tests / re-ingest)."""
        self.client.delete_collection(self.collection_name)
        self.collection = self._get_collection(self.collection_name)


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
