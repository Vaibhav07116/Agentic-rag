"""Source connectors: the seam between the agent and external systems.

Deliberately named `connectors`, not `mcp`.

The original layout had an empty package called `mcp/`. That name shadows the
official `mcp` Python SDK, so `from mcp import ClientSession` inside this
project would import the local folder instead of the SDK and fail in a
confusing way. MCP is how we *talk* to a source; it is not the source's
identity in our domain model.

Each connector returns normalized `SourceItem`s. That normalization is the
whole point: Gmail threads, Notion pages, and Jira issues look nothing alike,
but everything downstream only sees the same six fields.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable


@dataclass
class SourceItem:
    """One retrieved thing, normalized.

    `occurred_at` is when the event happened in the source system (not when we
    fetched it) — conflict resolution depends on that distinction.
    """

    id: str
    title: str
    content: str
    source: str
    occurred_at: str | None = None
    author: str | None = None
    uri: str | None = None
    kind: str = "item"
    trust: float = 0.8
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_evidence_kwargs(self) -> dict[str, Any]:
        """Shape expected by `EvidenceManager.add_evidence`."""
        return {
            "source_id": self.id,
            "content": self.content,
            "similarity_score": 0.8,
            "retrieval_method": f"{self.source}_mcp",
            "metadata": {
                "title": self.title,
                "author": self.author,
                "occurred_at": self.occurred_at,
                "uri": self.uri,
                "kind": self.kind,
                "trust": self.trust,
                **self.metadata,
            },
        }

    def to_tool_item(self) -> dict[str, Any]:
        """Shape `AgenticOrchestrator._collect_evidence` already consumes.

        Tool results are dictionaries, not dataclasses, because they cross a
        thread boundary (see `_execute_tools`). Keeping the conversion here
        means a new connector cannot forget a field.
        """
        return {
            "id": self.id,
            "title": self.title,
            "content": self.content,
            "author": self.author,
            "occurred_at": self.occurred_at,
            "uri": self.uri,
            "kind": self.kind,
            "trust": self.trust,
            **self.metadata,
        }


@runtime_checkable
class Connector(Protocol):
    """Minimal contract every source adapter implements.

    `search` is intentionally query-shaped rather than a raw API passthrough:
    the planner should not need to know Gmail's search syntax or Jira's JQL.
    """

    name: str

    def search(self, query: str, *, limit: int = 5) -> list[SourceItem]:
        ...
