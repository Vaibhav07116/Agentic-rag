"""Connect a real Google mailbox — read-only, live, nothing persisted.

The flow is the standard authorization-code grant with two additions that
matter for security:

  * `oauth_states` rows are one-time and expire. The raw state only exists in
    the authorization URL; the database stores its SHA-256.
  * The state is bound to the browser that started the flow through an
    HttpOnly cookie. A consent link forwarded to someone else cannot attach
    their mailbox to the original account, or vice versa.

The callback is a top-level navigation from Google, so it cannot carry the
Supabase bearer token. The state row is what identifies the user. That is why
the state must be unguessable, single-use and short-lived.

Only `gmail.readonly` is requested. Email content is fetched live for one
question and never written to the database; only the encrypted refresh token is
stored.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse

from app.api.auth import CurrentUser, CurrentUserDep
from app.connectors.gmail import (
    GmailError,
    exchange_code,
    fetch_account_email,
    revoke_token,
)
from app.core.config import settings
from app.core.secrets import SecretError, decrypt_secret, encrypt_secret
from app.db import repository

router = APIRouter(prefix="/integrations", tags=["integrations"])

COOKIE_NAME = "gmail_oauth_binding"

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GMAIL_READONLY = "https://www.googleapis.com/auth/gmail.readonly"
SCOPES = ["openid", "email", GMAIL_READONLY]


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _redirect(status_value: str) -> RedirectResponse:
    """Send the browser back to the app with a short machine-readable result.

    The target is fixed to `FRONTEND_URL`, never taken from the query string, so
    this endpoint cannot be used as an open redirect.
    """
    target = f"{settings.frontend_url.rstrip('/')}/?gmail={status_value}"
    response = RedirectResponse(target, status_code=status.HTTP_303_SEE_OTHER)
    response.delete_cookie(
        COOKIE_NAME,
        path="/api/integrations/google",
        secure=settings.oauth_cookie_secure,
        httponly=True,
        samesite="lax",
    )
    return response


def _unavailable_reason(user: CurrentUser) -> str | None:
    if user.is_anonymous:
        return "Sign in with a real account to connect a mailbox."
    if not settings.gmail_oauth_configured:
        return (
            "Google OAuth is not configured on the server "
            "(GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, TOKEN_ENCRYPTION_KEY)."
        )
    if not settings.sensitive_llm_configured:
        return (
            "A no-training model provider is not configured "
            "(SENSITIVE_LLM_API_KEY). Gmail stays off until it is."
        )
    return None


@router.get("/gmail")
def gmail_status(user: CurrentUser = CurrentUserDep) -> dict:
    """Non-secret connection state for the UI. Never returns a token."""
    credential = None
    if not user.is_anonymous:
        credential = repository.get_oauth_credential(user.id, "gmail")
    reason = _unavailable_reason(user)
    return {
        "connected": credential is not None,
        "account_email": credential["account_email"] if credential else None,
        "scopes": (credential["scopes"].split() if credential else []),
        "connected_at": credential["created_at"] if credential else None,
        "updated_at": credential["updated_at"] if credential else None,
        "can_connect": reason is None,
        "reason": reason,
        "oauth_configured": settings.gmail_oauth_configured,
        "sensitive_llm_configured": settings.sensitive_llm_configured,
        "read_only_scope": GMAIL_READONLY,
    }


@router.get("/google/start")
def google_start(response: Response, user: CurrentUser = CurrentUserDep) -> dict:
    """Create a one-time, browser-bound state and return Google's consent URL."""
    reason = _unavailable_reason(user)
    if reason is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=reason)

    state = secrets.token_urlsafe(32)
    binding = secrets.token_urlsafe(32)
    ttl = settings.oauth_state_ttl_s
    repository.create_oauth_state(
        user_id=user.id,
        state_hash=_hash(state),
        binding_hash=_hash(binding),
        expires_at=datetime.now(UTC) + timedelta(seconds=ttl),
    )

    response.set_cookie(
        COOKIE_NAME,
        binding,
        max_age=ttl,
        httponly=True,
        secure=settings.oauth_cookie_secure,
        samesite="lax",
        path="/api/integrations/google",
    )

    query = urlencode(
        {
            "client_id": settings.google_client_id,
            "redirect_uri": settings.oauth_redirect_uri,
            "response_type": "code",
            "scope": " ".join(SCOPES),
            "access_type": "offline",
            # Force a refresh token even on a repeat consent, so disconnecting
            # and reconnecting always yields a usable credential.
            "prompt": "consent",
            "include_granted_scopes": "true",
            "state": state,
        }
    )
    return {"authorize_url": f"{GOOGLE_AUTH_URL}?{query}", "expires_in": ttl}


@router.get("/google/callback")
def google_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    """Finish the grant. Every failure maps to a short, non-sensitive reason."""
    if error or not code or not state:
        return _redirect("denied")

    binding = request.cookies.get(COOKIE_NAME)
    if not binding:
        # No cookie means the callback did not come from the browser that
        # started the flow. Do not consume the state; let it expire.
        return _redirect("invalid_state")

    user_id: uuid.UUID | None = repository.consume_oauth_state(
        state_hash=_hash(state), binding_hash=_hash(binding)
    )
    if user_id is None:
        return _redirect("invalid_state")

    try:
        tokens = exchange_code(
            code,
            client_id=settings.google_client_id,
            client_secret=settings.google_client_secret,
            redirect_uri=settings.oauth_redirect_uri,
        )
    except GmailError:
        return _redirect("exchange_failed")

    granted = str(tokens.get("scope") or "").split()
    if GMAIL_READONLY not in granted:
        revoke_token(str(tokens.get("access_token") or ""))
        return _redirect("scope_denied")

    refresh_token = tokens.get("refresh_token")
    if not refresh_token:
        return _redirect("no_refresh_token")

    email = fetch_account_email(str(tokens["access_token"]))
    try:
        encrypted = encrypt_secret(str(refresh_token))
    except SecretError:
        return _redirect("server_misconfigured")

    repository.save_oauth_credential(
        user_id=user_id,
        provider="gmail",
        account_email=email,
        scopes=" ".join(granted),
        encrypted_token=encrypted,
    )
    return _redirect("connected")


@router.delete("/gmail", status_code=status.HTTP_204_NO_CONTENT)
def gmail_disconnect(user: CurrentUser = CurrentUserDep) -> Response:
    """Revoke at Google where possible, then always delete the local copy."""
    if user.is_anonymous:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Sign in with a real account to manage connections.",
        )

    credential = repository.get_oauth_credential(user.id, "gmail")
    if credential is not None:
        try:
            revoke_token(decrypt_secret(credential["encrypted_refresh_token"]))
        except (SecretError, httpx.HTTPError):
            # Revocation is best effort. The row is deleted either way, and the
            # user can also revoke access from their Google account page.
            pass
        repository.delete_oauth_credential(user.id, "gmail")

    return Response(status_code=status.HTTP_204_NO_CONTENT)
