"""Gmail connector — not implemented yet (Phase 5).

There is no first-party, SLA-backed Gmail MCP server. The plan is either the
Google Workspace MCP server or a thin adapter over the Gmail REST API behind
this same `search()` shape.

Implementing it requires:
  1. a Google Cloud project + OAuth client (Desktop or Web),
  2. scopes: gmail.readonly (never gmail.modify here),
  3. `users.messages.list` with a server-side `q=` filter,
  4. `users.messages.get` for bodies only on the top-N message ids,
     because fetching 40 bodies to throw away 32 is the main token cost.

Keep this module importable and fail loudly at call time: a partially written
connector that silently returns [] would look like "no emails matched", which
is a much worse failure than an exception.
"""

from __future__ import annotations

from app.connectors.base import SourceItem


class GmailConnector:
    name = "gmail"

    def search(self, query: str, *, limit: int = 5) -> list[SourceItem]:
        raise NotImplementedError(
            "Gmail connector is not implemented yet. "
            "Set ENABLE_GMAIL=false to use the mock tools, or implement "
            "connectors/gmail.py (see module docstring)."
        )
