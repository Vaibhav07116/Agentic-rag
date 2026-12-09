"""The fictional demo workspace, in one place.

`scripts/seed_demo.py` writes this to Postgres; the eval harness indexes it in
memory for offline runs. Titles are the stable identifiers the golden set uses:
chunk ids are content hashes, so they change whenever the text is edited, but
a title is a contract that a person can read in a failure message.
"""

from __future__ import annotations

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

    # ── Distractors ───────────────────────────────────────────────────
    # Nearby vocabulary, different answers. Without these, recall@5 over a
    # 7-document corpus is close to a coin flip and the eval would flatter
    # retrieval that does no real discrimination.
    {
        "source": "notion",
        "title": "Project Borealis — Q3 retrospective",
        "uri": "https://notion.so/northwind/borealis-q3-retro",
        "occurred_at": "2026-10-08T10:00:00Z",
        "content": (
            "Project Borealis migrated the analytics warehouse to a new cluster. "
            "The Borealis cutover happened on March 3 after two postponements. "
            "p95 query latency improved from 2.1 s to 900 ms, against a 1.2 s target. "
            "The team used a managed Kafka connector for the ingestion feed and "
            "accepted the vendor's premium because replay was required. "
            "Retro action: document the runbook before the next migration."
        ),
    },
    {
        "source": "jira",
        "title": "ATLAS-171 — Mobile SDK rewrite spike",
        "uri": "https://northwind.atlassian.net/browse/ATLAS-171",
        "occurred_at": "2026-11-12T13:40:00Z",
        "content": (
            "Spike: evaluate whether the mobile checkout SDK can be rewritten in Q1 "
            "2027. Status: Backlog. Assignee: unassigned. Priority: Low. "
            "The mobile SDK rewrite is explicitly out of scope for the Q4 Atlas "
            "cutover and no work has started. Estimated effort: six weeks for two "
            "engineers once the fraud-scoring replacement lands."
        ),
    },
    {
        "source": "gmail",
        "title": "Re: Q1 planning offsite",
        "uri": "https://mail.google.com/mail/u/0/#inbox/q1-offsite",
        "occurred_at": "2026-11-27T15:05:00Z",
        "content": (
            "From: People Operations\n"
            "To: All managers\n"
            "Subject: Re: Q1 planning offsite\n\n"
            "The offsite is provisionally booked for the second week of January in "
            "Lisbon. Budget approval is still pending; please hold travel bookings "
            "until Finance confirms. Agenda proposals are due on December 8."
        ),
    },
    {
        "source": "notes",
        "title": "Office move — seating plan",
        "uri": "",
        "occurred_at": "2026-11-15T09:30:00Z",
        "content": (
            "The third floor is being reconfigured in December. Engineering moves to "
            "the north side, support to the south side. Desk booking will be handled "
            "through the facilities portal from January 5. Monitors are not included "
            "in the move; raise a ticket with facilities if you need one."
        ),
    },
    {
        "source": "notion",
        "title": "Vendor security review — Snowflake renewal",
        "uri": "https://notion.so/northwind/vendor-snowflake-review",
        "occurred_at": "2026-11-06T11:15:00Z",
        "content": (
            "Annual security review for the Snowflake data warehouse contract. "
            "The vendor completed the questionnaire; two findings remain open "
            "(key rotation policy and audit log retention). Renewal is not urgent: "
            "the contract runs to August 2027 and there is no auto-renewal clause."
        ),
    },
    {
        "source": "notion",
        "title": "Warehouse stock — laptop stands",
        "uri": "https://notion.so/northwind/warehouse-laptop-stands",
        "occurred_at": "2026-11-30T08:00:00Z",
        "content": (
            "Inventory snapshot for the accessories warehouse.\n\n"
            "SKU-4471 (adjustable laptop stand) has 1,200 units on hand and 150 "
            "reserved for the January office move. The reorder point is 300 units "
            "and the supplier lead time is three weeks. SKU-4472 (monitor arm) has "
            "84 units, below its reorder point of 100, so a purchase order is open."
        ),
    },
    {
        "source": "notes",
        "title": "Security review — on-call rota SSO",
        "uri": "",
        "occurred_at": "2026-11-29T16:20:00Z",
        "content": (
            "Security reviewed the on-call rota's move to SSO on November 29 and "
            "approved it with no findings. The rota no longer uses a shared password. "
            "The finance reconciliation console was out of scope for this review and "
            "is tracked separately."
        ),
    },
]
