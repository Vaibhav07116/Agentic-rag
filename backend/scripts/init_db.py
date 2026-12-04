"""Create the pgvector extension and every table.

    python backend/scripts/init_db.py

Idempotent: safe to run against an existing database. This is deliberately a
script rather than a migration for now — the schema is still moving while the
API is being built. Once the frontend lands and the shape settles, the same
models are captured in an Alembic revision.
"""

from __future__ import annotations

import sys

from sqlalchemy import inspect, text

# Importing the models module registers every table on Base.metadata.
from app.db import models  # noqa: F401  (imported for its side effect)
from app.db.base import Base
from app.db.session import get_engine


def main() -> int:
    engine = get_engine()

    # The extension must exist before any CREATE TABLE that uses `vector`.
    with engine.begin() as connection:
        connection.execute(text("create extension if not exists vector"))

    Base.metadata.create_all(engine)

    # `create_all` does not alter an existing table, and this column was
    # added after the first deployment. IF NOT EXISTS keeps the script
    # idempotent until Alembic takes over.
    with engine.begin() as connection:
        connection.execute(
            text(
                "alter table messages add column if not exists "
                "insufficient boolean not null default false"
            )
        )

    inspector = inspect(engine)
    tables = sorted(inspector.get_table_names())
    print(f"database ready — {len(tables)} tables: {', '.join(tables)}")

    with engine.begin() as connection:
        version = connection.execute(
            text("select extversion from pg_extension where extname = 'vector'")
        ).scalar_one_or_none()
    print(f"pgvector: {version}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
