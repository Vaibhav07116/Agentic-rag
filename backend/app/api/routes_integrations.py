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

import base64
import hashlib
import json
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
NOTION_AUTH_URL = "https://api.notion.com/v1/oauth/authorize"
ATLASSIAN_AUTH_URL = "https://auth.atlassian.com/authorize"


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
    if not settings.enable_gmail:
        return "Gmail connector is disabled on the server."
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


def _credential_is_readable(credential: dict | None) -> bool:
    if credential is None:
        return False
    try:
        decrypt_secret(credential["encrypted_refresh_token"])
        return True
    except SecretError:
        return False


def _start_provider_oauth(
    response: Response,
    *,
    user: CurrentUser,
    provider: str,
    authorize_url: str,
    client_id: str,
    client_secret: str,
    redirect_uri: str,
    scope: str | None = None,
    extra: dict | None = None,
) -> dict:
    if user.is_anonymous:
        raise HTTPException(
            status_code=403, detail="Sign in with a real account to connect this source."
        )
    if not client_id or not client_secret or not settings.token_encryption_key:
        raise HTTPException(
            status_code=409, detail=f"{provider.title()} OAuth is not configured on the server."
        )
    if not settings.sensitive_llm_configured:
        raise HTTPException(
            status_code=409,
            detail="A no-training model provider is not configured for connected source data.",
        )
    state = secrets.token_urlsafe(32)
    binding = secrets.token_urlsafe(32)
    ttl = settings.oauth_state_ttl_s
    repository.create_oauth_state(
        user_id=user.id,
        state_hash=_hash(state),
        binding_hash=_hash(binding),
        expires_at=datetime.now(UTC) + timedelta(seconds=ttl),
    )
    cookie = f"{provider}_oauth_binding"
    response.set_cookie(
        cookie,
        binding,
        max_age=ttl,
        httponly=True,
        secure=settings.oauth_cookie_secure,
        samesite="lax",
        path=f"/api/integrations/{provider}",
    )
    query = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "state": state,
        **(extra or {}),
    }
    if scope:
        query["scope"] = scope
    return {"authorize_url": f"{authorize_url}?{urlencode(query)}", "expires_in": ttl}


def _provider_redirect(provider: str, status_value: str) -> RedirectResponse:
    response = RedirectResponse(
        f"{settings.frontend_url.rstrip('/')}/?{provider}={status_value}", status_code=303
    )
    response.delete_cookie(
        f"{provider}_oauth_binding",
        path=f"/api/integrations/{provider}",
        secure=settings.oauth_cookie_secure,
        httponly=True,
        samesite="lax",
    )
    return response


def _provider_state_user(request: Request, *, provider: str, state: str | None) -> uuid.UUID | None:
    binding = request.cookies.get(f"{provider}_oauth_binding")
    if not binding or not state:
        return None
    return repository.consume_oauth_state(state_hash=_hash(state), binding_hash=_hash(binding))


def _oauth_token(
    url: str, *, client_id: str, client_secret: str, body: dict, basic_auth: bool = False
) -> dict:
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    data = {**body, "client_id": client_id, "client_secret": client_secret}
    if basic_auth:
        pair = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
        headers["Authorization"] = f"Basic {pair}"
        data = body
    response = httpx.post(url, json=data, headers=headers, timeout=15)
    response.raise_for_status()
    result = response.json()
    return result if isinstance(result, dict) else {}


def _save_provider_token(
    user_id: uuid.UUID, provider: str, payload: dict, *, account: str | None, scopes: str
) -> None:
    encrypted = encrypt_secret(json.dumps(payload, separators=(",", ":")))
    repository.save_oauth_credential(
        user_id=user_id,
        provider=provider,
        account_email=account,
        scopes=scopes,
        encrypted_token=encrypted,
    )


def _provider_status(
    user: CurrentUser,
    provider: str,
    configured: bool,
    *,
    enabled: bool = True,
    sensitive_required: bool = True,
) -> dict:
    credential = (
        repository.get_oauth_credential(user.id, provider) if not user.is_anonymous else None
    )
    reason = None
    if user.is_anonymous:
        reason = "Sign in with a real account to connect this source."
    elif not enabled:
        reason = f"{provider.title()} connector is disabled on the server."
    elif not configured:
        reason = f"{provider.title()} OAuth is not configured on the server."
    elif sensitive_required and not settings.sensitive_llm_configured:
        reason = (
            "A no-training model provider is not configured. This source stays off until it is."
        )
    can_connect = reason is None
    if credential is not None and settings.token_encryption_key and not _credential_is_readable(credential):
        credential = None
        if reason is None:
            reason = f"Stored {provider.title()} credential could not be decrypted. Reconnect to restore access."
    return {
        "connected": credential is not None,
        "account": credential["account_email"] if credential else None,
        "scopes": credential["scopes"].split() if credential else [],
        "connected_at": credential["created_at"] if credential else None,
        "updated_at": credential["updated_at"] if credential else None,
        "can_connect": can_connect,
        "reason": reason,
        "oauth_configured": configured,
        "sensitive_llm_configured": settings.sensitive_llm_configured,
    }


@router.get("/notion")
def notion_status(user: CurrentUser = CurrentUserDep) -> dict:
    return _provider_status(
        user, "notion", settings.notion_oauth_configured, enabled=settings.enable_notion
    )


@router.get("/notion/start")
def notion_start(response: Response, user: CurrentUser = CurrentUserDep) -> dict:
    if not settings.enable_notion:
        raise HTTPException(status_code=409, detail="Notion connector is disabled on the server.")
    return _start_provider_oauth(
        response,
        user=user,
        provider="notion",
        authorize_url=NOTION_AUTH_URL,
        client_id=settings.notion_client_id,
        client_secret=settings.notion_client_secret,
        redirect_uri=settings.notion_oauth_redirect_uri,
        extra={"owner": "user"},
    )


@router.get("/notion/callback")
def notion_callback(
    request: Request, code: str | None = None, state: str | None = None, error: str | None = None
) -> RedirectResponse:
    if error or not code or not state:
        return _provider_redirect("notion", "denied")
    user_id = _provider_state_user(request, provider="notion", state=state)
    if not user_id:
        return _provider_redirect("notion", "invalid_state")
    try:
        token = _oauth_token(
            "https://api.notion.com/v1/oauth/token",
            client_id=settings.notion_client_id,
            client_secret=settings.notion_client_secret,
            basic_auth=True,
            body={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": settings.notion_oauth_redirect_uri,
            },
        )
        access_token = token.get("access_token")
        if not access_token:
            return _provider_redirect("notion", "exchange_failed")
        # Standard Notion public OAuth tokens do not expire and return no
        # refresh_token; do not invent an expiry that triggers a doomed refresh.
        expires_in = token.get("expires_in")
        expires_at = (
            int(datetime.now(UTC).timestamp()) + int(expires_in) if expires_in else None
        )
        _save_provider_token(
            user_id,
            "notion",
            {
                "access_token": access_token,
                "refresh_token": token.get("refresh_token"),
                "expires_at": expires_at,
                "workspace_id": token.get("workspace_id"),
            },
            account=token.get("workspace_name") or "Notion workspace",
            scopes="read content",
        )
    except (httpx.HTTPError, SecretError, ValueError):
        return _provider_redirect("notion", "exchange_failed")
    return _provider_redirect("notion", "connected")


@router.delete("/notion", status_code=status.HTTP_204_NO_CONTENT)
def notion_disconnect(user: CurrentUser = CurrentUserDep) -> Response:
    if user.is_anonymous:
        raise HTTPException(status_code=403, detail="Sign in to manage connections.")
    repository.delete_oauth_credential(user.id, "notion")
    return Response(status_code=204)


@router.get("/jira")
def jira_status(user: CurrentUser = CurrentUserDep) -> dict:
    return _provider_status(
        user, "jira", settings.jira_oauth_configured, enabled=settings.enable_jira
    )


@router.get("/jira/start")
def jira_start(response: Response, user: CurrentUser = CurrentUserDep) -> dict:
    if not settings.enable_jira:
        raise HTTPException(status_code=409, detail="Jira connector is disabled on the server.")
    return _start_provider_oauth(
        response,
        user=user,
        provider="jira",
        authorize_url=ATLASSIAN_AUTH_URL,
        client_id=settings.jira_client_id,
        client_secret=settings.jira_client_secret,
        redirect_uri=settings.jira_oauth_redirect_uri,
        scope="read:jira-work offline_access",
        extra={"audience": "api.atlassian.com", "prompt": "consent"},
    )


@router.get("/jira/callback")
def jira_callback(
    request: Request, code: str | None = None, state: str | None = None, error: str | None = None
) -> RedirectResponse:
    if error or not code or not state:
        return _provider_redirect("jira", "denied")
    user_id = _provider_state_user(request, provider="jira", state=state)
    if not user_id:
        return _provider_redirect("jira", "invalid_state")
    try:
        token = _oauth_token(
            "https://auth.atlassian.com/oauth/token",
            client_id=settings.jira_client_id,
            client_secret=settings.jira_client_secret,
            body={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": settings.jira_oauth_redirect_uri,
            },
        )
        access_token = token.get("access_token")
        refresh_token = token.get("refresh_token")
        if not access_token or not refresh_token:
            return _provider_redirect("jira", "exchange_failed")
        resources_response = httpx.get(
            "https://api.atlassian.com/oauth/token/accessible-resources",
            headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
            timeout=15,
        )
        resources_response.raise_for_status()
        resources = resources_response.json()
        if not isinstance(resources, list) or not resources:
            return _provider_redirect("jira", "no_sites")
        valid_resources = [
            resource
            for resource in resources
            if isinstance(resource, dict) and resource.get("id")
        ]
        jira_resources = [
            resource
            for resource in valid_resources
            if any("jira" in str(scope).lower() for scope in (resource.get("scopes") or []))
        ]
        resources = (jira_resources or valid_resources)[:5]
        if not resources:
            return _provider_redirect("jira", "no_sites")
        bundle = {
            "access_token": access_token,
            "refresh_token": refresh_token,
            "expires_at": int(datetime.now(UTC).timestamp()) + int(token.get("expires_in") or 3600),
            "resources": [
                {
                    "cloud_id": resource["id"],
                    "site_url": resource.get("url", ""),
                    "name": resource.get("name", "Jira site"),
                }
                for resource in resources
            ],
        }
        _save_provider_token(
            user_id,
            "jira",
            bundle,
            account=", ".join(resource["name"] for resource in bundle["resources"]),
            scopes="read:jira-work offline_access",
        )
    except (httpx.HTTPError, SecretError, ValueError, KeyError):
        return _provider_redirect("jira", "exchange_failed")
    return _provider_redirect("jira", "connected")


@router.delete("/jira", status_code=status.HTTP_204_NO_CONTENT)
def jira_disconnect(user: CurrentUser = CurrentUserDep) -> Response:
    if user.is_anonymous:
        raise HTTPException(status_code=403, detail="Sign in to manage connections.")
    repository.delete_oauth_credential(user.id, "jira")
    return Response(status_code=204)


@router.get("/gmail")
def gmail_status(user: CurrentUser = CurrentUserDep) -> dict:
    """Non-secret connection state for the UI. Never returns a token."""
    credential = None
    if not user.is_anonymous:
        credential = repository.get_oauth_credential(user.id, "gmail")
    reason = _unavailable_reason(user)
    can_connect = reason is None
    if credential is not None and settings.token_encryption_key and not _credential_is_readable(credential):
        credential = None
        if reason is None:
            reason = "Stored Gmail credential could not be decrypted. Reconnect to restore access."
    return {
        "connected": credential is not None,
        "account_email": credential["account_email"] if credential else None,
        "scopes": (credential["scopes"].split() if credential else []),
        "connected_at": credential["created_at"] if credential else None,
        "updated_at": credential["updated_at"] if credential else None,
        "can_connect": can_connect,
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
