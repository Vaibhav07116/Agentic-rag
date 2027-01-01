"""Read-only Jira Cloud issue search using Atlassian 3LO credentials."""

from __future__ import annotations

import re
from typing import Any

import httpx

from app.connectors.base import SourceItem, extract_search_terms, score_text_match

_ISSUE_KEY_RE = re.compile(r"\b([A-Z][A-Z0-9_]{1,15}-\d+)\b")
_PROJECT_KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,15}$")
_JIRA_STOPWORDS: frozenset[str] = frozenset(
    {
        "jira", "issue", "issues", "ticket", "tickets", "task", "tasks",
        "status", "current", "open", "closed", "assignee", "assigned",
        "reporter", "project", "projects", "sprint", "sprints",
    }
)
_SEARCH_FIELDS = (
    "summary,description,status,assignee,reporter,priority,"
    "issuetype,labels,duedate,updated,created,comment,project"
)


class JiraError(RuntimeError):
    """Jira could not be queried."""


class JiraAuthError(JiraError):
    """The Jira token is missing, expired, or lacks permission."""


def _escape_jql_phrase(value: str) -> str:
    return value[:160].replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").strip()


def _adf_text(value: Any) -> str:
    """Flatten Atlassian Document Format without trusting markup as HTML."""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        node_type = value.get("type")
        attrs = value.get("attrs") or {}
        if node_type == "text":
            own = str(value.get("text") or "")
        elif node_type == "hardBreak":
            own = "\n"
        elif node_type in {"mention", "status"} and isinstance(attrs, dict):
            own = str(attrs.get("text") or "")
        elif node_type == "emoji" and isinstance(attrs, dict):
            own = str(attrs.get("text") or attrs.get("shortName") or "")
        elif node_type == "inlineCard" and isinstance(attrs, dict):
            own = str(attrs.get("url") or "")
        else:
            own = ""

        children = [
            _adf_text(child)
            for child in value.get("content", [])
            if isinstance(child, (dict, list, str))
        ]
        separator = "\n" if node_type in {"doc", "bulletList", "orderedList"} else " "
        joined = separator.join(part for part in children if part)
        return f"{own} {joined}".strip() if own and joined else (own or joined).strip()
    if isinstance(value, list):
        return " ".join(_adf_text(child) for child in value if isinstance(child, (dict, list, str))).strip()
    return ""


class JiraConnector:
    name = "jira"

    def __init__(
        self,
        access_token: str,
        cloud_id: str,
        *,
        site_url: str = "",
        timeout: float = 12.0,
        client: httpx.Client | None = None,
    ):
        self.access_token = access_token
        self.cloud_id = cloud_id
        self.site_url = site_url.rstrip("/")
        self.timeout = timeout
        self.client = client

    def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        url = f"https://api.atlassian.com/ex/jira/{self.cloud_id}/rest/api/3/{path.lstrip('/')}"
        headers = {"Authorization": f"Bearer {self.access_token}", "Accept": "application/json"}
        request = self.client.get if self.client else httpx.get
        try:
            response = request(url, headers=headers, params=params, timeout=self.timeout)
        except httpx.HTTPError as exc:
            raise JiraError("Jira could not be reached.") from exc

        if response.status_code == 401:
            raise JiraAuthError("Jira authorization expired. Reconnect Jira.")
        if response.status_code == 403:
            raise JiraAuthError("Jira denied access. Reconnect and verify Jira permissions.")
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise JiraError(f"Jira returned HTTP {response.status_code}.") from exc
        payload = response.json()
        return payload if isinstance(payload, dict) else {}

    def _jql_search(self, jql: str, *, limit: int) -> list[dict[str, Any]]:
        payload = self._get(
            "search/jql",
            params={
                "jql": jql,
                "maxResults": limit,
                "fields": _SEARCH_FIELDS,
            },
        )
        issues = payload.get("issues") or []
        return [issue for issue in issues if isinstance(issue, dict)]

    def _fetch_issue(self, key: str) -> dict[str, Any] | None:
        try:
            issue = self._get(f"issue/{key}", params={"fields": _SEARCH_FIELDS})
            return issue if issue.get("key") or issue.get("fields") else None
        except JiraAuthError:
            raise
        except JiraError:
            return None

    def _accessible_project_keys(self) -> list[str]:
        try:
            payload = self._get("project/search", params={"maxResults": 20})
        except JiraAuthError:
            raise
        except JiraError:
            return []
        keys: list[str] = []
        for project in payload.get("values") or []:
            if not isinstance(project, dict):
                continue
            key = str(project.get("key") or "").strip()
            if _PROJECT_KEY_RE.match(key):
                keys.append(key)
        return keys[:20]

    def _to_item(self, issue: dict[str, Any]) -> SourceItem:
        fields = issue.get("fields") or {}
        key = str(issue.get("key") or issue.get("id") or "")
        summary = str(fields.get("summary") or key or "Jira issue")
        status = (fields.get("status") or {}).get("name", "Unknown")
        priority = (fields.get("priority") or {}).get("name")
        issuetype = (fields.get("issuetype") or {}).get("name")
        assignee = (fields.get("assignee") or {}).get("displayName")
        reporter = (fields.get("reporter") or {}).get("displayName")
        duedate = fields.get("duedate")
        labels = [str(label) for label in (fields.get("labels") or []) if label]
        description = _adf_text(fields.get("description"))
        comment_data = fields.get("comment") or {}
        comments = comment_data.get("comments", []) if isinstance(comment_data, dict) else []
        comment_text = "\n".join(
            f"{(comment.get('author') or {}).get('displayName', 'User')}: {_adf_text(comment.get('body'))}"
            for comment in comments[-10:]
            if isinstance(comment, dict) and _adf_text(comment.get("body"))
        )

        lines = [f"Issue: {summary}"]
        if issuetype:
            lines.append(f"Type: {issuetype}")
        lines.append(f"Status: {status}")
        if priority:
            lines.append(f"Priority: {priority}")
        lines.append(f"Assignee: {assignee or 'Unassigned'}")
        if reporter:
            lines.append(f"Reporter: {reporter}")
        if duedate:
            lines.append(f"Due date: {duedate}")
        if labels:
            lines.append(f"Labels: {', '.join(labels)}")
        if description:
            lines.append(description)
        if comment_text:
            lines.append(f"Comments:\n{comment_text}")

        return SourceItem(
            id=f"jira:{key}" if key else "jira:unknown",
            title=f"{key}: {summary}" if key else summary,
            content="\n".join(lines)[:12000],
            source=self.name,
            occurred_at=fields.get("updated") or fields.get("created"),
            uri=f"{self.site_url}/browse/{key}" if self.site_url and key else None,
            kind="issue",
            author=assignee or reporter,
            metadata={
                "status": status,
                "priority": priority,
                "project": (fields.get("project") or {}).get("key"),
            },
        )

    def search(self, query: str, *, limit: int = 5) -> list[SourceItem]:
        limit = min(max(limit, 1), 10)
        raw = (query or "").strip()
        seen_keys: set[str] = set()
        issues: list[dict[str, Any]] = []

        def add_issues(found: list[dict[str, Any]]) -> None:
            for issue in found:
                key = str(issue.get("key") or issue.get("id") or "")
                if key and key not in seen_keys:
                    seen_keys.add(key)
                    issues.append(issue)

        issue_keys = list(dict.fromkeys(_ISSUE_KEY_RE.findall(raw)))[:3]
        for key in issue_keys:
            issue = self._fetch_issue(key)
            if issue is not None:
                add_issues([issue])

        terms = extract_search_terms(raw, extra_stopwords=_JIRA_STOPWORDS)

        # Preserve quoted search expressions (e.g. `release "plan"`) directly.
        if '"' in raw:
            escaped = _escape_jql_phrase(raw)
            if escaped:
                add_issues(self._jql_search(f'text ~ "{escaped}" ORDER BY updated DESC', limit=limit))
        elif terms and len(issues) < limit:
            phrase = _escape_jql_phrase(" ".join(terms))
            if phrase:
                add_issues(self._jql_search(f'text ~ "{phrase}" ORDER BY updated DESC', limit=limit))
            if not issues and len(terms) >= 2:
                clauses = [f'text ~ "{_escape_jql_phrase(term)}"' for term in terms[:5] if term]
                if clauses:
                    add_issues(self._jql_search(f"({' OR '.join(clauses)}) ORDER BY updated DESC", limit=limit))

        if not issues:
            # Jira's /search/jql rejects unbounded queries (such as bare ORDER BY).
            # Bound fallback queries to accessible projects or the signed-in user.
            project_keys = self._accessible_project_keys()
            if project_keys:
                project_list = ", ".join(project_keys)
                add_issues(
                    self._jql_search(
                        f"project in ({project_list}) ORDER BY updated DESC",
                        limit=max(limit, 10),
                    )
                )
            else:
                add_issues(
                    self._jql_search(
                        "(assignee = currentUser() OR reporter = currentUser()) ORDER BY updated DESC",
                        limit=max(limit, 10),
                    )
                )

        items = [self._to_item(issue) for issue in issues]
        if terms:
            items.sort(
                key=lambda item: (
                    score_text_match(f"{item.title}\n{item.content}", terms),
                    item.occurred_at or "",
                ),
                reverse=True,
            )
        return items[:limit]
