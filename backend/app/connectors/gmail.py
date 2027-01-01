"""Gmail connector: read-only, live, nothing persisted.

Design choices that matter for privacy:

  * Only `gmail.readonly` is requested. The connector cannot send, label,
    delete, or change settings.
  * Message bodies are fetched for the current question, filtered, and passed
    as evidence for that one answer. They are not written to Postgres, logs or
    disk. The only stored credential is an encrypted refresh token.
  * OTP / verification / password-reset messages are dropped whole, and codes
    or long account numbers in retained messages are redacted before the model
    sees them (see `app.core.sensitive`).
  * Attachments are never downloaded.

The connector talks to the REST API directly with httpx; adding the Google SDK
would buy little and pull a large dependency into the image.
"""

from __future__ import annotations

import base64
import binascii
import html
import re
from datetime import UTC, date, datetime, time, timedelta
from html.parser import HTMLParser
from typing import Any, ClassVar
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx

from app.connectors.base import (
    SourceItem,
    extract_search_terms,
    score_text_match,
    select_source_query,
)
from app.connectors.gmail_dates import is_email_count_request, parse_email_count_request
from app.core.secrets import SecretError
from app.core.sensitive import is_secret_request, is_sensitive_email, redact_sensitive_text

GMAIL_API = "https://gmail.googleapis.com/gmail/v1/users/me"
GOOGLE_OAUTH_ENDPOINT = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
_COUNT_PAGE_SIZE = 500
_COUNT_PAGE_LIMIT = 100
_LATEST_EMAIL_RE = re.compile(
    r"\b(?:latest|most\s+recent|newest|last|recent)\b.{0,50}\b(?:e-?mails?|mails?|messages?)\b"
    r"|\b(?:e-?mails?|mails?|messages?)\b.{0,50}\b(?:latest|most\s+recent|newest|last|recent)\b",
    re.IGNORECASE,
)
_GMAIL_STOPWORDS: frozenset[str] = frozenset(
    {
        "email", "emails", "e-mail", "e-mails", "mail", "mails",
        "message", "messages", "inbox", "mailbox", "gmail",
        "subject", "sender", "senders", "received", "sent", "unread",
    }
)
_GMAIL_OPERATOR_RE = re.compile(
    r'(?:^|\s)(?:from|to|cc|bcc|subject|after|before|older_than|newer_than|in|is|has|label):|"',
    re.IGNORECASE,
)
_PRONOUN_FOLLOWUP_RE = re.compile(
    r"\b(?:it|its|they|them|their|that|this|those|these|she|he|her|his|earlier|previous|above)\b",
    re.IGNORECASE,
)


class GmailError(RuntimeError):
    """The mailbox could not be queried."""


class GmailAuthError(GmailError):
    """The stored credential is gone, revoked or lacks the Gmail scope."""


def refresh_access_token(
    refresh_token: str,
    *,
    client_id: str,
    client_secret: str,
    timeout: float = 20.0,
) -> str:
    """Exchange a refresh token for a short-lived access token.

    The refresh token is sent only to Google's token endpoint. Errors are
    converted to `GmailAuthError` so the caller can tell the user to reconnect
    instead of surfacing a provider payload.
    """
    if not refresh_token:
        raise GmailAuthError("Gmail is not connected.")
    try:
        response = httpx.post(
            GOOGLE_OAUTH_ENDPOINT,
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
            timeout=timeout,
        )
    except httpx.HTTPError as exc:
        raise GmailError("Google's token endpoint could not be reached.") from exc

    if response.status_code in {400, 401}:
        raise GmailAuthError("Google rejected the stored credential. Reconnect Gmail.")
    try:
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        raise GmailError("Google's token endpoint returned an error.") from exc

    token = response.json().get("access_token")
    if not token:
        raise GmailAuthError("Google returned no access token. Reconnect Gmail.")
    return token


def revoke_token(token: str, *, timeout: float = 20.0) -> None:
    """Best-effort revocation. Callers delete the local row regardless."""
    if not token:
        return
    try:
        httpx.post(REVOKE_URL, data={"token": token}, timeout=timeout)
    except httpx.HTTPError:
        # The local credential is still deleted; the user can revoke in Google.
        return


def exchange_code(
    code: str,
    *,
    client_id: str,
    client_secret: str,
    redirect_uri: str,
    timeout: float = 20.0,
) -> dict[str, Any]:
    """Trade a one-time authorization code for tokens.

    The response is returned verbatim because the caller needs `scope` to
    verify the grant, and `refresh_token` to persist encrypted. It is never
    logged or sent to the browser.
    """
    try:
        response = httpx.post(
            GOOGLE_OAUTH_ENDPOINT,
            data={
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
            timeout=timeout,
        )
    except httpx.HTTPError as exc:
        raise GmailError("Google's token endpoint could not be reached.") from exc

    if response.status_code >= 400:
        raise GmailAuthError("Google rejected the authorization code.")
    try:
        payload = response.json()
    except ValueError as exc:
        raise GmailError("Google returned an unreadable token response.") from exc
    if not payload.get("access_token"):
        raise GmailAuthError("Google returned no access token.")
    return payload


def fetch_account_email(access_token: str, *, timeout: float = 20.0) -> str | None:
    """Ask Google which mailbox this token belongs to. Best effort."""
    try:
        response = httpx.get(
            "https://www.googleapis.com/oauth2/v3/userinfo",
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=timeout,
        )
        response.raise_for_status()
        email = response.json().get("email")
        return str(email)[:320] if email else None
    except (httpx.HTTPError, ValueError, AttributeError):
        return None


def gmail_search_tool(
    user_id: Any,
    *,
    client_id: str,
    client_secret: str,
    max_messages: int = 5,
    body_chars: int = 4000,
    lookback_days: int = 365,
    timezone: str = "UTC",
) -> Any:
    """Build the `(query, subtasks) -> dict` callable the orchestrator runs.

    The credential is loaded and decrypted inside the call, so the caller never
    holds a usable token. A missing or revoked credential raises `GmailError`;
    the orchestrator records the failure and answers from other sources rather
    than crashing the stream.
    """
    # Imported lazily: keeps the connector importable in tests that never touch
    # the database, and avoids a repository <-> connector import cycle.
    from app.core.secrets import decrypt_secret
    from app.db import repository

    def tool(query: str, subtasks: list[str]) -> dict[str, Any]:
        if is_secret_request(query):
            raise GmailError(
                "I cannot retrieve one-time codes, passwords, or security credentials from Gmail."
            )
        credential = repository.get_oauth_credential(user_id, "gmail")
        if credential is None:
            raise GmailAuthError("Gmail is not connected.")
        try:
            refresh_token = decrypt_secret(credential["encrypted_refresh_token"])
        except SecretError as exc:
            raise GmailAuthError(
                "Stored Gmail credential could not be decrypted. Reconnect Gmail."
            ) from exc
        access_token = refresh_access_token(
            refresh_token, client_id=client_id, client_secret=client_secret
        )
        connector = GmailConnector(
            access_token,
            max_messages=max_messages,
            body_chars=body_chars,
            lookback_days=lookback_days,
        )
        count_text = "\n".join([query, *subtasks])
        count_request = parse_email_count_request(count_text, timezone)
        if count_request is not None:
            day, direction = count_request
            count = connector.count_on_date(day, timezone=timezone, direction=direction)
            direction_text = {
                "received": "received (excluding sent mail)",
                "sent": "sent",
                "all": "sent or received",
            }[direction]
            date_text = day.isoformat()
            search_query = connector._count_query(day, timezone=timezone, direction=direction)
            item = SourceItem(
                id=f"gmail:count:{day.isoformat()}:{direction}",
                title=f"Gmail count for {date_text}",
                content=(
                    f"Exactly {count} Gmail messages were {direction_text} on {date_text} "
                    f"in timezone {timezone}. Spam, trash, and drafts are excluded."
                ),
                source="gmail",
                occurred_at=datetime.combine(
                    day, time.min, tzinfo=ZoneInfo(timezone)
                ).isoformat(),
                uri=f"https://mail.google.com/mail/u/0/#search/{quote(search_query, safe='')}",
                kind="message_count",
            )
            return {"source": "gmail", "items": [item.to_tool_item()]}
        if is_email_count_request(count_text):
            raise GmailError(
                "For an exact Gmail count, include one calendar date, such as "
                "25 November or 2026-11-25."
            )

        effective_query = _effective_gmail_query(query, subtasks)
        items = connector.search(effective_query, limit=max_messages)
        if _LATEST_EMAIL_RE.search(query):
            items.sort(key=lambda item: item.occurred_at or "", reverse=True)
        return {"source": "gmail", "items": [item.to_tool_item() for item in items]}

    return tool


class _TextExtractor(HTMLParser):
    """Turn an HTML email body into readable text without a heavy parser."""

    _SKIP: ClassVar[set[str]] = {"script", "style", "head", "title"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip_depth = 0
        self._block = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self._SKIP:
            self._skip_depth += 1
        elif tag in {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4"}:
            self._block = True
        elif tag in {"td", "th"} and self.parts and not self.parts[-1].endswith((" ", "\n")):
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SKIP and self._skip_depth:
            self._skip_depth -= 1
        elif tag in {"p", "div", "li", "tr", "h1", "h2", "h3", "h4"}:
            self._block = True
        elif tag in {"td", "th"} and self.parts and not self.parts[-1].endswith((" ", "\n")):
            self.parts.append(" ")

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        if self._block:
            self.parts.append("\n")
            self._block = False
        self.parts.append(data)


def html_to_text(markup: str) -> str:
    parser = _TextExtractor()
    parser.feed(markup)
    text = "".join(parser.parts)
    text = html.unescape(text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n[ \t]+", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _decode_base64url(value: str) -> str:
    try:
        padded = value + "=" * (-len(value) % 4)
        return base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8", "replace")
    except (binascii.Error, ValueError, UnicodeError):
        return ""


def _walk_parts(payload: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Return (plain parts, html parts), skipping attachments."""
    plain: list[str] = []
    rich: list[str] = []

    def visit(part: dict[str, Any]) -> None:
        if part.get("filename") or part.get("body", {}).get("attachmentId"):
            return
        mime = (part.get("mimeType") or "").lower()
        data = part.get("body", {}).get("data")
        if data:
            text = _decode_base64url(data)
            if mime.startswith("text/plain"):
                plain.append(text)
            elif mime.startswith("text/html"):
                rich.append(text)
            elif not mime and text:
                plain.append(text)
        for child in part.get("parts") or []:
            visit(child)

    visit(payload)
    return plain, rich


def _extract_body(payload: dict[str, Any], max_chars: int) -> str:
    plain, rich = _walk_parts(payload)
    plain_parts = [part.strip() for part in plain if part.strip()]
    if plain_parts:
        body = "\n".join(plain_parts)
    else:
        rich_parts = [html_to_text(part) for part in rich if part.strip()]
        body = "\n".join(part for part in rich_parts if part)
    return body[:max_chars]


def _effective_gmail_query(query: str, subtasks: list[str]) -> str:
    """Resolve follow-up mail questions using Gmail-relevant subtasks."""
    raw = (query or "").strip()
    if _GMAIL_OPERATOR_RE.search(raw):
        return raw
    terms = extract_search_terms(raw, extra_stopwords=_GMAIL_STOPWORDS)
    if terms and not _PRONOUN_FOLLOWUP_RE.search(raw):
        return raw
    if _LATEST_EMAIL_RE.search(raw) and not terms and not _PRONOUN_FOLLOWUP_RE.search(raw):
        return raw
    combined = select_source_query("gmail", raw, subtasks)
    return combined or raw


def _shape_gmail_query(query: str) -> tuple[str, list[str]]:
    """Turn a natural-language question into (gmail_q, search_terms)."""
    raw = (query or "").strip()
    if not raw:
        return "", []
    if _GMAIL_OPERATOR_RE.search(raw):
        return raw, []

    terms = extract_search_terms(raw, extra_stopwords=_GMAIL_STOPWORDS)
    unread = bool(re.search(r"\bunread\b", raw, re.IGNORECASE))
    if not terms:
        return ("is:unread" if unread else ""), []
    prefix = "is:unread " if unread else ""
    return f"{prefix}{' '.join(terms)}".strip(), terms


def _headers(payload: dict[str, Any]) -> dict[str, str]:
    return {
        (header.get("name") or "").lower(): (header.get("value") or "")
        for header in payload.get("headers") or []
    }


def _occurred_at(raw: dict[str, Any]) -> str | None:
    raw_ms = raw.get("internalDate")
    if not raw_ms:
        return None
    try:
        return datetime.fromtimestamp(int(raw_ms) / 1000, UTC).isoformat()
    except (TypeError, ValueError, OSError):
        return None


class GmailConnector:
    """Query the authenticated user's mailbox for one question."""

    name = "gmail"

    def __init__(
        self,
        access_token: str,
        *,
        max_messages: int = 5,
        body_chars: int = 4000,
        lookback_days: int = 365,
        client: httpx.Client | None = None,
        account_index: int = 0,
    ):
        self.access_token = access_token
        self.max_messages = max_messages
        self.body_chars = body_chars
        self.lookback_days = lookback_days
        self._client = client
        self.account_index = account_index

    def search(self, query: str, *, limit: int = 5) -> list[SourceItem]:
        limit = max(1, min(limit, self.max_messages))
        gmail_query, terms = _shape_gmail_query(query)
        max_results = min(limit * 3, 15)
        listing = self._request(
            "messages",
            {
                "q": self._search_query(gmail_query),
                # Over-fetch a little: sensitive messages are dropped after parsing,
                # and a page of five OTP emails would otherwise return nothing.
                "maxResults": max_results,
                "includeSpamTrash": "false",
            },
        )
        messages = listing.get("messages") or []
        if not messages and len(terms) >= 2:
            unread_prefix = "is:unread " if gmail_query.startswith("is:unread ") else ""
            or_query = f"{unread_prefix}({' OR '.join(terms[:6])})".strip()
            listing = self._request(
                "messages",
                {
                    "q": self._search_query(or_query),
                    "maxResults": max_results,
                    "includeSpamTrash": "false",
                },
            )
            messages = listing.get("messages") or []

        items: list[SourceItem] = []
        fetch_cap = max_results if len(terms) >= 2 else limit
        for reference in messages:
            if len(items) >= fetch_cap:
                break
            message_id = reference.get("id")
            if not message_id:
                continue
            raw = self._request(f"messages/{message_id}", {"format": "full"})
            item = self._to_item(raw)
            if item is not None:
                items.append(item)

        if terms and not _LATEST_EMAIL_RE.search(query or ""):
            items.sort(
                key=lambda item: (
                    score_text_match(
                        f"{item.title}\n{item.author or ''}\n{item.content}", terms
                    ),
                    item.occurred_at or "",
                ),
                reverse=True,
            )
        else:
            items.sort(key=lambda item: item.occurred_at or "", reverse=True)
        return items[:limit]

    @staticmethod
    def _count_query(day: date, *, timezone: str, direction: str) -> str:
        zone = ZoneInfo(timezone)
        start = datetime.combine(day, time.min, tzinfo=zone)
        end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=zone)
        # Gmail also accepts Unix timestamps in after:/before:. The one-second
        # subtraction makes a message exactly at local midnight inclusive.
        terms = [f"after:{int(start.timestamp()) - 1}", f"before:{int(end.timestamp())}"]
        if direction == "received":
            terms.append("-in:sent")
        elif direction == "sent":
            terms.append("in:sent")
        terms.extend(("-in:spam", "-in:trash", "-in:draft"))
        return " ".join(terms)

    def count_on_date(self, day: date, *, timezone: str, direction: str) -> int:
        """Count every matching message ID without fetching message bodies.

        Gmail's `resultSizeEstimate` is not exact, so this follows page tokens
        until the result set is exhausted. A defensive page ceiling makes very
        large queries fail clearly instead of returning a partial count.
        """
        if direction not in {"received", "sent", "all"}:
            raise ValueError("direction must be received, sent, or all")
        query = self._count_query(day, timezone=timezone, direction=direction)
        page_token: str | None = None
        seen_tokens: set[str] = set()
        total = 0

        for _ in range(_COUNT_PAGE_LIMIT):
            params: dict[str, Any] = {
                "q": query,
                "maxResults": _COUNT_PAGE_SIZE,
                "includeSpamTrash": "false",
            }
            if page_token:
                params["pageToken"] = page_token
            listing = self._request("messages", params)
            total += len(listing.get("messages") or [])
            next_token = listing.get("nextPageToken")
            if not next_token:
                return total
            if next_token in seen_tokens:
                raise GmailError("Gmail repeated a page token while counting messages.")
            seen_tokens.add(next_token)
            page_token = next_token

        raise GmailError(
            "This date range returned too many messages to count safely. "
            "Narrow the date range and try again."
        )

    def _search_query(self, query: str) -> str:
        cleaned = re.sub(r"[\x00-\x1f]+", " ", query or "").strip()[:300]
        return (
            f"{cleaned} newer_than:{self.lookback_days}d "
            "-in:spam -in:trash -in:draft"
        ).strip()

    def _request(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {self.access_token}"}
        request = {"params": params, "headers": headers, "timeout": 20.0}
        try:
            if self._client is not None:
                response = self._client.get(f"{GMAIL_API}/{path}", **request)
            else:
                response = httpx.get(f"{GMAIL_API}/{path}", **request)
        except httpx.HTTPError as exc:
            raise GmailError("Gmail could not be reached.") from exc

        if response.status_code == 401:
            raise GmailAuthError("Gmail authorization expired. Reconnect Gmail.")
        if response.status_code == 403:
            raise GmailAuthError(
                "Google denied Gmail access. Reconnect and grant read-only access."
            )
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise GmailError("Gmail returned an error for this query.") from exc
        return response.json()

    def _to_item(self, raw: dict[str, Any]) -> SourceItem | None:
        payload = raw.get("payload") or {}
        headers = _headers(payload)
        subject = headers.get("subject", "").strip() or "(no subject)"
        sender = headers.get("from", "").strip()
        body = _extract_body(payload, self.body_chars)
        if not body:
            return None
        if is_sensitive_email(subject, body, sender):
            return None

        body = redact_sensitive_text(body)
        message_id = raw.get("id") or ""
        thread_id = raw.get("threadId") or message_id
        return SourceItem(
            id=f"gmail:{message_id}",
            title=subject[:200],
            content=body,
            source="gmail",
            occurred_at=_occurred_at(raw),
            author=sender[:200] or None,
            uri=f"https://mail.google.com/mail/u/{self.account_index}/#all/{message_id}",
            kind="email",
            trust=0.75,
            metadata={"thread_id": thread_id},
        )
