"""ERP lookups are read-only and fail into `errors`, never into a crash."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.connectors.erp import ErpConnector, ErpError
from app.core.config import Settings, settings
from app.core.devtools import FakeLLM
from app.core.orchestrator import AgenticOrchestrator
from app.db.memory_store import NullMemory
from app.services import _erp_tool


class FakeResponse:
    def __init__(self, payload: Any, status_code: int = 200):
        self.payload = payload
        self.status_code = status_code

    def json(self) -> Any:
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


class FakeHttp:
    def __init__(self, responses: list[Any]):
        self.responses = list(responses)
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def __call__(self, url: str, **kwargs: Any) -> FakeResponse:
        self.calls.append((url, kwargs))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def connector(http: FakeHttp) -> ErpConnector:
    return ErpConnector(
        "https://erp.example/api", "secret-key", timeout=3.0, http_get=http
    )


def test_stock_lookup_maps_to_a_claim_item():
    http = FakeHttp(
        [
            FakeResponse(
                {
                    "items": [
                        {
                            "sku": "SKU-1",
                            "name": "Widget",
                            "quantity": 42,
                            "warehouse": "A",
                            "updated_at": "2026-12-01T09:00:00Z",
                        }
                    ]
                }
            )
        ]
    )

    items = connector(http).search("How many units of Widget are in stock?")

    assert len(items) == 1
    item = items[0].to_tool_item()
    assert item["kind"] == "stock"
    assert item["claim_key"] == "erp.stock.SKU-1"
    assert item["claim_value"] == 42
    assert "42 units" in item["content"]
    assert item["occurred_at"] == "2026-12-01T09:00:00Z"

    url, kwargs = http.calls[0]
    assert url == "https://erp.example/api/stock"
    assert kwargs["params"] == {"product": "How many units of Widget are in stock?"}
    assert kwargs["headers"]["X-API-Key"] == "secret-key"
    assert kwargs["timeout"] == 3.0


def test_credit_lookup_uses_the_customer_endpoint():
    http = FakeHttp(
        [
            FakeResponse(
                {
                    "items": [
                        {
                            "id": "CUST-1",
                            "name": "Acme",
                            "balance": "1,200.00",
                            "credit_limit": "5,000.00",
                            "currency": "usd",
                        }
                    ]
                }
            )
        ]
    )

    items = connector(http).search("What is Acme's outstanding credit balance?")

    assert len(items) == 1
    item = items[0].to_tool_item()
    assert item["kind"] == "credit"
    assert item["claim_key"] == "erp.credit.CUST-1"
    assert item["claim_value"] == 1200.0
    assert "USD 1,200.00" in item["content"]
    assert "credit limit is USD 5,000.00" in item["content"]

    url, kwargs = http.calls[0]
    assert url == "https://erp.example/api/customers/credit"
    assert kwargs["params"] == {"name": "What is Acme's outstanding credit balance?"}


def test_timeout_becomes_an_erp_error():
    http = FakeHttp([httpx.TimeoutException("slow")])

    with pytest.raises(ErpError, match="timed out"):
        connector(http).search("stock for Widget")


def test_http_500_becomes_an_erp_error():
    http = FakeHttp([FakeResponse({}, status_code=500)])

    with pytest.raises(ErpError, match="HTTP 500"):
        connector(http).stock("Widget")


def test_erp_failure_is_recorded_in_errors_not_raised():
    def failing_tool(query: str, subtasks: list[str]) -> dict[str, Any]:
        raise ErpError("ERP returned HTTP 500.")

    orchestrator = AgenticOrchestrator(
        llm=FakeLLM(),
        memory=NullMemory(),
        tool_registry={"erp": failing_tool},
    )

    result = orchestrator._execute_tools(
        {"selected_tools": ["erp"], "query": "stock for Widget", "subtasks": []}
    )

    assert result["tool_results"]["erp"]["status"] == "error"
    assert result["errors"] == ["erp: ERP returned HTTP 500."]


def test_erp_flag_defaults_to_false():
    assert Settings.model_fields["use_erp_tool"].default is False


def test_erp_is_not_registered_by_default(monkeypatch):
    monkeypatch.setattr(settings, "use_erp_tool", False)
    monkeypatch.setattr(settings, "erp_base_url", "https://erp.example")
    monkeypatch.setattr(settings, "erp_api_key", "secret-key")

    assert _erp_tool() is None


def test_erp_is_registered_only_when_fully_configured(monkeypatch):
    monkeypatch.setattr(settings, "use_erp_tool", True)
    monkeypatch.setattr(settings, "erp_base_url", "")
    monkeypatch.setattr(settings, "erp_api_key", "secret-key")
    assert _erp_tool() is None

    monkeypatch.setattr(settings, "erp_base_url", "https://erp.example")
    tool = _erp_tool()
    assert callable(tool)


class PromptLLM(FakeLLM):
    def __init__(self):
        super().__init__()
        self.prompts: list[str] = []

    def generate_json(self, prompt: str, **kwargs: Any) -> Any:
        self.prompts.append(prompt)
        return {"subtasks": ["What does the ERP say?"]}


def _tool(query: str, subtasks: list[str]) -> dict[str, Any]:
    return {"source": "test", "items": []}


def test_decompose_prompt_lists_only_enabled_sources():
    llm = PromptLLM()
    orchestrator = AgenticOrchestrator(
        llm=llm, memory=NullMemory(), tool_registry={"erp": _tool}
    )

    orchestrator._decompose({"query": "How much stock do we have?"})

    prompt = llm.prompts[0]
    assert "erp:" in prompt
    assert "gmail:" not in prompt
    assert "notion:" not in prompt
    assert "jira:" not in prompt
