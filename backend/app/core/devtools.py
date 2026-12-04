"""Deterministic stand-in for `LLMClient`.

Used by the self-test and the test-suite so the whole pipeline — including the
LangGraph state machine — runs with no network, no API key, and no cost.

It deliberately misbehaves in one way: it cites `[99]`, a marker that does not
exist, so the citation verifier is exercised on every run.
"""

from __future__ import annotations

import json
from typing import Any

from app.core.llm import HashingEmbedder


class FakeLLM:
    embedding_model = "fake-hashing"

    def __init__(self, answer: str | None = None):
        self.embedder = HashingEmbedder()
        self.calls: list[str] = []
        self.answer = answer or (
            "The project is in progress with one blocked item [1]. "
            "Documentation sets out the quarterly goals [3]. "
            "A decision confirming Q4 scope appears in email [2]. "
            "An unknown source claims otherwise [99]."
        )

    def generate_json(self, prompt: str, **kwargs: Any) -> Any:
        self.calls.append("generate_json")
        return {
            "subtasks": [
                "What decisions were recorded in email threads?",
                "What does the project documentation say about goals?",
                "What is the current issue and blocker status?",
            ]
        }

    def chat(self, messages: list[dict[str, str]], **kwargs: Any) -> str:
        self.calls.append("chat")
        return self.answer

    def chat_stream(self, messages: list[dict[str, str]], **kwargs: Any):
        """Stream the canned answer in small pieces, like a real provider."""
        self.calls.append("chat_stream")
        words = self.answer.split(" ")
        for index, word in enumerate(words):
            yield word if index == 0 else " " + word

    def embed(self, texts) -> list[list[float]]:
        self.calls.append("embed")
        return self.embedder.embed(list(texts))

    def health(self) -> dict[str, Any]:
        return {"ok": True, "provider": "fake", "model": "fake"}


def fake_json(payload: Any) -> str:
    """Helper for tests that need a JSON string instead of a parsed value."""
    return json.dumps(payload)
