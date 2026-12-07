"""Chunk ids must be unique per owner, not per text alone."""

from __future__ import annotations

from app.db.vector_store import _chunk_id


def test_identical_text_gets_one_id_per_owner():
    text = "Freeze the release branch on Friday."
    assert _chunk_id(text, "upload", "user-a") != _chunk_id(text, "upload", "user-b")


def test_shared_and_private_namespaces_differ():
    text = "Northwind Labs quarterly objectives."
    assert _chunk_id(text, "notes", "shared") != _chunk_id(text, "notes", "user-a")


def test_id_is_stable_for_the_same_owner():
    first = _chunk_id("same text", "upload", "user-a")
    second = _chunk_id("same text", "upload", "user-a")
    assert first == second
    assert len(first) == 32


def test_source_and_content_both_matter():
    base = _chunk_id("alpha", "upload", "user-a")
    assert base != _chunk_id("alpha", "notes", "user-a")
    assert base != _chunk_id("beta", "upload", "user-a")
