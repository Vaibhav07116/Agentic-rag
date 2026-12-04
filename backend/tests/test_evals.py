"""Tests for the eval harness itself.

The harness decides whether the system is trustworthy, so its arithmetic and
its case set deserve the same scrutiny as the pipeline. These tests are pure
and offline; the live run is `python -m evals`.
"""

from __future__ import annotations

from evals.golden import CASES, DOCUMENTS, corpus_titles
from evals.metrics import (
    CaseResult,
    citation_coverage,
    matches,
    percentile,
    reciprocal_rank,
    summarize,
)

# ── golden set ───────────────────────────────────────────────────────

def test_case_ids_are_unique():
    ids = [case.id for case in CASES]
    assert len(ids) == len(set(ids))


def test_every_expected_document_exists_in_the_corpus():
    """A renamed document must break the eval loudly, not silently lower recall."""
    available = corpus_titles()
    missing = {title for title in DOCUMENTS.values() if title not in available}
    assert missing == set(), f"golden set references documents that do not exist: {missing}"


def test_refusals_are_measured_not_just_answers():
    refusals = [case for case in CASES if case.expect_refusal]
    assert len(refusals) >= 3, "refusal behaviour is part of the product"


def test_answerable_cases_expect_a_document():
    for case in CASES:
        if not case.expect_refusal:
            assert case.expect, f"{case.id} has no expected document"


# ── retrieval scoring ────────────────────────────────────────────────

def test_matches_all_and_any():
    expected = ["A", "B"]
    assert matches(expected, ["B", "A"], "all")
    assert not matches(expected, ["B", "C"], "all")
    assert matches(expected, ["B", "C"], "any")
    assert not matches(expected, ["C", "D"], "any")


def test_reciprocal_rank_uses_the_first_expected_hit():
    assert reciprocal_rank(["A"], ["C", "A"]) == 0.5
    assert reciprocal_rank(["A", "B"], ["B", "A"]) == 1.0
    assert reciprocal_rank(["A"], ["C", "D"]) == 0.0


# ── citation scoring ─────────────────────────────────────────────────

def test_citation_coverage_counts_sentences_not_paragraphs():
    answer = (
        "The cutover is December 12 [1]. The licence expires on December 31 [2]. "
        "No marker here at all, which is a problem."
    )
    assert citation_coverage(answer) == 2 / 3


def test_citation_coverage_ignores_the_verifier_footnote():
    answer = (
        "A supported sentence with a marker [1].\n\n"
        "_Note: some claims referenced sources that could not be verified._"
    )
    assert citation_coverage(answer) == 1.0


def test_citation_coverage_returns_none_without_sentences():
    assert citation_coverage("INSUFFICIENT_EVIDENCE") is None


def test_percentile_is_nearest_rank():
    values = [3.0, 1.0, 2.0, 4.0]
    assert percentile(values, 0.5) == 2.0
    assert percentile(values, 0.95) == 4.0
    assert percentile([], 0.5) == 0.0


# ── aggregation ──────────────────────────────────────────────────────

def _case(**overrides) -> CaseResult:
    base = {
        "id": "x",
        "question": "q",
        "expect_refusal": False,
        "expected": ["A"],
        "retrieved": ["A"],
        "matched": True,
        "reciprocal_rank": 1.0,
        "insufficient": False,
        "citations": 2,
        "invalid_markers": [],
        "coverage": 1.0,
        "latency_s": 1.0,
    }
    base.update(overrides)
    return CaseResult(**base)


def test_summary_separates_answerable_from_refusal_cases():
    results = [
        _case(),
        _case(id="miss", expected=["B"], retrieved=["A"], matched=False, reciprocal_rank=0.0),
        _case(id="r", expect_refusal=True, insufficient=True, citations=0, coverage=None),
    ]
    summary = summarize(results, "test")

    assert summary["answerable"] == 2
    assert summary["unanswerable"] == 1
    assert summary["recall_at_k"] == 0.5
    assert summary["mrr"] == 0.5
    assert summary["refusal_accuracy"] == 1.0
    assert summary["passed"] == 2  # the miss fails; pass is not a function of index


def test_a_refusal_on_an_answerable_question_fails():
    result = _case(insufficient=True, citations=0, coverage=None)
    assert result.passed is False


def test_an_answer_on_a_refusal_question_fails():
    result = _case(expect_refusal=True, insufficient=False, citations=3)
    assert result.passed is False


def test_invented_markers_are_surfaced_globally():
    results = [_case(invalid_markers=["[99]"]), _case(id="y", invalid_markers=["[42]"])]
    assert summarize(results, "test")["invalid_markers"] == 2
