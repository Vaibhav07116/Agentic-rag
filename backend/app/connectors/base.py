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

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

_TOKEN_RE = re.compile(r"[\w.+-]+@[\w.-]+|[A-Za-z0-9_]+(?:-[A-Za-z0-9_]+)+|[A-Za-z0-9_]+")

_COMMON_STOPWORDS: frozenset[str] = frozenset(
    {
        "a", "about", "all", "am", "an", "and", "any", "are", "as", "at",
        "be", "been", "being", "between", "both", "but", "by",
        "can", "check", "could",
        "did", "do", "does", "doing", "done", "during",
        "each", "explain",
        "few", "find", "for", "from",
        "get", "give", "got",
        "had", "has", "have", "having", "he", "her", "here", "hers", "him", "his", "how",
        "i", "if", "in", "into", "is", "it", "its",
        "just",
        "last", "latest", "list", "look",
        "me", "might", "more", "most", "my", "myself",
        "need", "new", "newest", "no", "not", "now",
        "of", "on", "or", "other", "our", "ours", "out", "over",
        "please",
        "recent", "recently", "regarding", "related",
        "say", "says", "said", "search", "see", "she", "should", "show", "some", "such",
        "summarize", "summary",
        "tell", "than", "that", "the", "their", "them", "then", "there", "these", "they",
        "this", "those", "through", "to", "today", "too",
        "under", "until", "up", "us",
        "very",
        "want", "was", "we", "were", "what", "when", "where", "which", "while", "who",
        "whom", "why", "will", "with", "would",
        "you", "your", "yours", "yesterday",
    }
)

_SOURCE_HINTS: dict[str, tuple[str, ...]] = {
    "gmail": ("gmail", "email", "e-mail", "mail", "message", "inbox", "thread", "reply"),
    "notion": ("notion", "doc", "docs", "document", "page", "wiki", "brief", "notes", "spec"),
    "jira": ("jira", "issue", "ticket", "task", "sprint", "blocker", "bug", "status"),
}


def extract_search_terms(
    text: str,
    *,
    extra_stopwords: frozenset[str] = frozenset(),
    max_terms: int = 8,
) -> list[str]:
    """Pull meaningful search tokens out of a natural-language question.

    External APIs (Gmail, Notion, Jira) treat full English sentences like
    "What did Alice say in her email about deployment?" as strict search terms
    and return zero matches. Stripping conversational filler keeps entities,
    ticket keys, email addresses, and topic nouns intact.
    """
    stop = _COMMON_STOPWORDS | extra_stopwords
    terms: list[str] = []
    seen: set[str] = set()
    for raw in _TOKEN_RE.findall(text or ""):
        token = raw.strip(".,!?:;'\"")
        if not token:
            continue
        folded = token.casefold()
        if folded in stop:
            continue
        if len(token) == 1 and token.islower():
            continue
        if folded in seen:
            continue
        seen.add(folded)
        terms.append(token)
        if len(terms) >= max_terms:
            break
    return terms


def select_source_query(source: str, query: str, subtasks: Sequence[str]) -> str:
    """Combine the user's question with only the subtasks relevant to `source`.

    Concatenating every subtask across all sources leaks unrelated keywords
    (such as "email threads" into Jira or "blockers" into Notion). Keeping only
    subtasks that fit `source` retains follow-up context without noise.
    """
    base = (query or "").strip()
    if not subtasks:
        return base

    own_hints = _SOURCE_HINTS.get(source, ())
    other_hints = tuple(
        word
        for name, words in _SOURCE_HINTS.items()
        if name != source
        for word in words
    )
    matched: list[str] = []
    for subtask in subtasks:
        text = (subtask or "").strip()
        if not text:
            continue
        lowered = text.casefold()
        has_own = any(word in lowered for word in own_hints)
        has_other = any(word in lowered for word in other_hints)
        if has_own or not has_other:
            matched.append(text)

    if not matched:
        return base
    combined = " ".join([base, *matched]) if base else " ".join(matched)
    return combined[:400]


def score_text_match(text: str, terms: Sequence[str]) -> int:
    """Count distinct search terms that appear in `text` (case-insensitive)."""
    if not text or not terms:
        return 0
    lowered = text.casefold()
    return sum(1 for term in terms if term.casefold() in lowered)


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
