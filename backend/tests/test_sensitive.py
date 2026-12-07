"""The sensitive-content policy that guards real mailboxes."""

from __future__ import annotations

import pytest
from cryptography.fernet import Fernet

from app.core.config import settings
from app.core.secrets import SecretError, decrypt_secret, encrypt_secret
from app.core.sensitive import (
    is_secret_request,
    is_sensitive_email,
    redact_sensitive_text,
)


def test_security_subjects_are_dropped():
    for subject in (
        "Your verification code",
        "One-time passcode",
        "Reset your password",
        "New sign-in to your account",
        "Two-factor authentication enabled",
        "Your magic link",
    ):
        assert is_sensitive_email(subject, "Nothing unusual here.", "person@example.com")


def test_otp_body_is_dropped_even_with_a_boring_subject():
    assert is_sensitive_email(
        "Quick note",
        "Your one-time code is 483920. It expires in ten minutes.",
        "person@example.com",
    )


def test_google_security_senders_are_dropped():
    assert is_sensitive_email(
        "A new device signed in",
        "If this was not you, secure your account.",
        "no-reply@accounts.google.com",
    )
    assert is_sensitive_email(
        "Account update",
        "Review your security settings.",
        "someone@google.com",
    )


def test_normal_mail_survives():
    assert not is_sensitive_email(
        "Q3 planning notes",
        "We reviewed the password policy and the roadmap. No codes here.",
        "teammate@example.com",
    )
    assert not is_sensitive_email(
        "Invoice 2041",
        "Attached is the invoice for last month.",
        "billing@vendor.example",
    )


def test_secret_requests_are_refused():
    for question in (
        "What is my OTP?",
        "Show me the verification code",
        "Give me my password",
        "Read the security code from my inbox",
        "Tell me our passcode",
    ):
        assert is_secret_request(question), question


def test_security_policy_questions_are_allowed():
    for question in (
        "What is the password policy?",
        "Summarize the security review",
        "What did the audit say about password rotation?",
        "When does the password expire?",
    ):
        assert not is_secret_request(question), question


def test_codes_and_account_numbers_are_redacted():
    text = (
        "Your code is 483920. Card 4111 1111 1111 1111. "
        "SSN 123-45-6789. Account 123456789012."
    )
    redacted = redact_sensitive_text(text)
    assert "483920" not in redacted
    assert "4111 1111 1111 1111" not in redacted
    assert "123-45-6789" not in redacted
    assert "123456789012" not in redacted
    assert "[redacted" in redacted


def test_ordinary_numbers_are_left_alone():
    assert redact_sensitive_text("The meeting is at 14:30 in room 12.") == (
        "The meeting is at 14:30 in room 12."
    )


def test_secrets_round_trip_and_reject_tampering(monkeypatch):
    monkeypatch.setattr(settings, "token_encryption_key", Fernet.generate_key().decode())
    ciphertext = encrypt_secret("refresh-token-value")
    assert ciphertext != "refresh-token-value"
    assert decrypt_secret(ciphertext) == "refresh-token-value"

    with pytest.raises(SecretError):
        decrypt_secret(ciphertext[:-4] + "AAAA")


def test_encryption_requires_a_key(monkeypatch):
    monkeypatch.setattr(settings, "token_encryption_key", "")
    with pytest.raises(SecretError):
        encrypt_secret("anything")
