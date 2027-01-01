"""Date interpretation for exact Gmail message-count requests."""

from __future__ import annotations

from datetime import date

import pytest

from app.connectors.gmail_dates import parse_email_count_request


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("How many mails did I receive on 25th November?", date(2026, 11, 25)),
        ("check number of mails i recieved on 25th december2026", date(2026, 12, 25)),
        ("Count emails received on November 25, 2025", date(2025, 11, 25)),
        ("How many messages were sent on 2026-11-25?", date(2026, 11, 25)),
    ],
)
def test_parses_explicit_count_date_and_direction(question, expected):
    parsed = parse_email_count_request(
        question, "Asia/Kolkata", today=date(2026, 12, 27)
    )

    assert parsed == (expected, "sent" if "sent" in question else "received")


def test_yearless_future_date_uses_the_most_recent_past_occurrence():
    assert parse_email_count_request(
        "How many mails arrived on 25th November?",
        "UTC",
        today=date(2027, 1, 4),
    ) == (date(2026, 11, 25), "received")


def test_relative_today_and_yesterday_use_the_selected_timezone_date():
    today = date(2026, 12, 27)
    assert parse_email_count_request(
        "How many emails did I receive today?", "Asia/Kolkata", today=today
    ) == (today, "received")
    assert parse_email_count_request(
        "How many emails came in yesterday?", "Asia/Kolkata", today=today
    ) == (date(2026, 12, 26), "received")


def test_non_count_question_is_not_interpreted_as_a_count():
    assert (
        parse_email_count_request(
            "Find the email from November 25", "UTC", today=date(2026, 12, 27)
        )
        is None
    )


def test_invalid_date_is_not_interpreted_as_a_count():
    assert (
        parse_email_count_request(
            "How many emails arrived on February 30, 2026?",
            "UTC",
            today=date(2026, 12, 27),
        )
        is None
    )
