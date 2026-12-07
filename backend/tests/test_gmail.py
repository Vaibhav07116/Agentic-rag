"""Gmail parsing, filtering and query shaping — no network, no mailbox."""

from __future__ import annotations

import base64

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


def test_html_to_text_strips_scripts_and_keeps_blocks():
    assert html_to_text("<p>First</p><p>Second</p>") == "First\nSecond"
    assert html_to_text("<script>x()</script>Only text") == "Only text"
