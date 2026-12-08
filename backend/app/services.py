"""Wiring shared by the routes.

Everything that touches the outside world (the LLM, the vector store, the
memory adapter) is constructed here, once per request, from the authenticated
user's id. Keeping that in one function is what makes the routes testable: a
test can monkeypatch `build_orchestrator` and never touch a provider.

Real connectors add one subtlety: a mailbox is answered by the *sensitive*
LLM, but documents are still embedded by the demo client (Groq has no embedding
endpoint). Those two clients are deliberately separate so a Gmail answer can
never silently fall back to a provider that trains on inputs.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from app.connectors.erp import erp_search_tool
from app.connectors.gmail import gmail_search_tool
from app.core.config import settings
from app.core.llm import get_llm, get_sensitive_llm
from app.core.orchestrator import AgenticOrchestrator
from app.core.rag import RAGPipeline
from app.db import repository
from app.db.memory_store import NullMemory, ThreadMemory
from app.db.vector_store import PgVectorStore

log = logging.getLogger(__name__)


def _has_gmail(user_id: uuid.UUID) -> bool:
    try:
        return repository.has_oauth_credential(user_id, "gmail")
    except Exception as exc:  # noqa: BLE001 - a missing credential table must not break ask
        log.warning("Could not check Gmail credential: %s", exc)
        return False


def _erp_tool() -> Any | None:
    """Build the ERP tool only when it is enabled and fully configured."""
    if not settings.use_erp_tool:
        return None
    if not settings.erp_base_url or not settings.erp_api_key:
        log.warning(
            "USE_ERP_TOOL is on but ERP_BASE_URL/ERP_API_KEY is missing; skipping ERP."
        )
        return None
    return erp_search_tool(
        base_url=settings.erp_base_url,
        api_key=settings.erp_api_key,
        timeout=settings.erp_timeout_s,
    )


def build_orchestrator(
    user_id: uuid.UUID, thread_id: uuid.UUID | None = None
) -> AgenticOrchestrator:
    """An orchestrator scoped to one user and one conversation.

    `include_demo=True` means the shared demo workspace (rows with a NULL
    user_id) is visible to everyone. Private uploads are scoped to this thread,
    so one conversation cannot retrieve another conversation's files.
    """
    embed_llm = get_llm()
    store = PgVectorStore(
        embed_llm.embed,
        user_id=user_id,
        include_demo=True,
        thread_id=thread_id,
    )
    pipeline = RAGPipeline(vector_store=store)
    memory = ThreadMemory(user_id, thread_id) if thread_id else NullMemory()

    tool_registry: dict = {}
    chat_llm = embed_llm

    gmail_connected = _has_gmail(user_id)
    if gmail_connected and settings.sensitive_llm_configured:
        chat_llm = get_sensitive_llm()
        tool_registry["gmail"] = gmail_search_tool(
            user_id,
            client_id=settings.google_client_id,
            client_secret=settings.google_client_secret,
            max_messages=settings.gmail_max_messages,
            body_chars=settings.gmail_body_chars,
            lookback_days=settings.gmail_lookback_days,
        )
    elif gmail_connected:
        # Refuse to send mail to the demo provider. The mailbox stays connected
        # but is not queried until a sensitive provider is configured again.
        log.error(
            "Gmail is connected for user %s but SENSITIVE_LLM_* is not configured; "
            "skipping the Gmail tool to avoid sending mail to the demo provider.",
            user_id,
        )

    if settings.use_mock_connectors:
        # Tests and the offline demo still exercise the mock sources unless a
        # real credential already claimed the "gmail" slot. Per-source flags
        # are respected so turning a source off really removes it.
        from app.core.orchestrator import TOOL_REGISTRY

        for name in settings.enabled_sources:
            entry = TOOL_REGISTRY.get(name)
            if entry is not None:
                tool_registry.setdefault(name, entry["run"])

    erp_tool = _erp_tool()
    if erp_tool is not None:
        tool_registry["erp"] = erp_tool

    return AgenticOrchestrator(
        llm=chat_llm,
        memory=memory,
        rag_pipeline=pipeline,
        tool_registry=tool_registry,
    )


def limits() -> dict:
    return {
        "daily_per_user": settings.daily_query_limit,
        "daily_per_ip": settings.demo_ip_daily_limit,
    }
