"""pgvector implementation of the vector store.

Same four methods as the in-memory store, so the orchestrator does not
know or care which one is behind it:

    add_documents(documents) -> list[str]
    similarity_search(query, k, where) -> list[(Document, score)]
    count() -> int
    reset()

Two differences that matter:

  * Vectors live in the same database as users, threads and quotas, so a
    deleted thread or a re-ingested document is one transaction, not a
    cross-service reconciliation job.
  * The embedding width is fixed by the column (see `models.EMBEDDING_DIM`).
    A degraded embedder returning a shorter vector is zero-padded, which
    preserves cosine ranking because padding does not change direction.
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager

from sqlalchemy import delete, desc, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.rag import Document
from app.db.models import EMBEDDING_DIM, Chunk
from app.db.session import get_engine, get_session_factory, read_session

log = logging.getLogger(__name__)

DEMO_USER_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")

# Vectors are large; keep each statement comfortably below the point where
# a remote connection starts dropping it.
_WRITE_BATCH_SIZE = 4

# Reciprocal rank fusion constant from the original Cormack et al. paper.
# 60 damps the difference between neighbouring ranks, so a document that only
# one retriever found still has a chance against one both retrievers agree on.
_RRF_K = 60

# Fetch more candidates from each retriever than the caller asked for, so a
# document ranked 12th by vectors but 1st by keywords can still win the fusion.
_CANDIDATE_MULTIPLIER = 3


def _rrf_fuse(
    vector_ranked: Sequence[str],
    keyword_ranked: Sequence[str],
    limit: int,
) -> list[str]:
    """Order the union of two rankings by reciprocal rank fusion.

    A document found by both retrievers adds the two reciprocals, so it beats
    one found by only one — unless it is far down both lists. Ties fall back to
    the chunk id for determinism.
    """
    scores: dict[str, float] = {}
    for ranking in (vector_ranked, keyword_ranked):
        for rank, chunk_id in enumerate(ranking, start=1):
            scores[chunk_id] = scores.get(chunk_id, 0.0) + 1.0 / (_RRF_K + rank)
    ordered = sorted(scores, key=lambda chunk_id: (-scores[chunk_id], chunk_id))
    return ordered[:limit]


def _searchable(document: Document) -> str:
    """Text that gets embedded. Titles carry identifiers the body may not.

    A ticket id like "ATLAS-155" appears only in the title; the body says
    "Move internal dashboards to SSO". Embedding the body alone made the exact
    id score *last* for "What is the status of ATLAS-155?". Titles are part of
    what a person searches by, so they belong in the vector too. The stored
    content stays untouched — this is only the text handed to the embedder.
    """
    title = str(document.metadata.get("title") or "").strip()
    return f"{title}\n{document.content}" if title else document.content


def _chunk_id(content: str, source: str, owner: str) -> str:
    """Content-addressed id inside one owner's namespace.

    `id` is the global primary key, so the owner must be part of the hash:
    without it, two accounts uploading the same text fight over one row and the
    first uploader's `user_id` wins. Demo rows use "shared"; a private owner is
    the user id (plus the conversation when known, so the same text can live in
    two chats).
    """
    return hashlib.sha256(f"{owner}\x00{source}\x00{content}".encode()).hexdigest()[:32]


def _fit(vector: Sequence[float], dim: int = EMBEDDING_DIM) -> list[float]:
    """Pad or truncate to the column width.

    Zero-padding leaves the direction of the vector unchanged, so cosine
    similarity — and therefore ranking — is unaffected. Truncation is the
    Matryoshka behaviour the embedding model documents.
    """
    values = list(vector)
    if len(values) == dim:
        return values
    if len(values) > dim:
        return values[:dim]
    return values + [0.0] * (dim - len(values))


class PgVectorStore:
    """Vector search backed by the `chunks` table."""

    def __init__(
        self,
        embed_fn: Callable[[Sequence[str]], list[list[float]]],
        *,
        user_id: uuid.UUID | None = None,
        include_demo: bool = True,
        thread_id: uuid.UUID | None = None,
        session_factory=None,
    ):
        self.embed = embed_fn
        self.user_id = user_id
        self.include_demo = include_demo
        self.thread_id = thread_id
        self._session_factory = session_factory or get_session_factory
        self._keyword_available = True

    # ── plumbing ─────────────────────────────────────────────────────

    @contextmanager
    def _session(self) -> Iterator[Session]:
        session = self._session_factory()()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    @contextmanager
    def _read(self) -> Iterator[Session]:
        """Reads run in autocommit: one round trip, no BEGIN/COMMIT overhead."""
        with read_session() as session:
            yield session

    def _scope(self, statement):
        """Restrict to rows this instance is allowed to see.

        Demo rows (user_id IS NULL) are shared. Private rows are never returned
        to another user — this is the isolation boundary, so it lives in one
        place rather than in every caller.
        """
        if self.user_id is None:
            return statement.where(Chunk.user_id.is_(None))
        if self.include_demo:
            statement = statement.where(
                (Chunk.user_id == self.user_id) | Chunk.user_id.is_(None)
            )
        else:
            statement = statement.where(Chunk.user_id == self.user_id)

        # Private uploads belong to one conversation. Demo rows (NULL user_id)
        # remain shared, but another chat's uploads must never be searchable
        # here. Legacy rows without a thread_id are excluded until the backfill
        # script assigns them.
        if self.thread_id is not None:
            statement = statement.where(
                Chunk.user_id.is_(None)
                | (Chunk.meta["thread_id"].astext == str(self.thread_id))
            )
        return statement

    # ── writes ───────────────────────────────────────────────────────

    def add_documents(self, documents: Sequence[Document]) -> list[str]:
        documents = [d for d in documents if d.content and d.content.strip()]
        if not documents:
            return []

        embeddings = self.embed([_searchable(d) for d in documents])
        if len(embeddings) != len(documents):
            raise RuntimeError(
                f"Embedding count mismatch: {len(embeddings)} vectors for {len(documents)} texts"
            )

        if self.user_id is None:
            owner = "shared"
        elif self.thread_id is not None:
            owner = f"{self.user_id}:{self.thread_id}"
        else:
            owner = str(self.user_id)

        rows = []
        for document, vector in zip(documents, embeddings, strict=True):
            source = str(document.metadata.get("source", ""))
            rows.append(
                {
                    "id": _chunk_id(document.content, source, owner),
                    "user_id": self.user_id,
                    "content": document.content,
                    "embedding": _fit(vector),
                    "meta": document.metadata,
                    "chunk_index": int(document.metadata.get("chunk_index", 0) or 0),
                }
            )

        # One statement for every row is tempting, but a 1536-dimension vector
        # is ~20 KB of wire format, so a 13-document seed is a quarter-megabyte
        # INSERT. Over a remote pooler that died mid-statement ("SSL error:
        # unexpected eof while reading") and took the whole write with it.
        # Small batches bound the blast radius; each batch is its own
        # transaction, so a retry resumes instead of starting over.
        for start in range(0, len(rows), _WRITE_BATCH_SIZE):
            self._upsert(rows[start : start + _WRITE_BATCH_SIZE])

        log.info("Upserted %d chunk(s)", len(rows))
        return [row["id"] for row in rows]

    def _upsert(self, rows: list[dict]) -> None:
        statement = insert(Chunk).values(rows)
        statement = statement.on_conflict_do_update(
            index_elements=[Chunk.id],
            set_={
                # `user_id` is deliberately absent: a conflict must never
                # reassign ownership of a row.
                "content": statement.excluded.content,
                "embedding": statement.excluded.embedding,
                # The column is named "metadata" while the attribute is `meta`,
                # so `excluded` must be indexed by column name.
                "metadata": statement.excluded["metadata"],
            },
        )
        for attempt in range(2):
            try:
                with self._session() as session:
                    session.execute(statement)
                return
            except OperationalError as exc:
                if attempt == 1:
                    raise
                # The connection is dead, not the data. Drop the pool so the
                # retry cannot pick the same broken socket back up.
                log.warning("Batch insert failed (%s); retrying on a new connection", exc)
                get_engine().dispose()

    # ── reads ────────────────────────────────────────────────────────

    def _keyword_ranked(
        self,
        session: Session,
        query: str,
        where: dict | None,
        limit: int,
    ) -> list[str]:
        """Chunk ids matching the query's words and identifiers, best first.

        `websearch_to_tsquery` accepts what a person types (quoted phrases,
        OR, minus) and never raises on stray punctuation, which matters because
        the query comes straight from the chat box.
        """
        tsquery = func.websearch_to_tsquery("english", query)
        statement = self._scope(
            select(
                Chunk.id,
                func.ts_rank_cd(Chunk.search_vector, tsquery).label("rank"),
            )
        )
        for key, value in (where or {}).items():
            statement = statement.where(Chunk.meta[key].astext == str(value))
        statement = (
            statement.where(Chunk.search_vector.op("@@")(tsquery))
            .order_by(desc("rank"))
            .limit(limit)
        )
        return [row[0] for row in session.execute(statement).all()]

    def similarity_search(
        self,
        query: str,
        k: int | None = None,
        where: dict | None = None,
    ) -> list[tuple[Document, float]]:
        """Hybrid (vector + full-text) search fused by reciprocal rank.

        Vector search understands paraphrases; full-text search nails exact
        identifiers such as "ATLAS-142" that embeddings often bury. The two
        rankings are fused, so either retriever can surface a document and
        agreement between them wins.

        Scores stay in 0..1 so the caller's relevance floor keeps working:
        vector hits keep their cosine similarity, and lexical-only hits are
        anchored to the best vector score.
        """
        k = k or settings.top_k_retrieval
        if not query or not query.strip():
            return []

        vector = _fit(self.embed([query])[0])
        distance = Chunk.embedding.cosine_distance(vector).label("distance")
        candidates = k * _CANDIDATE_MULTIPLIER

        # Explicit columns, not the ORM entity: a Core connection does not apply
        # ORM result processing, and `select(Chunk, ...)` would expand to every
        # column instead of returning one object.
        vector_statement = self._scope(select(Chunk.id, distance))
        for key, value in (where or {}).items():
            vector_statement = vector_statement.where(
                Chunk.meta[key].astext == str(value)
            )
        vector_statement = vector_statement.order_by(distance).limit(candidates)

        with self._read() as session:
            vector_rows = session.execute(vector_statement).all()

            keyword_ids: list[str] = []
            if self._keyword_available:
                try:
                    keyword_ids = self._keyword_ranked(session, query, where, candidates)
                except (ProgrammingError, OperationalError) as exc:
                    # A deployment that has not run the migration must still
                    # answer questions; vector-only is worse, not broken.
                    self._keyword_available = False
                    log.warning(
                        "Full-text search unavailable; using vectors only: %s", exc
                    )

            vector_ids = [row[0] for row in vector_rows]
            ranked = _rrf_fuse(vector_ids, keyword_ids, k)
            if not ranked:
                return []

            statement = self._scope(
                select(Chunk.id, Chunk.content, Chunk.meta)
            ).where(Chunk.id.in_(ranked))
            for key, value in (where or {}).items():
                statement = statement.where(Chunk.meta[key].astext == str(value))
            rows = session.execute(statement).all()

        vector_scores = {
            chunk_id: max(0.0, min(1.0, 1.0 - float(dist)))
            for chunk_id, dist in vector_rows
        }
        top_vector = max(vector_scores.values(), default=0.0)
        keyword_scores: dict[str, float] = {}
        for rank, chunk_id in enumerate(keyword_ids, start=1):
            weight = 0.75 + 0.25 * (1.0 - (rank - 1) / max(1, len(keyword_ids)))
            keyword_scores[chunk_id] = (
                min(1.0, top_vector * weight) if top_vector else weight
            )

        by_id = {row[0]: row for row in rows}
        hits: list[tuple[Document, float]] = []
        for chunk_id in ranked:
            row = by_id.get(chunk_id)
            if row is None:
                continue
            _, content, meta = row
            score = max(
                vector_scores.get(chunk_id, 0.0),
                keyword_scores.get(chunk_id, 0.0),
            )
            hits.append(
                (
                    Document(content=content, metadata=dict(meta or {}), id=chunk_id),
                    score,
                )
            )
        return hits

    def count(self) -> int:
        statement = self._scope(select(func.count()).select_from(Chunk))
        with self._read() as session:
            return int(session.execute(statement).scalar_one())

    def reset(self) -> None:
        """Delete every row this instance can see. Used by re-ingest and tests."""
        statement = self._scope(delete(Chunk))
        with self._session() as session:
            session.execute(statement)

    def prune(self, keep_ids: Sequence[str]) -> int:
        """Delete visible chunks whose id is not in `keep_ids`.

        Safer than `reset` for a reseed: write the new rows first, then remove
        what is stale. A failure in the write leaves the old data intact
        instead of an empty workspace.
        """
        statement = self._scope(delete(Chunk))
        if keep_ids:
            statement = statement.where(Chunk.id.not_in(list(keep_ids)))
        with self._session() as session:
            return int(session.execute(statement).rowcount or 0)

    def delete_ids(self, ids: Sequence[str]) -> int:
        """Delete specific chunks. Safer than `reset` when other data must survive."""
        if not ids:
            return 0
        statement = self._scope(delete(Chunk)).where(Chunk.id.in_(list(ids)))
        with self._session() as session:
            result = session.execute(statement)
            return int(result.rowcount or 0)

    def delete_document(self, doc_id: str) -> int:
        """Delete every chunk of one upload, scoped to this store's user.

        `include_demo=False` on the caller's store is what prevents a user from
        deleting a shared demo document: `_scope` filters to their own rows
        before the doc_id predicate runs.
        """
        if not doc_id:
            return 0
        statement = self._scope(delete(Chunk)).where(Chunk.meta["doc_id"].astext == doc_id)
        with self._session() as session:
            result = session.execute(statement)
            return int(result.rowcount or 0)
