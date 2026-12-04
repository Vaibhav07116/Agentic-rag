"""Evidence tracking: every retrieved fact becomes an addressable object.

Why this file exists: citations are only trustworthy if the cited thing
existed *before* the answer was written. So evidence is created at retrieval
time, given a stable id, and the generator is only allowed to cite ids that
are in the run's evidence set.

Fixes vs. the previous version:
  * No longer imports `rag` (which pulled in Chroma/embeddings just to use
    an unrelated Document class).
  * Recency is computed from the *source's* timestamp (`occurred_at`), not
    from `retrieved_at` — the old code compared "now" to "now", so the
    recency factor was always 1.0.
  * Duplicates are detected by content hash instead of an unused variable.
  * `resolve_conflicts` no longer pretends to resolve conflicts it cannot
    detect: it dedupes, and conflicts are reported separately and kept.
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

# Relevance/trust are both 0..1. Confidence is their product with recency.
_RECENCY_HALF_LIFE_DAYS = 45.0


def _parse_timestamp(value: Any) -> float | None:
    """Accept epoch seconds, ISO-8601 strings, or None. Returns epoch seconds."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        text = value.strip().replace("Z", "+00:00")
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed.timestamp()
    return None


@dataclass
class EvidenceItem:
    """One retrieved fact, with enough provenance to audit it later."""

    source_id: str
    content: str
    similarity_score: float
    retrieval_method: str = "vector_similarity"
    metadata: dict[str, Any] = field(default_factory=dict)
    retrieved_at: float = field(default_factory=time.time)

    # Derived in __post_init__
    evidence_hash: str = field(init=False)
    confidence: float = field(init=False)

    def __post_init__(self) -> None:
        if not isinstance(self.content, str):
            raise TypeError(f"Evidence content must be str, got {type(self.content).__name__}")
        if not 0.0 <= self.similarity_score <= 1.0:
            raise ValueError(f"similarity_score must be in 0..1, got {self.similarity_score}")

        self.evidence_hash = hashlib.sha256(
            f"{self.source_id}:{self.content}".encode()
        ).hexdigest()[:16]
        self.confidence = self._compute_confidence()

    def _compute_confidence(self) -> float:
        relevance = self.similarity_score
        trust = float(self.metadata.get("trust", 0.8))
        trust = max(0.0, min(1.0, trust))

        occurred = _parse_timestamp(self.metadata.get("occurred_at"))
        if occurred is None:
            recency = 1.0  # unknown age: do not punish the evidence
        else:
            age_days = max(0.0, (self.retrieved_at - occurred) / 86400.0)
            recency = 0.5 ** (age_days / _RECENCY_HALF_LIFE_DAYS)

        return round(relevance * trust * recency, 3)

    @property
    def id(self) -> str:
        """Stable id used for citation binding."""
        return f"ev_{self.evidence_hash}"

    @property
    def source(self) -> str:
        """Source family, e.g. 'gmail' from 'gmail:msg_123'."""
        return self.source_id.split(":", 1)[0]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "source_id": self.source_id,
            "source": self.source,
            "content": self.content,
            "similarity_score": self.similarity_score,
            "retrieval_method": self.retrieval_method,
            "metadata": self.metadata,
            "retrieved_at": self.retrieved_at,
            "evidence_hash": self.evidence_hash,
            "confidence": self.confidence,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EvidenceItem:
        item = cls(
            source_id=data["source_id"],
            content=data["content"],
            similarity_score=float(data["similarity_score"]),
            retrieval_method=data.get("retrieval_method", "unknown"),
            metadata=dict(data.get("metadata") or {}),
            retrieved_at=float(data.get("retrieved_at", time.time())),
        )
        # Preserve the stored confidence if it was computed under older rules.
        if "confidence" in data:
            item.confidence = float(data["confidence"])
        return item


class EvidenceManager:
    """Ordered, deduplicated collection of evidence for a single run."""

    def __init__(self) -> None:
        self._evidence: list[EvidenceItem] = []
        self._by_hash: dict[str, EvidenceItem] = {}

    def add_evidence(
        self,
        source_id: str,
        content: str,
        similarity_score: float,
        retrieval_method: str = "unknown",
        metadata: dict[str, Any] | None = None,
    ) -> EvidenceItem | None:
        """Add evidence; returns None if an identical item already exists."""
        item = EvidenceItem(
            source_id=source_id,
            content=content,
            similarity_score=similarity_score,
            retrieval_method=retrieval_method,
            metadata=metadata or {},
        )
        if item.evidence_hash in self._by_hash:
            return None
        self._by_hash[item.evidence_hash] = item
        self._evidence.append(item)
        return item

    # ── accessors ────────────────────────────────────────────────────

    def get_all_evidence(self) -> list[EvidenceItem]:
        return list(self._evidence)

    def get_evidence(self, source_id: str) -> EvidenceItem | None:
        return next((e for e in self._evidence if e.source_id == source_id), None)

    def get_by_id(self, evidence_id: str) -> EvidenceItem | None:
        return next((e for e in self._evidence if e.id == evidence_id), None)

    def get_high_confidence_evidence(self, threshold: float = 0.4) -> list[EvidenceItem]:
        return [e for e in self._evidence if e.confidence >= threshold]

    def get_sorted_by_confidence(self) -> list[EvidenceItem]:
        return sorted(self._evidence, key=lambda e: e.confidence, reverse=True)

    def __len__(self) -> int:
        return len(self._evidence)

    # ── citations ────────────────────────────────────────────────────

    def numbered(self, limit: int | None = None) -> list[tuple[int, EvidenceItem]]:
        """Evidence paired with the [n] marker the model must use.

        Numbering is assigned here, deterministically, so the prompt and the
        verification step agree on what [3] means.

        Ordering is round-robin across sources, but both the buckets and the
        items inside them are ordered by similarity to the question. The
        round-robin keeps every source visible early (a pure confidence sort
        lets recent Jira issues crowd Notion and Gmail out of a truncated
        prompt). Ordering by similarity keeps the most relevant document in the
        first slot: the eval caught a model refusing to answer while the
        correct document sat at position four behind unrelated emails.
        """
        items = sorted(self._evidence, key=lambda item: item.similarity_score, reverse=True)

        buckets: dict[str, list[EvidenceItem]] = {}
        for item in items:
            buckets.setdefault(item.source, []).append(item)

        # Strongest source first, so the single best item leads the prompt.
        order = sorted(
            buckets, key=lambda source: buckets[source][0].similarity_score, reverse=True
        )

        ordered: list[EvidenceItem] = []
        while any(buckets.values()):
            for source in order:
                if buckets[source]:
                    ordered.append(buckets[source].pop(0))

        if limit:
            ordered = ordered[:limit]

        return list(enumerate(ordered, start=1))

    def format_citation(self, evidence: EvidenceItem, style: str = "simple") -> str:
        if style == "detailed":
            occurred = evidence.metadata.get("occurred_at", "unknown")
            return (
                f"[{evidence.source_id}] ({evidence.retrieval_method}, "
                f"conf:{evidence.confidence:.2f}, when:{occurred})"
            )
        return f"[{evidence.source_id}] (conf:{evidence.confidence:.2f})"

    def format_full_citations(self, style: str = "simple") -> str:
        if not self._evidence:
            return "[No evidence collected]"
        return "\n".join(
            f"{i}. {self.format_citation(item, style)}"
            for i, item in enumerate(self.get_sorted_by_confidence(), start=1)
        )

    # ── dedupe / conflicts ───────────────────────────────────────────

    def resolve_conflicts(self) -> list[EvidenceItem]:
        """Return deduplicated evidence, best first.

        Deliberately does *not* drop contradictory items: deciding that two
        sources disagree requires reading them, which is the synthesizer's
        job. Silently picking one is how RAG systems produce confident lies.
        """
        return self.get_sorted_by_confidence()

    def find_conflicts(self) -> list[dict[str, Any]]:
        """Group evidence that shares a `claim_key` but carries different values.

        Sources opt in by setting metadata["claim_key"] (e.g. "alpha.deadline")
        and metadata["claim_value"]. Without that, we cannot detect conflicts
        reliably, so we report none rather than guess.
        """
        groups: dict[str, list[EvidenceItem]] = {}
        for item in self._evidence:
            key = item.metadata.get("claim_key")
            if key:
                groups.setdefault(str(key), []).append(item)

        conflicts = []
        for key, items in groups.items():
            values = {str(i.metadata.get("claim_value", i.content)) for i in items}
            if len(values) > 1:
                conflicts.append({"claim_key": key, "values": sorted(values), "evidence": items})
        return conflicts

    # ── reporting ────────────────────────────────────────────────────

    def generate_traceability_report(self) -> dict[str, Any]:
        by_source: dict[str, int] = {}
        by_method: dict[str, int] = {}
        for item in self._evidence:
            by_source[item.source] = by_source.get(item.source, 0) + 1
            by_method[item.retrieval_method] = by_method.get(item.retrieval_method, 0) + 1

        scores = [e.similarity_score for e in self._evidence]
        return {
            "total_evidence_items": len(self._evidence),
            "high_confidence_count": len(self.get_high_confidence_evidence()),
            "evidence_by_source": by_source,
            "evidence_by_method": by_method,
            "average_similarity": round(sum(scores) / len(scores), 3) if scores else 0.0,
            "conflicts": len(self.find_conflicts()),
            "generated_at": time.time(),
        }

    def to_dict(self) -> dict[str, Any]:
        return {"evidence": [e.to_dict() for e in self._evidence]}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EvidenceManager:
        manager = cls()
        for raw in data.get("evidence", []):
            item = EvidenceItem.from_dict(raw)
            manager._by_hash[item.evidence_hash] = item
            manager._evidence.append(item)
        return manager
