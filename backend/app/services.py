"""Wiring shared by the routes.

Everything that touches the outside world (the LLM, the vector store, the
memory adapter) is constructed here, once per request, from the authenticated
user's id. Keeping that in one function is what makes the routes testable: a
test can monkeypatch `build_orchestrator` and never touch a provider.

Real connectors add one subtlety: connected workspaces (Gmail, Notion, Jira)
are answered by the *sensitive* LLM, while documents are still embedded by the
demo client (Groq has no embedding endpoint). Those two clients are deliberately
separate so private source content never goes to a provider that trains on
inputs.
"""

from __future__ import annotations

import base64
import json
import logging
import time
import uuid
from typing import Any

import httpx

from app.connectors.base import select_source_query
from app.connectors.erp import erp_search_tool
from app.connectors.gmail import gmail_search_tool
from app.connectors.jira import JiraAuthError, JiraConnector, JiraError
from app.connectors.notion import NotionAuthError, NotionConnector, NotionError
from app.core.config import settings
from app.core.llm import get_llm, get_sensitive_llm
from app.core.orchestrator import AgenticOrchestrator
from app.core.rag import RAGPipeline
from app.core.secrets import SecretError, decrypt_secret, encrypt_secret
from app.db import repository
from app.db.memory_store import NullMemory, ThreadMemory
from app.db.vector_store import PgVectorStore

log = logging.getLogger(__name__)


def _has_provider(user_id: uuid.UUID, provider: str) -> bool:
    try:
        return repository.has_oauth_credential(user_id, provider)
    except Exception as exc:  # noqa: BLE001 - a missing credential table must not break ask
        log.warning("Could not check %s credential: %s", provider, exc)
        return False


def _has_gmail(user_id: uuid.UUID) -> bool:
    return _has_provider(user_id, "gmail")


def _provider_payload(user_id: uuid.UUID, provider: str) -> tuple[dict | None, str | None]:
    try:
        row = repository.get_oauth_credential(user_id, provider)
        if not row:
            return None, None
        payload = json.loads(decrypt_secret(row["encrypted_refresh_token"]))
        if not isinstance(payload, dict) or not payload.get("access_token"):
            return None, f"Stored {provider.title()} credential is invalid. Reconnect {provider.title()}."
        return payload, None
    except SecretError:
        log.warning("Could not decrypt %s credential for user %s", provider, user_id)
        return (
            None,
            f"Stored {provider.title()} credential could not be decrypted. Reconnect {provider.title()}.",
        )
    except Exception as exc:  # noqa: BLE001 - bad/revoked credential must not break unrelated RAG
        log.warning("Could not load %s credential for user %s: %s", provider, user_id, type(exc).__name__)
        return None, None


def _refresh_provider_bundle(
    user_id: uuid.UUID, source: str, bundle: dict[str, Any]
) -> dict[str, Any]:
    refresh_token = bundle.get("refresh_token")
    if not refresh_token:
        raise ValueError(f"Missing {source} refresh token")

    if source == "notion":
        endpoint = "https://api.notion.com/v1/oauth/token"
        headers = {
            "Authorization": "Basic "
            + base64.b64encode(
                f"{settings.notion_client_id}:{settings.notion_client_secret}".encode()
            ).decode(),
            "Content-Type": "application/json",
        }
        refresh_body = {
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        }
    else:
        endpoint = "https://auth.atlassian.com/oauth/token"
        headers = {"Content-Type": "application/json"}
        refresh_body = {
            "grant_type": "refresh_token",
            "client_id": settings.jira_client_id,
            "client_secret": settings.jira_client_secret,
            "refresh_token": refresh_token,
        }

    response = httpx.post(endpoint, json=refresh_body, headers=headers, timeout=15)
    response.raise_for_status()
    refreshed = response.json()

    updated = dict(bundle)
    updated["access_token"] = refreshed["access_token"]
    updated["refresh_token"] = refreshed.get("refresh_token", refresh_token)
    expires_in = refreshed.get("expires_in")
    if expires_in:
        updated["expires_at"] = int(time.time()) + int(expires_in)

    row = repository.get_oauth_credential(user_id, source) or {}
    repository.save_oauth_credential(
        user_id=user_id,
        provider=source,
        account_email=row.get("account_email"),
        scopes="read content" if source == "notion" else "read:jira-work offline_access",
        encrypted_token=encrypt_secret(json.dumps(updated, separators=(",", ":"))),
    )
    return updated


def _run_notion_search(access_token: str, search_query: str) -> list[dict[str, Any]]:
    items = NotionConnector(access_token).search(search_query, limit=5)
    return [item.to_tool_item() for item in items]


def _run_jira_search(bundle: dict[str, Any], search_query: str) -> list[dict[str, Any]]:
    resources = bundle.get("resources") or [
        {"cloud_id": bundle.get("cloud_id"), "site_url": bundle.get("site_url", "")}
    ]
    items: list[dict[str, Any]] = []
    last_error: JiraError | None = None
    attempted = 0
    for resource in resources[:5]:
        cloud_id = resource.get("cloud_id") if isinstance(resource, dict) else None
        if not cloud_id:
            continue
        attempted += 1
        try:
            found = JiraConnector(
                str(bundle["access_token"]),
                str(cloud_id),
                site_url=str(resource.get("site_url", "")),
            ).search(search_query, limit=max(1, 5 - len(items)))
            items.extend(item.to_tool_item() for item in found)
        except JiraAuthError:
            raise
        except JiraError as exc:
            last_error = exc
        if len(items) >= 5:
            break
    if not items and attempted > 0 and last_error is not None:
        raise last_error
    return items[:5]


def _source_tool(user_id: uuid.UUID, source: str):
    """Build a small live-search tool from a user's encrypted credential."""
    payload, load_error = _provider_payload(user_id, source)
    if load_error:
        def error_tool(_query: str, _subtasks: list[str]) -> dict:
            return {"source": source, "items": [], "error": load_error}

        return error_tool
    if not payload:
        return None

    def run(query: str, subtasks: list[str]) -> dict:
        try:
            search_query = select_source_query(source, query, subtasks)
            bundle = dict(payload)
            expires_at = bundle.get("expires_at")
            has_refresh = bool(bundle.get("refresh_token"))
            refreshed_now = False
            if has_refresh and expires_at is not None and int(expires_at) <= int(time.time()) + 60:
                bundle = _refresh_provider_bundle(user_id, source, bundle)
                payload.update(bundle)
                refreshed_now = True

            try:
                if source == "notion":
                    items = _run_notion_search(str(bundle["access_token"]), search_query)
                else:
                    items = _run_jira_search(bundle, search_query)
            except (JiraAuthError, NotionAuthError):
                if has_refresh and not refreshed_now:
                    bundle = _refresh_provider_bundle(user_id, source, bundle)
                    payload.update(bundle)
                    if source == "notion":
                        items = _run_notion_search(str(bundle["access_token"]), search_query)
                    else:
                        items = _run_jira_search(bundle, search_query)
                else:
                    raise

            return {"source": source, "items": items}
        except (JiraAuthError, NotionAuthError) as exc:
            log.warning("%s auth failed for user %s (%s)", source, user_id, type(exc).__name__)
            return {"source": source, "items": [], "error": str(exc)}
        except (httpx.HTTPError, JiraError, NotionError, SecretError, KeyError, TypeError, ValueError) as exc:
            # Jira encodes the search text into its request URL; avoid logging
            # provider exception strings so private questions stay out of logs.
            log.warning("%s search failed for user %s (%s)", source, user_id, type(exc).__name__)
            return {
                "source": source,
                "items": [],
                "error": f"{source.title()} search failed. Reconnect if the issue persists.",
            }

    return run


def _erp_tool() -> Any | None:
    """Build the ERP tool only when it is enabled and fully configured."""
    if not settings.use_erp_tool:
        return None
    if not settings.erp_base_url or not settings.erp_api_key:
        log.warning("USE_ERP_TOOL is on but ERP_BASE_URL/ERP_API_KEY is missing; skipping ERP.")
        return None
    return erp_search_tool(
        base_url=settings.erp_base_url,
        api_key=settings.erp_api_key,
        timeout=settings.erp_timeout_s,
    )


def build_orchestrator(
    user_id: uuid.UUID, thread_id: uuid.UUID | None = None, *, timezone: str = "UTC"
) -> AgenticOrchestrator:
    """An orchestrator scoped to one user and one conversation.

    Shared demo rows are useful for the disconnected demo, but must not be
    mixed into an account with a live Gmail, Notion, or Jira connection:
    fictional demo documents can otherwise be presented as live workspace
    results. Private uploads stay scoped to this thread in either mode.
    """
    gmail_connected = _has_provider(user_id, "gmail")
    notion_connected = _has_provider(user_id, "notion")
    jira_connected = _has_provider(user_id, "jira")
    has_live_connector = gmail_connected or notion_connected or jira_connected

    embed_llm = get_llm()
    store = PgVectorStore(
        embed_llm.embed,
        user_id=user_id,
        include_demo=not has_live_connector,
        thread_id=thread_id,
    )
    pipeline = RAGPipeline(vector_store=store)
    memory = ThreadMemory(user_id, thread_id) if thread_id else NullMemory()

    tool_registry: dict = {}
    chat_llm = embed_llm

    if gmail_connected and settings.enable_gmail and settings.sensitive_llm_configured:
        chat_llm = get_sensitive_llm()
        tool_registry["gmail"] = gmail_search_tool(
            user_id,
            client_id=settings.google_client_id,
            client_secret=settings.google_client_secret,
            max_messages=settings.gmail_max_messages,
            body_chars=settings.gmail_body_chars,
            lookback_days=settings.gmail_lookback_days,
            timezone=timezone,
        )
    elif gmail_connected and settings.enable_gmail:
        # Refuse to send mail to the demo provider. The mailbox stays connected
        # but is not queried until a sensitive provider is configured again.
        log.error(
            "Gmail is connected for user %s but SENSITIVE_LLM_* is not configured; "
            "skipping the Gmail tool to avoid sending mail to the demo provider.",
            user_id,
        )

    if settings.sensitive_llm_configured:
        enabled_workspace = {
            "notion": settings.enable_notion,
            "jira": settings.enable_jira,
        }
        for source, enabled in enabled_workspace.items():
            if not enabled:
                continue
            source_tool = _source_tool(user_id, source)
            if source_tool is not None:
                chat_llm = get_sensitive_llm()
                tool_registry[source] = source_tool

    if settings.use_mock_connectors:
        # Tests and the offline demo still exercise the mock sources unless a
        # real credential already claimed the slot. Per-source flags are
        # respected so turning a source off really removes it.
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
