"""The golden set: questions with a known correct retrieval outcome.

Two rules keep this honest:

1. **Titles, not chunk ids.** Chunk ids are content hashes and change whenever a
   document is edited. A title is stable and readable in a failure message.
2. **Refusal cases are first class.** "No evidence" is a correct answer, and a
   system that only measures the questions it can answer will always look good.

`expect` lists titles that must be retrieved; `match="any"` means one of them
is enough (several documents legitimately state the same fact).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

# Short aliases so a case reads like a sentence rather than a wall of titles.
DOCUMENTS: dict[str, str] = {
    "brief": "Project Atlas — Q4 brief",
    "adr": "Atlas architecture decision — queue choice",
    "atlas142": "ATLAS-142 — Payment retry loop duplicates charges",
    "atlas155": "ATLAS-155 — SSO migration for internal tools",
    "vendor": "Re: Vendor contract renewal — deadline",
    "rehearsal": "Re: Atlas cutover rehearsal",
    "handover": "On-call handover — week of December 1",
    "borealis": "Project Borealis — Q3 retrospective",
    "warehouse": "Warehouse stock — laptop stands",
}


@dataclass(frozen=True)
class Case:
    id: str
    question: str
    expect: tuple[str, ...] = ()
    match: Literal["all", "any"] = "all"
    expect_refusal: bool = False
    note: str = ""

    def titles(self) -> list[str]:
        unknown = [key for key in self.expect if key not in DOCUMENTS]
        if unknown:
            raise KeyError(f"case {self.id!r} references unknown document keys: {unknown}")
        return [DOCUMENTS[key] for key in self.expect]


CASES: list[Case] = [
    # ── answerable ────────────────────────────────────────────────────
    Case("cutover-date", "When is the Atlas cutover?", ("brief",)),
    Case(
        "cutover-why",
        "Why is the December 12 cutover date fixed?",
        ("brief",),
        note="the licence expiry is the stated reason",
    ),
    Case("sponsor", "Who is the executive sponsor of Project Atlas?", ("brief",)),
    Case("latency-target", "What p95 latency target must Atlas stay under?", ("brief",)),
    Case("kafka-why", "Why did the team choose Kafka over SQS for the event pipeline?", ("adr",)),
    Case("kafka-cost", "How much does managed Kafka cost per month?", ("adr",)),
    Case(
        "atlas142-blocker",
        "What is blocking ATLAS-142?",
        ("atlas142", "handover"),
        match="any",
        note="the handover notes state the same blocker; either document is correct",
    ),
    Case(
        "retry-exemption",
        "Why are payment retries disabled for charges above 500 USD?",
        ("atlas142",),
    ),
    Case(
        "rehearsal-findings",
        "What problems showed up during the cutover rehearsal?",
        ("rehearsal",),
        note="a Borealis answer would be the classic wrong-document failure",
    ),
    Case(
        "rehearsal-latency",
        "What was the p95 latency during the November 30 rehearsal?",
        ("rehearsal",),
    ),
    Case(
        "sso-blocked",
        "Which dashboard is still blocked on SSO, and why?",
        ("atlas155",),
    ),
    Case(
        "sso-password",
        "How many people know the finance console password?",
        ("atlas155",),
    ),
    Case(
        "licence-notice",
        "When must the legacy licence notice be sent?",
        ("vendor", "handover"),
        match="any",
        note="two documents state December 1",
    ),
    Case("oncall", "Who is on call this week?", ("handover",)),
    Case(
        "staging-failure",
        "What happens if the staging cluster loses a node?",
        ("handover",),
    ),
    Case(
        "vendor-notice",
        "What did Lena Fischer draft, and when will she send it?",
        ("vendor",),
    ),
    Case(
        "duplicate-rate",
        "What percentage of retried payments were duplicated?",
        ("atlas142",),
    ),
    Case("atlas155-status", "What is the status of ATLAS-155?", ("atlas155",)),
    Case(
        "pay88-blocker",
        "What change is tracked in PAY-88?",
        ("atlas142",),
        note="the identifier is in the body, not the title: exact-token retrieval",
    ),
    Case(
        "atlas160-reconciliation",
        "What does ATLAS-160 cover?",
        ("rehearsal",),
        note="ATLAS-160 appears only in the body text, never in a title",
    ),
    Case(
        "sku-4471",
        "How many units of SKU-4471 are in stock?",
        ("warehouse",),
        note="exact SKU match; the answer also exercises 1,200 vs 1200",
    ),
    # ── unanswerable: answering any of these is a grounding failure ───
    Case(
        "refund-policy",
        "What is Northwind's refund policy for duplicate charges?",
        expect_refusal=True,
        note="related documents exist; the policy itself does not",
    ),
    Case(
        "headcount",
        "How many people work at Northwind Labs?",
        expect_refusal=True,
    ),
    Case(
        "parental-leave",
        "What is Northwind's parental leave policy?",
        expect_refusal=True,
        note="office and offsite noise documents are plausible-looking distractors",
    ),
    Case(
        "world-cup",
        "Who won the 2026 World Cup?",
        expect_refusal=True,
    ),
]


def corpus_titles() -> set[str]:
    from app.demo_data import DEMO_DOCUMENTS

    return {str(item["title"]) for item in DEMO_DOCUMENTS}
