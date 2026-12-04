"""Token verification tests.

These run offline: a real ES256 key pair is generated, a token is signed with
it, and the JWKS lookup is replaced with a stub that returns the public half.
That exercises exactly the code that runs in production — algorithm check,
signature, audience, issuer, expiry — without a network call.
"""

from __future__ import annotations

import time
import uuid
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec

from app.api import auth
from app.core.config import settings


@pytest.fixture
def keypair():
    private_key = ec.generate_private_key(ec.SECP256R1())
    return private_key, private_key.public_key()


@pytest.fixture
def stub_jwks(monkeypatch, keypair):
    _, public_key = keypair

    class StubClient:
        def get_signing_key_from_jwt(self, _token):
            return SimpleNamespace(key=public_key)

    monkeypatch.setattr(auth, "_jwks", lambda: StubClient())


def _claims(**overrides):
    claims = {
        "sub": str(uuid.uuid4()),
        "aud": "authenticated",
        "iss": auth._issuer(),
        "exp": int(time.time()) + 300,
        "role": "authenticated",
        "is_anonymous": True,
    }
    claims.update(overrides)
    return claims


def test_valid_token_is_accepted(stub_jwks, keypair):
    private_key, _ = keypair
    token = jwt.encode(_claims(), private_key, algorithm="ES256")

    decoded = auth.decode_token(token)
    assert decoded["aud"] == "authenticated"
    assert decoded["is_anonymous"] is True


def test_expired_token_is_rejected(stub_jwks, keypair):
    private_key, _ = keypair
    token = jwt.encode(_claims(exp=int(time.time()) - 10), private_key, algorithm="ES256")

    with pytest.raises(auth.AuthError):
        auth.decode_token(token)


def test_wrong_audience_is_rejected(stub_jwks, keypair):
    private_key, _ = keypair
    token = jwt.encode(_claims(aud="someone-else"), private_key, algorithm="ES256")

    with pytest.raises(auth.AuthError):
        auth.decode_token(token)


def test_wrong_issuer_is_rejected(stub_jwks, keypair):
    private_key, _ = keypair
    token = jwt.encode(_claims(iss="https://evil.example/auth/v1"), private_key, algorithm="ES256")

    with pytest.raises(auth.AuthError):
        auth.decode_token(token)


def test_token_signed_by_another_key_is_rejected(stub_jwks):
    other_key = ec.generate_private_key(ec.SECP256R1())
    token = jwt.encode(_claims(), other_key, algorithm="ES256")

    with pytest.raises(auth.AuthError):
        auth.decode_token(token)


def test_hs256_is_refused():
    """A shared-secret token must not be accepted by a JWKS project."""
    token = jwt.encode({"sub": "x"}, "x" * 32, algorithm="HS256")

    with pytest.raises(auth.AuthError, match="unsupported token algorithm"):
        auth.decode_token(token)


def test_malformed_token_is_rejected():
    with pytest.raises(auth.AuthError):
        auth.decode_token("not-a-jwt")


def test_issuer_matches_configured_project():
    assert auth._issuer() == settings.supabase_url.rstrip("/") + "/auth/v1"
