"""Read-only, bounded Notion search and page content retrieval."""

from __future__ import annotations

from typing import Any

import httpx

from app.connectors.base import SourceItem, extract_search_terms, score_text_match

NOTION_API = "https://api.notion.com/v1"
NOTION_VERSION = "2022-06-28"
_NOTION_STOPWORDS: frozenset[str] = frozenset(
    {
        "notion", "page", "pages", "doc", "docs", "document", "documents",
        "documentation", "wiki", "workspace", "notes", "note", "database",
    }
)


class NotionError(RuntimeError):
    """Notion could not be queried."""


class NotionAuthError(NotionError):
    """The Notion token is missing, expired, or revoked."""


def _rich_text(value: Any) -> str:
    if not isinstance(value, list):
        return ""
    return "".join(str(part.get("plain_text", "")) for part in value if isinstance(part, dict))


def _page_title(page: dict[str, Any]) -> str:
    props = page.get("properties") or {}
    for prop in props.values():
        if isinstance(prop, dict) and prop.get("type") == "title":
            title = _rich_text(prop.get("title"))
            if title:
                return title
    return "Untitled Notion page"


def _property_value(prop: dict[str, Any]) -> str:
    kind = prop.get("type")
    if not isinstance(kind, str) or kind == "title":
        return ""
    value = prop.get(kind)
    if value is None:
        return ""
    if kind == "rich_text":
        return _rich_text(value)
    if kind in {"select", "status"} and isinstance(value, dict):
        return str(value.get("name") or "")
    if kind == "multi_select" and isinstance(value, list):
        return ", ".join(str(opt.get("name", "")) for opt in value if isinstance(opt, dict) and opt.get("name"))
    if kind == "date" and isinstance(value, dict):
        start = value.get("start") or ""
        end = value.get("end") or ""
        return f"{start} to {end}" if start and end else str(start)
    if kind == "people" and isinstance(value, list):
        names = [
            str(person.get("name") or (person.get("person") or {}).get("email") or "")
            for person in value
            if isinstance(person, dict)
        ]
        return ", ".join(name for name in names if name)
    if kind == "checkbox":
        return "Yes" if value else "No"
    if kind in {"number", "url", "email", "phone_number", "created_time", "last_edited_time"}:
        return str(value)
    if kind == "unique_id" and isinstance(value, dict):
        prefix = value.get("prefix")
        number = value.get("number")
        if number is None:
            return ""
        return f"{prefix}-{number}" if prefix else str(number)
    if kind == "formula" and isinstance(value, dict):
        ftype = value.get("type")
        if ftype == "date":
            return _property_value({"type": "date", "date": value.get("date")})
        return str(value.get(ftype) or "") if ftype else ""
    return ""


def _format_properties(page: dict[str, Any]) -> list[str]:
    props = page.get("properties") or {}
    lines: list[str] = []
    for name, prop in props.items():
        if not isinstance(prop, dict):
            continue
        rendered = _property_value(prop).strip()
        if rendered:
            lines.append(f"{name}: {rendered}")
    return lines


def _block_line(block: dict[str, Any]) -> str:
    kind = block.get("type")
    if not isinstance(kind, str):
        return ""
    body = block.get(kind)
    if not isinstance(body, dict):
        return ""
    if kind == "to_do":
        text = _rich_text(body.get("rich_text"))
        if not text:
            return ""
        mark = "[x]" if body.get("checked") else "[ ]"
        return f"{mark} {text}"
    if kind == "table_row":
        cells = body.get("cells") or []
        rendered = [_rich_text(cell).strip() for cell in cells]
        return " | ".join(rendered) if any(rendered) else ""
    if kind == "child_page":
        title = str(body.get("title") or "").strip()
        return f"Subpage: {title}" if title else ""
    if kind == "child_database":
        title = str(body.get("title") or "").strip()
        return f"Database: {title}" if title else ""
    if kind in {"bookmark", "embed", "link_preview"}:
        url = str(body.get("url") or "").strip()
        caption = _rich_text(body.get("caption")).strip()
        if caption and url:
            return f"{caption}: {url}"
        return caption or url
    if kind == "equation":
        return str(body.get("expression") or "").strip()
    return _rich_text(body.get("rich_text"))


class NotionConnector:
    name = "notion"

    def __init__(
        self, access_token: str, *, timeout: float = 12.0, client: httpx.Client | None = None
    ):
        self.access_token = access_token
        self.timeout = timeout
        self.client = client

    def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        headers = {
            "Authorization": f"Bearer {self.access_token}",
            "Notion-Version": NOTION_VERSION,
            "Accept": "application/json",
        }
        try:
            if self.client:
                response = self.client.request(
                    method, f"{NOTION_API}{path}", headers=headers, timeout=self.timeout, **kwargs
                )
            else:
                response = httpx.request(
                    method, f"{NOTION_API}{path}", headers=headers, timeout=self.timeout, **kwargs
                )
        except httpx.HTTPError as exc:
            raise NotionError("Notion could not be reached.") from exc

        if response.status_code == 401:
            raise NotionAuthError("Notion authorization expired or was revoked. Reconnect Notion.")
        if response.status_code == 403:
            raise NotionAuthError(
                "Notion denied access. Reconnect and ensure pages are shared with the integration."
            )
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise NotionError(f"Notion returned HTTP {response.status_code}.") from exc
        payload = response.json()
        return payload if isinstance(payload, dict) else {}

    def _page_text(self, page_id: str) -> str:
        parts: list[str] = []
        cursor: str | None = None
        for _ in range(3):
            params: dict[str, Any] = {"page_size": 100}
            if cursor:
                params["start_cursor"] = cursor
            result = self._request("GET", f"/blocks/{page_id}/children", params=params)
            for block in result.get("results", []):
                if not isinstance(block, dict):
                    continue
                line = _block_line(block)
                if line:
                    parts.append(line)
                kind = block.get("type")
                if block.get("has_children") and kind != "child_database" and block.get("id"):
                    # Fetch one child level only; Notion pages can contain deep trees.
                    try:
                        children = self._request(
                            "GET", f"/blocks/{block.get('id')}/children", params={"page_size": 50}
                        )
                    except NotionAuthError:
                        raise
                    except NotionError:
                        continue
                    for child in children.get("results", []):
                        if isinstance(child, dict):
                            child_text = _block_line(child)
                            if child_text:
                                parts.append(child_text)
            if not result.get("has_more") or not result.get("next_cursor"):
                break
            cursor = result["next_cursor"]
        return "\n".join(parts)[:12000]

    def _search_pages(self, query: str | None, *, page_size: int) -> list[dict[str, Any]]:
        body: dict[str, Any] = {
            "filter": {"property": "object", "value": "page"},
            "page_size": page_size,
            "sort": {"direction": "descending", "timestamp": "last_edited_time"},
        }
        if query:
            body["query"] = query[:200]
        result = self._request("POST", "/search", json=body)
        return [
            page
            for page in result.get("results", [])
            if isinstance(page, dict) and page.get("object") == "page" and page.get("id")
        ]

    def _build_item(self, page: dict[str, Any]) -> SourceItem:
        page_id = str(page.get("id", ""))
        title = _page_title(page)
        prop_lines = _format_properties(page)
        try:
            body_text = self._page_text(page_id)
        except NotionAuthError:
            raise
        except NotionError:
            body_text = ""

        sections = [line for line in [*prop_lines, body_text] if line]
        content = "\n".join(sections)[:12000] or title
        return SourceItem(
            id=f"notion:{page_id}" if page_id else "notion:unknown",
            title=title,
            content=content,
            source=self.name,
            occurred_at=page.get("last_edited_time"),
            uri=page.get("url"),
            kind="page",
            metadata={"workspace": (page.get("parent") or {}).get("type", "workspace")},
        )

    def search(self, query: str, *, limit: int = 5) -> list[SourceItem]:
        limit = min(max(limit, 1), 10)
        terms = extract_search_terms(query, extra_stopwords=_NOTION_STOPWORDS)

        pages: list[dict[str, Any]] = []
        seen_ids: set[str] = set()

        def add_pages(candidates: list[dict[str, Any]]) -> None:
            for page in candidates:
                page_id = str(page.get("id", ""))
                if page_id and page_id not in seen_ids:
                    seen_ids.add(page_id)
                    pages.append(page)

        if terms:
            # Notion's /search matches page titles only. Try the cleaned keyword
            # phrase first, then fall back to individual terms and recent pages
            # so body-only matches are still found.
            add_pages(self._search_pages(" ".join(terms), page_size=limit))
            if not pages and len(terms) > 1:
                for term in terms[:3]:
                    add_pages(self._search_pages(term, page_size=limit))
                    if len(pages) >= limit:
                        break

        broad_fallback = not pages
        if broad_fallback:
            add_pages(self._search_pages(None, page_size=12))

        items = [self._build_item(page) for page in pages[:10]]
        if terms:
            scored = [
                (score_text_match(f"{item.title}\n{item.content}", terms), item)
                for item in items
            ]
            if broad_fallback and any(score > 0 for score, _ in scored):
                scored = [(score, item) for score, item in scored if score > 0]
            scored.sort(key=lambda pair: (pair[0], pair[1].occurred_at or ""), reverse=True)
            items = [item for _, item in scored]
        return items[:limit]
