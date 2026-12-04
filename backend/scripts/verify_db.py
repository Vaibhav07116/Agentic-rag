"""End-to-end check of the pgvector store against the real database.

    python backend/scripts/verify_db.py

Writes three chunks, searches them with a real embedding call, prints the
ranking, then removes them so the database is left as it was found. If this
passes, retrieval works with Supabase, real embeddings, and the 1536-dim
schema.
"""

from __future__ import annotations

import sys

from app.core.llm import get_llm
from app.core.rag import Document
from app.db.vector_store import PgVectorStore


def main() -> int:
    llm = get_llm()
    store = PgVectorStore(llm.embed)

    print(f"embedding model : {llm.embedding_model} ({llm.embedding_status})")
    before = store.count()
    print(f"chunks before   : {before}")

    documents = [
        Document(
            "The alpha milestone moved from March 1 to April 15 because the vendor "
            "delivered the authentication module three weeks late.",
            metadata={"source": "notes", "title": "Project X status", "path": "notes.md"},
        ),
        Document(
            "The beta rollout stays in Q4. The platform team owns the migration and "
            "the data team owns the backfill.",
            metadata={"source": "notes", "title": "Project X plan", "path": "plan.md"},
        ),
        Document(
            "Cafeteria menu for Tuesday: tomato soup and a cheese sandwich.",
            metadata={"source": "misc", "title": "Lunch", "path": "lunch.md"},
        ),
    ]
    ids = store.add_documents(documents)
    print(f"upserted        : {len(ids)} chunks")
    print(f"chunks after    : {store.count()}")

    query = "When is the alpha milestone now?"
    hits = store.similarity_search(query, k=3)
    print(f"\nquery: {query!r}")
    for document, score in hits:
        print(f"  {score:.3f}  {document.metadata.get('title')}: {document.content[:60]}...")

    assert hits, "similarity search returned nothing"
    assert "alpha" in hits[0][0].content.lower(), f"wrong top hit: {hits[0][0].content[:80]!r}"
    assert hits[0][1] > hits[-1][1], "scores are not ordered"

    # Idempotency: re-ingesting the same text must not duplicate rows.
    store.add_documents(documents)
    assert store.count() == before + len(documents), "re-ingest created duplicate rows"

    # Clean up only what this script inserted, so a demo seed is never wiped.
    removed = store.delete_ids(ids)
    print(f"\nchunks after cleanup: {store.count()} ({removed} removed)")
    print("\nPGVECTOR STORE OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
