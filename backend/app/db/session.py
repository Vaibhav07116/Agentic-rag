"""Database engine and session handling.

The engine is created lazily. That matters for two reasons:

  * importing the app must not require a database (tests, CLI, `--help`);
  * a bad connection string should surface as a clear runtime error at the
    first query, not as an import-time traceback that hides the real cause.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings

log = logging.getLogger(__name__)

_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


def get_engine() -> Engine:
    """Return the process-wide engine, creating it on first use."""
    global _engine
    if _engine is None:
        if not settings.database_url:
            raise RuntimeError(
                "DATABASE_URL is not set. Add the Supabase connection string to .env "
                "(Project Settings -> Database -> Connection string -> URI)."
            )
        _engine = create_engine(
            settings.sqlalchemy_url,
            pool_pre_ping=True,
            pool_size=settings.db_pool_size,
            max_overflow=settings.db_pool_size,
            pool_recycle=settings.db_pool_recycle_s,
            connect_args={"connect_timeout": 15, "application_name": "agentic-rag"},
        )
        log.info("Database engine created for %s", _engine.url.render_as_string(hide_password=True))
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    global _session_factory
    if _session_factory is None:
        _session_factory = sessionmaker(
            bind=get_engine(),
            expire_on_commit=False,
            autoflush=False,
        )
    return _session_factory


@contextmanager
def session_scope() -> Iterator[Session]:
    """Transactional scope: commit on success, roll back on any exception."""
    session = get_session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@contextmanager
def read_session() -> Iterator[Session]:
    """A session whose connection never opens a transaction.

    Every read used to cost three round trips (BEGIN, SELECT, COMMIT). Against
    a remote Postgres that is the dominant cost of a request. AUTOCOMMIT
    collapses them into one, which is simply correct: a SELECT has nothing to
    commit. A Session (rather than a bare Connection) is used so ORM entities
    come back as objects, not as their first column.
    """
    with get_engine().connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        session = Session(bind=connection, expire_on_commit=False, autoflush=False)
        try:
            yield session
        finally:
            session.close()


def get_db() -> Iterator[Session]:
    """FastAPI dependency. One session per request, closed afterwards."""
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()


def reset_engine() -> None:
    """Drop the cached engine (used by tests that point at a different database)."""
    global _engine, _session_factory
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _session_factory = None
