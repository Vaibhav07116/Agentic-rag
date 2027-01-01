"""Request and response models.

Kept deliberately thin: the API returns dicts assembled by the repository, and
these models exist to validate *input* and to document the shape for OpenAPI.
"""

from __future__ import annotations

import uuid
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field, field_validator


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    timezone: str = Field(default="UTC", min_length=1, max_length=64)
    thread_id: uuid.UUID | None = Field(
        default=None,
        description="Omit to start a new thread; the stream's first event returns its id.",
    )

    @field_validator("question")
    @classmethod
    def question_must_not_be_blank(cls, value: str) -> str:
        question = value.strip()
        if not question:
            raise ValueError("question must contain non-whitespace text")
        return question

    @field_validator("timezone")
    @classmethod
    def timezone_must_be_valid(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("timezone must be a valid IANA timezone") from exc
        return value


class ThreadCreate(BaseModel):
    title: str = Field(default="New conversation", max_length=200)


class FactCreate(BaseModel):
    key: str = Field(min_length=1, max_length=200)
    value: str = Field(min_length=1, max_length=4000)
    source: str = Field(default="manual", max_length=100)
    importance: float = Field(default=0.5, ge=0.0, le=1.0)


class DocumentCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=200_000)
    source: str = Field(default="upload", max_length=50)
    thread_id: uuid.UUID | None = Field(
        default=None,
        description="Conversation that owns this file. Omit to create one.",
    )


class HealthResponse(BaseModel):
    ok: bool
    version: str
    database: dict
    llm: dict
    quota: dict
