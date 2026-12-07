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
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Any, ClassVar

import httpx

from app.connectors.base import SourceItem
from app.core.sensitive import is_sensitive_email, redact_sensitive_text

GMAIL_API = "https://gmail.googleapis.com/gmail/v1/users/me"
GOOGLE_OAUTH_ENDPOINT = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"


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
        credential = repository.get_oauth_credential(user_id, "gmail")
        if credential is None:
            raise GmailAuthError("Gmail is not connected.")
        refresh_token = decrypt_secret(credential["encrypted_refresh_token"])
        access_token = refresh_access_token(
            refresh_token, client_id=client_id, client_secret=client_secret
        )
        connector = GmailConnector(
            access_token,
            max_messages=max_messages,
            body_chars=body_chars,
            lookback_days=lookback_days,
        )
        items = connector.search(query, limit=max_messages)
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

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SKIP and self._skip_depth:
            self._skip_depth -= 1
        elif tag in {"p", "div", "li", "tr", "h1", "h2", "h3", "h4"}:
            self._block = True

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
            if mime == "text/plain":
                plain.append(text)
            elif mime == "text/html":
                rich.append(text)
            elif not mime and text:
                plain.append(text)
        for child in part.get("parts") or []:
            visit(child)

    visit(payload)
    return plain, rich


def _extract_body(payload: dict[str, Any], max_chars: int) -> str:
    plain, rich = _walk_parts(payload)
    if plain:
        body = "\n".join(part.strip() for part in plain if part.strip())
    elif rich:
        body = "\n".join(html_to_text(part) for part in rich if part.strip())
    else:
        return ""
    return body[:max_chars]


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
        params = {
            "q": self._search_query(query),
            # Over-fetch a little: sensitive messages are dropped after parsing,
            # and a page of five OTP emails would otherwise return nothing.
            "maxResults": min(limit * 3, 15),
            "includeSpamTrash": "false",
        }
        listing = self._request("messages", params)
        messages = listing.get("messages") or []

        items: list[SourceItem] = []
        for reference in messages:
            if len(items) >= limit:
                break
            message_id = reference.get("id")
            if not message_id:
                continue
            raw = self._request(f"messages/{message_id}", {"format": "full"})
            item = self._to_item(raw)
            if item is not None:
                items.append(item)
        return items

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
