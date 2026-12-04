"""Seed the shared demo workspace.

    python backend/scripts/seed_demo.py            # add/update the demo documents
    python backend/scripts/seed_demo.py --reset    # delete existing demo rows first

Demo rows have `user_id IS NULL`, which `PgVectorStore._scope` treats as visible
to every visitor. They are fictional: a made-up company ("Northwind Labs") and
a made-up project ("Atlas"), so a recruiter can ask real questions without
connecting an account.

Ids are content-addressed, so running this twice updates instead of duplicating.
"""

from __future__ import annotations

import argparse
import sys

from app.core.llm import get_llm
from app.core.rag import Document
from app.db.vector_store import PgVectorStore

DEMO_DOCUMENTS: list[dict] = [
    {
        "source": "notion",
        "title": "Project Atlas — Q4 brief",
        "uri": "https://notion.so/northwind/atlas-q4-brief",
        "occurred_at": "2026-10-02T09:00:00Z",
        "content": (
            "Project Atlas is Northwind Labs' migration of the checkout platform to a "
            "queue-based architecture. Executive sponsor: Priya Raman (VP Engineering). "
            "Delivery lead: Marcus Bell. The Q4 objective is to move 100% of checkout "
            "traffic to the new event pipeline while keeping p95 latency under 400 ms.\n\n"
            "Milestones: design freeze on October 15, shadow traffic at 10% by November 1, "
            "full cutover on December 12. The December 12 date is fixed because the legacy "
            "licence expires on December 31 and renewing it costs 240,000 USD per year.\n\n"
            "Out of scope for Q4: the mobile SDK rewrite and the fraud-scoring model "
            "replacement. Both are scheduled for Q1 2027."
        ),
    },
    {
        "source": "notion",
        "title": "Atlas architecture decision — queue choice",
        "uri": "https://notion.so/northwind/adr-014-queue",
        "occurred_at": "2026-09-18T14:30:00Z",
        "content": (
            "ADR-014: we selected Apache Kafka over AWS SQS for the Atlas event pipeline. "
            "Rationale: replay capability is required for the reconciliation job, and SQS "
            "does not retain messages after acknowledgement. Managed Kafka (Confluent Cloud) "
            "costs approximately 1,800 USD per month at projected volume, against 900 USD "
            "for SQS. The team accepted the premium for replay and ordering guarantees.\n\n"
            "Trade-off recorded: operating Kafka requires on-call coverage. Marcus Bell "
            "owns the runbook. The decision was reviewed by Priya Raman and approved on "
            "September 18, 2026."
        ),
    },
    {
        "source": "jira",
        "title": "ATLAS-142 — Payment retry loop duplicates charges",
        "uri": "https://northwind.atlassian.net/browse/ATLAS-142",
        "occurred_at": "2026-11-21T16:05:00Z",
        "content": (
            "Bug: when the payment gateway times out, the retry worker re-submits the "
            "charge without the idempotency key, producing duplicate charges for roughly "
            "0.3% of retried payments. Reported by support on November 19 after three "
            "customer complaints.\n\n"
            "Status: In Progress. Priority: Highest. Assignee: Dana Whitfield. "
            "Root cause identified on November 21: the retry worker builds a new request "
            "payload instead of reusing the original one, so the idempotency key is lost.\n\n"
            "Blocked on: the payments team must expose the original request id in the "
            "gateway callback. That change is tracked in PAY-88 and is expected on "
            "December 5. Until then, retries are disabled for charges above 500 USD."
        ),
    },
    {
        "source": "jira",
        "title": "ATLAS-155 — SSO migration for internal tools",
        "uri": "https://northwind.atlassian.net/browse/ATLAS-155",
        "occurred_at": "2026-11-28T11:20:00Z",
        "content": (
            "Move internal dashboards from shared passwords to SSO via Okta. Status: In "
            "Review. Assignee: Sofia Marchetti. Priority: High.\n\n"
            "Two dashboards remain: the finance reconciliation console and the on-call "
            "rota. The finance console is blocked because the vendor does not support "
            "SAML and requires a custom OIDC integration, estimated at three days of work. "
            "The on-call rota is complete and waiting for a security review.\n\n"
            "Risk: the shared password for the finance console is known to at least "
            "twelve people. Security asked for a mitigation by December 10."
        ),
    },
    {
        "source": "gmail",
        "title": "Re: Vendor contract renewal — deadline",
        "uri": "https://mail.google.com/mail/u/0/#inbox/vendor-renewal",
        "occurred_at": "2026-11-25T08:12:00Z",
        "content": (
            "From: Lena Fischer (Procurement)\n"
            "To: Priya Raman, Marcus Bell\n"
            "Subject: Re: Vendor contract renewal — deadline\n\n"
            "The legacy checkout licence auto-renews on December 31 unless we give 30 "
            "days' written notice. That means notice must be sent by December 1.\n\n"
            "Legal confirmed that a notice email is sufficient; no signature is required. "
            "I have drafted the notice and will send it on December 1 once Marcus confirms "
            "that the Atlas cutover is still on track for December 12. If the cutover slips, "
            "we should renew for one quarter at 60,000 USD rather than let the licence lapse."
        ),
    },
    {
        "source": "gmail",
        "title": "Re: Atlas cutover rehearsal",
        "uri": "https://mail.google.com/mail/u/0/#inbox/cutover-rehearsal",
        "occurred_at": "2026-12-01T17:40:00Z",
        "content": (
            "From: Marcus Bell\n"
            "To: Atlas delivery team\n"
            "Subject: Re: Atlas cutover rehearsal\n\n"
            "The rehearsal on November 30 moved 10% of shadow traffic through the new "
            "pipeline for four hours. p95 latency was 310 ms, inside the 400 ms target. "
            "Two issues surfaced: the dead-letter queue filled with 1,200 malformed events "
            "from the legacy adapter, and the reconciliation job ran 40 minutes late.\n\n"
            "Decision: the December 12 cutover stands. Dana is fixing the adapter this "
            "week. The reconciliation delay is accepted for the first week and will be "
            "addressed in ATLAS-160."
        ),
    },
    {
        "source": "notes",
        "title": "On-call handover — week of December 1",
        "uri": "",
        "occurred_at": "2026-12-01T09:00:00Z",
        "content": (
            "On-call: Sofia Marchetti (primary), Dana Whitfield (secondary).\n\n"
            "Open risks: (1) ATLAS-142 duplicate charges — retries disabled above 500 USD "
            "until PAY-88 lands on December 5. (2) The finance console still uses a shared "
            "password; security wants a mitigation by December 10. (3) The staging cluster "
            "has no failover; a node loss takes the environment down for about 30 minutes. "
            "Hardware for a second node was ordered on November 27 with a two-week lead time.\n\n"
            "Reminder: the legacy licence notice must be sent by December 1 or it renews "
            "automatically for a full year."
        ),
    },
]


def main() -> int:
    parser = argparse.ArgumentParser(description="Seed the shared demo workspace.")
    parser.add_argument("--reset", action="store_true", help="delete existing demo rows first")
    args = parser.parse_args()

    llm = get_llm()
    store = PgVectorStore(llm.embed, user_id=None, include_demo=True)

    if args.reset:
        store.reset()
        print("deleted existing demo chunks")

    before = store.count()
    documents = [
        Document(
            content=item["content"],
            metadata={
                "source": item["source"],
                "title": item["title"],
                "uri": item["uri"],
                "occurred_at": item["occurred_at"],
            },
        )
        for item in DEMO_DOCUMENTS
    ]
    ids = store.add_documents(documents)

    print(f"embedding model : {llm.embedding_model} ({llm.embedding_status})")
    print(f"documents       : {len(documents)}")
    print(f"chunks written  : {len(ids)}")
    print(f"demo chunks     : {before} -> {store.count()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
