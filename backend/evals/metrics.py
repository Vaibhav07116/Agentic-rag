"""Scoring for the eval. Pure functions, no I/O, no model calls.

Nothing here asks a model to grade another model. Every number is derived from
what the pipeline actually returned: which documents were retrieved, whether a
citation marker resolved, and whether the answer carried the refusal sentinel.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

_MARKER_RE = re.compile(r"\[\d+\]")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
_NOTE_PREFIX = "_note:"


@dataclass
class CaseResult:
    id: str
    question: str
    expect_refusal: bool
    expected: list[str]
    retrieved: list[str]
    matched: bool
    reciprocal_rank: float
    insufficient: bool
    citations: int
    invalid_markers: list[str]
    coverage: float | None
    latency_s: float
    error: str | None = None
    answer: str = ""
    note: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        if self.error:
            return False
        if self.expect_refusal:
            return self.insufficient
        return self.matched and not self.insufficient and self.citations > 0


def matches(expected: list[str], retrieved: list[str], match: str = "all") -> bool:
    """Did retrieval surface the required document(s)?"""
    if not expected:
        return True
    found = [title for title in expected if title in retrieved]
    if match == "any":
        return bool(found)
    return len(found) == len(expected)


def reciprocal_rank(expected: list[str], retrieved: list[str]) -> float:
    """1/rank of the first expected title, or 0 when none were retrieved."""
    for rank, title in enumerate(retrieved, start=1):
        if title in expected:
            return 1.0 / rank
    return 0.0


def citation_coverage(answer: str) -> float | None:
    """Share of answer sentences that carry at least one citation marker.

    Short fragments and the verifier's own footnote are ignored. Returns None
    when there is nothing sentence-shaped to measure (e.g. a refusal).
    """
    sentences = []
    for paragraph in answer.splitlines():
        paragraph = paragraph.strip()
        if not paragraph or paragraph.lower().startswith(_NOTE_PREFIX):
            continue
        for sentence in _SENTENCE_SPLIT.split(paragraph):
            sentence = sentence.strip()
            if len(sentence) >= 25:
                sentences.append(sentence)
    if not sentences:
        return None
    cited = sum(1 for sentence in sentences if _MARKER_RE.search(sentence))
    return cited / len(sentences)


def percentile(values: list[float], fraction: float) -> float:
    """Nearest-rank percentile. Good enough for a handful of timings."""
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, math.ceil(fraction * len(ordered)) - 1)
    return ordered[index]


def summarize(results: list[CaseResult], mode: str) -> dict:
    answerable = [r for r in results if not r.expect_refusal]
    refusals = [r for r in results if r.expect_refusal]
    answered = [r for r in answerable if r.citations and not r.insufficient]
    latencies = [r.latency_s for r in results if not r.error]
    coverages = [r.coverage for r in answered if r.coverage is not None]

    def mean(values: list[float]) -> float:
        return sum(values) / len(values) if values else 0.0

    passed = [r for r in results if r.passed]
    return {
        "mode": mode,
        "cases": len(results),
        "answerable": len(answerable),
        "unanswerable": len(refusals),
        "passed": len(passed),
        "pass_rate": mean([1.0 if r.passed else 0.0 for r in results]),
        "recall_at_k": mean([1.0 if r.matched else 0.0 for r in answerable]),
        "mrr": mean([r.reciprocal_rank for r in answerable]),
        "answered_rate": mean([1.0 if r.citations and not r.insufficient else 0.0 for r in answerable]),
        "refusal_accuracy": mean([1.0 if r.insufficient else 0.0 for r in refusals]),
        "invalid_markers": sum(len(r.invalid_markers) for r in results),
        "citation_coverage": mean(coverages) if coverages else None,
        "latency_p50_s": round(percentile(latencies, 0.50), 2),
        "latency_p95_s": round(percentile(latencies, 0.95), 2),
        "errors": sum(1 for r in results if r.error),
    }
