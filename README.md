# Atlas — Agentic RAG with verified citations

Ask questions across Gmail, Notion, Jira and uploaded documents. Every factual
claim comes back with a citation, and **the server checks that the citation is
real**: markers the model invents are replaced with `[unverified]`, and when no
evidence is retrieved the system refuses to answer instead of falling back on
the model's priors.

A live demo is deployed on free tiers; the workspace is seeded with fictional
company data, so no OAuth or API key is needed to try it.

![Empty state](docs/ui-empty.png)

![Answer with citations](docs/ui-answer.png)

---

## What makes it different from a chatbot over documents

1. **Citations are verified in code.** The model writes prose; a validator
   matches every `[n]` marker against the evidence that was actually retrieved.
   Unknown markers become `[unverified]` and the response is flagged.
2. **No evidence means no answer.** If retrieval returns nothing above the
   relevance floor, the graph returns a refusal. There is no "general
   knowledge" fallback, because that is exactly where hallucinations start.
3. **The model never chooses what happens next.** It plans *what to search for*;
   a fixed LangGraph state machine decides *which step runs*. Every transition
   is inspectable and testable.
4. **Retrieval is transactional with the application data.** Vectors live in
   Postgres via pgvector, not in a separate vector database, so deleting a
   thread or re-ingesting a document is one transaction.
5. **Quota is part of the product.** The public demo runs on a free LLM key, so
   a per-user daily quota and a per-IP ceiling are enforced before any model
   call.

---

## Architecture

```
question
   │
   ▼
decompose ──► select_tools ──► execute_tools (Gmail, Notion, Jira in parallel)
                                   │
                                   ▼
                          retrieve_documents (pgvector, cosine + HNSW)
                                   │
                                   ▼
                          collect_evidence (dedupe, score, filter)
                                   │
                                   ▼
                          build_context (round-robin citation packing)
                                   │
                                   ▼
                          generate_answer (streamed token by token)
                                   │
                                   ▼
                          verify (code rejects invented markers)
                                   │
                                   ▼
                          finalize (persist turn + citations)
```

Nine nodes, explicit edges, no open-ended agent loop.

| Layer | Choice | Why |
|---|---|---|
| Orchestration | LangGraph `StateGraph` | Explicit flow, parallel fan-out, easy to test |
| LLM | Any OpenAI-compatible provider | Gemini free tier by default; Groq, OpenRouter, Ollama, custom via config |
| Model resilience | Ordered fallback chain + persisted preference | Free tiers return 503 under load; a hung primary used to cost 51 s |
| Embeddings | `gemini-embedding-001` truncated to 1536 dims | 3072 cannot be indexed by pgvector (limit 2000) |
| Database | Supabase Postgres 17 + pgvector 0.8 | Auth, rows and vectors in one free service |
| Backend | FastAPI + SQLAlchemy 2 + psycopg 3 | Sync endpoints in Starlette's threadpool; SSE for streaming |
| Frontend | React 19 + Vite + TypeScript + Tailwind 4 | Free static hosting on Vercel |
| Auth | Supabase JWT (ES256 via JWKS) | Guest sessions are real users; one auth path for everyone |

### The graph and the stream share one definition

`orchestrator.py` declares the pipeline once as a list. The LangGraph graph is
built from it, and the SSE path walks the same list — it stops after
`build_context`, streams the answer, then runs `verify` and `finalize`. Adding a
node cannot make the two paths diverge silently, and a test asserts they agree.

### Reading a remote database efficiently

Against Supabase, a naive read cost three round trips (BEGIN, SELECT, COMMIT).
Reads now run on an `AUTOCOMMIT` connection: one round trip, which is simply
correct for a SELECT. The integration suite caught the ORM-result pitfall this
introduces (a Core connection returns columns, not entities).

---

## Local setup

**Prerequisites:** Python 3.12, Node 20+, a free Supabase project.

```bash
git clone https://github.com/Vaibhav07116/Agentic-rag.git
cd Agentic-rag

python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env          # fill in the values below
```

### Environment

| Variable | Where to find it |
|---|---|
| `LLM_API_KEY` | [Google AI Studio](https://aistudio.google.com/apikey) (free) |
| `DATABASE_URL` | Supabase → Project Settings → Database → Connection string → **URI** |
| `SUPABASE_URL` | Supabase → Project Settings → API |
| `SUPABASE_ANON_KEY` | Supabase → Project Settings → API (publishable key) |

`DATABASE_URL` notes:

- Percent-encode special characters in the password (`@` → `%40`).
- Supabase's **direct** host is IPv6-only for many projects. Render and Docker
  have no IPv6 route, so use the **Supavisor pooler** host instead:
  `postgresql://postgres.<ref>:<password>@aws-1-<region>.pooler.supabase.com:5432/postgres`
  (session mode, port 5432 — it supports prepared statements).

### Database and demo data

```bash
.venv/bin/python backend/scripts/init_db.py     # extension + 6 tables
.venv/bin/python backend/scripts/seed_demo.py   # 7 fictional documents
```

### Run

```bash
# terminal 1 — API
cd backend && ../.venv/bin/uvicorn app.main:app --reload --port 8000

# terminal 2 — UI
cd frontend
cp .env.example .env.local     # VITE_SUPABASE_URL, VITE_SUPABASE_ANON_KEY
npm install && npm run dev
```

Open http://localhost:5173.

**One dashboard setting is required:** Supabase → Authentication → Sign In /
Providers → **Anonymous sign-ins → Enable**. Without it the "Try the demo"
button returns `anonymous_provider_disabled`. Email magic links work
independently but are rate-limited on the free tier.

---

## API

Every endpoint requires `Authorization: Bearer <supabase access token>` except
`/health`.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/health` | DB check, chunk counts, model config (also the keep-alive target) |
| `POST` | `/api/ask` | Ask a question; returns `text/event-stream` |
| `GET`/`POST` | `/api/threads` | List / create conversations |
| `GET`/`DELETE` | `/api/threads/{id}` | History / delete |
| `GET`/`POST` | `/api/memory` | Long-term facts |
| `DELETE` | `/api/memory/{key}` | Forget a fact |
| `GET`/`POST` | `/api/documents` | List / ingest text |

`POST /api/ask` event sequence:

```
{"type":"thread","thread_id":"…"}          once
{"type":"sources","sources":[…]}           evidence found, before generation
{"type":"token","text":"The "}             many
{"type":"done","result":{…}}               verified answer + citations
```

The `done` event is authoritative: tokens are the raw draft, `result.answer` is
the version whose citation markers passed verification.

---

## Tests

```bash
cd backend
../.venv/bin/python -m pytest                     # 30 offline tests, no key, no network
RUN_DB_TESTS=1 ../.venv/bin/python -m pytest      # + 9 tests against real Postgres
../.venv/bin/python -m ruff check .
```

The offline suite uses a deterministic `FakeLLM`, so the full nine-node graph
runs in about two seconds. The integration suite exercises the real database,
pgvector, JWT claims and SSE serialisation; it creates and deletes one
throwaway user.

---

## Deployment (free tier)

### 1. Render — API

The repository includes a `render.yaml` blueprint and a `Dockerfile`.

- Render → **New +** → **Blueprint** → select this repo.
- Provide the secret environment variables it prompts for:
  `LLM_API_KEY`, `DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_ANON_KEY`.
- Set `API_CORS_ORIGINS` to the Vercel URL once it exists
  (e.g. `https://atlas-rag.vercel.app`).
- Region is set to **Singapore**, the closest Render region to the Supabase
  project (AWS Tokyo). Change both if your project lives elsewhere.

Or manually: **New +** → **Web Service** → Docker → root `Dockerfile`,
health check path `/health`.

### 2. Vercel — UI

- Vercel → **Add New** → **Project** → import the repo.
- **Root directory:** `frontend`
- Framework preset: Vite (build `npm run build`, output `dist`)
- Environment variables:
  - `VITE_SUPABASE_URL`
  - `VITE_SUPABASE_ANON_KEY`
  - `VITE_API_URL` — the Render URL, no trailing slash

### 3. Keep-alive

Render's free tier sleeps after ~15 minutes; Supabase pauses free projects after
7 days without a query. `.github/workflows/keepalive.yml` pings `/health` every
10 minutes, which performs a real database query.

Set the repository variable **`API_URL`** (Settings → Variables → Actions) to
the Render URL. Without it the workflow exits cleanly and does nothing.

### Free-tier realities

- **Render cold start:** ~40 s after 15 minutes idle. The app warms the model in
  a background thread on boot.
- **Supabase pause:** prevented by the keep-alive above.
- **LLM quota:** shared by every visitor. The per-user and per-IP caps exist for
  this reason; raise them deliberately, not casually.
- **Email magic links:** Supabase's built-in SMTP is rate-limited; guest
  sessions are the intended demo path.

---

## Project layout

```
backend/
  app/
    core/        config, llm, rag, evidence, memory, orchestrator, utils
    db/          models, session, repository, pgvector store, memory adapter
    api/         auth, routes (health, ask, threads, memory, documents), quota
    connectors/  source contract + typed stubs
    cli.py       python -m app.cli {selftest,health,ask,chat,search,ingest,memory}
    main.py      FastAPI app
  tests/         offline suite + DB integration suite
  scripts/       init_db, seed_demo, verify_db
frontend/
  src/           App, components, API client, Supabase client
docs/            project report + screenshots
Dockerfile       production image
render.yaml      Render blueprint
```

---

## Honest limitations

- **The Gmail/Notion/Jira connectors are typed stubs.** They return realistic
  mock items behind a stable contract; real OAuth connectors are the next
  phase. The retrieval, citation and streaming machinery is real.
- **The per-IP limiter is in-process.** It assumes one API instance, which is
  what the free tier provides. Horizontal scaling needs Redis or Postgres.
- **The free Gemini tier may use inputs to improve Google's products.** Demo
  data is fictional; do not connect a real mailbox without disclosing that.
- **Retrieval quality is judged by inspection, not a golden set.** An eval
  harness is the main missing piece on the quality side.
- **Tool results are not persisted to the vector store**, so they are only
  searchable within the turn that fetched them.

---

## Engineering notes

`docs/PROJECT_REPORT.md` records the baseline, the ten bugs found by running the
system, and the measured results. `PROGRESS.md` is the current handoff.
