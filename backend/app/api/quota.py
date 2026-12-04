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
    """Best-effort client address behind Render's proxy.

    `X-Forwarded-For` is client-controlled unless a trusted proxy overwrites
    it. It is used only for a coarse abuse ceiling; the per-user quota is the
    control that actually matters.
    """
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"
