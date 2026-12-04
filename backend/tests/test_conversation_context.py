"""Follow-up questions must retrieve the subject of the earlier turn.

A follow-up such as "tell me the number" contains no program name, so embedding
it alone matches every program. These tests pin the fix: the earlier user
questions are prepended to the retrieval query (not the answer query).
"""

from __future__ import annotations

from app.core.orchestrator import _recent_user_questions

from .helpers import make_orchestrator

BCE_TEXT = (
    "Program 24BCE. The 4-credit courses are CSE3003 Operating Systems, "
    "CSE3004 Algorithms and CSE3005 Software Engineering."
)
BAI_TEXT = (
    "Program 24BAI. The 4-credit courses are AIML2001 Foundations of AI "
    "and AIML2002 Deep Learning."
)


def test_recent_user_questions_ignores_assistant_turns():
    context = (
        "Recent conversation:\n"
        "User: Which courses does 24BCE have?\n"
        "Assistant: CSE3003 and CSE3004 [1].\n"
        "User: How many are worth 4 credits?\n"
    )
    assert _recent_user_questions(context) == (
        "Which courses does 24BCE have?\nHow many are worth 4 credits?"
    )


def test_recent_user_questions_keeps_the_most_recent():
    context = "User: one\nUser: two\nUser: three\nUser: four\n"
    assert _recent_user_questions(context) == "two\nthree\nfour"


def test_recent_user_questions_caps_a_pasted_essay():
    context = "User: " + ("x" * 5000) + "\n"
    assert len(_recent_user_questions(context)) == 300


def test_follow_up_searches_with_the_earlier_question(tmp_path):
    orchestrator, _ = make_orchestrator(
        tmp_path,
        documents=[
            (BCE_TEXT, {"source": "upload", "title": "24BCE programme"}),
            (BAI_TEXT, {"source": "upload", "title": "24BAI programme"}),
        ],
    )
    orchestrator.memory.add_message(
        "user", "If a student belongs to program 24BCE, which courses are worth 4 credits?"
    )
    orchestrator.memory.add_message(
        "assistant", "CSE3003, CSE3004 and CSE3005 are worth 4 credits [1]."
    )

    # Capture the exact string handed to the vector store. Asserting on the
    # ranking instead would depend on the embedder; the query is the contract.
    store = orchestrator.rag_pipeline.vector_store
    seen: dict[str, str] = {}
    original = store.similarity_search

    def spy(query: str, k: int):
        seen["query"] = query
        return original(query, k)

    store.similarity_search = spy  # type: ignore[method-assign]

    state = orchestrator.prepare(
        "do not tell me the names, tell me the number of courses worth 4 credits"
    )

    assert "24BCE" in seen["query"], "retrieval must see the earlier subject"
    assert "do not tell me the names" in seen["query"], "the follow-up must still be searched"
    assert state["query"].startswith("do not tell me"), "the answer prompt keeps the raw question"
    assert state["search_query"] != state["query"]
