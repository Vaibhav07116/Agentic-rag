"""End-to-end verified answer tests across Gmail, Notion, and Jira connectors."""

from __future__ import annotations

import base64
from typing import Any

import httpx

from app.connectors.gmail import GmailConnector
from app.connectors.jira import JiraConnector
from app.connectors.notion import NotionConnector
from app.core.config import Settings
from app.core.devtools import FakeLLM
from app.core.llm import LLMClient
from app.core.memory import MemoryManager
from app.core.orchestrator import AgenticOrchestrator
from app.core.rag import RAGPipeline, VectorStore


class ScriptedLLM(FakeLLM):
    def __init__(self, *, sources: list[str], subtasks: list[str], answer: str):
        super().__init__(answer=answer)
        self._sources = sources
        self._subtasks = subtasks

    def generate_json(self, prompt: str, **kwargs: Any) -> Any:
        self.calls.append("generate_json")
        if '"sources"' in prompt:
            return {"sources": self._sources}
        return {"subtasks": self._subtasks}


def _b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode()


def _make_live_style_orchestrator(tmp_path, *, llm: ScriptedLLM) -> AgenticOrchestrator:
    def gmail_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/messages"):
            return httpx.Response(200, json={"messages": [{"id": "g1"}]})
        return httpx.Response(
            200,
            json={
                "id": "g1",
                "threadId": "tg1",
                "internalDate": "1764500000000",
                "payload": {
                    "mimeType": "text/plain",
                    "headers": [
                        {"name": "Subject", "value": "Re: Phoenix budget"},
                        {"name": "From", "value": "Priya Raman <priya@example.com>"},
                    ],
                    "body": {"data": _b64("Approved budget is $25,000 for Q4.")},
                },
            },
        )

    def notion_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/search":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "object": "page",
                            "id": "n1",
                            "url": "https://notion.so/n1",
                            "last_edited_time": "2026-12-01T10:00:00Z",
                            "properties": {
                                "Name": {"type": "title", "title": [{"plain_text": "Phoenix Launch Spec"}]},
                                "Target": {"type": "date", "date": {"start": "2026-12-12"}},
                            },
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "type": "paragraph",
                        "paragraph": {"rich_text": [{"plain_text": "Launch target is December 12."}]},
                    }
                ]
            },
        )

    def jira_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/issue/PHX-9"):
            return httpx.Response(
                200,
                json={
                    "key": "PHX-9",
                    "fields": {
                        "summary": "Cutover checklist",
                        "updated": "2026-12-02T09:00:00Z",
                        "status": {"name": "In Progress"},
                        "priority": {"name": "High"},
                        "assignee": {"displayName": "Marcus Bell"},
                        "project": {"key": "PHX"},
                    },
                },
            )
        return httpx.Response(200, json={"issues": []})

    gmail_client = httpx.Client(transport=httpx.MockTransport(gmail_handler))
    notion_client = httpx.Client(transport=httpx.MockTransport(notion_handler))
    jira_client = httpx.Client(transport=httpx.MockTransport(jira_handler))

    registry = {
        "gmail": lambda q, _sub: {
            "source": "gmail",
            "items": [
                item.to_tool_item()
                for item in GmailConnector("tok", client=gmail_client).search(q, limit=5)
            ],
        },
        "notion": lambda q, _sub: {
            "source": "notion",
            "items": [
                item.to_tool_item()
                for item in NotionConnector("tok", client=notion_client).search(q, limit=5)
            ],
        },
        "jira": lambda q, _sub: {
            "source": "jira",
            "items": [
                item.to_tool_item()
                for item in JiraConnector(
                    "tok", "cloud-1", site_url="https://example.atlassian.net", client=jira_client
                ).search(q, limit=5)
            ],
        },
    }

    store = VectorStore(embed_fn=llm.embed, embedding_model="fake-hashing")
    return AgenticOrchestrator(
        llm=llm,
        memory=MemoryManager(long_db_path=str(tmp_path / "mem.json")),
        rag_pipeline=RAGPipeline(vector_store=store),
        tool_registry=registry,
    )


def test_cross_connector_query_returns_verified_gmail_notion_jira_citations(tmp_path):
    llm = ScriptedLLM(
        sources=["gmail", "notion", "jira"],
        subtasks=[
            "What budget did Priya approve in Gmail for Phoenix?",
            "What does the Notion spec say about Phoenix launch?",
            "What is the Jira status of PHX-9?",
        ],
        answer=(
            "Priya approved a $25,000 budget [1]. "
            "The Notion spec targets December 12th, 2026 [2]. "
            "Jira ticket PHX-9 is In Progress with Marcus Bell [3]. "
            "Fake ref [99]."
        ),
    )
    orch = _make_live_style_orchestrator(tmp_path, llm=llm)

    result = orch.invoke("Summarize Phoenix budget, Notion launch target, and PHX-9 status")

    assert result["errors"] == []
    assert result["unsupported_numbers"] == []
    assert result["invalid_citations"] == ["[99]"]
    assert {c["source"] for c in result["citations"]} == {"gmail", "notion", "jira"}
    assert result["report"]["evidence_by_source"] == {"gmail": 1, "notion": 1, "jira": 1}

    events = list(orch.stream("Summarize Phoenix budget, Notion launch target, and PHX-9 status"))
    assert events[-1]["type"] == "done"
    assert {c["source"] for c in events[-1]["result"]["citations"]} == {"gmail", "notion", "jira"}


def test_source_errors_surface_clearly_when_no_evidence_exists(tmp_path):
    llm = ScriptedLLM(sources=["notion"], subtasks=["Search Notion"], answer="")
    store = VectorStore(embed_fn=llm.embed, embedding_model="fake-hashing")
    orch = AgenticOrchestrator(
        llm=llm,
        memory=MemoryManager(long_db_path=str(tmp_path / "mem.json")),
        rag_pipeline=RAGPipeline(vector_store=store),
        tool_registry={
            "notion": lambda _q, _s: {
                "source": "notion",
                "items": [],
                "error": "Notion authorization expired or was revoked. Reconnect Notion.",
            }
        },
    )

    result = orch.invoke("Check Notion for launch notes")

    assert result["insufficient_evidence"] is True
    assert result["confidence"] == 0.0
    assert "Notion authorization expired" in result["answer"]
    assert result["errors"] == ["notion: Notion authorization expired or was revoked. Reconnect Notion."]


def test_gpt_oss_thinking_params_pin_low_reasoning_effort(tmp_path):
    client = LLMClient(
        Settings(
            llm_preset="groq",
            llm_api_key="gsk_dummy",
            llm_model="openai/gpt-oss-120b",
            reasoning_effort="minimal",
            model_state_path=str(tmp_path / "state.json"),
        )
    )
    params = client._thinking_params()
    effort = params.get("reasoning_effort") or params.get("extra_body", {}).get("reasoning_effort")
    assert effort == "low"
