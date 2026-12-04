"""Conversation memory backed by Postgres.

`AgenticOrchestrator` only requires two methods — `add_message` and
`get_full_context` — so this class is a drop-in replacement for the JSON-backed
`MemoryManager` used by the CLI.

`add_message` is deliberately a no-op. The API persists a turn as one atomic
transaction *after* generation (see `repository.add_turn`), because:

  * the assistant message must store its verified citations, which only exist
    once the stream has finished;
  * writing the question first would put it in the context window twice —
    once as history and once as the current question.
"""

from __future__ import annotations

import uuid

from app.core.config import settings
from app.db import repository


class ThreadMemory:
    """Read-only conversation context for one thread."""

    def __init__(
        self,
        user_id: uuid.UUID,
        thread_id: uuid.UUID | None = None,
        *,
        max_message_chars: int = 800,
    ):
        self.user_id = user_id
        self.thread_id = thread_id
        self.max_message_chars = max_message_chars

    def add_message(self, role: str, content: str) -> None:
        """No-op: persistence happens in the route, with citations attached."""

    def get_full_context(self, max_facts: int = 8) -> str:
        parts: list[str] = []

        if self.thread_id is not None:
            messages = repository.recent_messages(
                self.thread_id, limit=settings.short_term_limit
            )
            if messages:
                lines = [
                    f"{message['role']}: {message['content'][: self.max_message_chars]}"
                    for message in messages
                ]
                parts.append("Recent conversation:\n" + "\n".join(lines))

        facts = repository.list_facts(self.user_id, limit=max_facts)
        if facts:
            lines = [f"- {fact['key']}: {fact['value']}" for fact in facts]
            parts.append("Known facts:\n" + "\n".join(lines))

        return "\n\n".join(parts)


class NullMemory:
    """Used when there is no thread yet (e.g. a one-off question)."""

    def add_message(self, role: str, content: str) -> None:
        return None

    def get_full_context(self, max_facts: int = 8) -> str:
        return ""
