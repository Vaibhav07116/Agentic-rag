"""Seed the shared demo workspace.

    python backend/scripts/seed_demo.py            # add/update the demo documents
    python backend/scripts/seed_demo.py --reset    # delete existing demo rows first

Demo rows have `user_id IS NULL`, which `PgVectorStore._scope` treats as visible
to every visitor. They are fictional: a made-up company ("Northwind Labs") and
a made-up project ("Atlas"), so a recruiter can ask real questions without
connecting an account.

Ids are content-addressed, so running this twice updates instead of duplicating.
"""

from __future__ import annotations

import argparse
import sys

from app.core.llm import get_llm
from app.core.rag import Document
from app.db.vector_store import PgVectorStore
from app.demo_data import DEMO_DOCUMENTS


def main() -> int:
    parser = argparse.ArgumentParser(description="Seed the shared demo workspace.")
    parser.add_argument(
        "--reset",
        action="store_true",
        help="after writing, remove demo rows that are not part of this seed",
    )
    args = parser.parse_args()

    llm = get_llm()
    store = PgVectorStore(llm.embed, user_id=None, include_demo=True)

    before = store.count()
    documents = [
        Document(
            content=item["content"],
            metadata={
                "source": item["source"],
                "title": item["title"],
                "uri": item["uri"],
                "occurred_at": item["occurred_at"],
            },
        )
        for item in DEMO_DOCUMENTS
    ]
    ids = store.add_documents(documents)

    # Prune only after the new rows are committed. Deleting first means a
    # failed write leaves an empty demo workspace, which is exactly what
    # happened once with `--reset`.
    pruned = store.prune(ids) if args.reset else 0

    print(f"embedding model : {llm.embedding_model} ({llm.embedding_status})")
    print(f"documents       : {len(documents)}")
    print(f"chunks written  : {len(ids)}")
    print(f"demo chunks     : {before} -> {store.count()} ({pruned} stale removed)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
