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
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor, as_completed
from decimal import Decimal, InvalidOperation
from itertools import pairwise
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
    search_query: str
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
    unsupported_numbers: list[str]
    insufficient_evidence: bool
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
# adding one entry here, not editing three if/elif chains. The description is
# what the planner LLM sees, so it must say when the source is useful.
TOOL_REGISTRY: dict[str, dict[str, Any]] = {
    "gmail": {
        "description": (
            "Search the user's Gmail for decisions, discussions, replies and "
            "action items recorded in email threads."
        ),
        "run": _mock_gmail,
    },
    "notion": {
        "description": (
            "Search Notion pages for documentation, project briefs, plans, "
            "specifications and written goals."
        ),
        "run": _mock_notion,
    },
    "jira": {
        "description": (
            "Search Jira for issues, tickets, sprint status, blockers, "
            "deadlines and task progress."
        ),
        "run": _mock_jira,
    },
}


def _describe_tool(name: str, tool: Any) -> str:
    """The planner-facing description of one enabled source."""
    entry = TOOL_REGISTRY.get(name)
    if isinstance(entry, dict) and entry.get("description"):
        return str(entry["description"])
    doc = getattr(tool, "__doc__", None)
    if doc:
        return doc.strip().splitlines()[0]
    return f"Search the {name} source."


_MONTH_NAMES = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
)
_CITATION_MARKER_RE = re.compile(r"\[\d+\]")
_NUMERIC_DATE_RE = re.compile(
    r"\b(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4})\b"
)
_MONTH_DATE_RE = re.compile(
    rf"\b(?:{_MONTH_NAMES}\s+\d{{1,2}}(?:,\s*\d{{4}})?|"
    rf"\d{{1,2}}\s+{_MONTH_NAMES}(?:\s+\d{{4}})?)\b",
    re.IGNORECASE,
)
_TIME_RE = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\b")
_NUMBER_RE = re.compile(
    r"(?<![\w\[\]/.-])(?<!\d)([-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)(?![\w\]/.-])"
)


def _numbers_in(text: str) -> list[tuple[str, Decimal]]:
    """Extract number tokens, ignoring citations, dates, times and identifiers.

    Currency symbols and thousands separators are not part of the token, so
    `$1,200`, `1200` and `1200.00` all normalise to the same value. Percentages
    are compared by their numeric part; the unit is not part of the claim.
    """
    cleaned = _CITATION_MARKER_RE.sub(" ", text or "")
    cleaned = _NUMERIC_DATE_RE.sub(" ", cleaned)
    cleaned = _MONTH_DATE_RE.sub(" ", cleaned)
    cleaned = _TIME_RE.sub(" ", cleaned)

    found: list[tuple[str, Decimal]] = []
    for match in _NUMBER_RE.finditer(cleaned):
        raw = match.group(1)
        try:
            value = Decimal(raw.replace(",", ""))
        except InvalidOperation:
            continue
        found.append((raw, value))
    return found


# ── Orchestrator ─────────────────────────────────────────────────────

# The pipeline is declared once. The graph is built from it, and the streaming
# path walks the same list, so the two cannot drift apart when a node is added.
PIPELINE: list[tuple[str, str]] = [
    ("load_context", "_load_context"),
    ("decompose", "_decompose"),
    ("select_tools", "_select_tools"),
    ("execute_tools", "_execute_tools"),
    ("retrieve_documents", "_retrieve_documents"),
    ("collect_evidence", "_collect_evidence"),
    ("build_context", "_build_context"),
    ("generate_answer", "_generate_answer"),
    ("verify", "_verify"),
    ("finalize", "_finalize"),
]

# Streaming stops here, then generates token by token, then runs verify+finalize.
STREAM_STAGE = "build_context"

NO_EVIDENCE_ANSWER = (
    "I could not find any evidence for this question in the connected "
    "sources. I will not answer from general knowledge, because that "
    "could not be verified."
)

# The model is told to start with this line when the evidence does not answer
# the question. It is stripped before the answer is shown, but it gives the
# system (and the eval harness) a deterministic refusal flag instead of relying
# on guessing from prose.
INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"

_INSUFFICIENT_RE = re.compile(rf"^\s*{INSUFFICIENT_EVIDENCE}\b[\s:.\-]*", re.IGNORECASE)


def is_insufficient(answer: str) -> bool:
    """True when the model declined to answer for lack of support."""
    return bool(_INSUFFICIENT_RE.match(answer)) or answer.strip() == NO_EVIDENCE_ANSWER.strip()


def strip_insufficient(answer: str) -> str:
    """Remove the control sentinel so it never reaches the user."""
    return _INSUFFICIENT_RE.sub("", answer, count=1).strip()


_USER_LINE_RE = re.compile(r"^\s*user:\s*(.+)$", re.IGNORECASE)
_MAX_EARLIER_CHARS = 300


def _recent_user_questions(memory_context: str, limit: int = 3) -> str:
    """The last `limit` user questions from a rendered memory context.

    Each is capped: retrieval only needs the subject, and a pasted essay in an
    earlier turn must not dominate the embedding query.
    """
    questions = [
        match.group(1).strip()[: _MAX_EARLIER_CHARS]
        for line in memory_context.splitlines()
        if (match := _USER_LINE_RE.match(line))
    ]
    return "\n".join(questions[-limit:])


def _sentinel_decision(buffer: str) -> tuple[str, bool] | None:
    """Decide what to do with the buffered start of a streamed answer.

    Returns None while the buffer could still turn out to be the sentinel,
    otherwise (text_to_emit, still_holding).
    """
    probe = buffer.lstrip()
    if not probe:
        return None
    if len(probe) <= len(INSUFFICIENT_EVIDENCE):
        if INSUFFICIENT_EVIDENCE.startswith(probe.upper()):
            return None
        return buffer, False
    if probe.upper().startswith(INSUFFICIENT_EVIDENCE):
        return probe[len(INSUFFICIENT_EVIDENCE):].lstrip(" \t:.-"), False
    return buffer, False


class AgenticOrchestrator:
    def __init__(
        self,
        llm: LLMClient | None = None,
        memory: MemoryManager | None = None,
        rag_pipeline: RAGPipeline | None = None,
        tool_registry: dict[str, Any] | None = None,
    ):
        self.llm = llm or get_llm()
        self.memory = memory or MemoryManager()
        self._rag_pipeline = rag_pipeline
        # `None` preserves the historical behaviour: mock tools when explicitly
        # enabled for tests/dev, otherwise none. A real per-user registry is
        # passed by `build_orchestrator`.
        if tool_registry is not None:
            self.tool_registry = tool_registry
        elif settings.use_mock_connectors:
            # Honour the per-source flags even in mock mode: a disabled source
            # must not appear in the planner's options.
            enabled = set(settings.enabled_sources)
            self.tool_registry = {
                name: entry["run"]
                for name, entry in TOOL_REGISTRY.items()
                if name in enabled
            }
        else:
            self.tool_registry = {}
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

        for name, method in PIPELINE:
            graph.add_node(name, getattr(self, method))

        graph.add_edge(START, PIPELINE[0][0])
        for (current, _), (following, _) in pairwise(PIPELINE):
            graph.add_edge(current, following)
        graph.add_edge(PIPELINE[-1][0], END)

        return graph.compile()

    @staticmethod
    def _initial_state(query: str) -> AgentState:
        return {
            "query": query,
            "search_query": query,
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
            "insufficient_evidence": False,
            "confidence": 0.0,
            "report": {},
            "logs": [],
            "errors": [],
        }

    @staticmethod
    def _merge(state: dict[str, Any], update: dict[str, Any]) -> None:
        """Apply a node's partial update with the same semantics as the graph.

        LangGraph appends to `logs`/`errors` (they are `Annotated[..., operator.add]`)
        and replaces every other key. The streaming path runs the nodes directly,
        so it has to reproduce that rule explicitly.
        """
        for key, value in update.items():
            if key in ("logs", "errors"):
                state[key] = [*state.get(key, []), *value]
            else:
                state[key] = value

    # ── nodes ────────────────────────────────────────────────────────

    def _load_context(self, state: AgentState) -> dict[str, Any]:
        """Load conversation memory and enrich the retrieval query.

        Retrieval runs on `search_query`, not the raw text. A follow-up like
        "how many of those are worth 4 credits?" is embedded on its own: the
        pronoun and the program name are gone, so the store returns unrelated
        rows and the model answers from the wrong evidence.

        Earlier *user* questions are prepended (not the assistant answers:
        those restate evidence and would dilute the query). This is a string
        join rather than a model call on purpose — it is free, deterministic
        and cannot fail.
        """
        memory_context = self.memory.get_full_context()
        query = (state.get("query") or "").strip()
        search_query = query
        logs: list[str] = []

        earlier = _recent_user_questions(memory_context, limit=3)
        if query and earlier:
            search_query = f"{earlier}\n{query}"
            logs.append("Prepended earlier questions to the retrieval query.")

        return {
            "memory_context": memory_context,
            "search_query": search_query,
            "logs": logs,
        }

    def _decompose(self, state: AgentState) -> dict[str, Any]:
        """Break the question into sub-questions, one per information need."""
        query = (state.get("query") or "").strip()
        if not query:
            return {"subtasks": [], "errors": ["Empty query."]}

        enabled = "\n".join(
            f"- {name}: {_describe_tool(name, tool)}"
            for name, tool in sorted(self.tool_registry.items())
        )
        if not enabled:
            enabled = "- uploaded documents: the user's uploaded files"
        else:
            enabled += "\n- uploaded documents: the user's uploaded files"

        prompt = (
            "Break the user's question into 2-4 independent sub-questions that "
            "each need a different source of information.\n\n"
            f"Question: {query}\n\n"
            f"Available sources:\n{enabled}\n\n"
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
            # Only ask sources this orchestrator can actually query.
            fallback: list[str] = []
            if "gmail" in self.tool_registry:
                fallback.append(f"What do the emails say about: {query}")
            if "notion" in self.tool_registry:
                fallback.append(f"What documentation exists about: {query}")
            if "jira" in self.tool_registry:
                fallback.append(f"What is the task status for: {query}")
            if "erp" in self.tool_registry:
                fallback.append(
                    f"What do stock levels and credit balances say about: {query}"
                )
            fallback = fallback[:4] or [f"What information exists about: {query}"]
            return {
                "subtasks": fallback,
                "logs": [f"Decomposition fell back to a template ({exc})."],
            }

    def _select_tools(self, state: AgentState) -> dict[str, Any]:
        """Pick the minimum set of sources that can answer the sub-questions.

        The planner LLM chooses from the enabled sources only; code validates
        its answer (unknown or disabled names are dropped, at most four survive)
        and falls back to keyword matching whenever the planner misbehaves.
        """
        subtasks = state.get("subtasks") or [state.get("query", "")]
        enabled = sorted(self.tool_registry)

        if not enabled:
            return {
                "selected_tools": [],
                "logs": [
                    "Tool selection: keyword fallback",
                    "No live connectors configured; answer will cite documents only.",
                ],
            }

        chosen: list[str] = []
        reason = "keyword fallback"
        try:
            chosen = self._select_tools_with_llm(subtasks, enabled)
            if chosen:
                reason = "llm"
        except Exception as exc:  # noqa: BLE001 - a bad planner must never break the answer
            log.warning("Tool planner failed (%s); using keyword fallback", exc)

        if chosen:
            reasons = dict.fromkeys(chosen, "chosen by the planner LLM")
        else:
            chosen, reasons = self._select_tools_by_keywords(subtasks, enabled)

        skipped = sorted(set(enabled) - set(chosen))
        logs = [
            f"Tool selection: {reason}",
            f"Selected sources: {', '.join(chosen) or 'none'}",
        ]
        if skipped:
            logs.append(f"Skipped: {', '.join(skipped)} (no sub-question required them)")
        return {
            "selected_tools": chosen,
            "logs": logs + [f"{s}: {r}" for s, r in reasons.items()],
        }

    def _select_tools_with_llm(
        self, subtasks: list[str], enabled: list[str]
    ) -> list[str]:
        """Ask the planner to choose sources, returning only valid names."""
        options = "\n".join(
            f"- {name}: {_describe_tool(name, self.tool_registry[name])}"
            for name in enabled
        )
        questions = "\n".join(
            f"{index}. {subtask}" for index, subtask in enumerate(subtasks, 1)
        )
        prompt = (
            "Choose the sources needed to answer the question below. "
            "Only choose from the enabled sources, use the minimum set, "
            "and never choose more than four.\n\n"
            f"Enabled sources:\n{options}\n\n"
            f"Sub-questions:\n{questions}\n\n"
            'Return JSON only, in this exact shape: {"sources": ["name"]}'
        )

        data = self.llm.generate_json(prompt, max_tokens=200)
        raw = data.get("sources") if isinstance(data, dict) else data
        if not isinstance(raw, (list, tuple)):
            raise ValueError("planner did not return a list of sources")

        chosen: list[str] = []
        for item in raw:
            name = str(item).strip().lower()
            if name in enabled and name not in chosen:
                chosen.append(name)
        return chosen[:4]

    @staticmethod
    def _select_tools_by_keywords(
        subtasks: list[str], enabled: list[str]
    ) -> tuple[list[str], dict[str, str]]:
        """Deterministic planner used when the LLM is unavailable or invalid."""
        allowed = set(enabled)
        keywords = {
            "gmail": {"email", "mail", "thread", "discussion", "decision", "reply", "inbox"},
            "notion": {"document", "doc", "page", "wiki", "plan", "brief", "notes", "spec"},
            "jira": {
                "issue", "ticket", "task", "sprint", "blocker",
                "status", "deadline", "bug", "progress",
            },
            "erp": {
                "stock", "inventory", "units", "quantity", "warehouse",
                "sku", "credit", "balance", "outstanding", "customer",
            },
        }

        chosen: list[str] = []
        reasons: dict[str, str] = {}
        for subtask in subtasks:
            text = subtask.lower()
            for source, words in keywords.items():
                if source in allowed and source not in chosen and any(w in text for w in words):
                    chosen.append(source)
                    reasons[source] = f"matched '{next(w for w in words if w in text)}' in a subtask"

        # A bare "summarize project X" has no tool keywords but clearly needs
        # all sources. This is the one deliberate case where we fan out fully.
        if not chosen:
            chosen = [s for s in ("gmail", "notion", "jira", "erp") if s in allowed]
            reasons = dict.fromkeys(chosen, "no specific keyword; broad project question")

        return chosen, reasons

    def _execute_tools(self, state: AgentState) -> dict[str, Any]:
        """Run selected tools concurrently; a failure is recorded, not raised."""
        selected = state.get("selected_tools") or []
        query = state.get("query", "")
        subtasks = state.get("subtasks") or []

        if not selected:
            # Normal when no connectors are configured: documents are the only
            # source. Not an error — the refusal path still depends on whether
            # retrieval found anything.
            return {
                "tool_results": {},
                "logs": ["No tool calls: answering from the document store."],
            }

        results: dict[str, dict[str, Any]] = {}
        started = time.time()

        with ThreadPoolExecutor(max_workers=min(4, len(selected))) as pool:
            futures = {
                pool.submit(self.tool_registry[name], query, subtasks): name
                for name in selected
                if name in self.tool_registry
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
        it, `main.py ingest` put text into the store that no answer could ever
        cite. Hits are normalized into the same shape the tool items use, so
        `_collect_evidence` treats a note and a Jira issue identically.

        Never raises: a broken store degrades the answer, it does not abort it.
        """
        query = (state.get("search_query") or state.get("query") or "").strip()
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

        memory_context = state.get("memory_context", "")
        return {
            "context": "\n\n".join(blocks),
            "sources": sources,
            "memory_context": memory_context,
            "logs": [f"Packed {len(sources)} evidence blocks ({used} chars)."],
        }

    def _generation_messages(self, state: AgentState) -> list[dict[str, str]] | None:
        """Build the grounded-answer prompt, or None when there is no evidence.

        Returning None is the refusal path: without evidence there is nothing
        the model is allowed to say.
        """
        context = state.get("context", "")
        if not context.strip():
            return None

        memory_context = state.get("memory_context", "")
        system = (
            "You are a project analyst answering from retrieved evidence.\n\n"
            "RULES:\n"
            "1. Every factual sentence must end with one or more markers like [1] or [2][3].\n"
            "2. Only cite markers that appear in the evidence below. Never invent a marker.\n"
            "3. Read every evidence block before deciding something is missing; the most "
            "relevant block is first, and later blocks may still contain the answer.\n"
            f"4. If the evidence does not answer the question at all, start with a line "
            f"containing only {INSUFFICIENT_EVIDENCE}, then say in one sentence what is "
            "missing. Do not guess and do not pad with unrelated facts. If a figure is "
            "described as approximate, projected or estimated, answer with it and say so: "
            "that is still an answer.\n"
            "5. If two sources disagree, state both positions with their markers.\n"
            "6. Prefer newer evidence when sources conflict, and say that you did.\n"
            "7. Never use outside knowledge.\n"
            "8. If the user asks how many, count only the matching items in the "
            "evidence and lead with the number. Do not estimate.\n"
            "9. Follow an explicit format request (for example 'just the number' "
            "or 'do not list the names'); add at most one short supporting sentence.\n\n"
            "Answer in as many short paragraphs as the question needs (usually "
            "1-6). No 'Sources:' section; the system adds it."
        )
        user = (
            f"QUESTION: {state.get('query', '')}\n\n"
            f"EVIDENCE:\n{context}\n\n"
            + (f"CONVERSATION CONTEXT:\n{memory_context}\n\n" if memory_context else "")
            + "ANSWER:"
        )
        return [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]

    def _generate_answer(self, state: AgentState) -> dict[str, Any]:
        """Write the answer, citing only the numbered evidence blocks."""
        messages = self._generation_messages(state)
        if messages is None:
            return {
                "answer": NO_EVIDENCE_ANSWER,
                "citations": [],
                "confidence": 0.0,
                "logs": ["No evidence available; skipped generation."],
            }

        try:
            answer = self.llm.chat(messages, temperature=0.1)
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

        # The sentinel is a control signal, not prose. Strip it before the
        # answer is stored or shown, and remember that the model declined.
        insufficient = is_insufficient(answer)
        if insufficient:
            answer = strip_insufficient(answer)
            if not answer:
                answer = NO_EVIDENCE_ANSWER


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

        # Numeric grounding: a figure the answer states must appear in the
        # evidence. Dates, times and identifiers are deliberately excluded, and
        # commas/currency/percent signs are normalised before comparison.
        unsupported: list[str] = []
        if not insufficient:
            evidence_text = "\n".join(
                str(item.get("content", ""))
                for item in (state.get("evidence") or [])
                if isinstance(item, dict)
            )
            if not evidence_text:
                evidence_text = state.get("context", "")
            supported_values = {value for _, value in _numbers_in(evidence_text)}

            seen_values: set[Decimal] = set()
            for raw, value in _numbers_in(cleaned):
                if value in supported_values or value in seen_values:
                    continue
                unsupported.append(raw)
                seen_values.add(value)

            if unsupported:
                cleaned += (
                    "\n\n_Note: these numbers were not found in the retrieved "
                    f"evidence: {', '.join(unsupported)}._"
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
        # A refusal is not a confident answer, however many sources it lists.
        confidence = 0.0 if insufficient else round(min(1.0, base + 0.35 * coverage), 2)
        if unsupported:
            # The prose may still be useful, but an invented figure is a
            # material reliability problem; cap confidence just above refusal.
            confidence = min(confidence, 0.4)

        logs = [f"Verified {len(citations)}/{len(sources)} sources used as citations."]
        if insufficient:
            logs.append("Model reported the evidence as insufficient; confidence forced to 0.")
        if invalid:
            logs.append(f"Rejected {len(invalid)} invalid citation markers.")
        if unsupported:
            logs.append(f"Rejected {len(unsupported)} unsupported number(s).")
        return {
            "answer": cleaned,
            "citations": citations,
            "invalid_citations": invalid,
            "unsupported_numbers": unsupported,
            "insufficient_evidence": insufficient,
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
        final = self.graph.invoke(self._initial_state(query), config=config or {})
        return self._result(final)

    def prepare(self, query: str) -> dict[str, Any]:
        """Run the retrieval half of the pipeline, stopping before generation.

        The streaming endpoint uses this so sources can be displayed while the
        answer is still being written. It walks the same `PIPELINE` the graph is
        built from, so the two paths cannot diverge.
        """
        state: dict[str, Any] = dict(self._initial_state(query))
        for name, method in PIPELINE:
            self._merge(state, getattr(self, method)(state))
            if name == STREAM_STAGE:
                break
        return state

    def stream(self, query: str) -> Iterator[dict[str, Any]]:
        """Yield SSE-friendly events: sources, then answer tokens, then the result.

        The order matters to the UI: sources arrive first, so the client can
        render the evidence panel before the first token is generated.
        """
        state: dict[str, Any] = self.prepare(query)
        yield {
            "type": "sources",
            "sources": state.get("sources", []),
            "subtasks": state.get("subtasks", []),
            "selected_tools": state.get("selected_tools", []),
            "documents_retrieved": len(state.get("document_hits", [])),
        }

        messages = self._generation_messages(state)
        parts: list[str] = []

        if messages is None:
            parts.append(NO_EVIDENCE_ANSWER)
            yield {"type": "token", "text": NO_EVIDENCE_ANSWER}
            state["logs"] = [*state.get("logs", []), "No evidence available; skipped generation."]
        else:
            try:
                # Hold the first few characters back: if the model declines,
                # the sentinel must not flash up in the UI before the verifier
                # strips it.
                held = ""
                holding = True
                for token in self.llm.chat_stream(messages, temperature=0.1):
                    parts.append(token)
                    if not holding:
                        yield {"type": "token", "text": token}
                        continue

                    held += token
                    decision = _sentinel_decision(held)
                    if decision is None:
                        continue
                    text, holding = decision
                    if text:
                        yield {"type": "token", "text": text}
                    held = ""

                if holding and held:
                    text = strip_insufficient(held) if is_insufficient(held) else held
                    if text:
                        yield {"type": "token", "text": text}
                state["logs"] = [*state.get("logs", []), "Answer generated."]
            except LLMError as exc:
                # If nothing was emitted yet, the client still gets a message
                # instead of an empty bubble. A partial answer is left intact.
                if not parts:
                    parts.append(
                        "I retrieved evidence but could not generate an answer. "
                        "The model provider returned an error."
                    )
                    yield {"type": "token", "text": parts[0]}
                state["errors"] = [*state.get("errors", []), f"Generation failed: {exc}"]

        state["answer"] = "".join(parts)
        self._merge(state, self._verify(state))
        self._merge(state, self._finalize(state))

        yield {"type": "done", "result": self._result(state)}

    @staticmethod
    def _result(final: dict[str, Any]) -> dict[str, Any]:
        """Flatten graph state into the shape the API and CLI both return."""
        return {
            "query": final.get("query", ""),
            "answer": final.get("answer", ""),
            "citations": final.get("citations", []),
            "sources": final.get("sources", []),
            "confidence": final.get("confidence", 0.0),
            "insufficient_evidence": bool(final.get("insufficient_evidence", False)),
            "subtasks": final.get("subtasks", []),
            "selected_tools": final.get("selected_tools", []),
            "documents_retrieved": len(final.get("document_hits", [])),
            "invalid_citations": final.get("invalid_citations", []),
            "unsupported_numbers": final.get("unsupported_numbers", []),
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
    if result.get("insufficient_evidence"):
        lines.append("evidence: insufficient — answered only to say what is missing")
    if result.get("invalid_citations"):
        lines.append(f"rejected markers: {', '.join(result['invalid_citations'])}")
    return "\n".join(lines)


def get_orchestrator() -> AgenticOrchestrator:
    return AgenticOrchestrator()
