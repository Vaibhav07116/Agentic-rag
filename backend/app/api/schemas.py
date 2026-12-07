"""Request and response models.

Kept deliberately thin: the API returns dicts assembled by the repository, and
these models exist to validate *input* and to document the shape for OpenAPI.
"""

from __future__ import annotations

import uuid

from pydantic import BaseModel, Field


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    thread_id: uuid.UUID | None = Field(
        default=None,
        description="Omit to start a new thread; the stream's first event returns its id.",
    )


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
