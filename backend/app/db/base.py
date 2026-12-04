"""Declarative base for all ORM models.

Kept separate from `models.py` so Alembic and the test suite can import the
metadata without importing every model (and therefore every column type).
"""

from __future__ import annotations

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass
