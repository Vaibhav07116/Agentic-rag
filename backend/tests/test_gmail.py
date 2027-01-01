"""Gmail parsing, filtering and query shaping — no network, no mailbox."""

from __future__ import annotations

import base64
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.connectors.gmail import (
    GmailAuthError,
    GmailConnector,
    GmailError,
    html_to_text,
)


def b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode()


def message(
    message_id: str,
    subject: str,
    sender: str,
    body: str = "",
    *,
    mime: str = "text/plain",
    parts: list[dict] | None = None,
) -> dict:
    payload: dict = {
        "mimeType": mime,
        "headers": [
            {"name": "Subject", "value": subject},
            {"name": "From", "value": sender},
        ],
    }
    if parts is not None:
        payload["parts"] = parts
    elif body:
        payload["body"] = {"data": b64(body)}
    return {
        "id": message_id,
        "threadId": f"thread-{message_id}",
        "internalDate": "1700000000000",
        "payload": payload,
    }


class FakeResponse:
    def __init__(self, body: dict, status_code: int = 200):
        self._body = body
        self.status_code = status_code

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return self._body


class FakeClient:
    def __init__(self, responses: list[dict | FakeResponse]):
        self._responses = list(responses)
        self.calls: list[tuple[str, dict]] = []

    def get(self, url: str, **kwargs):
        self.calls.append((url, kwargs.get("params") or {}))
        response = self._responses.pop(0)
        if isinstance(response, FakeResponse):
            return response
        return FakeResponse(response)


def connector(client: FakeClient) -> GmailConnector:
    return GmailConnector("access-token", client=client, max_messages=5)


def test_search_drops_otp_and_google_alerts_and_redacts_numbers():
    client = FakeClient(
        [
            {
                "messages": [
                    {"id": "keep"},
                    {"id": "otp"},
                    {"id": "google"},
                ]
            },
            message(
                "keep",
                "Invoice for October",
                "billing@vendor.example",
                "Account number 123456789012 is due on Friday.",
            ),
            message(
                "otp",
                "Quick note",
                "person@example.com",
                "Your verification code is 483920.",
            ),
            message(
                "google",
                "Security alert",
                "no-reply@accounts.google.com",
                "A new device signed in.",
            ),
        ]
    )

    items = connector(client).search("invoice", limit=5)

    assert len(items) == 1
    item = items[0]
    assert item.id == "gmail:keep"
    assert item.title == "Invoice for October"
    assert item.source == "gmail"
    assert "123456789012" not in item.content
    assert "[redacted-number]" in item.content
    assert item.uri.endswith("#all/keep")
    assert item.metadata == {"thread_id": "thread-keep"}


def test_plain_text_is_preferred_over_html():
    client = FakeClient(
        [
            {"messages": [{"id": "m1"}]},
            message(
                "m1",
                "Notes",
                "person@example.com",
                parts=[
                    {"mimeType": "text/plain", "body": {"data": b64("Plain version")}},
                    {
                        "mimeType": "text/html",
                        "body": {"data": b64("<p>Rich version</p>")},
                    },
                ],
            ),
        ]
    )

    items = connector(client).search("notes")

    assert len(items) == 1
    assert items[0].content == "Plain version"


def test_html_is_converted_when_no_plain_part_exists():
    client = FakeClient(
        [
            {"messages": [{"id": "m1"}]},
            message(
                "m1",
                "Notes",
                "person@example.com",
                parts=[
                    {
                        "mimeType": "text/html",
                        "body": {
                            "data": b64(
                                "<style>.x{}</style><p>Hello <b>world</b></p>"
                                "<script>alert(1)</script>"
                            )
                        },
                    }
                ],
            ),
        ]
    )

    items = connector(client).search("notes")

    assert len(items) == 1
    assert items[0].content == "Hello world"
    assert "alert" not in items[0].content


def test_attachments_are_ignored():
    client = FakeClient(
        [
            {"messages": [{"id": "m1"}]},
            message(
                "m1",
                "Report",
                "person@example.com",
                parts=[
                    {"mimeType": "text/plain", "body": {"data": b64("Visible body")}},
                    {
                        "mimeType": "text/plain",
                        "filename": "secrets.txt",
                        "body": {"data": b64("hidden attachment")},
                    },
                ],
            ),
        ]
    )

    items = connector(client).search("report")

    assert items[0].content == "Visible body"
    assert "hidden attachment" not in items[0].content


def test_empty_messages_are_skipped():
    client = FakeClient(
        [
            {"messages": [{"id": "empty"}, {"id": "full"}]},
            message("empty", "No body", "person@example.com"),
            message("full", "Has body", "person@example.com", "Useful text"),
        ]
    )

    items = connector(client).search("text")

    assert [item.id for item in items] == ["gmail:full"]


def test_search_query_is_bounded_and_excludes_spam():
    connector_ = GmailConnector("token", lookback_days=30)
    query = connector_._search_query("  invoice\n2024  ")
    assert query == "invoice 2024 newer_than:30d -in:spam -in:trash -in:draft"
    assert len(connector_._search_query("x" * 500)) < 400


def test_exact_count_pages_through_ids_without_fetching_bodies():
    client = FakeClient(
        [
            {"messages": [{"id": "a"}, {"id": "b"}], "nextPageToken": "page-2"},
            {"messages": [{"id": "c"}]},
        ]
    )

    count = connector(client).count_on_date(
        date(2026, 11, 25), timezone="Asia/Kolkata", direction="received"
    )

    assert count == 3
    assert all(url.endswith("/messages") for url, _ in client.calls)
    assert client.calls[0][1]["maxResults"] == 500
    assert client.calls[0][1]["q"].endswith("-in:sent -in:spam -in:trash -in:draft")
    assert client.calls[1][1]["pageToken"] == "page-2"


def test_exact_count_uses_selected_timezone_boundaries():
    day = date(2026, 11, 25)
    query = GmailConnector._count_query(day, timezone="Asia/Kolkata", direction="all")
    terms = dict(term.split(":", 1) for term in query.split()[:2])
    start = datetime.combine(day, time.min, tzinfo=ZoneInfo("Asia/Kolkata"))
    end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=ZoneInfo("Asia/Kolkata"))

    assert int(terms["after"]) == int(start.timestamp()) - 1
    assert int(terms["before"]) == int(end.timestamp())


def test_exact_count_detects_repeated_page_token():
    client = FakeClient(
        [
            {"messages": [{"id": "a"}], "nextPageToken": "same"},
            {"messages": [{"id": "b"}], "nextPageToken": "same"},
        ]
    )

    with pytest.raises(GmailError, match="repeated a page token"):
        connector(client).count_on_date(
            date(2026, 11, 25), timezone="UTC", direction="received"
        )


def test_unauthorized_asks_the_user_to_reconnect():
    client = FakeClient([FakeResponse({}, status_code=401)])
    with pytest.raises(GmailAuthError, match="Reconnect"):
        connector(client).search("anything")


def test_forbidden_asks_the_user_to_reconnect():
    client = FakeClient([FakeResponse({}, status_code=403)])
    with pytest.raises(GmailAuthError, match="Reconnect"):
        connector(client).search("anything")


def test_other_status_is_a_generic_gmail_error():
    class Boom(FakeResponse):
        def raise_for_status(self) -> None:
            import httpx

            raise httpx.HTTPStatusError("boom", request=None, response=None)  # type: ignore[arg-type]

    client = FakeClient([Boom({}, status_code=500)])
    with pytest.raises(GmailError, match="error"):
        connector(client).search("anything")


def test_html_table_cells_do_not_merge_and_blank_plain_falls_back_to_html():
    assert html_to_text("<table><tr><td>Item</td><td>1200</td></tr></table>") == "Item 1200"

    client = FakeClient(
        [
            {"messages": [{"id": "m1"}]},
            message(
                "m1",
                "Report",
                "person@example.com",
                parts=[
                    {"mimeType": "text/plain", "body": {"data": b64("   \r\n  ")}},
                    {"mimeType": "text/html", "body": {"data": b64("<p>HTML content</p>")}},
                ],
            ),
        ]
    )

    items = connector(client).search("report")
    assert len(items) == 1
    assert items[0].content == "HTML content"


def test_natural_language_mail_query_extracts_keywords_and_falls_back_to_or():
    client = FakeClient(
        [
            {"messages": []},  # strict AND query returns nothing
            {"messages": [{"id": "m1"}]},  # OR fallback finds it
            message("m1", "Project Atlas", "alice@example.com", "Atlas deployment is on Friday."),
        ]
    )

    items = connector(client).search("What did Alice email me about Project Atlas?", limit=5)

    assert len(items) == 1
    assert items[0].id == "gmail:m1"
    first_q = client.calls[0][1]["q"]
    second_q = client.calls[1][1]["q"]
    assert "Alice Project Atlas" in first_q
    assert "(Alice OR Project OR Atlas)" in second_q


def test_recent_mailbox_listing_queries_do_not_require_literal_words():
    client = FakeClient(
        [
            {"messages": [{"id": "m1"}]},
            message("m1", "Weekly Update", "lead@example.com", "All milestones on track."),
        ]
    )

    items = connector(client).search("Summarize my recent emails", limit=5)

    assert len(items) == 1
    assert client.calls[0][1]["q"].startswith("newer_than:")


def test_latest_email_from_sender_preserves_sender_filter():
    client = FakeClient(
        [
            {"messages": [{"id": "m1"}]},
            message("m1", "Invoice", "bob@example.com", "Please review invoice 42."),
        ]
    )

    items = connector(client).search("Find my latest email from Bob", limit=5)

    assert len(items) == 1
    assert client.calls[0][1]["q"].startswith("Bob ")


def test_html_to_text_strips_scripts_and_keeps_blocks():
    assert html_to_text("<p>First</p><p>Second</p>") == "First\nSecond"
    assert html_to_text("<script>x()</script>Only text") == "Only text"


def test_gmail_search_tool_handles_secret_requests_and_undecryptable_tokens(monkeypatch):
    import uuid

    from app.connectors import gmail as gmail_mod
    from app.core.config import settings
    from app.db import repository

    monkeypatch.setattr(settings, "token_encryption_key", "")
    user_id = uuid.uuid4()
    tool = gmail_mod.gmail_search_tool(
        user_id, client_id="cid", client_secret="sec"  # noqa: S106
    )

    with pytest.raises(GmailError, match="cannot retrieve one-time codes"):
        tool("What is my OTP?", [])

    monkeypatch.setattr(
        repository,
        "get_oauth_credential",
        lambda _uid, _prov: {"encrypted_refresh_token": "corrupted-ciphertext"},
    )
    with pytest.raises(GmailAuthError, match="Reconnect Gmail"):
        tool("Summarize my recent emails", [])


def test_gmail_search_tool_resolves_followup_via_subtasks(monkeypatch):
    import uuid

    from cryptography.fernet import Fernet

    from app.connectors import gmail as gmail_mod
    from app.core.config import settings
    from app.core.secrets import encrypt_secret
    from app.db import repository

    monkeypatch.setattr(settings, "token_encryption_key", Fernet.generate_key().decode())
    encrypted = encrypt_secret("refresh-token")
    monkeypatch.setattr(
        repository,
        "get_oauth_credential",
        lambda _uid, _prov: {"encrypted_refresh_token": encrypted},
    )
    monkeypatch.setattr(gmail_mod, "refresh_access_token", lambda *_a, **_k: "access-token")

    seen_queries: list[str] = []

    class FakeGmailConn:
        def __init__(self, *_args, **_kwargs):
            pass

        def search(self, query: str, *, limit: int = 5):
            seen_queries.append(query)
            return []

    monkeypatch.setattr(gmail_mod, "GmailConnector", FakeGmailConn)
    tool = gmail_mod.gmail_search_tool(
        uuid.uuid4(), client_id="cid", client_secret="sec"  # noqa: S106
    )

    tool("When did she send it?", ["When did Alice send the email about Project Atlas?"])
    assert seen_queries
    assert "Alice" in seen_queries[0]
    assert "Project Atlas" in seen_queries[0]
