"""Sensitive-content policy for real connectors.

Gmail is not a document store. It contains one-time codes, password resets,
security alerts and other messages whose value to an answer is zero and whose
value to an attacker is high. The connector applies this module before anything
reaches the prompt:

  * `is_sensitive_email` drops whole messages (no embeddings, no logs, no LLM).
  * `redact_sensitive_text` removes codes and long account numbers from the
    messages that do continue.
  * `is_secret_request` refuses questions that ask the assistant to fetch a
    secret in the first place.

These are heuristics, not a guarantee. They are deliberately conservative and
are covered by tests; the stronger guarantee is architectural: Gmail content is
never persisted, only fetched for the current question.
"""

from __future__ import annotations

import re

# Strong subject signals. A message whose subject is "Your verification code"
# is dropped even if the body is empty or the code is an image.
_SENSITIVE_SUBJECT = re.compile(
    r"\b("
    r"one[-\s]?time(?:\s+(?:password|code|passcode|pin))?"
    r"|otp"
    r"|(?:verification|security|authentication|confirmation|login|sign[-\s]?in)\s+"
    r"(?:code|pin|link)"
    r"|two[-\s]?factor|2fa|mfa"
    r"|passcode"
    r"|password\s+reset|reset\s+(?:your|the)\s+password"
    r"|verify\s+your\s+(?:email|account|identity)"
    r"|magic\s+link|recovery\s+code|backup\s+code"
    r"|new\s+(?:device|sign[-\s]?in|login)\b"
    r"|security\s+alert"
    r"|suspicious\s+(?:sign[-\s]?in|login|activity)"
    r"|account\s+(?:security|recovery)\b"
    r")\b",
    re.IGNORECASE,
)

# A code phrase plus an actual 4-8 digit code in the body. This avoids dropping
# a normal note that merely mentions "security code" as a topic.
_OTP_WITH_CODE = re.compile(
    r"\b(?:otp|one[-\s]?time\s+(?:code|password|passcode|pin)|"
    r"verification\s+code|security\s+code|authentication\s+code|"
    r"login\s+code|sign[-\s]?in\s+code|passcode|2fa\s+code|mfa\s+code)\b"
    r"[\s\S]{0,80}?\b\d{4,8}\b",
    re.IGNORECASE,
)

# A question that is trying to retrieve a secret, not ask about security policy.
_SECRET_REQUEST = re.compile(
    r"\b(?:what(?:'s|\s+is)?|show|tell|give|send|read|find|get|reveal|share|fetch)\b"
    r"[\s\S]{0,45}?"
    r"\b(?:"
    r"my\s+(?:otp|password|passcode|verification\s+code|security\s+code|2fa\s+code|"
    r"recovery\s+code|backup\s+code)"
    r"|the\s+(?:otp|password|passcode|verification\s+code|security\s+code|2fa\s+code)"
    r"|our\s+(?:otp|password|passcode)"
    r"|(?:otp|passcode|verification\s+code|security\s+code|2fa\s+code|"
    r"recovery\s+code|backup\s+code)"
    r")\b(?!\s+(?:review|audit|scan|analysis))",
    re.IGNORECASE,
)

# "Password policy", "password rotation", "password manager" are safe topics.
_PASSWORD_TOPIC = re.compile(
    r"\bpassword\s+(?:polic(?:y|ies)|requirements?|rules?|strength|rotation|manager|"
    r"guidelines?|best\s+practices?|hashing|storage|expiry)\b",
    re.IGNORECASE,
)

_SECRET_WORDS = re.compile(
    r"\b(otp|one[-\s]?time\s+(?:code|password)|verification\s+code|security\s+code|"
    r"passcode|password|2fa|mfa|recovery\s+code|backup\s+code)\b",
    re.IGNORECASE,
)

_CODE_AFTER_WORD = re.compile(
    r"\b(code|otp|passcode|pin)\b([^.\n]{0,60}?)\b(\d{4,8})\b",
    re.IGNORECASE,
)
_CODE_BEFORE_WORD = re.compile(
    r"\b(\d{4,8})\b([^.\n]{0,60}?)\b(code|otp|passcode|pin)\b",
    re.IGNORECASE,
)

_CARD_NUMBER = re.compile(r"\b(?:\d[ -]?){13,19}\b")
_SSN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_LONG_NUMBER = re.compile(r"(?<!\d)\d{9,}(?!\d)")

# Known security senders whose messages are dropped even if the subject is
# generic. Matched on the domain, never on a display name.
_SENSITIVE_SENDER_DOMAINS = (
    "accounts.google.com",
    "security-noreply.google.com",
    "google.com",  # only combined with a security subject/body signal below
)


def _sender_domain(sender: str) -> str:
    match = re.search(r"[\w.+-]+@([\w.-]+)", sender or "")
    return match.group(1).lower() if match else ""


def is_sensitive_email(subject: str, body: str, sender: str = "") -> bool:
    """True if the whole message must be dropped.

    Errs toward dropping. A missing benign email is an inconvenience; leaking a
    live OTP or reset link into a model prompt is not.
    """
    subject = subject or ""
    body = body or ""

    if _SENSITIVE_SUBJECT.search(subject):
        return True
    if _OTP_WITH_CODE.search(body) or _OTP_WITH_CODE.search(subject):
        return True

    domain = _sender_domain(sender)
    if domain in {"accounts.google.com", "security-noreply.google.com"}:
        return True
    if any(domain == d or domain.endswith(f".{d}") for d in ("google.com",)):
        combined = f"{subject}\n{body[:1000]}"
        if re.search(r"\b(security|verification|sign[-\s]?in|password)\b", combined, re.I):
            return True
    return False


def is_secret_request(question: str) -> bool:
    """True when the user is asking the assistant to reveal a secret.

    Security-policy questions ("what is the password policy?") stay allowed.
    """
    text = question or ""
    if not _SECRET_WORDS.search(text):
        return False
    if _PASSWORD_TOPIC.search(text):
        return False
    return bool(_SECRET_REQUEST.search(text))


def redact_sensitive_text(text: str) -> str:
    """Remove codes and account numbers before text enters the prompt."""
    if not text:
        return text

    # Keep the sentence structure but replace the digits themselves.
    text = _CODE_AFTER_WORD.sub(lambda m: f"{m.group(1)}{m.group(2)}[redacted]", text)
    text = _CODE_BEFORE_WORD.sub(lambda m: f"[redacted]{m.group(2)}{m.group(3)}", text)
    text = _SSN.sub("[redacted-ssn]", text)
    text = _CARD_NUMBER.sub("[redacted-number]", text)
    text = _LONG_NUMBER.sub("[redacted-number]", text)
    return text
