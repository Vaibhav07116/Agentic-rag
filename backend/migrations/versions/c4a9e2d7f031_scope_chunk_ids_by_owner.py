"""scope chunk ids by owner

`chunks.id` used to hash only source + content, so two accounts uploading the
same text collided on one row. `PgVectorStore._upsert` updates content and
metadata but never `user_id`, which meant the first uploader kept the row and
the second could not retrieve their own file.

This rewrites every existing id with the new owner-aware hash:

    owner = "shared"                      (user_id IS NULL, the demo workspace)
          | str(user_id)                  (private upload without a thread)
          | f"{user_id}:{thread_id}"      (private upload inside a conversation)

Keeping the conversation in the owner preserves per-chat isolation: the same
text uploaded in two chats of one account must stay two rows. Demo data is not
re-seeded; the ids change in place, so no re-embedding and no data loss.

Revision ID: c4a9e2d7f031
Revises: 8f3c1d2a7b90
Create Date: 2026-12-07 09:10:00.000000

"""
import hashlib
import logging
import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c4a9e2d7f031"
down_revision: str | Sequence[str] | None = "8f3c1d2a7b90"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

log = logging.getLogger(__name__)


def _owner(user_id, metadata: dict | None) -> str:
    if user_id is None:
        return "shared"
    thread_id = (metadata or {}).get("thread_id")
    return f"{user_id}:{thread_id}" if thread_id else str(user_id)


def _chunk_id(content: str, source: str, owner: str) -> str:
    return hashlib.sha256(f"{owner}\x00{source}\x00{content}".encode()).hexdigest()[:32]


def _source(metadata: dict | None) -> str:
    return str((metadata or {}).get("source", ""))


def upgrade() -> None:
    bind = op.get_bind()
    rows = bind.execute(
        sa.text("SELECT id, user_id, content, metadata FROM chunks")
    ).mappings().all()

    moves: list[tuple[str, str]] = []
    targets: dict[str, list[str]] = {}
    for row in rows:
        new_id = _chunk_id(
            row["content"], _source(row["metadata"]), _owner(row["user_id"], row["metadata"])
        )
        targets.setdefault(new_id, []).append(row["id"])
        if new_id != row["id"]:
            moves.append((row["id"], new_id))

    collisions = {new: old for new, old in targets.items() if len(old) > 1}
    if collisions:
        raise RuntimeError(
            "Refusing to rewrite chunk ids: several rows map to the same owner id "
            f"({list(collisions.values())[:3]}). Merge those duplicates first."
        )

    # Two phases: a target id may equal another row's current id, and Postgres
    # checks the primary key immediately, so the old ids must vacate first.
    temporary: list[tuple[str, str]] = []
    for old_id, new_id in moves:
        tmp_id = f"tmp-{uuid.uuid4().hex}"
        bind.execute(
            sa.text("UPDATE chunks SET id = :tmp WHERE id = :old"),
            {"tmp": tmp_id, "old": old_id},
        )
        temporary.append((tmp_id, new_id))
    for tmp_id, new_id in temporary:
        bind.execute(
            sa.text("UPDATE chunks SET id = :new WHERE id = :tmp"),
            {"new": new_id, "tmp": tmp_id},
        )

    log.info("Rewrote %d chunk id(s) with an owner-scoped hash", len(moves))


def downgrade() -> None:
    """Best-effort return to content-only ids.

    Two owners may now hold the same text, which the old scheme cannot
    represent: the first row keeps the legacy id and later duplicates keep
    their owner-scoped id. Nothing is deleted.
    """
    bind = op.get_bind()
    rows = bind.execute(
        sa.text("SELECT id, user_id, content, metadata FROM chunks")
    ).mappings().all()

    current = {row["id"] for row in rows}
    planned: set[str] = set()
    moves: list[tuple[str, str]] = []
    for row in rows:
        legacy_id = hashlib.sha256(
            f"{_source(row['metadata'])}\x00{row['content']}".encode()
        ).hexdigest()[:32]
        if legacy_id == row["id"]:
            continue
        if legacy_id in current or legacy_id in planned:
            log.warning("Keeping owner-scoped id %s (legacy id taken)", row["id"])
            continue
        planned.add(legacy_id)
        moves.append((row["id"], legacy_id))

    temporary: list[tuple[str, str]] = []
    for old_id, new_id in moves:
        tmp_id = f"tmp-{uuid.uuid4().hex}"
        bind.execute(
            sa.text("UPDATE chunks SET id = :tmp WHERE id = :old"),
            {"tmp": tmp_id, "old": old_id},
        )
        temporary.append((tmp_id, new_id))
    for tmp_id, new_id in temporary:
        bind.execute(
            sa.text("UPDATE chunks SET id = :new WHERE id = :tmp"),
            {"new": new_id, "tmp": tmp_id},
        )

    log.info("Reverted %d chunk id(s) to the legacy hash", len(moves))
