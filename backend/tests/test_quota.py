"""Quota refunds and proxy-aware client addresses."""

from __future__ import annotations

import uuid
from typing import Any

from starlette.requests import Request

from app.api import routes_ask
from app.api.auth import CurrentUser
from app.api.quota import client_ip
from app.api.schemas import AskRequest
from app.core.config import Settings, settings


def make_request(headers: list[tuple[bytes, bytes]] | None = None) -> Request:
    return Request(
        {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/api/ask",
            "raw_path": b"/api/ask",
            "query_string": b"",
            "headers": headers or [],
            "client": ("127.0.0.1", 1234),
            "server": ("testserver", 80),
        }
    )


# ── client address ───────────────────────────────────────────────────

def test_trusted_proxy_count_defaults_to_one():
    assert Settings.model_fields["trusted_proxy_count"].default == 1


def test_client_ip_takes_the_rightmost_hop_and_ignores_a_spoofed_left(monkeypatch):
    monkeypatch.setattr(settings, "trusted_proxy_count", 1)
    request = make_request(
        [(b"x-forwarded-for", b"6.6.6.6, 203.0.113.7")]
    )

    # 6.6.6.6 is what the client prepended; the proxy appended the real peer.
    assert client_ip(request) == "203.0.113.7"


def test_client_ip_walks_back_by_the_trusted_proxy_count(monkeypatch):
    monkeypatch.setattr(settings, "trusted_proxy_count", 2)
    request = make_request(
        [(b"x-forwarded-for", b"6.6.6.6, 198.51.100.9, 10.0.0.2")]
    )

    assert client_ip(request) == "198.51.100.9"


def test_client_ip_falls_back_to_the_socket_peer(monkeypatch):
    monkeypatch.setattr(settings, "trusted_proxy_count", 2)

    assert client_ip(make_request()) == "127.0.0.1"
    assert (
        client_ip(make_request([(b"x-forwarded-for", b"203.0.113.7")]))
        == "127.0.0.1"
    )


def test_client_ip_ignores_forwarded_header_when_no_proxy_is_trusted(monkeypatch):
    monkeypatch.setattr(settings, "trusted_proxy_count", 0)
    request = make_request([(b"x-forwarded-for", b"203.0.113.7")])

    assert client_ip(request) == "127.0.0.1"


# ── quota refunds on provider failure ────────────────────────────────

class FakeStream:
    def __init__(self, result: dict[str, Any] | None, *, explode: bool = False):
        self.result = result
        self.explode = explode

    def stream(self, question: str):
        yield {
            "type": "sources",
            "sources": [],
            "subtasks": [],
            "selected_tools": [],
            "documents_retrieved": 0,
        }
        if self.explode:
            raise RuntimeError("provider connection dropped")
        if self.result is not None:
            yield {"type": "token", "text": self.result["answer"]}
            yield {"type": "done", "result": self.result}


def run_ask(monkeypatch, stream: FakeStream) -> list[str]:
    order: list[str] = []
    thread_id = uuid.uuid4()

    monkeypatch.setattr(routes_ask._ip_limiter, "check", lambda ip: None)
    monkeypatch.setattr(routes_ask.repository, "consume_quota", lambda *a, **k: 1)
    monkeypatch.setattr(
        routes_ask.repository,
        "create_thread",
        lambda *a, **k: {"id": str(thread_id), "title": "New conversation"},
    )
    monkeypatch.setattr(routes_ask.repository, "rename_thread", lambda *a, **k: True)
    monkeypatch.setattr(
        routes_ask.repository, "refund_quota", lambda user_id: order.append("refund")
    )
    monkeypatch.setattr(
        routes_ask.repository, "add_turn", lambda *a, **k: order.append("turn")
    )
    monkeypatch.setattr(routes_ask, "build_orchestrator", lambda *a, **k: stream)

    # This test is about the route's quota refund and persistence behavior.
    # Starlette wraps sync SSE generators in AnyIO's worker pool. That pool
    # blocks in this test runtime, so capture the generator directly here; the
    # API integration suite separately checks SSE framing through TestClient.
    class CapturedResponse:
        def __init__(self, content, **_kwargs):
            self.body_iterator = content

    monkeypatch.setattr(routes_ask, "StreamingResponse", CapturedResponse)

    response = routes_ask.ask(
        AskRequest(question="What is the policy?"),
        make_request(),
        CurrentUser(id=uuid.uuid4(), email=None, is_anonymous=True),
    )
    list(response.body_iterator)
    return order


def test_provider_failure_refunds_before_storing_the_turn(monkeypatch):
    stream = FakeStream(
        {
            "answer": "I retrieved evidence but could not generate an answer.",
            "citations": [],
            "confidence": 0.0,
            "insufficient_evidence": False,
            "errors": ["Generation failed: provider unavailable"],
        }
    )

    assert run_ask(monkeypatch, stream) == ["refund", "turn"]


def test_unexpected_stream_failure_also_refunds(monkeypatch):
    assert run_ask(monkeypatch, FakeStream(None, explode=True)) == ["refund", "turn"]


def test_refusal_is_not_refunded(monkeypatch):
    stream = FakeStream(
        {
            "answer": "I could not find any evidence for that.",
            "citations": [],
            "confidence": 0.0,
            "insufficient_evidence": True,
            "errors": [],
        }
    )

    assert run_ask(monkeypatch, stream) == ["turn"]


def test_successful_answer_is_not_refunded(monkeypatch):
    stream = FakeStream(
        {
            "answer": "The policy is documented [1].",
            "citations": [{"marker": 1}],
            "confidence": 0.9,
            "insufficient_evidence": False,
            "errors": [],
        }
    )

    assert run_ask(monkeypatch, stream) == ["turn"]


def test_tool_error_alone_is_not_refunded(monkeypatch):
    stream = FakeStream(
        {
            "answer": "Documents answer the question [1].",
            "citations": [{"marker": 1}],
            "confidence": 0.8,
            "insufficient_evidence": False,
            "errors": ["erp: ERP returned HTTP 500."],
        }
    )

    assert run_ask(monkeypatch, stream) == ["turn"]
