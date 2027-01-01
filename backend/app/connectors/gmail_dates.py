"""Parse explicit one-day Gmail count questions and build their local date."""

from __future__ import annotations

import re
from datetime import date, datetime
from zoneinfo import ZoneInfo

_MONTH = (
    r"January|Jan|February|Feb|March|Mar|April|Apr|May|June|Jun|July|Jul|"
    r"August|Aug|September|Sept|Sep|October|Oct|November|Nov|December|Dec"
)
_MONTH_NUMBERS = {
    name.casefold(): index
    for index, pair in enumerate(
        (
            ("January", "Jan"),
            ("February", "Feb"),
            ("March", "Mar"),
            ("April", "Apr"),
            ("May",),
            ("June", "Jun"),
            ("July", "Jul"),
            ("August", "Aug"),
            ("September", "Sept", "Sep"),
            ("October", "Oct"),
            ("November", "Nov"),
            ("December", "Dec"),
        ),
        start=1,
    )
    for name in pair
}

_DATE_PATTERNS = (
    re.compile(r"\b(?P<year>\d{4})[-/](?P<month>\d{1,2})[-/](?P<day>\d{1,2})\b"),
    re.compile(
        rf"\b(?P<month>{_MONTH})\.?\s+(?P<day>\d{{1,2}})(?:st|nd|rd|th)?"
        r"(?:,?\s*(?P<year>\d{4}))?\b",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\b(?P<day>\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<month>{_MONTH})\.?"
        r"(?:,?\s*(?P<year>\d{4}))?\b",
        re.IGNORECASE,
    ),
)
_COUNT_RE = re.compile(r"\b(?:how\s+many|number\s+of|count(?:\s+of)?)\b", re.I)
_MAIL_RE = re.compile(r"\b(?:e-?mails?|mails?|messages?)\b", re.I)


def is_email_count_request(text: str) -> bool:
    return bool(_COUNT_RE.search(text) and _MAIL_RE.search(text))


def parse_email_count_request(
    text: str,
    timezone: str,
    *,
    today: date | None = None,
) -> tuple[date, str] | None:
    """Return (local calendar date, direction) for a dated mail-count question.

    A missing year means the most recent occurrence of the stated month/day.
    Direction is ``received``, ``sent`` or ``all``.
    """
    if not is_email_count_request(text):
        return None

    local_today = today or datetime.now(ZoneInfo(timezone)).date()
    lowered = text.casefold()
    if re.search(r"\btoday\b", lowered):
        return local_today, _direction(lowered)
    if re.search(r"\byesterday\b", lowered):
        return date.fromordinal(local_today.toordinal() - 1), _direction(lowered)

    found: tuple[int, int, int | None] | None = None
    for pattern in _DATE_PATTERNS:
        match = pattern.search(text)
        if not match:
            continue
        month_text = match.groupdict().get("month")
        month = (
            int(month_text)
            if month_text and month_text.isdigit()
            else _MONTH_NUMBERS[month_text.casefold()]
            if month_text
            else 0
        )
        found = (month, int(match.group("day")), int(match.group("year")) if match.group("year") else None)
        if pattern is _DATE_PATTERNS[0]:
            # ISO-style dates capture the groups in year/month/day order.
            found = (int(match.group("month")), int(match.group("day")), int(match.group("year")))
        break

    if found is None:
        return None

    month, day, year = found
    if year is None:
        year = local_today.year
        if (month, day) > (local_today.month, local_today.day):
            year -= 1
    try:
        requested = date(year, month, day)
    except ValueError:
        return None

    return requested, _direction(lowered)


def _direction(lowered: str) -> str:
    if re.search(r"\b(?:sent|send|outgoing)\b", lowered):
        return "sent"
    if re.search(
        r"\b(?:received|recieved|receive|got|inbox|incoming|arrived|came\s+in)\b",
        lowered,
    ):
        return "received"
    return "all"
