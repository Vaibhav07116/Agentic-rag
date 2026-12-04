"""Agentic orchestrator: a LangGraph state machine.

    decompose → select_tools → execute_tools → collect_evidence
              → build_context → generate_answer → verify → finalize

Design rules:
  * Control flow is explicit (a graph), not an open-ended agent loop. Every
    step is inspectable and every step can fail without killing the run.
  * The LLM does *thinking* (decompose, write). It does not decide graph
    topology, and it cannot invent evidence.
  * Tools run in parallel; one failing source degrades the answer instead of
    aborting it.
  * Citations are verified against the evidence set by code, not by the model.

Fixes vs. the first version:
  * `settings` was used but never imported.
  * The graph was returned uncompiled, so `.invoke()` did not exist.
  * `StateGraph(dict)` had no state schema.
  * `_direct_answer` fell back to ungrounded "general knowledge" answers with
    a fabricated source — removed. An answer without evidence now says so.
  * `_extract_citations` appended every source as a citation whether or not
    the answer used it — replaced with strict marker validation.
  * Short-term and long-term memory were computed but never placed in the
    prompt — now they are.
  * Success messages were appended to `error_messages` — logs and errors are
    now separate channels.
"""

from __future__ import annotations

import logging
import operator
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph

from app.core.config import settings
from app.core.evidence import EvidenceManager
from app.core.llm import LLMClient, LLMError, get_llm
from app.core.memory import MemoryManager
from app.core.rag import RAGPipeline

log = logging.getLogger(__name__)


# ── State ────────────────────────────────────────────────────────────

class AgentState(TypedDict, total=False):
    """Graph state. `logs`/`errors` accumulate; everything else is replaced."""

    query: str
    subtasks: list[str]
    selected_tools: list[str]
    tool_results: dict[str, dict[str, Any]]
    document_hits: list[dict[str, Any]]
    evidence: list[dict[str, Any]]
    context: str
    sources: list[dict[str, Any]]
    memory_context: str
    answer: str
    citations: list[dict[str, Any]]
    invalid_citations: list[str]
    confidence: float
    report: dict[str, Any]
    logs: Annotated[list[str], operator.add]
    errors: Annotated[list[str], operator.add]


# ── Source connectors (mock for now; real MCP adapters slot in here) ──

def _mock_gmail(query: str, subtasks: list[str]) -> dict[str, Any]:
    topic = subtasks[0] if subtasks else query
    return {
        "source": "gmail",
        "items": [
            {
                "id": f"gmail:msg_{i}",
                "title": f"Re: {topic[:60]}",
                "content": (
                    f"Email thread about {topic}. Decision: scope confirmed for Q4. "
                    f"Action item {i + 1} assigned to the platform team."
                ),
                "author": "pm@example.com",
                "occurred_at": f"2026-10-{10 + i:02d}T09:00:00Z",
                "uri": f"https://mail.google.com/mail/u/0/#inbox/msg_{i}",
                "kind": "thread",
                "trust": 0.8,
            }
            for i in range(3)
        ],
    }


def _mock_notion(query: str, subtasks: list[str]) -> dict[str, Any]:
    topic = subtasks[0] if subtasks else query
    return {
        "source": "notion",
        "items": [
            {
                "id": f"notion:page_{i}",
                "title": f"{topic[:60]} — project brief",
                "content": (
                    f"Documented goals and milestones for {topic}. "
                    f"Phase {i + 1} targets the current quarter."
                ),
                "author": "docs@example.com",
                "occurred_at": f"2026-09-{15 + i:02d}T12:00:00Z",
                "uri": f"https://notion.so/page_{i}",
                "kind": "page",
                "trust": 0.85,
            }
            for i in range(2)
        ],
    }


def _mock_jira(query: str, subtasks: list[str]) -> dict[str, Any]:
    topic = subtasks[0] if subtasks else query
    statuses = ["In Progress", "Blocked", "Done"]
    return {
        "source": "jira",
        "items": [
            {
                "id": f"jira:PROJ-{100 + i}",
                "title": f"PROJ-{100 + i}: {topic[:50]}",
                "content": (
                    f"Issue {100 + i} — status {statuses[i]}, priority "
                    f"{'High' if i == 0 else 'Medium'}, assignee team-{i}."
                ),
                "author": "jira@example.com",
                "occurred_at": f"2026-11-{5 + i:02d}T08:00:00Z",
                "uri": f"https://example.atlassian.net/browse/PROJ-{100 + i}",
                "kind": "issue",
                "trust": 0.9,
                "claim_key": "project.status",
                "claim_value": statuses[i],
            }
            for i in range(3)
        ],
    }


# A registry keeps tool selection and execution in sync: adding a source means
# adding one entry here, not editing three if/elif chains.
TOOL_REGISTRY: dict[str, Any] = {
    "gmail": _mock_gmail,
    "notion": _mock_notion,
    "jira": _mock_jira,
}


# ── Orchestrator ─────────────────────────────────────────────────────

class AgenticOrchestrator:
    def __init__(
        self,
        llm: LLMClient | None = None,
        memory: MemoryManager | None = None,
        rag_pipeline: RAGPipeline | None = None,
    ):
        self.llm = llm or get_llm()
        self.memory = memory or MemoryManager()
        self._rag_pipeline = rag_pipeline
        self.graph = self._build_graph()

    @property
    def rag_pipeline(self) -> RAGPipeline:
        """Lazily built: importing the orchestrator must not need an API key."""
        if self._rag_pipeline is None:
            self._rag_pipeline = RAGPipeline(embed_fn=self.llm.embed)
        return self._rag_pipeline

    # ── graph ────────────────────────────────────────────────────────

    def _build_graph(self):
        graph = StateGraph(AgentState)

        graph.add_node("decompose", self._decompose)
        graph.add_node("select_tools", self._select_tools)
        graph.add_node("execute_tools", self._execute_tools)
        graph.add_node("retrieve_documents", self._retrieve_documents)
        graph.add_node("collect_evidence", self._collect_evidence)
        graph.add_node("build_context", self._build_context)
        graph.add_node("generate_answer", self._generate_answer)
        graph.add_node("verify", self._verify)
        graph.add_node("finalize", self._finalize)

        graph.add_edge(START, "decompose")
        graph.add_edge("decompose", "select_tools")
        graph.add_edge("select_tools", "execute_tools")
        graph.add_edge("execute_tools", "retrieve_documents")
        graph.add_edge("retrieve_documents", "collect_evidence")
        graph.add_edge("collect_evidence", "build_context")
        graph.add_edge("build_context", "generate_answer")
        graph.add_edge("generate_answer", "verify")
        graph.add_edge("verify", "finalize")
        graph.add_edge("finalize", END)

        return graph.compile()

    # ── nodes ────────────────────────────────────────────────────────

    def _decompose(self, state: AgentState) -> dict[str, Any]:
        """Break the question into sub-questions, one per information need."""
        query = (state.get("query") or "").strip()
        if not query:
            return {"subtasks": [], "errors": ["Empty query."]}

        prompt = (
            "Break the user's question into 2-4 independent sub-questions that "
            "each need a different source of information.\n\n"
            f"Question: {query}\n\n"
            "Available sources: Gmail (decisions, discussions), Notion "
            "(documentation, plans), Jira (issues, status, blockers).\n\n"
            'Return JSON only, in this exact shape: {"subtasks": ["...", "..."]}'
        )

        try:
            data = self.llm.generate_json(prompt, max_tokens=600)
            raw = data.get("subtasks", data) if isinstance(data, dict) else data
            subtasks = [str(item).strip() for item in raw if str(item).strip()][:4]
            if not subtasks:
                raise LLMError("empty subtask list")
            return {"subtasks": subtasks, "logs": [f"Decomposed into {len(subtasks)} subtasks."]}
        except (LLMError, ValueError, TypeError, AttributeError) as exc:
            # Deterministic fallback: still a valid plan, just less clever.
            fallback = [
                f"What do the emails say about: {query}",
                f"What documentation exists about: {query}",
                f"What is the task status for: {query}",
            ]
            return {
                "subtasks": fallback,
                "logs": [f"Decomposition fell back to a template ({exc})."],
            }

    def _select_tools(self, state: AgentState) -> dict[str, Any]:
        """Pick the minimum set of sources that can answer the sub-questions."""
        subtasks = state.get("subtasks") or [state.get("query", "")]
        enabled = set(settings.enabled_sources)

        keywords = {
            "gmail": {"email", "mail", "thread", "discussion", "decision", "reply", "inbox"},
            "notion": {"document", "doc", "page", "wiki", "plan", "brief", "notes", "spec"},
            "jira": {
                "issue", "ticket", "task", "sprint", "blocker",
                "status", "deadline", "bug", "progress",
            },
        }

        chosen: list[str] = []
        reasons: dict[str, str] = {}
        for subtask in subtasks:
            text = subtask.lower()
            for source, words in keywords.items():
                if source in enabled and source not in chosen and any(w in text for w in words):
                    chosen.append(source)
                    reasons[source] = f"matched '{next(w for w in words if w in text)}' in a subtask"

        # A bare "summarize project X" has no tool keywords but clearly needs
        # all sources. This is the one deliberate case where we fan out fully.
        if not chosen:
            chosen = [s for s in ("gmail", "notion", "jira") if s in enabled]
            reasons = dict.fromkeys(chosen, "no specific keyword; broad project question")

        skipped = sorted(enabled - set(chosen))
        logs = [f"Selected sources: {', '.join(chosen) or 'none'}"]
        if skipped:
            logs.append(f"Skipped: {', '.join(skipped)} (no sub-question required them)")
        return {
            "selected_tools": chosen,
            "logs": logs + [f"{s}: {r}" for s, r in reasons.items()],
        }

    def _execute_tools(self, state: AgentState) -> dict[str, Any]:
        """Run selected tools concurrently; a failure is recorded, not raised."""
        selected = state.get("selected_tools") or []
        query = state.get("query", "")
        subtasks = state.get("subtasks") or []

        if not selected:
            return {"tool_results": {}, "errors": ["No tools selected."]}

        results: dict[str, dict[str, Any]] = {}
        started = time.time()

        with ThreadPoolExecutor(max_workers=min(4, len(selected))) as pool:
            futures = {
                pool.submit(TOOL_REGISTRY[name], query, subtasks): name
                for name in selected
                if name in TOOL_REGISTRY
            }
            for future in as_completed(futures):
                name = futures[future]
                try:
                    payload = future.result()
                    results[name] = {"status": "ok", "items": payload.get("items", [])}
                except Exception as exc:
                    log.exception("Tool %s failed", name)
                    results[name] = {"status": "error", "items": [], "error": str(exc)}

        failed = [name for name, r in results.items() if r["status"] == "error"]
        elapsed = round((time.time() - started) * 1000)
        logs = [f"Retrieved from {len(results) - len(failed)}/{len(results)} sources in {elapsed}ms"]
        errors = [f"{name}: {results[name]['error']}" for name in failed]
        return {"tool_results": results, "logs": logs, "errors": errors}

    def _retrieve_documents(self, state: AgentState) -> dict[str, Any]:
        """Search the vector store for ingested documents.

        This is the retrieval half of RAG that was previously missing: without
        it, `main.py ingest` put text into Chroma that no answer could ever
        cite. Hits are normalized into the same shape the tool items use, so
        `_collect_evidence` treats a note and a Jira issue identically.

        Never raises: a broken store degrades the answer, it does not abort it.
        """
        query = (state.get("query") or "").strip()
        if not query:
            return {"document_hits": []}

        try:
            store = self.rag_pipeline.vector_store
            if store.count() == 0:
                return {
                    "document_hits": [],
                    "logs": ["Vector store is empty; no ingested documents to retrieve."],
                }

            hits = store.similarity_search(query, k=settings.top_k_retrieval)
        except Exception as exc:  # noqa: BLE001 - retrieval must not kill the run
            log.warning("Document retrieval failed: %s", exc)
            return {
                "document_hits": [],
                "errors": [f"Document retrieval failed: {type(exc).__name__}: {exc}"],
            }

        floor = settings.min_document_score
        if hits:
            floor = max(floor, settings.document_relative_floor * hits[0][1])
        collected: list[dict[str, Any]] = []
        for document, score in hits:
            if score < floor:
                continue
            metadata = dict(document.metadata or {})
            # Group citations under a readable family name: the file's own
            # `source` label when it has one, else "documents".
            family = str(metadata.get("source") or "documents")
            collected.append(
                {
                    "source_id": f"{family}:{document.id}",
                    "content": document.content,
                    "score": round(score, 3),
                    "metadata": metadata,
                }
            )

        dropped = len(hits) - len(collected)
        logs = [f"Retrieved {len(collected)} document chunk(s) from the vector store."]
        if dropped:
            logs.append(f"Dropped {dropped} chunk(s) below the {floor:.2f} relevance floor.")
        return {"document_hits": collected, "logs": logs}

    def _collect_evidence(self, state: AgentState) -> dict[str, Any]:
        """Normalize every tool item into one evidence shape, deduplicated."""
        manager = EvidenceManager()
        results = state.get("tool_results") or {}

        for source, payload in results.items():
            if payload.get("status") != "ok":
                continue
            for item in payload.get("items", []):
                content = item.get("content", "")
                if not content.strip():
                    continue
                manager.add_evidence(
                    source_id=item.get("id") or f"{source}:unknown",
                    content=content,
                    similarity_score=0.8,
                    retrieval_method=f"{source}_mcp",
                    metadata={
                        "title": item.get("title", ""),
                        "author": item.get("author", ""),
                        "occurred_at": item.get("occurred_at"),
                        "uri": item.get("uri", ""),
                        "kind": item.get("kind", ""),
                        "trust": item.get("trust", 0.8),
                        "claim_key": item.get("claim_key"),
                        "claim_value": item.get("claim_value"),
                    },
                )

        # Ingested documents (vector store) enter the same pool, so they can be
        # cited exactly like a tool result.
        for hit in state.get("document_hits") or []:
            metadata = dict(hit.get("metadata") or {})
            manager.add_evidence(
                source_id=hit["source_id"],
                content=hit["content"],
                similarity_score=float(hit.get("score", 0.0)),
                retrieval_method="vector_similarity",
                metadata={
                    "title": metadata.get("title")
                    or metadata.get("path")
                    or metadata.get("source")
                    or "document",
                    "author": metadata.get("author", ""),
                    "occurred_at": metadata.get("occurred_at"),
                    "uri": metadata.get("path") or metadata.get("uri", ""),
                    "kind": metadata.get("kind", "document"),
                    "trust": metadata.get("trust", 0.85),
                    "source": metadata.get("source"),
                },
            )

        report = manager.generate_traceability_report()
        return {
            "evidence": manager.to_dict()["evidence"],
            "report": report,
            "logs": [f"Collected {len(manager)} evidence items."],
        }

    def _build_context(self, state: AgentState) -> dict[str, Any]:
        """Number the evidence and pack it into the prompt budget."""
        manager = EvidenceManager.from_dict({"evidence": state.get("evidence", [])})
        numbered = manager.numbered(limit=settings.top_k_retrieval * 2)

        budget = settings.max_context_chars
        used = 0
        blocks: list[str] = []
        sources: list[dict[str, Any]] = []

        for marker, item in numbered:
            if used >= budget:
                break
            header = (
                f"[{marker}] source={item.source} when={item.metadata.get('occurred_at', '?')} "
                f"title={item.metadata.get('title', '')}"
            )
            body = item.content[: max(0, budget - used - len(header))]
            block = f"{header}\n{body}"
            blocks.append(block)
            used += len(block)
            sources.append(
                {
                    "marker": marker,
                    "evidence_id": item.id,
                    "source": item.source,
                    "source_id": item.source_id,
                    "title": item.metadata.get("title", ""),
                    "uri": item.metadata.get("uri", ""),
                    "occurred_at": item.metadata.get("occurred_at"),
                    "confidence": item.confidence,
                }
            )

        memory_context = self.memory.get_full_context()
        return {
            "context": "\n\n".join(blocks),
            "sources": sources,
            "memory_context": memory_context,
            "logs": [f"Packed {len(sources)} evidence blocks ({used} chars)."],
        }

    def _generate_answer(self, state: AgentState) -> dict[str, Any]:
        """Write the answer, citing only the numbered evidence blocks."""
        query = state.get("query", "")
        context = state.get("context", "")
        memory_context = state.get("memory_context", "")

        if not context.strip():
            return {
                "answer": (
                    "I could not find any evidence for this question in the connected "
                    "sources. I will not answer from general knowledge, because that "
                    "could not be verified."
                ),
                "citations": [],
                "confidence": 0.0,
                "logs": ["No evidence available; skipped generation."],
            }

        system = (
            "You are a project analyst answering from retrieved evidence.\n\n"
            "RULES:\n"
            "1. Every factual sentence must end with one or more markers like [1] or [2][3].\n"
            "2. Only cite markers that appear in the evidence below. Never invent a marker.\n"
            "3. If the evidence is insufficient, say exactly what is missing.\n"
            "4. If two sources disagree, state both positions with their markers.\n"
            "5. Prefer newer evidence when sources conflict, and say that you did.\n"
            "6. Never use outside knowledge.\n\n"
            "Answer in 3-6 short paragraphs. No 'Sources:' section; the system adds it."
        )
        user = (
            f"QUESTION: {query}\n\n"
            f"EVIDENCE:\n{context}\n\n"
            + (f"CONVERSATION CONTEXT:\n{memory_context}\n\n" if memory_context else "")
            + "ANSWER:"
        )

        try:
            answer = self.llm.chat(
                [{"role": "system", "content": system}, {"role": "user", "content": user}],
                temperature=0.1,
            )
            return {"answer": answer, "logs": ["Answer generated."]}
        except LLMError as exc:
            return {
                "answer": "I retrieved evidence but could not generate an answer. "
                          "The model provider returned an error.",
                "errors": [f"Generation failed: {exc}"],
            }

    _MARKER_RE = re.compile(r"\[(\d+)\]")

    def _verify(self, state: AgentState) -> dict[str, Any]:
        """Structural citation check: every marker must point at real evidence."""
        answer = state.get("answer", "")
        sources = state.get("sources", [])
        valid_markers = {s["marker"] for s in sources}

        used: list[int] = []
        invalid: list[str] = []

        def replace(match: re.Match[str]) -> str:
            number = int(match.group(1))
            if number in valid_markers:
                if number not in used:
                    used.append(number)
                return match.group(0)
            invalid.append(match.group(0))
            return "[unverified]"

        cleaned = self._MARKER_RE.sub(replace, answer)
        if invalid:
            cleaned += (
                "\n\n_Note: some claims referenced sources that could not be "
                "verified and were marked [unverified]._"
            )

        citations = [
            {
                "marker": number,
                "source": next(s["source"] for s in sources if s["marker"] == number),
                "source_id": next(s["source_id"] for s in sources if s["marker"] == number),
                "uri": next(s["uri"] for s in sources if s["marker"] == number),
                "title": next(s["title"] for s in sources if s["marker"] == number),
            }
            for number in sorted(used)
        ]

        report = dict(state.get("report") or {})
        base = 0.55 if citations else 0.0
        coverage = min(1.0, len(citations) / max(1, len(sources)))
        confidence = round(min(1.0, base + 0.35 * coverage), 2) if citations else 0.0

        logs = [f"Verified {len(citations)}/{len(sources)} sources used as citations."]
        if invalid:
            logs.append(f"Rejected {len(invalid)} invalid citation markers.")
        return {
            "answer": cleaned,
            "citations": citations,
            "invalid_citations": invalid,
            "confidence": confidence,
            "report": report,
            "logs": logs,
        }

    def _finalize(self, state: AgentState) -> dict[str, Any]:
        """Persist the turn in short-term memory and close the run."""
        self.memory.add_message("user", state.get("query", ""))
        self.memory.add_message("assistant", state.get("answer", ""))
        return {"logs": [f"Run complete in {len(state.get('logs', []))} steps."]}

    # ── public API ───────────────────────────────────────────────────

    def invoke(self, query: str, config: dict[str, Any] | None = None) -> dict[str, Any]:
        """Run the graph and return a flat, JSON-friendly result."""
        initial: AgentState = {
            "query": query,
            "subtasks": [],
            "selected_tools": [],
            "tool_results": {},
            "document_hits": [],
            "evidence": [],
            "context": "",
            "sources": [],
            "memory_context": "",
            "answer": "",
            "citations": [],
            "invalid_citations": [],
            "confidence": 0.0,
            "report": {},
            "logs": [],
            "errors": [],
        }

        final = self.graph.invoke(initial, config=config or {})

        return {
            "query": query,
            "answer": final.get("answer", ""),
            "citations": final.get("citations", []),
            "sources": final.get("sources", []),
            "confidence": final.get("confidence", 0.0),
            "subtasks": final.get("subtasks", []),
            "selected_tools": final.get("selected_tools", []),
            "documents_retrieved": len(final.get("document_hits", [])),
            "invalid_citations": final.get("invalid_citations", []),
            "report": final.get("report", {}),
            "logs": final.get("logs", []),
            "errors": final.get("errors", []),
        }

    def render(self, result: dict[str, Any]) -> str:
        """Format a result as terminal text with a source appendix."""
        return render_result(result)


def render_result(result: dict[str, Any]) -> str:
    """Render a run result as terminal text. Stateless, so CLI callers can use it."""
    lines = [result.get("answer", ""), ""]

    if result.get("citations"):
        lines.append("Sources")
        for citation in result["citations"]:
            title = citation.get("title") or citation["source_id"]
            lines.append(f"  [{citation['marker']}] {citation['source']}: {title}")
            if citation.get("uri"):
                lines.append(f"      {citation['uri']}")

    lines.append("")
    lines.append(f"confidence: {result.get('confidence', 0.0):.2f}")
    if result.get("invalid_citations"):
        lines.append(f"rejected markers: {', '.join(result['invalid_citations'])}")
    return "\n".join(lines)


def get_orchestrator() -> AgenticOrchestrator:
    return AgenticOrchestrator()
