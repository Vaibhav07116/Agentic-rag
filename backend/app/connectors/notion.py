"""Notion connector — not implemented yet (Phase 4, first real source).

Notion ships an official remote MCP server (OAuth), which makes it the
lowest-risk integration to build first. Useful endpoints behind it:

  * search        — find pages/databases by title
  * fetch(page)   — page properties + block children
  * query(db)     — database rows (tasks, plans)

Notes for implementation:
  * Page blocks are a tree; flatten depth-first and cap depth (2-3) or a
    single page can exceed the whole context budget.
  * `last_edited_time` is the useful freshness signal for `occurred_at`.
"""

from __future__ import annotations

from app.connectors.base import SourceItem


class NotionConnector:
    name = "notion"

    def search(self, query: str, *, limit: int = 5) -> list[SourceItem]:
        raise NotImplementedError(
            "Notion connector is not implemented yet. "
            "Set ENABLE_NOTION=false to use the mock tools, or implement "
            "connectors/notion.py."
        )
