"""FastAPI application entry point.

Run locally:

    uvicorn app.main:app --reload --port 8000

Interactive docs: http://localhost:8000/docs
"""

from __future__ import annotations

import logging
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import (
    routes_ask,
    routes_documents,
    routes_health,
    routes_integrations,
    routes_memory,
    routes_threads,
)
from app.core.config import settings
from app.core.llm import get_llm

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
)
log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    log.info(
        "starting api env=%s provider=%s db=%s cors=%s",
        settings.app_env,
        settings.llm_preset,
        "configured" if settings.database_url else "MISSING",
        settings.cors_origins,
    )

    # Probe the model in the background. A cold process otherwise makes the
    # first visitor wait for a saturated primary to time out before the
    # fallback is tried. This also refreshes the persisted model preference,
    # which is lost whenever an ephemeral filesystem is recycled.
    threading.Thread(target=_warm_up_model, name="llm-warmup", daemon=True).start()
    yield


def _warm_up_model() -> None:
    try:
        result = get_llm().health()
        log.info("model warm-up: ok=%s active=%s", result.get("ok"), result.get("active_model"))
    except Exception as exc:  # noqa: BLE001 - warm-up must never take the app down
        log.warning("model warm-up failed: %s", exc)


app = FastAPI(
    title="Agentic RAG API",
    version=routes_health.VERSION,
    lifespan=lifespan,
    description=(
        "Answers questions over Gmail, Notion, Jira and uploaded documents, "
        "with citation markers verified in code. Every request requires a "
        "Supabase access token; anonymous guest sessions are supported."
    ),
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,  # bearer tokens, not cookies
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
)

app.include_router(routes_health.router)
app.include_router(routes_ask.router, prefix="/api")
app.include_router(routes_threads.router, prefix="/api")
app.include_router(routes_memory.router, prefix="/api")
app.include_router(routes_documents.router, prefix="/api")
app.include_router(routes_integrations.router, prefix="/api")


@app.get("/", include_in_schema=False)
def root():
    return {
        "name": "Agentic RAG API",
        "version": routes_health.VERSION,
        "docs": "/docs",
        "health": "/health",
    }
