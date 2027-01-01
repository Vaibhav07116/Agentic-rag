"""Answers may only state numbers that the evidence actually contains."""

from __future__ import annotations

from typing import Any

from app.core.devtools import FakeLLM
from app.core.orchestrator import AgenticOrchestrator
from app.db.memory_store import NullMemory
from tests.helpers import make_orchestrator


def sources(*markers: int) -> list[dict[str, Any]]:
    return [
        {
            "marker": marker,
            "source": "notes",
            "source_id": f"notes:{marker}",
            "uri": "",
            "title": "Notes",
        }
        for marker in markers
    ]


def verify(
    answer: str,
    evidence: str | list[str],
    *,
    markers: tuple[int, ...] = (1,),
) -> dict[str, Any]:
    texts = [evidence] if isinstance(evidence, str) else list(evidence)
    orchestrator = AgenticOrchestrator(
        llm=FakeLLM(), memory=NullMemory(), tool_registry={}
    )
    return orchestrator._verify(
        {
            "answer": answer,
            "sources": sources(*markers),
            "evidence": [{"content": text} for text in texts],
            "report": {},
        }
    )


def test_supported_number_is_accepted():
    result = verify("There are 1,200 units in stock [1].", "Stock: 1200 units.")

    assert result["unsupported_numbers"] == []
    assert "not found in the retrieved evidence" not in result["answer"]
    assert result["confidence"] > 0.4


def test_invented_number_is_flagged_and_caps_confidence():
    result = verify("There are 1,200 units in stock [1].", "Stock: 1100 units.")

    assert result["unsupported_numbers"] == ["1,200"]
    assert "not found in the retrieved evidence" in result["answer"]
    assert result["confidence"] == 0.4


def test_thousands_separators_are_normalised_in_both_directions():
    assert (
        verify("1200 units [1].", "There are 1,200 units.")["unsupported_numbers"]
        == []
    )
    assert (
        verify("1,200 units [1].", "There are 1200 units.")["unsupported_numbers"]
        == []
    )


def test_currency_and_percentages_are_normalised():
    assert (
        verify("The balance is $1,200.50 [1].", "Balance: 1200.5")[
            "unsupported_numbers"
        ]
        == []
    )
    assert (
        verify("Growth was 15% [1].", "Growth was 15 percent.")["unsupported_numbers"]
        == []
    )


def test_dates_times_and_citation_markers_are_not_numbers():
    result = verify(
        "The deadline is April 15, 2026 at 09:30 [2], not 2026-04-15, nor November 25th, 2026 [1].",
        "The deadline moved.",
        markers=(1, 2),
    )

    assert result["unsupported_numbers"] == []
    assert "not found in the retrieved evidence" not in result["answer"]


def test_numbers_in_evidence_title_are_accepted():
    orchestrator = AgenticOrchestrator(
        llm=FakeLLM(), memory=NullMemory(), tool_registry={}
    )
    result = orchestrator._verify(
        {
            "answer": "Budget is $4,500 [1].",
            "sources": sources(1),
            "evidence": [
                {
                    "content": "Approved for Q4.",
                    "metadata": {"title": "Re: Budget 4500", "author": "finance@example.com"},
                }
            ],
            "report": {},
        }
    )

    assert result["unsupported_numbers"] == []
    assert result["confidence"] > 0.4


def test_identifiers_are_not_mistaken_for_numbers():
    result = verify("SKU-1 shipped in Q4 [1].", "The item shipped.")

    assert result["unsupported_numbers"] == []


def test_refusal_is_not_given_a_numbers_note():
    from app.core.orchestrator import INSUFFICIENT_EVIDENCE

    result = verify(
        f"{INSUFFICIENT_EVIDENCE}\nThe evidence does not mention 1,200 units.",
        "Something unrelated.",
    )

    assert result["insufficient_evidence"] is True
    assert result["unsupported_numbers"] == []
    assert "not found in the retrieved evidence" not in result["answer"]


def test_done_event_carries_unsupported_numbers(tmp_path):
    orchestrator, _ = make_orchestrator(
        tmp_path,
        documents=[("There are 1100 units in stock.", {"source": "notes"})],
        answer="There are 1,200 units in stock [1].",
    )

    events = list(orchestrator.stream("How many units are in stock?"))
    done = events[-1]

    assert done["type"] == "done"
    assert done["result"]["unsupported_numbers"] == ["1,200"]
