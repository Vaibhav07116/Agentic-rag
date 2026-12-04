# PROGRESS — Agentic RAG System

> Living handoff notes. Read this first when resuming.
> `docs/PROJECT_REPORT.md` is a dated snapshot; this file is always current.

**Last updated:** 2026-12-04
**Repo:** https://github.com/Vaibhav07116/Agentic-rag
**Session:** `ses_df28696c3ffeC3vG6s3IYYnxp9`

```bash
opencode --session ses_df28696c3ffeC3vG6s3IYYnxp9
# or
cd ~/agentic-rag-system && opencode --continue
```

---

## Where this is going

A deployable full-stack web app: React + Vite frontend, FastAPI backend,
Supabase Postgres + pgvector, deployed free on Vercel + Render.

Target: **a public URL where a recruiter asks a question about a seeded demo
workspace and gets a cited answer — no setup, no OAuth, no key of their own.**

---

## ✅ Verified working (2026-12-04)

```
pytest -q (from backend/)      → 20 passed
ruff check .                   → All checks passed
python -m app.cli health       → ok: true, gemini, embeddings 1536-dim
python backend/scripts/init_db.py → 6 tables, pgvector 0.8.2
python backend/scripts/verify_db.py → PGVECTOR STORE OK
```

`verify_db.py` against real Supabase:

```
embedding model : gemini-embedding-001 (api)
upserted        : 3 chunks
query: 'When is the alpha milestone now?'
  0.734  Project X status: The alpha milestone moved from March 1 to April 15...
  0.622  Project X plan: The beta rollout stays in Q4...
  0.461  Lunch: Cafeteria menu for Tuesday...
re-ingest did not duplicate rows; cleanup removed exactly 3.
```

---

## Repository layout

```
backend/
  app/
    core/        config, llm, rag, evidence, memory, orchestrator, utils, devtools
    db/          base, session, models, vector_store (pgvector)
    api/         (empty — FastAPI routers land next)
    connectors/  SourceItem contract + typed stubs
    cli.py       python -m app.cli
  tests/         20 tests, fake LLM, no network
  scripts/       init_db.py, verify_db.py
  pyproject.toml package metadata + ruff/pytest config
docs/PROJECT_REPORT.md
requirements.txt  single pinned dependency list (includes -e ./backend)
```

Install: `.venv/bin/pip install -r requirements.txt`
Run CLI: `.venv/bin/python -m app.cli <command>`
Run tests: `cd backend && ../.venv/bin/python -m pytest`

---

## Decisions locked in

| Decision | Choice | Why |
|---|---|---|
| LLM | Gemini `gemini-3.8-flash` + flash-lite fallback | Free tier; 3.8-flash returns 503 under load |
| Embeddings | `gemini-embedding-001` @ **1536 dims** | 3072 cannot be indexed by pgvector (limit 2000) |
| Database | **Supabase Postgres 17 + pgvector 0.8.2** | Auth + rows + vectors in one free service |
| Vector store | pgvector, cosine, HNSW | Transactional with app data; no second service |
| Backend | FastAPI + SQLAlchemy 2 + psycopg 3 | Sync endpoints, threadpool via Starlette |
| Frontend | React + Vite + TS + Tailwind | Vercel free tier |
| Orchestration | LangGraph `StateGraph` | Explicit flow, parallel fan-out |
| Grounding | No evidence → no answer | Never answer from model priors |
| Demo mode | Seeded workspace, **no OAuth required** | A recruiter must not need to connect anything |

### Environment gotcha (already fixed)

`DATABASE_URL` needed two repairs: the `[ ]` from Supabase's
`[YOUR-PASSWORD]` placeholder had been left in, and the password contained an
`@` that must be percent-encoded as `%40`. Both fixed; connection verified.

---

## Data model

| Table | Purpose |
|---|---|
| `profiles` | Mirror of Supabase auth users (same UUID) |
| `threads` | Conversations, owned by a profile |
| `messages` | Turns; assistant turns store verified citations + confidence |
| `facts` | Long-term memory, unique per (user, key) |
| `chunks` | Text + `vector(1536)` + JSONB metadata; HNSW cosine index |
| `usage_counters` | Per-user daily quota — protects the free LLM key |

`chunks.user_id IS NULL` means "shared demo workspace". Private rows are
filtered inside `PgVectorStore._scope`, the single isolation boundary.

---

## Next steps

1. **FastAPI app** (`app/main.py` + `app/api/`):
   - `GET /health` (db + llm + vector counts)
   - `POST /api/ask` — SSE streaming of the graph's answer
   - `GET/POST /api/threads`, `GET /api/threads/{id}/messages`
   - `GET/POST/DELETE /api/memory` (facts)
   - Supabase JWT verification (JWKS) + `profiles` upsert on first login
   - quota check against `usage_counters` before any LLM call
2. **Demo seed script** — fictional company workspace, ~20 chunks, idempotent.
3. **React frontend** — chat, inline citations, sources panel, memory viewer.
4. **Deploy** — Render (Docker), Vercel, keep-alive cron, README with screenshots.
5. **Alembic** — capture the schema once it stops moving.
6. **Real connectors** — Notion first (official MCP server), then Jira, Gmail.

---

## Known constraints

- Render free sleeps after 15 min (~40 s cold start); Supabase pauses after 7
  days idle. One keep-alive cron must ship with the deployment.
- Free Gemini tier uses inputs to improve Google's products → needs a visible
  disclosure before any real connector.
- `gemini-3.8-flash` 503s frequently; the fallback chain and the persisted
  model preference (30 min TTL) are load-bearing, not cosmetic.
- ChromaDB is still present as the offline store; remove it once pgvector
  covers the tests.

---

## History

- **2026-11-27** — rewrote the broken original; graph verified offline.
- **2026-11-29** — document retrieval wired into the answer path; relevance
  floor made scale-aware; model fallback latency 121 s → 1.1 s.
- **2026-11-30** — first commit pushed to GitHub.
- **2026-12-04** — backend package restructure; Supabase + pgvector data layer
  verified end to end.
