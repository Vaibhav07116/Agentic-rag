"""Assign pre-scoping uploads to a conversation.

Before files were conversation-scoped, every private chunk was searchable in
every chat. Retrieval now filters on `metadata.thread_id`, so legacy chunks
would disappear from the UI until they are claimed by a thread.

For each user with unassigned private chunks, this script attaches them to
their most recently active thread. If the user has no thread yet, it creates
one named "Imported files". It is idempotent: chunks that already have a
`thread_id` are untouched.

    python backend/scripts/backfill_thread_documents.py --dry-run
    python backend/scripts/backfill_thread_documents.py
"""

from __future__ import annotations

import argparse
import sys
import uuid

from sqlalchemy import select

from app.db.models import Chunk, Thread
from app.db.session import session_scope


def _unassigned_user_ids(session) -> list[uuid.UUID]:
    statement = (
        select(Chunk.user_id)
        .where(
            Chunk.user_id.isnot(None),
            Chunk.meta["thread_id"].astext.is_(None),
        )
        .distinct()
    )
    return [row[0] for row in session.execute(statement) if row[0] is not None]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="print the plan only")
    args = parser.parse_args()

    assigned = 0
    with session_scope() as session:
        user_ids = _unassigned_user_ids(session)
        if not user_ids:
            print("No unassigned uploads found.")
            return 0

        for user_id in user_ids:
            thread = session.execute(
                select(Thread)
                .where(Thread.user_id == user_id)
                .order_by(Thread.updated_at.desc())
                .limit(1)
            ).scalar_one_or_none()

            created = False
            if thread is None:
                thread = Thread(user_id=user_id, title="Imported files")
                session.add(thread)
                session.flush()
                created = True

            chunks = (
                session.execute(
                    select(Chunk).where(
                        Chunk.user_id == user_id,
                        Chunk.meta["thread_id"].astext.is_(None),
                    )
                )
                .scalars()
                .all()
            )

            print(
                f"user {user_id}: {len(chunks)} chunk(s) -> "
                f"thread {thread.id} ({thread.title!r})"
                + (" [created]" if created else "")
            )
            if args.dry_run:
                continue

            for chunk in chunks:
                chunk.meta = {**dict(chunk.meta or {}), "thread_id": str(thread.id)}
            assigned += len(chunks)

    if args.dry_run:
        print("Dry run: no rows written.")
    else:
        print(f"Assigned {assigned} chunk(s).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
