# PROGRESS — Agentic RAG System

> Living handoff notes. Read this first when resuming.
> `docs/PROJECT_REPORT.md` is a dated snapshot; this file is always current.

**Last updated:** 2026-12-09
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

## ✅ Verified working (2026-12-09)

```
pytest -q (from backend/)          → 117 passed, 20 skipped
RUN_DB_TESTS=1 pytest -q           → 136 passed, 1 skipped (real Supabase)
ruff check .                       → All checks passed
npm run build (from frontend/)      → tsc clean, vite build ok
docker build + docker run          → /health ok:true, DB 17.12, /api/ask 401 without token
python -m app.cli health            → ok: true, gemini, embeddings 1536-dim
python -m evals                    → 25/25, recall 1.00, MRR 0.93, refusal 1.00
alembic upgrade/check              → head a7c1e9d4b260, no new operations detected
```

Alembic baseline `62da29fabc11` captures all six tables, `messages.insufficient`
and the HNSW index. Verified three ways on throwaway databases: a fresh DB
migrates from empty, a legacy `create_all` DB is stamped then checks clean, and
the live Supabase schema reports `No new upgrade operations detected`.

Document upload is now a UI flow, verified in headless Chrome: add a `.txt`/paste
document → listed with its chunk count → ask about it → the answer cites
`UPLOAD / Zebra release plan` → delete removes it (second delete returns 404).
API-level test also confirmed demo documents stay shared and non-deletable.

PDF uploads are parsed server-side with pypdf (no `pdftotext` binary needed in
the image). Pages with no text layer are rendered by pypdfium2 and OCR'd by
Tesseract, installed in the image. Verified in headless Chrome: pick a PDF →
title auto-fills → text is extracted and chunked → ask about it → answer cites
`UPLOAD / lecture11`. Also verified: a 410k-character extraction is rejected
before any embedding call.

OCR was verified inside the production image (Tesseract 5.5.0) rather than the
bare checkout: a rendered image-only PDF produced `NORTHWIND ATLAS CUTOVER`
exactly, and an API run uploaded a scanned Orion review, answered "14 March
2027 … Priya Raman" with `[1] upload / Orion migration review (scan)`, then
deleted it (204). Limits: 180 DPI, 20 OCR pages, 45 s/page, 75 s total.

End-to-end, with real auth and the real model:

```
created Supabase user → signed in → real access token
POST /api/ask   first token 14.3s (cold), citations verified (gmail/notes/notion)
GET  /api/threads, /api/threads/{id}   → user + assistant turn persisted
no token → 401, bad token → 401
```

The UI was driven in headless Chrome with a real session: workspace rendered,
example question answered with inline citation chips, zero runtime errors.
Screenshots: `docs/ui-empty.png`, `docs/ui-answer.png`.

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
    db/          base, session, models, vector_store, repository, memory_store
    api/         auth, schemas, quota, routes_{ask,health,threads,memory,documents}
    connectors/  SourceItem contract + typed stubs
    services.py  shared dependencies (llm, store, session)
    demo_data.py the fictional Northwind Labs workspace (14 documents)
    cli.py       python -m app.cli
    main.py      FastAPI app + lifespan (model warm-up)
  evals/         golden set, metrics, runner (python -m evals)
  tests/         offline suite + real-DB integration suite
  scripts/       init_db.py, verify_db.py, seed_demo.py
  pyproject.toml package metadata + ruff/pytest config
frontend/
  src/
    App.tsx           session gate + workspace layout + ask() stream handling
    components/       AuthGate, Sidebar, Chat, CitationText, SourcesPanel,
                      MemoryPanel, DocumentsPanel, Composer, Drawer, Icons
    lib/              api.ts (SSE over fetch), supabase.ts, types.ts
  vite.config.ts, tsconfig.json, package.json
docs/            PROJECT_REPORT.md + ui-empty.png, ui-answer.png
Dockerfile       production image (python:3.12-slim, non-root)
render.yaml      Render blueprint (Singapore, /health check)
.github/workflows/keepalive.yml
README.md        setup, API, tests, deployment, limitations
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
| Auth | Supabase JWT (ES256/JWKS), guests are real users | One auth path; guest → email keeps history |
| Streaming | SSE over `fetch`, not EventSource | EventSource cannot POST or send a bearer token |
| DB host | Supavisor pooler, **IPv4** | Direct host is IPv6-only; Render/Docker have no route |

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

Deployment is the only thing between this and the goal (a public URL a
recruiter can open). The eval harness is built and passing.

1. **Push** — `main` is ahead of `origin/main`; the user runs `git push`
   (no stored credentials in this environment).
2. **Render**: New + → Blueprint → this repo. Provide `LLM_API_KEY`,
   `DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_ANON_KEY`. `/health` is the check.
3. **Vercel**: import repo, root `frontend`, set `VITE_SUPABASE_URL`,
   `VITE_SUPABASE_ANON_KEY`, `VITE_API_URL` (Render URL).
4. **Wire the two together**: set Render `API_CORS_ORIGINS` to the Vercel URL;
   set the repo variable `API_URL` to the Render URL for the keep-alive cron.
5. **Enable guest sign-in** in Supabase (Authentication → Sign In / Providers →
   Anonymous sign-ins). Without it the landing page's main button errors.
6. After both are live: repeat the headless-Chrome check against production.

Next feature: real connectors (Notion → Jira → Gmail), with the free-Gemini
data-use disclosure already on the auth screen.
Schema changes are now migration-first (`backend/migrations/`).

---

## Known constraints

- Render free sleeps after 15 min (~40 s cold start); Supabase pauses after 7
  days idle. One keep-alive cron must ship with the deployment.
- OCR on the free instance is slow. The 20-page / 75-second cap is a product
  limit, not a bug: larger scans must be split into separate uploads.
- Free Gemini tier uses inputs to improve Google's products → needs a visible
  disclosure before any real connector.
- `gemini-3.8-flash` 503s frequently; the fallback chain and the persisted
  model preference (30 min TTL) are load-bearing, not cosmetic.
- Hybrid retrieval fuses a Postgres full-text ranking with pgvector, so the
  `chunks.search_vector` column and its GIN index must exist. If the migration
  has not run, retrieval logs a warning and falls back to vectors only.
- Numeric verification is deliberately literal: a figure the answer states must
  appear in retrieved evidence. Dates, times, citation markers and identifiers
  are excluded, but a unit conversion ("1.2k" vs "1200") is treated as
  unsupported.

---

## History

- **2026-11-27** — rewrote the broken original; graph verified offline.
- **2026-11-29** — document retrieval wired into the answer path; relevance
  floor made scale-aware; model fallback latency 121 s → 1.1 s.
- **2026-11-30** — first commit pushed to GitHub.
- **2026-12-04** — backend package restructure; Supabase + pgvector data layer
  verified end to end.
- **2026-12-04** — FastAPI layer (JWT, SSE, threads, memory, quota, documents),
  demo seed, integration suite.
- **2026-12-04** — React + Vite UI complete and driven in headless Chrome with a
  real session; Docker image built and run; Render blueprint, Vercel config and
  keep-alive cron added; README written.
- **2026-12-04** — eval harness (22 cases, no LLM judge). It immediately found
  three real defects: stub connectors fabricating citable evidence (now off by
  default), titles missing from the embedding, and relevance buried by
  source round-robin ordering. Also fixed a reseed that could empty the
  workspace, and batched vector writes after the pooler dropped a 420 KB
  INSERT.
- **2026-12-04** — Alembic baseline captured (`62da29fabc11`): all six tables,
  `messages.insufficient`, the HNSW index and the `vector` extension.
  `init_db.py` is now a thin wrapper that upgrades a fresh DB, stamps a legacy
  `create_all` DB and no-ops when current. Verified on throwaway databases and
  `alembic check` reports no drift against the live Supabase schema.
- **2026-12-04** — document library: uploads now carry a `doc_id`, the sidebar
  has a Documents panel (paste text or pick `.txt`/`.md`), and
  `DELETE /api/documents/{doc_id}` removes one upload. Demo documents are
  listed as shared and cannot be deleted. Verified end to end in headless
  Chrome (upload → cited answer → delete, zero runtime errors).
- **2026-12-04** — PDF uploads. The browser now sends the file as multipart and
  the server extracts its text with pypdf (pure Python, no OS package), so PDF
  bytes are never decoded as UTF-8 mojibake. Limits: 20 MB, 300 pages, 400k
  extracted characters; scanned PDFs return 422 instead of indexing nothing.
  Embeddings now batch 64 inputs per request for long documents. Verified in
  headless Chrome and against the API (happy path, scan, over-limit).
- **2026-12-05** — scanned PDF OCR. Pages without a text layer are rendered by
  pypdfium2 at 180 DPI and read by Tesseract (`pytesseract`); the Docker image
  installs `tesseract-ocr` + English data. Extraction moved off the event loop
  (`run_in_threadpool`). Limits (20 pages, 45 s/page, 75 s total) keep a free
  0.1-CPU instance from hanging a request; mixed PDFs still index their text
  pages if OCR is unavailable. Verified inside the built image and through the
  real API with a real user: upload → cited answer → delete.
- **2026-12-05** — UI redesign. The slate/indigo admin look was replaced with a
  monochrome black system: Geist + Geist Mono, a black canvas with a faint grid,
  hairline borders, white primary actions and a drifting spotlight behind the
  hero and auth screens. Rebuilt the sidebar, chat/empty state, composer,
  citation chips, sources rail, and both drawers (new shared `Drawer`
  component), plus a full icon set. Added a working ⌘K shortcut for a new
  conversation. Verified at 1440px and 390px in headless Chrome — auth,
  workspace, answer with citations, documents drawer, mobile sidebar — with
  zero runtime errors. `docs/ui-*.png` refreshed.
- **2026-12-04** — follow-up context. Retrieval used to run on the raw
  follow-up text while memory was only loaded *after* retrieval, so a question
  like "how many of those are worth 4 credits?" matched every programme. A new
  first node, `load_context`, loads the thread's turns and prepends the last
  three user questions to `search_query` (capped at 300 chars each). The answer
  prompt still gets the raw question plus the conversation context. Measured
  with real embeddings: the 24BCE score rose 0.652 → 0.824 and the gap over
  24BAI widened 0.037 → 0.081; the follow-up answered `4 [1].` and cited only
  24BCE. Added `tests/test_conversation_context.py` (4 tests).
- **2026-12-09** — retrieval and quota hardening (Problems 1–4). Chunk ids now
  include the owner (`shared`, user id, or user:thread) and a data migration
  rewrote existing ids in place; tool selection asks the planner LLM over
  registry descriptions, validates names, caps at four and falls back to
  keywords; a read-only ERP connector is registered only when
  `USE_ERP_TOOL=true`; failed generations refund the daily quota while refusals
  do not, and `TRUSTED_PROXY_COUNT` reads client addresses from the right of
  `X-Forwarded-For`.
- **2026-12-09** — numeric grounding (Problem 5). `_verify` extracts figures
  from the answer, normalises commas, currency and percent signs, ignores
  dates/times/citation markers/identifiers, and flags anything absent from the
  evidence. Flagged answers get a short note, `unsupported_numbers` in the
  result and SSE `done` payload, and confidence capped at 0.4.
- **2026-12-09** — hybrid retrieval (Problem 6a). Alembic adds a generated
  `search_vector` with a GIN index; `PgVectorStore` fuses the lexical ranking
  with the vector ranking by reciprocal rank fusion. New eval cases cover
  `PAY-88`, `ATLAS-160` and `SKU-4471`. Live eval kept recall and refusal at
  1.00; MRR 0.94 on the original cases.
- **2026-12-09** — chunking and dependency cleanup (Problems 6b/6c). Chunks end
  at paragraph, sentence or word boundaries rather than arbitrary spaces, and
  the ChromaDB package/settings were removed; the offline store is now a small
  in-process cosine implementation. Production continues to use pgvector.
