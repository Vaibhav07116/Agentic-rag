"""`POST /api/ask` — the streaming answer endpoint.

Server-Sent Events rather than WebSockets: the traffic is one-directional, SSE
reconnects automatically, and it survives every proxy Render puts in front of
the app.

Event sequence:

    {"type": "thread", ...}                 once, before any work
    {"type": "sources", ...}                evidence found, before generation
    {"type": "token", "text": "..."}        many
    {"type": "done", "result": {...}}       the verified answer + citations

The `done` event is authoritative. Tokens are the model's raw draft; the result
carries the version whose citation markers have been checked in code.
"""

from __future__ import annotations

import json
import logging
import uuid

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import StreamingResponse

from app.api.auth import CurrentUser, CurrentUserDep
from app.api.quota import IpLimiter, client_ip
from app.api.schemas import AskRequest
from app.core.config import settings
from app.db import repository
from app.services import build_orchestrator

log = logging.getLogger(__name__)

router = APIRouter(tags=["ask"])
_ip_limiter = IpLimiter(limit=settings.demo_ip_daily_limit)

SSE_HEADERS = {
    "Cache-Control": "no-cache, no-transform",
    "Connection": "keep-alive",
    # Stops nginx-style proxies from buffering the stream into one blob.
    "X-Accel-Buffering": "no",
}


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n"


def _title(question: str) -> str:
    first_line = question.strip().splitlines()[0]
    return (first_line[:80] + "…") if len(first_line) > 80 else first_line


def _generation_failed(result: dict) -> bool:
    """Distinguish a provider failure from a deliberate no-evidence refusal."""
    return any(
        str(error).startswith("Generation failed:")
        for error in (result.get("errors") or [])
    )


@router.post("/ask")
def ask(
    payload: AskRequest,
    request: Request,
    user: CurrentUser = CurrentUserDep,
):
    thread: dict | None = None
    if payload.thread_id is not None:
        thread = repository.get_thread(user.id, payload.thread_id)
        if thread is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Thread not found.")

    # Cheap in-memory check first, then the per-user allowance. Spending a
    # user's quota on a request that was rejected anyway would be unfair.
    _ip_limiter.check(client_ip(request))

    try:
        repository.consume_quota(user.id, settings.daily_query_limit)
    except repository.QuotaExceeded as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(exc),
            headers={"Retry-After": "3600"},
        ) from exc

    if thread is None:
        thread = repository.create_thread(user.id, title=_title(payload.question))

    thread_id = uuid.UUID(thread["id"])

    # A file uploaded before the first question creates the conversation with
    # the default title. The first real question gives it a useful name, and
    # the stream's opening event carries the new title to the sidebar.
    if thread["title"] == "New conversation":
        title = _title(payload.question)
        if repository.rename_thread(user.id, thread_id, title):
            thread["title"] = title

    try:
        orchestrator = build_orchestrator(user.id, thread_id, timezone=payload.timezone)
    except Exception:
        # The question was charged but no answer can be produced.
        repository.refund_quota(user.id)
        raise

    def events():
        yield _sse({"type": "thread", "thread_id": thread["id"], "title": thread["title"]})

        answer = ""
        result: dict | None = None

        try:
            for event in orchestrator.stream(payload.question):
                if event["type"] == "token":
                    answer += event["text"]
                elif event["type"] == "done":
                    result = event["result"]
                yield _sse(event)
        except Exception:
            log.exception("Streaming answer failed for thread %s", thread_id)
            # The provider failed before a usable answer existed: return the
            # question to the user's allowance. A refusal is not this path.
            repository.refund_quota(user.id)
            message = (
                "The answer could not be generated. The retrieval step completed, "
                "but the model provider failed."
            )
            yield _sse({"type": "error", "message": message})
            repository.add_turn(
                thread_id,
                payload.question,
                answer or message,
                [],
                0.0,
            )
            return

        if result is not None:
            if _generation_failed(result):
                repository.refund_quota(user.id)
            repository.add_turn(
                thread_id,
                payload.question,
                result.get("answer", ""),
                result.get("citations", []),
                result.get("confidence", 0.0),
                result.get("insufficient_evidence", False),
            )

    return StreamingResponse(events(), media_type="text/event-stream", headers=SSE_HEADERS)
