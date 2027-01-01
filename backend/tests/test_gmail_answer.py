"""Exact Gmail facts are bound directly to the evidence that returned them."""

from app.core.orchestrator import AgenticOrchestrator


def _state(query: str, content: str, *, kind: str, title: str = "", author: str = ""):
    evidence_id = "ev_gmail_fixture"
    return {
        "query": query,
        "selected_tools": ["gmail"],
        "evidence": [
            {
                "id": evidence_id,
                "source": "gmail",
                "content": content,
                "metadata": {
                    "kind": kind,
                    "title": title,
                    "author": author,
                    "occurred_at": "2026-12-25T18:00:00+00:00",
                },
            }
        ],
        "sources": [{"evidence_id": evidence_id, "marker": 1}],
    }


def test_latest_email_answer_uses_subject_and_sender_from_one_source():
    answer = AgenticOrchestrator._direct_gmail_answer(
        _state(
            "Find my latest email and tell me its subject and sender.",
            "Email body text.",
            kind="email",
            title="Deployment window confirmed",
            author="Asha Rao <asha@example.com>",
        )
    )

    assert answer == (
        'Your latest email is from Asha Rao <asha@example.com> with the subject '
        '"Deployment window confirmed". [1]'
    )


def test_exact_count_answer_uses_gmail_count_result():
    answer = AgenticOrchestrator._direct_gmail_answer(
        _state(
            "How many emails did I receive on 2026-12-25?",
            "Exactly 0 Gmail messages were received (excluding sent mail) on 2026-12-25 in timezone Asia/Kolkata. Spam, trash, and drafts are excluded.",
            kind="message_count",
        )
    )

    assert answer.startswith("Exactly 0 Gmail messages were received")
    assert answer.endswith("[1]")


def test_exact_count_without_live_count_evidence_refuses_to_guess():
    state = _state("How many emails did I receive yesterday?", "irrelevant", kind="email")

    answer = AgenticOrchestrator._direct_gmail_answer(state)

    assert answer.startswith("INSUFFICIENT_EVIDENCE")
    assert "exact count" in answer


def test_latest_email_summary_and_plural_queries_are_not_short_circuited():
    for query in (
        "Summarize my latest email",
        "What does my latest email say about deployment?",
        "What are my 3 most recent emails?",
    ):
        assert (
            AgenticOrchestrator._direct_gmail_answer(
                _state(
                    query,
                    "Deployment shifted to Friday.",
                    kind="email",
                    title="Deployment",
                    author="lead@example.com",
                )
            )
            is None
        )


def test_failed_gmail_count_surfaces_tool_error_reason():
    state = _state("How many emails did I receive?", "irrelevant", kind="email")
    state["tool_results"] = {
        "gmail": {
            "status": "error",
            "items": [],
            "error": "For an exact Gmail count, include one calendar date, such as 25 November or 2026-11-25.",
        }
    }

    answer = AgenticOrchestrator._direct_gmail_answer(state)
    assert answer.startswith("INSUFFICIENT_EVIDENCE")
    assert "include one calendar date" in answer
