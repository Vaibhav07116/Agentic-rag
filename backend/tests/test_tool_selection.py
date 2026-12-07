"""Planner-driven tool selection is validated by code, not trusted blindly."""

from __future__ import annotations

from typing import Any

from app.core.devtools import FakeLLM
from app.core.llm import LLMError
from app.core.orchestrator import AgenticOrchestrator
from app.db.memory_store import NullMemory


class PlannerLLM(FakeLLM):
    """FakeLLM whose JSON answer is scripted per test."""

    def __init__(self, payload: Any):
        super().__init__()
        self.payload = payload
        self.prompts: list[str] = []

    def generate_json(self, prompt: str, **kwargs: Any) -> Any:
        self.calls.append("generate_json")
        self.prompts.append(prompt)
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


def _tool(query: str, subtasks: list[str]) -> dict[str, Any]:
    return {"source": "test", "items": []}


def _orchestrator(
    payload: Any, names: list[str]
) -> tuple[AgenticOrchestrator, PlannerLLM]:
    llm = PlannerLLM(payload)
    registry = dict.fromkeys(names, _tool)
    orchestrator = AgenticOrchestrator(
        llm=llm, memory=NullMemory(), tool_registry=registry
    )
    return orchestrator, llm


def test_valid_llm_selection_is_used():
    orchestrator, llm = _orchestrator(
        {"sources": ["gmail", "jira"]}, ["gmail", "jira", "notion"]
    )

    result = orchestrator._select_tools(
        {"subtasks": ["What did email say?", "Any blockers?"]}
    )

    assert result["selected_tools"] == ["gmail", "jira"]
    assert "Tool selection: llm" in result["logs"]
    prompt = llm.prompts[0]
    assert "gmail:" in prompt
    assert "notion:" in prompt


def test_unknown_and_disabled_names_are_dropped():
    orchestrator, _ = _orchestrator(
        {"sources": ["Gmail", "notion", "unknown-source", 7]},
        ["gmail", "jira"],
    )

    result = orchestrator._select_tools({"subtasks": ["anything"]})

    # "notion" is known but disabled for this user; the rest are unknown.
    assert result["selected_tools"] == ["gmail"]
    assert "Tool selection: llm" in result["logs"]


def test_selection_is_capped_at_four():
    names = ["gmail", "notion", "jira", "docs", "slack"]
    orchestrator, _ = _orchestrator({"sources": names}, names)

    result = orchestrator._select_tools({"subtasks": ["anything"]})

    assert result["selected_tools"] == names[:4]


def test_malformed_json_falls_back_to_keywords():
    orchestrator, _ = _orchestrator(LLMError("invalid JSON"), ["gmail", "jira"])

    result = orchestrator._select_tools(
        {"subtasks": ["What did the email thread decide?"]}
    )

    assert result["selected_tools"] == ["gmail"]
    assert "Tool selection: keyword fallback" in result["logs"]


def test_response_without_a_source_list_falls_back():
    orchestrator, _ = _orchestrator({"subtasks": ["unrelated shape"]}, ["gmail", "jira"])

    result = orchestrator._select_tools({"subtasks": ["Any blockers in Jira?"]})

    assert result["selected_tools"] == ["jira"]
    assert "Tool selection: keyword fallback" in result["logs"]
