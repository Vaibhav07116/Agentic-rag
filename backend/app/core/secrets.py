"""Encrypt provider credentials at rest.

Only OAuth refresh tokens are stored. Email bodies are never persisted by the
Gmail connector, so a database dump cannot reconstruct a mailbox; it could
still leak a refresh token, which is why that one value is encrypted.

The key lives in `TOKEN_ENCRYPTION_KEY` (a Fernet key). Losing it means users
reconnect; leaking it is equivalent to leaking every stored token, so treat it
like the service-role key.
"""

from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import settings


class SecretError(RuntimeError):
    """Encryption is not configured, or the ciphertext cannot be trusted."""


def _fernet() -> Fernet:
    key = settings.token_encryption_key.strip()
    if not key:
        raise SecretError(
            "TOKEN_ENCRYPTION_KEY is not set. Generate one with: "
            'python -c "from cryptography.fernet import Fernet; '
            'print(Fernet.generate_key().decode())"'
        )
    try:
        return Fernet(key.encode())
    except (ValueError, TypeError) as exc:
        raise SecretError("TOKEN_ENCRYPTION_KEY is not a valid Fernet key.") from exc


def encrypt_secret(value: str) -> str:
    """Encrypt a non-empty secret into a URL-safe token."""
    if not value:
        raise SecretError("Refusing to encrypt an empty secret.")
    return _fernet().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_secret(token: str) -> str:
    """Decrypt a value produced by `encrypt_secret`.

    Any tampering, truncation or wrong key raises `SecretError`; callers must
    treat that as "reconnect required", never as an empty token.
    """
    try:
        return _fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError, TypeError) as exc:
        raise SecretError("Stored credential could not be decrypted.") from exc
