# PROGRESS — Agentic RAG System

> Handoff notes. Read this first when resuming.

**Last updated:** 2026-11-29
**OpenCode session:** `ses_df28696c3ffeC3vG6s3IYYnxp9`

```bash
opencode --session ses_df28696c3ffeC3vG6s3IYYnxp9
# or
cd ~/agentic-rag-system && opencode --continue
```

---

## ✅ Status: working end to end with real Gemini

```
$ .venv/bin/python main.py health
{
  "ok": true,
  "provider": "gemini",
  "configured_model": "gemini-3.8-flash",
  "active_model": "gemini-flash-lite-latest",
  "latency_ms": 3143,
  "embeddings": "api (gemini-embedding-001)"
}

$ .venv/bin/python main.py selftest --llm
  [PASS] config  [PASS] evidence  [PASS] memory
  [PASS] vector_store  [PASS] graph  [PASS] llm

$ .venv/bin/python -m pytest -q        → 20 passed
$ .venv/bin/python -m ruff check .     → All checks passed
$ .venv/bin/python main.py selftest --llm → all PASS, 2.4s
```

### The RAG path is now closed (2026-11-29)

`ingest` used to write into Chroma that no answer could ever cite. There is now
a `retrieve_documents` node between `execute_tools` and `collect_evidence`.
Verified live:

```
$ main.py ask "When is the alpha milestone now and why did it move?"
The alpha milestone is now scheduled for April 15 [1]. Previously, it was
set for March 1 [1]. ... the vendor delivered the authentication module
three weeks late [1].

Sources
  [1] notes: /tmp/opencode/notes.md

  · Retrieved 1 document chunk(s) from the vector store.
  · Collected 4 evidence items.
```

**Bug found by the new test:** a fixed relevance threshold (0.35) silently
dropped a *correct* match. Cause: score scales differ per embedder —
`gemini-embedding-001` puts unrelated pairs near 0.5, the hashing fallback
near 0.0. A single absolute cutoff cannot work for both. The filter is now
absolute (`MIN_DOCUMENT_SCORE=0.1`) **plus** relative (must be ≥ 50% of the
best hit, `DOCUMENT_RELATIVE_FLOOR=0.5`), which adapts to the active embedder.

---

## ⚠️ Two incidents, both resolved

### 1. Files were reverted on 2026-11-25

The Nov-25 rewrites of `config.py`, `llm.py`, `rag.py` and `orchestrator.py`
were overwritten by an older Gemma/Ollama version. `evidence.py` and
`memory.py` survived. On 2026-11-27 the coherent set was re-applied and
verified. Old versions are in `.backup-2026-11-27/`.

**Still not done: `git init`.** Do this before the next big edit.

### 2. `gemini-3.8-flash` is capacity-constrained on the free tier

Real response from Google:

```
503 UNAVAILABLE
"This model is currently experiencing high demand.
 Spikes in demand are usually temporary."
```

Not a config or billing problem — the model is simply saturated. Verified live:

| Model | Result |
|---|---|
| `gemini-3.8-flash` | 503 / timeout |
| `gemini-flash-latest` | timeout |
| `gemini-3.6-flash` | timeout |
| `gemini-3.5-flash-lite` | OK (~1.4s) |
| `gemini-flash-lite-latest` | OK (~1.1s) |

**Fix:** `LLMClient` now has a fallback chain. Primary stays
`gemini-3.8-flash`; on 429/503/timeout it walks
`LLM_FALLBACK_MODELS` (default `gemini-flash-lite-latest,gemini-3.5-flash-lite`).

**Second fix (2026-11-29): the fallback was too slow.** A one-shot CLI run
started cold, waited the full request timeout on the dead primary, then fell
back — measured **121 s** for `main.py health`. Three changes:

| Change | Effect |
|---|---|
| `REQUEST_TIMEOUT_S` 120 → 45 | a saturated model fails fast instead of hanging |
| Preferred model persisted to `MODEL_STATE_PATH` (`data/model_state.json`), TTL 30 min | a new process starts on the model that last worked |
| `_model_chain` keeps the full chain behind the preferred model | a remembered fallback can never become a single point of failure |

Measured after: cold run 5.8 s, warm run **1.1 s**, full `ask` 5.1 s.

---

## What this project is

Agentic RAG over live data (Gmail / Notion / Jira) + short/long-term memory,
producing answers with verified citations.

```
query → decompose → select tools → retrieve (parallel) → collect evidence
      → pack context → generate → verify citations → finalize
```

---

## Decisions locked in

| Decision | Choice | Why |
|---|---|---|
| LLM | **Free API, not local** | Local `gemma4` (8B, 9.6 GB) hangs the machine |
| Provider | **Gemini, `gemini-3.8-flash`** | Free tier, 1M context, strong JSON + agentic work |
| Resilience | **Fallback chain → flash-lite, remembered across runs** | 3.8-flash 503s under load; lite answers in ~1s |
| Embeddings | **`gemini-embedding-001`**, 3072 dims | Same key, no torch, verified working |
| Client | `openai` SDK + configurable `base_url` | One code path for every provider |
| Thinking | `REASONING_EFFORT=low` | Gemini 3+ cannot disable thinking; tokens are billed |
| Orchestrator | LangGraph 1.2 `StateGraph` | Explicit, inspectable, parallel fan-out |
| Vector store | ChromaDB embedded, **cosine** | No server; collection keyed by embedding model |
| Python | 3.12 in `.venv` | 3.14 lacks wheels for parts of the stack |
| Grounding | No evidence → no answer | Never fall back to "general knowledge" |
| Doc relevance | absolute floor + 50% of best hit | Score scales differ per embedder; one absolute cutoff drops correct matches |

### Verified against live docs (2026-11-27)

- `gemini-3.8-flash` **is** on the free tier (input and output free).
- `text-embedding-004` is gone; current text embeddings are
  `gemini-embedding-001` (text) / `gemini-embedding-2` (multimodal).
- OpenAI compatibility: `https://generativelanguage.googleapis.com/v1beta/openai/`
- Gemini 3/4 cannot disable thinking; use `reasoning_effort`.
- Free tier: **inputs are used to improve Google's products** — privacy
  caveat before connecting real Gmail/Notion/Jira.
- The `client.interactions.create(...)` shape in Google's newer snippets is
  the **native `google-genai` SDK**, not the OpenAI-compat path. We stay on
  the compat path for portability.

---

## State of the code

| File | Notes |
|---|---|
| `config.py` | pydantic-settings; presets; `reasoning_effort`; `llm_fallback_models` |
| `llm.py` | `LLMClient`: model fallback chain, retries, JSON extraction, chat/embed, hashing fallback |
| `rag.py` | chunking, cosine Chroma store, idempotent upsert |
| `evidence.py` | content-addressed evidence, recency scoring, round-robin numbering across sources |
| `memory.py` | short-term window, long-term JSON store, atomic saves |
| `orchestrator.py` | compiled graph, parallel tools, vector retrieval node, code-verified citations, memory in prompt |
| `main.py` | CLI: `selftest`, `health`, `ask`, `chat`, `search`, `ingest`, `memory` |
| `utils.py` | self-tests run in temp dirs; never touches real data |
| `connectors/` | `SourceItem` + `Connector` protocol; gmail/notion/jira raise `NotImplementedError` |
| `tests/` | 20 pytest tests + `FakeLLM` + `helpers.make_orchestrator` (offline, temp Chroma) |
| `requirements.txt` | pinned |
| `.env.example`, `.gitignore` | present |

**Note:** the old `mcp/` package was deleted. It contained only empty files
and would have shadowed the official `mcp` SDK on import.

---

## Commands

```bash
cd ~/agentic-rag-system

.venv/bin/python main.py health                 # provider + model + embeddings
.venv/bin/python main.py ask "question" --logs   # one-shot
.venv/bin/python main.py chat                    # interactive, memory persists
.venv/bin/python main.py search "query"          # inspect vector retrieval
.venv/bin/python main.py ingest notes.md         # add a file to the vector store
.venv/bin/python main.py memory list             # long-term facts
.venv/bin/python main.py selftest --llm          # full component check

.venv/bin/python -m pytest -q
.venv/bin/python -m ruff check . --exclude .venv,.backup-2026-11-27
```

---

## Next steps

1. **`git init && git commit`** — the single highest-value action right now.
2. Real connectors, in this order (official remote MCP servers exist for all
   three; each replaces one `TOOL_REGISTRY` mock behind the same shape):
   Notion → Jira → Gmail.
3. Clarification gate (`interrupt()`) when the query is ambiguous.
4. Golden-set eval harness (questions with known answer sources).

---

## Design debt (deliberate)

- `TOOL_REGISTRY` holds mocks; connectors are typed stubs.
- No clarification gate yet.
- No LangGraph checkpointer; conversation state lives in `MemoryManager`.
- No eval harness.
- Live tool results are not persisted into the vector store, so they are only
  searchable within the turn that fetched them.
- The phase-1 architecture doc exists only in chat, not in `docs/`.
