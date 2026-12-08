"""Database operations used by the API.

Every function opens its own short transaction and returns plain dicts. The
routes never see an ORM object, so a closed session cannot surprise them with a
lazy-load error halfway through serialising a response.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert

from app.db.models import (
    Chunk,
    Fact,
    Message,
    OAuthCredential,
    OAuthState,
    Profile,
    Thread,
    UsageCounter,
)
from app.db.session import read_session, session_scope

_known_profiles: set[uuid.UUID] = set()


class QuotaExceeded(Exception):
    """Raised when a user has spent their daily allowance."""

    def __init__(self, limit: int):
        self.limit = limit
        super().__init__(f"Daily limit of {limit} questions reached")


# ── serialisation ────────────────────────────────────────────────────


def _thread(thread: Thread) -> dict:
    return {
        "id": str(thread.id),
        "title": thread.title,
        "created_at": thread.created_at.isoformat() if thread.created_at else None,
        "updated_at": thread.updated_at.isoformat() if thread.updated_at else None,
    }


def _message(message: Message) -> dict:
    return {
        "id": str(message.id),
        "role": message.role,
        "content": message.content,
        "citations": message.citations or [],
        "confidence": message.confidence,
        "insufficient": bool(message.insufficient),
        "created_at": message.created_at.isoformat() if message.created_at else None,
    }


def _fact(fact: Fact) -> dict:
    return {
        "key": fact.key,
        "value": fact.value,
        "source": fact.source,
        "importance": fact.importance,
        "updated_at": fact.updated_at.isoformat() if fact.updated_at else None,
    }


# ── profiles ─────────────────────────────────────────────────────────


def ensure_profile(user_id: uuid.UUID, email: str | None = None) -> None:
    """Mirror a Supabase user locally on first sight.

    `do_nothing` rather than `do_update`: this runs on every authenticated
    request, and writing the same row each time would turn a read into a write
    for no benefit. Email changes are reconciled by the auth provider anyway.
    """
    if user_id in _known_profiles:
        return

    statement = (
        insert(Profile)
        .values(id=user_id, email=email)
        .on_conflict_do_nothing(index_elements=[Profile.id])
    )
    with session_scope() as session:
        session.execute(statement)
    _known_profiles.add(user_id)


def forget_profile(user_id: uuid.UUID) -> None:
    """Drop the in-process cache entry.

    Only needed when a profile row is removed while the process keeps running
    (admin deletion, test cleanup). Without this the next request would skip
    the insert and hit a foreign-key error.
    """
    _known_profiles.discard(user_id)


# ── threads ──────────────────────────────────────────────────────────


def create_thread(user_id: uuid.UUID, title: str = "New conversation") -> dict:
    with session_scope() as session:
        thread = Thread(user_id=user_id, title=title.strip()[:200] or "New conversation")
        session.add(thread)
        session.flush()
        return _thread(thread)


def list_threads(user_id: uuid.UUID, limit: int = 50) -> list[dict]:
    statement = (
        select(Thread)
        .where(Thread.user_id == user_id)
        .order_by(Thread.updated_at.desc())
        .limit(limit)
    )
    with read_session() as session:
        return [_thread(thread) for thread in session.execute(statement).scalars()]


def get_thread(user_id: uuid.UUID, thread_id: uuid.UUID) -> dict | None:
    statement = select(Thread).where(Thread.id == thread_id, Thread.user_id == user_id)
    with read_session() as session:
        thread = session.execute(statement).scalar_one_or_none()
        return _thread(thread) if thread else None


def delete_thread(user_id: uuid.UUID, thread_id: uuid.UUID) -> bool:
    """Delete a conversation and the files that belong to it.

    Files are conversation-scoped, so leaving the chunks behind would keep
    private text alive after the user deleted the chat. Demo chunks are never
    touched because they have a NULL user_id and no thread_id.
    """
    with session_scope() as session:
        thread = session.get(Thread, thread_id)
        if thread is None or thread.user_id != user_id:
            return False
        session.execute(
            delete(Chunk).where(
                Chunk.user_id == user_id,
                Chunk.meta["thread_id"].astext == str(thread_id),
            )
        )
        session.delete(thread)
        return True


def rename_thread(user_id: uuid.UUID, thread_id: uuid.UUID, title: str) -> bool:
    """Rename a thread the user owns. Used when an upload-created chat gets
    its first question, so the sidebar shows the question rather than
    "New conversation"."""
    clean = title.strip()[:200] or "New conversation"
    statement = (
        update(Thread)
        .where(Thread.id == thread_id, Thread.user_id == user_id)
        .values(title=clean, updated_at=datetime.now(UTC))
    )
    with session_scope() as session:
        return bool(session.execute(statement).rowcount)


# ── messages ─────────────────────────────────────────────────────────


def add_turn(
    thread_id: uuid.UUID,
    question: str,
    answer: str,
    citations: list[dict] | None = None,
    confidence: float | None = None,
    insufficient: bool = False,
) -> None:
    """Persist a question and its answer in one transaction.

    Writing both together means a failed generation never leaves a dangling
    question with no reply, and a crash between the two writes is impossible.
    """
    with session_scope() as session:
        session.add(Message(thread_id=thread_id, role="user", content=question))
        session.add(
            Message(
                thread_id=thread_id,
                role="assistant",
                content=answer,
                citations=citations or [],
                confidence=confidence,
                insufficient=insufficient,
            )
        )
        thread = session.get(Thread, thread_id)
        if thread is not None:
            thread.updated_at = datetime.now(UTC)


def list_messages(thread_id: uuid.UUID, limit: int = 200) -> list[dict]:
    statement = (
        select(Message)
        .where(Message.thread_id == thread_id)
        .order_by(Message.created_at)
        .limit(limit)
    )
    with read_session() as session:
        return [_message(message) for message in session.execute(statement).scalars()]


def recent_messages(thread_id: uuid.UUID, limit: int) -> list[dict]:
    """The newest `limit` messages, returned oldest-first for prompt assembly."""
    statement = (
        select(Message)
        .where(Message.thread_id == thread_id)
        .order_by(Message.created_at.desc())
        .limit(limit)
    )
    with read_session() as session:
        rows = [_message(message) for message in session.execute(statement).scalars()]
    return list(reversed(rows))


# ── facts (long-term memory) ─────────────────────────────────────────


def upsert_fact(
    user_id: uuid.UUID,
    key: str,
    value: str,
    source: str = "manual",
    importance: float = 0.5,
) -> dict:
    normalised = key.strip().lower()
    statement = insert(Fact).values(
        id=uuid.uuid4(),
        user_id=user_id,
        key=normalised,
        value=value,
        source=source,
        importance=importance,
    )
    statement = statement.on_conflict_do_update(
        index_elements=[Fact.user_id, Fact.key],
        set_={
            "value": statement.excluded.value,
            "source": statement.excluded.source,
            "importance": statement.excluded.importance,
            "updated_at": func.now(),
        },
    )
    with session_scope() as session:
        session.execute(statement)
        fact = session.execute(
            select(Fact).where(Fact.user_id == user_id, Fact.key == normalised)
        ).scalar_one()
        return _fact(fact)


def list_facts(user_id: uuid.UUID, limit: int = 100) -> list[dict]:
    statement = (
        select(Fact)
        .where(Fact.user_id == user_id)
        .order_by(Fact.importance.desc(), Fact.updated_at.desc())
        .limit(limit)
    )
    with read_session() as session:
        return [_fact(fact) for fact in session.execute(statement).scalars()]


def delete_fact(user_id: uuid.UUID, key: str) -> bool:
    statement = delete(Fact).where(Fact.user_id == user_id, Fact.key == key.strip().lower())
    with session_scope() as session:
        return bool(session.execute(statement).rowcount)


# ── quota ────────────────────────────────────────────────────────────


def consume_quota(user_id: uuid.UUID, limit: int) -> int:
    """Atomically spend one question from today's allowance.

    The `where` clause on the upsert is what makes this safe under concurrency:
    two requests arriving together cannot both read 49 and both write 50. The
    row is only incremented while below the limit, and no row is returned once
    the limit is reached.
    """
    day = datetime.now(UTC).date()
    statement = insert(UsageCounter).values(
        id=uuid.uuid4(), user_id=user_id, day=day, count=1
    )
    statement = statement.on_conflict_do_update(
        index_elements=[UsageCounter.user_id, UsageCounter.day],
        set_={"count": UsageCounter.count + 1},
        where=UsageCounter.count < limit,
    ).returning(UsageCounter.count)

    with session_scope() as session:
        count = session.execute(statement).scalar_one_or_none()

    if count is None:
        raise QuotaExceeded(limit)
    return int(count)


def refund_quota(user_id: uuid.UUID) -> int:
    """Return one question to today's allowance.

    Only called when the provider failed before a usable answer existed. The
    `count > 0` predicate makes this safe against a double refund and against a
    request that crossed midnight: it can never make the counter negative.
    """
    day = datetime.now(UTC).date()
    statement = (
        update(UsageCounter)
        .where(
            UsageCounter.user_id == user_id,
            UsageCounter.day == day,
            UsageCounter.count > 0,
        )
        .values(count=UsageCounter.count - 1)
        .returning(UsageCounter.count)
    )
    with session_scope() as session:
        count = session.execute(statement).scalar_one_or_none()
    return int(count or 0)


def quota_used(user_id: uuid.UUID) -> int:
    day = datetime.now(UTC).date()
    statement = select(UsageCounter.count).where(
        UsageCounter.user_id == user_id, UsageCounter.day == day
    )
    with read_session() as session:
        return int(session.execute(statement).scalar_one_or_none() or 0)


# ── documents (chunk summaries) ──────────────────────────────────────


def document_summaries(
    user_id: uuid.UUID, thread_id: uuid.UUID | None = None
) -> list[dict]:
    """Group chunks into the documents they came from.

    The chunk table is the only source of truth, so there is no separate
    documents table to drift out of sync on re-ingest. `doc_id` is written at
    upload time; older rows (the demo workspace) have no id and are therefore
    listed as shared and non-deletable.

    When `thread_id` is given, only that conversation's private uploads are
    returned. Demo rows are never part of a conversation's file list.
    """
    doc_id = func.coalesce(Chunk.meta["doc_id"].astext, "")
    title = func.coalesce(Chunk.meta["title"].astext, "(untitled)")
    source = func.coalesce(Chunk.meta["source"].astext, "unknown")
    shared = Chunk.user_id.is_(None)
    statement = (
        select(
            doc_id.label("doc_id"),
            title.label("title"),
            source.label("source"),
            func.count().label("chunks"),
            func.max(Chunk.created_at).label("added_at"),
            shared.label("shared"),
        )
        .group_by(doc_id, title, source, Chunk.user_id)
        .order_by(func.max(Chunk.created_at).desc())
    )
    if thread_id is not None:
        statement = statement.where(
            Chunk.user_id == user_id,
            Chunk.meta["thread_id"].astext == str(thread_id),
        )
    else:
        statement = statement.where(
            (Chunk.user_id == user_id) | Chunk.user_id.is_(None)
        )
    with read_session() as session:
        return [
            {
                "id": row.doc_id or None,
                "title": row.title,
                "source": row.source,
                "chunks": int(row.chunks),
                "added_at": row.added_at.isoformat() if row.added_at else None,
                "shared": bool(row.shared),
            }
            for row in session.execute(statement)
        ]


# ── oauth credentials / state ────────────────────────────────────────


def save_oauth_credential(
    *,
    user_id: uuid.UUID,
    provider: str,
    account_email: str | None,
    scopes: str,
    encrypted_token: str,
) -> None:
    """Insert or replace one connection. The token is already ciphertext."""
    statement = (
        insert(OAuthCredential)
        .values(
            user_id=user_id,
            provider=provider,
            account_email=account_email,
            scopes=scopes,
            encrypted_refresh_token=encrypted_token,
        )
        .on_conflict_do_update(
            index_elements=[OAuthCredential.user_id, OAuthCredential.provider],
            set_={
                "account_email": account_email,
                "scopes": scopes,
                "encrypted_refresh_token": encrypted_token,
                "updated_at": func.now(),
            },
        )
    )
    with session_scope() as session:
        session.execute(statement)


def get_oauth_credential(user_id: uuid.UUID, provider: str) -> dict | None:
    """Server-side only: the returned dict contains the encrypted token."""
    statement = select(OAuthCredential).where(
        OAuthCredential.user_id == user_id,
        OAuthCredential.provider == provider,
    )
    with read_session() as session:
        credential = session.execute(statement).scalar_one_or_none()
        if credential is None:
            return None
        return {
            "provider": credential.provider,
            "account_email": credential.account_email,
            "scopes": credential.scopes,
            "encrypted_refresh_token": credential.encrypted_refresh_token,
            "created_at": credential.created_at.isoformat() if credential.created_at else None,
            "updated_at": credential.updated_at.isoformat() if credential.updated_at else None,
        }


def has_oauth_credential(user_id: uuid.UUID, provider: str) -> bool:
    statement = select(func.count()).select_from(OAuthCredential).where(
        OAuthCredential.user_id == user_id,
        OAuthCredential.provider == provider,
    )
    with read_session() as session:
        return bool(session.execute(statement).scalar_one())


def delete_oauth_credential(user_id: uuid.UUID, provider: str) -> bool:
    statement = delete(OAuthCredential).where(
        OAuthCredential.user_id == user_id,
        OAuthCredential.provider == provider,
    )
    with session_scope() as session:
        return bool(session.execute(statement).rowcount)


def create_oauth_state(
    *,
    user_id: uuid.UUID,
    state_hash: str,
    binding_hash: str,
    expires_at: datetime,
) -> None:
    # Opportunistic cleanup keeps the table tiny without a scheduler.
    with session_scope() as session:
        session.execute(
            delete(OAuthState).where(OAuthState.expires_at < datetime.now(UTC))
        )
        session.add(
            OAuthState(
                state_hash=state_hash,
                user_id=user_id,
                binding_hash=binding_hash,
                expires_at=expires_at,
            )
        )


def consume_oauth_state(*, state_hash: str, binding_hash: str) -> uuid.UUID | None:
    """Atomically mark a state used and return its user, or None.

    A wrong binding value, an expired state and a replayed state all return
    None. The single `UPDATE ... WHERE used_at IS NULL` is what makes replay
    impossible even under concurrent callbacks.
    """
    statement = (
        update(OAuthState)
        .where(
            OAuthState.state_hash == state_hash,
            OAuthState.binding_hash == binding_hash,
            OAuthState.used_at.is_(None),
            OAuthState.expires_at > datetime.now(UTC),
        )
        .values(used_at=datetime.now(UTC))
        .returning(OAuthState.user_id)
    )
    with session_scope() as session:
        return session.execute(statement).scalar_one_or_none()
