"""Request validation at the API boundary."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.api.schemas import AskRequest


@pytest.mark.parametrize("question", ["", "   ", "\n\t"])
def test_ask_rejects_blank_questions(question):
    with pytest.raises(ValidationError):
        AskRequest(question=question)


def test_ask_trims_question_surrounding_whitespace():
    assert AskRequest(question="  What changed?  ").question == "What changed?"


def test_ask_accepts_valid_per_user_timezone():
    assert AskRequest(question="How many emails arrived yesterday?", timezone="Asia/Kolkata").timezone == "Asia/Kolkata"


def test_ask_rejects_unknown_timezone():
    with pytest.raises(ValidationError):
        AskRequest(question="How many emails arrived yesterday?", timezone="Mars/Atlas")
