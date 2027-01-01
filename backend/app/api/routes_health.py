"""Health and readiness.

`/health` is also the endpoint a keep-alive cron hits, so it must be cheap: it
checks the database (which is what pauses on the Supabase free tier). A real
LLM probe is available in development only; leaving it public in production
would let unauthenticated callers spend the configured provider quota.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Query
from sqlalchemy import func, select, text

from app.core.config import settings
from app.core.llm import get_llm
from app.db.models import Chunk
from app.db.session import session_scope

log = logging.getLogger(__name__)

router = APIRouter(tags=["health"])
VERSION = "0.1.0"


@router.get("/health")
def health(
    probe: str = Query(default="", description="Set to 'llm' for a development-only model call.")
):
    database: dict = {"ok": False}
    try:
        with session_scope() as session:
            session.execute(text("select 1"))
            if settings.app_env != "prod":
                total = session.execute(select(func.count()).select_from(Chunk)).scalar_one()
                demo = session.execute(
                    select(func.count()).select_from(Chunk).where(Chunk.user_id.is_(None))
                ).scalar_one()
                version = session.execute(text("show server_version")).scalar_one()
                database = {
                    "ok": True,
                    "postgres": version,
                    "chunks": int(total),
                    "demo_chunks": int(demo),
                }
            else:
                database = {"ok": True}
    except Exception as exc:  # noqa: BLE001 - a health check must report, never raise
        log.warning("Health check could not reach the database: %s", exc)
        database = {"ok": False}
        if settings.app_env != "prod":
            database["error"] = str(exc)[:200]

    if settings.app_env == "prod":
        return {"ok": bool(database["ok"]), "version": VERSION}

    llm: dict = {
        "provider": settings.llm_preset,
        "configured_model": settings.llm_model or "(preset default)",
        "embedding_model": settings.embedding_model or "(preset default)",
        "embedding_dimensions": settings.embedding_dimensions,
        "ok": None,
    }
    if probe == "llm" and settings.app_env != "prod":
        try:
            llm.update(get_llm().health())
        except Exception as exc:  # noqa: BLE001 - same: report the failure as data
            llm.update({"ok": False, "error": str(exc)[:200]})

    return {
        "ok": bool(database["ok"]),
        "version": VERSION,
        "database": database,
        "llm": llm,
        "quota": {
            "daily_per_user": settings.daily_query_limit,
            "daily_per_ip": settings.demo_ip_daily_limit,
        },
    }
