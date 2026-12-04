"""Bring the database schema up to date.

    python backend/scripts/init_db.py

Thin wrapper around Alembic, kept because this is the command the README and
the deployment notes already tell people to run:

  * empty database            -> ``alembic upgrade head``
  * database created before   -> stamp the baseline revision, then upgrade
    Alembic existed              (its tables already match the baseline)
  * already managed           -> ``alembic upgrade head`` (no-op when current)

The schema itself lives in ``backend/migrations/versions``; this script does
not contain DDL of its own, so the two can never drift.
"""

from __future__ import annotations

import sys
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text

from app.db.session import get_engine

BACKEND = Path(__file__).resolve().parents[1]


def _config() -> Config:
    # `alembic.ini` resolves `script_location` relative to itself, so this
    # works from the repository root as well as from backend/.
    return Config(str(BACKEND / "alembic.ini"))


def main() -> int:
    config = _config()
    engine = get_engine()
    inspector = inspect(engine)
    # Inspect the default schema explicitly: with a search path such as
    # `public, extensions`, get_table_names() would also list tables from the
    # other schemas on the path.
    schema = inspector.default_schema_name
    tables = set(inspector.get_table_names(schema=schema))

    legacy = "profiles" in tables and "alembic_version" not in tables
    if legacy:
        baseline = ScriptDirectory.from_config(config).get_bases()[0]
        print(f"existing schema without a version table — stamping {baseline}")
        command.stamp(config, baseline)

    # Creates the extension, every table and the HNSW index on a fresh
    # database; applies only the missing revisions on an existing one.
    command.upgrade(config, "head")

    inspector = inspect(engine)
    tables = sorted(inspector.get_table_names(schema=inspector.default_schema_name))
    print(f"database ready — {len(tables)} tables: {', '.join(tables)}")

    with engine.connect() as connection:
        version = connection.execute(
            text("select extversion from pg_extension where extname = 'vector'")
        ).scalar_one_or_none()
        revision = connection.execute(
            text("select version_num from alembic_version")
        ).scalar_one_or_none()
    print(f"pgvector: {version}")
    print(f"schema revision: {revision}")

    engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(main())
