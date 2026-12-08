"""Per-IP request limiting.

The per-user quota is the primary control, but a bot can create anonymous
sessions cheaply. This adds a second ceiling per network address.

The counter lives in process memory on purpose: the deployment runs a single
Render instance, and a database round-trip on every request would cost more
than the protection is worth. If the API is ever scaled horizontally this must
move to Redis or Postgres — the limitation is stated rather than hidden.
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime

from fastapi import HTTPException, Request, status

from app.core.config import settings


class IpLimiter:
    def __init__(self, limit: int):
        self.limit = limit
        self._counts: dict[tuple[str, str], int] = {}
        self._lock = threading.Lock()

    def check(self, ip: str) -> None:
        day = datetime.now(UTC).date().isoformat()
        key = (ip, day)

        with self._lock:
            if len(self._counts) > 10_000:
                # Drop yesterday's keys so the dict cannot grow forever.
                self._counts = {k: v for k, v in self._counts.items() if k[1] == day}
            used = self._counts.get(key, 0)
            if used >= self.limit:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=(
                        f"This network has reached the daily demo limit of {self.limit} "
                        "questions. Try again tomorrow."
                    ),
                    headers={"Retry-After": "3600"},
                )
            self._counts[key] = used + 1


def client_ip(request: Request) -> str:
    """Best-effort client address behind a known number of proxies.

    `X-Forwarded-For` is append-only: each proxy adds the peer it received the
    request from, so the rightmost entries are the trustworthy ones. Counting
    `TRUSTED_PROXY_COUNT` hops from the right ignores anything a client
    prepended on the left. With no usable header — or fewer hops than expected
    — use the socket peer rather than trusting a partially spoofed chain.
    """
    fallback = request.client.host if request.client else "unknown"
    trusted = max(0, settings.trusted_proxy_count)
    if not trusted:
        return fallback

    forwarded = [
        part.strip()
        for part in request.headers.get("x-forwarded-for", "").split(",")
        if part.strip()
    ]
    index = len(forwarded) - trusted
    if index < 0:
        return fallback
    return forwarded[index]
