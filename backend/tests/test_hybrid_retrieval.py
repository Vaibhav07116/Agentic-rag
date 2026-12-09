"""Reciprocal rank fusion keeps both retrieval signals in play."""

from __future__ import annotations

from app.db.vector_store import _rrf_fuse


def test_document_found_by_both_retrievers_wins():
    fused = _rrf_fuse(
        vector_ranked=["vector-1", "shared"],
        keyword_ranked=["shared", "keyword-1"],
        limit=3,
    )

    assert fused[0] == "shared"


def test_union_contains_documents_each_retriever_found_alone():
    fused = _rrf_fuse(
        vector_ranked=["vector-only"],
        keyword_ranked=["keyword-only"],
        limit=5,
    )

    assert set(fused) == {"vector-only", "keyword-only"}


def test_fusion_respects_the_limit_and_is_deterministic():
    first = _rrf_fuse(["a", "b", "c"], ["c", "b"], limit=2)
    second = _rrf_fuse(["a", "b", "c"], ["c", "b"], limit=2)

    assert len(first) == 2
    assert first == second


def test_empty_rankings_return_nothing():
    assert _rrf_fuse([], [], limit=5) == []
