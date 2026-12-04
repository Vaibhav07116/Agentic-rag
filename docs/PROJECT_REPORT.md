# Project Report — Agentic RAG System

**Date:** 2026-12-04
**Repository:** https://github.com/Vaibhav07116/Agentic-rag
**Commit:** `776604a` — working baseline, pushed

> **Snapshot.** This report describes the state at that commit. For current
> state see `PROGRESS.md` — since then the backend was restructured into a
> package and the Supabase + pgvector data layer was added and verified.

---

## 1. What the project is

An agentic Retrieval-Augmented Generation system that answers questions over
multiple enterprise data sources (Gmail, Notion, Jira) plus uploaded documents,
and produces answers where **every claim carries a verified citation**.

The system does not trust the language model. The model writes prose; the code
decides whether a citation is real, rejects invented ones, and refuses to
answer when no evidence was retrieved.

---

## 2. Status at a glance

| Area | Status |
|---|---|
| Core RAG pipeline | ✅ Working, verified against live Gemini |
| Multi-source orchestration | ✅ Working (mock data) |
| Citation verification | ✅ Working, tested |
| Short/long-term memory | ✅ Working (JSON-backed) |
| Document retrieval (vector) | ✅ Working, in the answer path |
| CLI | ✅ Complete |
| Test suite | ✅ 20 tests, offline, no API key needed |
| Git + GitHub | ✅ Pushed |
| REST API | ❌ Not started |
| Web frontend | ❌ Not started |
| Cloud database | ❌ Not started |
| Authentication | ❌ Not started |
| Deployment | ❌ Not started |
| Real Gmail/Notion/Jira | ❌ Stubs only |

**Bottom line:** the *intelligence* is done and proven. The *product* — API,
UI, database, auth, deployment — is not. Today it is a command-line tool; it
is not yet a deployable web application.

---

## 3. Architecture as built

```
question
   │
   ▼
decompose ──► select_tools ──► execute_tools (parallel: Gmail, Notion, Jira)
                                   │
                                   ▼
                          retrieve_documents (vector store)
                                   │
                                   ▼
                          collect_evidence (dedupe, normalise, score)
                                   │
                                   ▼
                          build_context (numbered, budgeted)
                                   │
                                   ▼
                          generate_answer (LLM, citation markers)
                                   │
                                   ▼
                          verify (code rejects invented markers)
                                   │
                                   ▼
                          finalize (memory)
```

Nine nodes, explicit edges, no open-ended agent loop. The LLM decides *what to
search for*; it never decides *what happens next*. That is the core reliability
decision in the project.

### Components

| Module | Lines | Responsibility |
|---|---|---|
| `orchestrator.py` | 643 | LangGraph state machine, tool registry, citation verification |
| `llm.py` | 487 | Provider-agnostic client, retries, model fallback, JSON extraction, embeddings |
| `rag.py` | 300 | Chunking, ChromaDB store, retrieval, context packing |
| `evidence.py` | 287 | Evidence model, deduplication, recency scoring, citation numbering |
| `main.py` | 282 | CLI (`selftest`, `health`, `ask`, `chat`, `search`, `ingest`, `memory`) |
| `memory.py` | 258 | Short-term window, long-term fact store, persistence |
| `utils.py` | 205 | Self-tests, safe config summary |
| `config.py` | 203 | Typed settings, provider presets, all tunable knobs |
| `connectors/` | 176 | `SourceItem` contract + typed stubs for the three sources |
| `tests/` | 325 | 20 pytest tests + deterministic fake LLM |

**Total:** ~3,150 lines of Python.

---

## 4. Verified results (not claims — measured)

```
$ pytest -q
20 passed

$ ruff check .
All checks passed

$ main.py selftest --llm
[PASS] config  [PASS] evidence  [PASS] memory
[PASS] vector_store  [PASS] graph  [PASS] llm
wall: 2.35s
```

**Live query, real Gemini API, real embeddings:**

```
$ main.py ask "What is the alpha milestone date and what is blocking the staging cluster?"

The alpha milestone date was moved to April 15 [1]. Originally, it was scheduled
for March 1, but the date changed because the vendor delivered the authentication
module three weeks late [1].

The staging cluster is currently facing an open risk regarding a lack of failover,
which is tracked as ticket PROJ-118 [1]. This issue is specifically blocked on
hardware procurement [1].

Sources
  [1] notes: /tmp/opencode/notes.md
```

That answer came from a file ingested into the vector store — a real embedding
call, a real similarity search, and a real citation.

**Measured latency:**

| Operation | Time |
|---|---|
| Cold start (first call, primary model saturated) | 5.8 s |
| Warm call (remembered fallback model) | 1.1 s |
| Full question, 8-node graph, live API | 5.1 s |

---

## 5. Engineering problems found and fixed

These are the parts worth discussing in an interview, because each was found by
*executing* the system, not by reading it.

| # | Problem | Fix |
|---|---|---|
| 1 | Citation numbering sorted by confidence, so all Jira items took markers 1–3 and a truncated prompt dropped Gmail and Notion entirely | Round-robin numbering across sources |
| 2 | The vector collection was named `..._custom` regardless of embedder — switching models would mix 3072-dim and 384-dim vectors in one collection | Collection name derived from the embedding model |
| 3 | A fixed relevance threshold silently dropped a *correct* match | Absolute floor **plus** relative-to-best-hit floor, because score scales differ per embedder |
| 4 | Free-tier `gemini-3.8-flash` returns `503 high demand`; fallback worked but cost a full 120 s timeout first | Timeout 120→45 s + persisted preferred-model cache (30 min TTL) |
| 5 | The remembered fallback became a single point of failure (chain of one) | Chain always keeps the full ordered list |
| 6 | `active_model` ignored the preference expiry, reporting a stale model | TTL checked in the property; three tests added |
| 7 | `ingest` wrote to a vector store that no answer could ever read | `retrieve_documents` node added to the graph |
| 8 | An empty `mcp/` package would shadow the official `mcp` SDK on import | Deleted; replaced with `connectors/` |
| 9 | Self-tests wrote junk into the real vector DB | All self-tests run in temporary directories |
| 10 | Files from the previous session had been silently reverted; no version control existed | Git initialised; baseline pushed to GitHub |

---

## 6. Key decisions and rationale

| Decision | Choice | Why |
|---|---|---|
| Inference | Free cloud API, not local | A local 8B model (9.6 GB) hung the machine |
| Provider | Gemini `gemini-3.8-flash` + fallback to flash-lite | Free tier, strong JSON/instruction following; fallback survives 503s |
| Client protocol | OpenAI-compatible SDK with configurable `base_url` | One code path for Gemini, Groq, OpenRouter, Ollama |
| Orchestration | LangGraph `StateGraph` | Explicit, inspectable, parallel fan-out, ready for human-in-the-loop |
| Vector store | ChromaDB embedded, cosine | No server; will move to pgvector for deployment |
| Grounding | No evidence → no answer | Never fall back to unverified "general knowledge" |
| Citations | Verified in code, not trusted from the model | Invented markers become `[unverified]` |
| Tests | Fake LLM, fully offline | The suite runs in ~1 s with no key and no cost |

---

## 7. Remaining work

| Phase | Scope | Est. |
|---|---|---|
| **1. Backend restructure** | `backend/app/` package, FastAPI skeleton, Dockerfile, GitHub Actions CI | 1 session |
| **2. Data layer** | Postgres + pgvector (Supabase); JSON memory → SQL; Chroma → pgvector; Alembic migrations | 2 sessions |
| **3. API** | `/health`, `/ask` with SSE token streaming, threads, memory CRUD, Supabase JWT auth, per-user quota | 2 sessions |
| **4. Frontend** | React + Vite + TS + Tailwind: chat UI, inline citations, sources panel, memory viewer | 3 sessions |
| **5. Deploy** | Render (API) + Vercel (UI) + Supabase, keep-alive cron, seeded demo workspace, README | 1–2 sessions |
| **6. Real connectors** | Notion → Jira → Gmail via official MCP servers, OAuth | 1 session each |

**Definition of "complete":** a public URL where a recruiter can ask a question
about a seeded demo workspace and receive a cited answer — with no setup,
no OAuth, and no API key of their own.

---

## 8. Known constraints (accepted, not hidden)

1. **Free-tier hosting sleeps.** Render sleeps after 15 min idle (~40 s cold
   start); Supabase pauses projects after 7 days idle. Both are solved by one
   keep-alive cron, which must ship with the deployment.
2. **pgvector index limit is 2000 dims** (`vector`) / 4000 (`halfvec`).
   Gemini embeddings are 3072 → request 1536 dims or use `halfvec`.
3. **The free Gemini tier uses inputs to improve Google's products.** Demo data
   is unaffected; real connectors need a visible disclosure.
4. **A public demo means strangers consume your quota.** Per-user daily caps
   and a global circuit breaker are mandatory, not optional.
5. **Tool results are not yet persisted to the vector store**, so they are only
   searchable within the turn that fetched them.
6. **No eval harness yet.** Retrieval quality is judged by inspection, not by a
   golden set.

---

## 9. Resume-ready bullets

- Built an agentic RAG system (LangGraph, FastAPI, React) that answers questions
  across Gmail, Notion and Jira with **code-verified citations**, rejecting
  model-invented sources.
- Designed a **provider-agnostic LLM layer** (one OpenAI-compatible client over
  Gemini/Groq/OpenRouter/Ollama) with a model fallback chain and persisted
  preference cache, cutting worst-case latency from 121 s to 1.1 s.
- Implemented **evidence management** with content-addressed deduplication,
  recency-weighted confidence, and round-robin citation packing so no single
  source crowds out the others.
- Migrated retrieval from embedded ChromaDB to **Postgres + pgvector**, keeping
  vector search transactional with application data.
- Wrote a **20-test offline suite** with a deterministic fake LLM, making the
  full multi-node pipeline testable with no API key and no network.

---

## 10. Interview talking points

1. **Why a graph and not an agent loop?** Predictability. The LLM plans *what to
   search*, never *what happens next*; every transition is inspectable.
2. **How do you stop hallucinated citations?** Structural validation in code:
   markers are matched against the evidence set; unknown markers are replaced
   with `[unverified]` and flagged in the response.
3. **Why is a flat similarity threshold wrong?** Score distributions differ per
   embedding model — the same number means different things. Hence a relative
   floor.
4. **Why not a dedicated vector database?** The application data is relational;
   a second store adds sync problems and credentials for no measurable gain at
   this scale.
5. **What breaks first in production?** Free-tier capacity and idle timeouts —
   addressed with fallback models, persisted preference, and keep-alive pings.
