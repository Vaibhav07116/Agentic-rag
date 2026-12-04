"""Jira connector — not implemented yet (Phase 5).

Atlassian runs an official remote MCP server (OAuth 2.1) for Jira. The
implementation will map a natural-language question to JQL, e.g.

    project = PROJ AND status != Done AND updated >= -90d ORDER BY updated DESC

Notes for implementation:
  * Never build JQL by string-concatenating raw user text; validate the
    project key against a strict pattern first.
  * `fields.updated` is the staleness signal. If an email says a deadline
    moved but Jira was not touched, the two disagree — keep both evidence
    items and let the synthesizer surface the conflict.
"""

from __future__ import annotations

from app.connectors.base import SourceItem


class JiraConnector:
    name = "jira"

    def search(self, query: str, *, limit: int = 5) -> list[SourceItem]:
        raise NotImplementedError(
            "Jira connector is not implemented yet. "
            "Set ENABLE_JIRA=false to use the mock tools, or implement "
            "connectors/jira.py."
        )
