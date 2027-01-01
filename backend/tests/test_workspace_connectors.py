"""Tests for Notion and Jira connectors, OAuth wiring, and live source tools."""

from __future__ import annotations

import json
import time
import uuid

import httpx
from cryptography.fernet import Fernet

from app import services
from app.api import auth as auth_module
from app.api import routes_integrations
from app.connectors.base import extract_search_terms, select_source_query
from app.connectors.jira import JiraAuthError, JiraConnector
from app.connectors.notion import NotionAuthError, NotionConnector
from app.core.config import settings
from app.core.devtools import FakeLLM
from app.core.secrets import decrypt_secret, encrypt_secret


def test_extract_search_terms_and_select_source_query():
    assert extract_search_terms(
        "What did Alice email me about ATLAS-142?",
        extra_stopwords=frozenset({"email"}),
    ) == ["Alice", "ATLAS-142"]

    selected = select_source_query(
        "jira",
        "Who is assigned to it?",
        [
            "What do emails say about the vendor contract?",
            "Who is the assignee for Jira ticket ATLAS-142?",
        ],
    )
    assert "ATLAS-142" in selected
    assert "vendor contract" not in selected


def test_notion_search_fetches_page_text_with_headers():
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/v1/search":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "object": "page",
                            "id": "page-1",
                            "url": "https://notion.so/page-1",
                            "last_edited_time": "2026-12-01T00:00:00Z",
                            "properties": {
                                "Name": {"type": "title", "title": [{"plain_text": "Release plan"}]}
                            },
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "type": "paragraph",
                        "paragraph": {"rich_text": [{"plain_text": "Ship on Friday"}]},
                    }
                ]
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        items = NotionConnector("secret-token", client=client).search("release", limit=2)

    assert len(items) == 1
    assert items[0].id == "notion:page-1"
    assert items[0].title == "Release plan"
    assert items[0].content == "Ship on Friday"
    assert items[0].uri == "https://notion.so/page-1"
    assert all(request.headers["Authorization"] == "Bearer secret-token" for request in requests)
    assert all(request.headers["Notion-Version"] == "2022-06-28" for request in requests)


def test_notion_falls_back_to_recent_pages_and_reads_database_properties():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/search":
            body = json.loads(request.content.decode())
            calls.append(body.get("query"))
            if body.get("query"):
                # Title search misses body-only and property matches.
                return httpx.Response(200, json={"results": []})
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "object": "page",
                            "id": "page-other",
                            "url": "https://notion.so/page-other",
                            "last_edited_time": "2026-12-02T00:00:00Z",
                            "properties": {
                                "Name": {"type": "title", "title": [{"plain_text": "Lunch menu"}]},
                            },
                        },
                        {
                            "object": "page",
                            "id": "page-db",
                            "url": "https://notion.so/page-db",
                            "last_edited_time": "2026-12-01T00:00:00Z",
                            "properties": {
                                "Name": {"type": "title", "title": [{"plain_text": "Weekly Sync"}]},
                                "Status": {"type": "status", "status": {"name": "Blocked"}},
                                "Target": {"type": "date", "date": {"start": "2026-12-18"}},
                                "Owner": {"type": "people", "people": [{"name": "Priya Raman"}]},
                            },
                        },
                    ]
                },
            )
        if request.url.path == "/v1/blocks/page-db/children":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "type": "to_do",
                            "to_do": {
                                "checked": False,
                                "rich_text": [{"plain_text": "Finish Kubernetes rollout"}],
                            },
                        },
                        {
                            "type": "table_row",
                            "table_row": {
                                "cells": [
                                    [{"plain_text": "Cluster"}],
                                    [{"plain_text": "eu-west-1"}],
                                ]
                            },
                        },
                    ]
                },
            )
        return httpx.Response(200, json={"results": []})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        items = NotionConnector("secret-token", client=client).search(
            "What does Notion say about Kubernetes?", limit=5
        )

    assert "Kubernetes" in calls
    assert None in calls
    assert [item.id for item in items] == ["notion:page-db"]
    assert "Status: Blocked" in items[0].content
    assert "Target: 2026-12-18" in items[0].content
    assert "Owner: Priya Raman" in items[0].content
    assert "[ ] Finish Kubernetes rollout" in items[0].content
    assert "Cluster | eu-west-1" in items[0].content


def test_notion_unauthorized_raises_auth_error():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"message": "unauthorized"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        try:
            NotionConnector("bad-token", client=client).search("plan")
        except NotionAuthError as exc:
            assert "Reconnect Notion" in str(exc)
        else:
            raise AssertionError("Expected NotionAuthError")


def test_jira_search_escapes_literal_query_and_normalizes_issue():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(dict(request.url.params))
        return httpx.Response(
            200,
            json={
                "issues": [
                    {
                        "key": "RAG-7",
                        "fields": {
                            "summary": "Add retrieval",
                            "updated": "2026-12-01T00:00:00Z",
                            "status": {"name": "In Progress"},
                            "priority": {"name": "High"},
                            "issuetype": {"name": "Task"},
                            "description": {
                                "type": "doc",
                                "content": [
                                    {
                                        "type": "paragraph",
                                        "content": [{"type": "text", "text": "Index source"}],
                                    }
                                ],
                            },
                            "assignee": {"displayName": "A User"},
                            "reporter": {"displayName": "B User"},
                            "project": {"key": "RAG"},
                        },
                    }
                ]
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        items = JiraConnector(
            "token", "cloud-1", site_url="https://example.atlassian.net", client=client
        ).search('release "plan"', limit=2)

    assert items[0].id == "jira:RAG-7"
    assert items[0].uri == "https://example.atlassian.net/browse/RAG-7"
    assert "Index source" in items[0].content
    assert "Priority: High" in items[0].content
    assert "Reporter: B User" in items[0].content
    assert '\\"plan\\"' in seen["jql"]


def test_jira_direct_key_lookup_and_bounded_project_fallback():
    seen_paths: list[str] = []
    seen_jql: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_paths.append(request.url.path)
        if request.url.path.endswith("/issue/ATLAS-142"):
            return httpx.Response(
                200,
                json={
                    "key": "ATLAS-142",
                    "fields": {
                        "summary": "Payment retry duplicates charges",
                        "updated": "2026-12-01T00:00:00Z",
                        "status": {"name": "Blocked"},
                        "priority": {"name": "Highest"},
                        "description": {
                            "type": "doc",
                            "content": [
                                {
                                    "type": "paragraph",
                                    "content": [
                                        {"type": "mention", "attrs": {"text": "@Dana"}},
                                        {"type": "text", "text": "waiting on PAY-88"},
                                    ],
                                }
                            ],
                        },
                        "project": {"key": "ATLAS"},
                    },
                },
            )
        if request.url.path.endswith("/project/search"):
            return httpx.Response(200, json={"values": [{"key": "ATLAS"}]})
        if request.url.path.endswith("/search/jql"):
            jql = request.url.params.get("jql", "")
            seen_jql.append(jql)
            if "project in (ATLAS)" in jql:
                return httpx.Response(
                    200,
                    json={
                        "issues": [
                            {
                                "key": "ATLAS-155",
                                "fields": {
                                    "summary": "SSO migration",
                                    "updated": "2026-12-02T00:00:00Z",
                                    "status": {"name": "In Review"},
                                    "project": {"key": "ATLAS"},
                                },
                            }
                        ]
                    },
                )
            return httpx.Response(200, json={"issues": []})
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        conn = JiraConnector(
            "token", "cloud-1", site_url="https://example.atlassian.net", client=client
        )
        key_items = conn.search("What is the status of ATLAS-142?", limit=5)
        broad_items = conn.search("Show me my open Jira issues", limit=5)

    assert [item.id for item in key_items] == ["jira:ATLAS-142"]
    assert "@Dana" in key_items[0].content
    assert [item.id for item in broad_items] == ["jira:ATLAS-155"]
    assert any("project in (ATLAS)" in jql for jql in seen_jql)


def test_jira_unauthorized_raises_auth_error():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"message": "unauthorized"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        try:
            JiraConnector("bad-token", "cloud-1", client=client).search("status")
        except JiraAuthError as exc:
            assert "Reconnect Jira" in str(exc)
        else:
            raise AssertionError("Expected JiraAuthError")


def test_notion_does_not_refresh_when_refresh_token_is_missing(monkeypatch):
    key = Fernet.generate_key().decode()
    monkeypatch.setattr(settings, "token_encryption_key", key)
    user_id = uuid.uuid4()

    # Simulate an existing Notion credential written with a past expiry and no refresh_token.
    encrypted = encrypt_secret(
        json.dumps(
            {
                "access_token": "notion-access-token",
                "refresh_token": None,
                "expires_at": int(time.time()) - 500,
                "workspace_id": "ws-1",
            }
        )
    )
    monkeypatch.setattr(
        services.repository,
        "get_oauth_credential",
        lambda uid, provider: {
            "provider": provider,
            "account_email": "Team Wiki",
            "scopes": "read content",
            "encrypted_refresh_token": encrypted,
        },
    )
    monkeypatch.setattr(
        services.httpx,
        "post",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("should not refresh Notion")),
    )
    monkeypatch.setattr(
        services,
        "_run_notion_search",
        lambda token, q: [{"id": "notion:p1", "title": "Q4 Plan", "content": f"Match for {q}"}],
    )

    tool = services._source_tool(user_id, "notion")
    assert tool is not None
    result = tool("What is the Q4 plan?", ["What Notion docs discuss the Q4 plan?"])

    assert "error" not in result
    assert result["items"][0]["id"] == "notion:p1"


def test_jira_refreshes_expired_token_and_saves_updated_bundle(monkeypatch):
    key = Fernet.generate_key().decode()
    monkeypatch.setattr(settings, "token_encryption_key", key)
    monkeypatch.setattr(settings, "jira_client_id", "jira-cid")
    monkeypatch.setattr(settings, "jira_client_secret", "jira-sec")
    user_id = uuid.uuid4()

    encrypted = encrypt_secret(
        json.dumps(
            {
                "access_token": "stale-token",
                "refresh_token": "refresh-1",
                "expires_at": int(time.time()) - 10,
                "resources": [
                    {
                        "cloud_id": "cloud-1",
                        "site_url": "https://example.atlassian.net",
                        "name": "Example",
                    }
                ],
            }
        )
    )
    saved: list[dict] = []
    monkeypatch.setattr(
        services.repository,
        "get_oauth_credential",
        lambda uid, provider: {
            "provider": provider,
            "account_email": "Example",
            "scopes": "read:jira-work offline_access",
            "encrypted_refresh_token": encrypted,
        },
    )
    monkeypatch.setattr(
        services.repository,
        "save_oauth_credential",
        lambda **kwargs: saved.append(kwargs),
    )

    def fake_post(url, **kwargs):
        assert url == "https://auth.atlassian.com/oauth/token"
        return httpx.Response(
            200,
            json={
                "access_token": "fresh-token",
                "refresh_token": "refresh-2",
                "expires_in": 3600,
            },
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr(services.httpx, "post", fake_post)
    monkeypatch.setattr(
        services,
        "_run_jira_search",
        lambda bundle, _q: [
            {
                "id": "jira:ENG-1",
                "title": "ENG-1: Ready",
                "content": f"Token={bundle['access_token']}",
            }
        ],
    )

    tool = services._source_tool(user_id, "jira")
    assert tool is not None
    result = tool("Check ENG-1", [])

    assert result["items"][0]["content"] == "Token=fresh-token"
    assert len(saved) == 1
    persisted = json.loads(decrypt_secret(saved[0]["encrypted_token"]))
    assert persisted["refresh_token"] == "refresh-2"  # noqa: S105
    assert persisted["access_token"] == "fresh-token"  # noqa: S105


def test_notion_callback_leaves_expires_at_none_when_provider_omits_expires_in(monkeypatch):
    key = Fernet.generate_key().decode()
    monkeypatch.setattr(settings, "token_encryption_key", key)
    monkeypatch.setattr(settings, "notion_client_id", "n-cid")
    monkeypatch.setattr(settings, "notion_client_secret", "n-sec")
    user_id = uuid.uuid4()
    saved: list[dict] = []

    monkeypatch.setattr(routes_integrations, "_provider_state_user", lambda *_a, **_k: user_id)
    monkeypatch.setattr(
        routes_integrations,
        "_oauth_token",
        lambda *_a, **_k: {
            "access_token": "notion-secret",
            "workspace_id": "ws-1",
            "workspace_name": "Northwind",
        },
    )
    monkeypatch.setattr(
        routes_integrations.repository,
        "save_oauth_credential",
        lambda **kwargs: saved.append(kwargs),
    )

    request = httpx.Request("GET", "http://localhost/api/integrations/notion/callback")
    response = routes_integrations.notion_callback(request, code="abc", state="xyz")

    assert response.status_code == 303
    assert response.headers["location"].endswith("/?notion=connected")
    stored = json.loads(decrypt_secret(saved[0]["encrypted_token"]))
    assert stored["access_token"] == "notion-secret"  # noqa: S105
    assert stored["expires_at"] is None


def test_unreadable_credential_flags_reconnect_in_status_and_tool(monkeypatch):
    key = Fernet.generate_key().decode()
    monkeypatch.setattr(settings, "token_encryption_key", key)
    monkeypatch.setattr(settings, "notion_client_id", "n-cid")
    monkeypatch.setattr(settings, "notion_client_secret", "n-sec")
    monkeypatch.setattr(settings, "sensitive_llm_api_key", "gsk_test_key")
    monkeypatch.setattr(settings, "enable_notion", True)
    user = auth_module.CurrentUser(id=uuid.uuid4(), email="u@example.com", is_anonymous=False)

    monkeypatch.setattr(
        routes_integrations.repository,
        "get_oauth_credential",
        lambda _uid, _provider: {
            "provider": "notion",
            "account_email": "Old Workspace",
            "scopes": "read content",
            "encrypted_refresh_token": "not-valid-fernet-ciphertext",
            "created_at": "2026-12-01T00:00:00Z",
            "updated_at": "2026-12-01T00:00:00Z",
        },
    )

    status = routes_integrations.notion_status(user)
    assert status["connected"] is False
    assert status["can_connect"] is True
    assert "could not be decrypted" in status["reason"]

    tool = services._source_tool(user.id, "notion")
    assert tool is not None
    result = tool("anything", [])
    assert "Reconnect Notion" in result["error"]


def test_build_orchestrator_disables_demo_data_for_notion_or_jira(monkeypatch):
    monkeypatch.setattr(settings, "sensitive_llm_preset", "groq")
    monkeypatch.setattr(settings, "sensitive_llm_api_key", "gsk_test_key")
    monkeypatch.setattr(settings, "enable_notion", True)
    monkeypatch.setattr(settings, "enable_jira", True)
    monkeypatch.setattr(settings, "use_mock_connectors", False)
    user_id = uuid.uuid4()

    seen_include_demo: list[bool] = []
    fake = FakeLLM()
    monkeypatch.setattr(services, "get_llm", lambda: fake)
    monkeypatch.setattr(services, "get_sensitive_llm", lambda: fake)
    monkeypatch.setattr(
        services.repository,
        "has_oauth_credential",
        lambda _uid, provider: provider == "notion",
    )
    monkeypatch.setattr(services, "_source_tool", lambda _uid, s: (lambda q, sub: {"source": s, "items": []}) if s == "notion" else None)

    class SpyStore:
        def __init__(self, _embed, *, user_id=None, include_demo=True, thread_id=None):
            seen_include_demo.append(include_demo)

    monkeypatch.setattr(services, "PgVectorStore", SpyStore)

    orch = services.build_orchestrator(user_id)
    assert seen_include_demo == [False]
    assert "notion" in orch.tool_registry
