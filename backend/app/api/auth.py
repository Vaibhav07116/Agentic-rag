"""Supabase access-token verification.

Every request must carry a Supabase JWT — including guest sessions created with
`signInAnonymously()`. Anonymous users are *real* users with a real UUID and a
real signed token; they simply have no email attached. That means the API has
exactly one authentication path, and per-user data isolation is identical for
guests and registered users.

This project signs tokens with an asymmetric key (ES256) and publishes the
public half at `/auth/v1/.well-known/jwks.json`, so no shared secret is stored
in the backend. Keys are cached in-process and refetched on unknown `kid`.
"""

from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass

import jwt
from fastapi import Depends, HTTPException, Request, status
from jwt import PyJWKClient

from app.core.config import settings
from app.db import repository

ALLOWED_ALGORITHMS = ("ES256", "RS256")
AUDIENCE = "authenticated"


class AuthError(Exception):
    """A token was missing, malformed, expired, or signed by the wrong key."""


@dataclass(frozen=True)
class CurrentUser:
    id: uuid.UUID
    email: str | None
    is_anonymous: bool


_jwks_client: PyJWKClient | None = None
_jwks_lock = threading.Lock()


def _issuer() -> str:
    return settings.supabase_url.rstrip("/") + "/auth/v1"


def _jwks() -> PyJWKClient:
    """One cached client for the process.

    `PyJWKClient` caches fetched keys internally; reusing the instance avoids a
    network round-trip on every request.
    """
    global _jwks_client
    if _jwks_client is None:
        with _jwks_lock:
            if _jwks_client is None:
                if not settings.supabase_url:
                    raise AuthError("SUPABASE_URL is not configured")
                _jwks_client = PyJWKClient(
                    _issuer() + "/.well-known/jwks.json",
                    cache_keys=True,
                    lifespan=3600,
                )
    return _jwks_client


def decode_token(token: str) -> dict:
    """Verify a Supabase access token and return its claims.

    Raises `AuthError` with a short, non-sensitive reason. The exception text is
    never returned to the client verbatim — an attacker should not learn whether
    a token was expired or signed with the wrong key.
    """
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        raise AuthError("malformed token") from exc

    algorithm = header.get("alg", "")
    if algorithm not in ALLOWED_ALGORITHMS:
        # HS256 would mean the project still uses a shared JWT secret. Rather
        # than silently accepting a weaker scheme, fail with a clear message.
        raise AuthError(f"unsupported token algorithm {algorithm!r}")

    try:
        signing_key = _jwks().get_signing_key_from_jwt(token)
        return jwt.decode(
            token,
            signing_key.key,
            algorithms=[algorithm],
            audience=AUDIENCE,
            issuer=_issuer(),
            options={"require": ["exp", "sub", "aud"]},
        )
    except AuthError:
        raise
    except jwt.PyJWTError as exc:
        raise AuthError(str(exc)) from exc
    except Exception as exc:  # network failure while fetching JWKS
        raise AuthError("could not verify token signing key") from exc


def get_current_user(request: Request) -> CurrentUser:
    """FastAPI dependency: resolve the bearer token into a user.

    Profiles are mirrored on first sight, so a brand-new guest session works
    without a separate registration call.
    """
    authorization = request.headers.get("authorization", "")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing bearer token. Sign in (guest sign-in is fine) before calling the API.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        claims = decode_token(token.strip())
    except AuthError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    try:
        user_id = uuid.UUID(str(claims["sub"]))
    except (KeyError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Token has no valid subject."
        ) from exc

    email = claims.get("email")
    is_anonymous = bool(claims.get("is_anonymous", False))
    repository.ensure_profile(user_id, email)

    return CurrentUser(id=user_id, email=email, is_anonymous=is_anonymous)


CurrentUserDep = Depends(get_current_user)
