# Atlas — Agentic RAG with verified citations

Ask questions across Gmail, Notion, Jira and uploaded documents. Every factual
claim comes back with a citation, and **the server checks that the citation is
real**: markers the model invents are replaced with `[unverified]`, and when no
evidence is retrieved the system refuses to answer instead of falling back on
the model's priors.

The repository includes a fictional demo workspace and deployment configuration.
Production URLs and optional provider connections depend on the environment
being configured; see the [detailed project and interview guide](docs/PROJECT_GUIDE.md).

![Empty state](docs/ui-empty.png)

![Answer with citations](docs/ui-answer.png)

---

## What makes it different from a chatbot over documents

1. **Citations are verified in code.** The model writes prose; a validator
   matches every `[n]` marker against the evidence that was actually retrieved.
   Unknown markers become `[unverified]` and the response is flagged.
2. **No evidence means no answer.** If retrieval returns nothing above the
   relevance floor, the graph returns a refusal. If evidence exists but does
   not answer the question, the model must open with `INSUFFICIENT_EVIDENCE`;
   the server strips that sentinel and flags the turn, so a refusal is a
   machine-checkable outcome rather than a turn of phrase. There is no
   "general knowledge" fallback, because that is where hallucinations start.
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
load_context (conversation memory; enrich the retrieval query)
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

Ten nodes, explicit edges, no open-ended agent loop.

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

### Follow-up questions keep their subject

A follow-up like *"how many of those are worth 4 credits?"* has no program name
in it. If it were embedded on its own, the vector search would match every
programme and the model would answer from the wrong rows. `load_context` runs
first: it loads the thread's recent turns and prepends the last three **user**
questions to the retrieval query. The answer prompt still receives the raw
question, and the earlier turns travel separately as conversation context. It
is a string join, not an extra model call, so it adds no latency and cannot
fail.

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

### Google sign-in (optional)

Google login is handled by Supabase, not by the FastAPI app. Each deployment
needs its own Google OAuth client:

1. **Google Cloud Console → APIs & Services → OAuth consent screen**: choose
   *External*, set an app name and support email, and add your Google account
   under **Test users** while the app is in *Testing*.
2. **Credentials → Create credentials → OAuth client ID → Web application**:
   - Authorized JavaScript origin: `http://localhost:5173`
   - Authorized redirect URI:
     `https://<project-ref>.supabase.co/auth/v1/callback`
3. **Supabase → Authentication → Providers → Google**: enable the provider and
   paste the client ID and secret. The callback URL shown there must match the
   redirect URI above.
4. Reload the app. The Google button stays disabled until
   `GET /auth/v1/settings` reports `external.google = true`.

Login only asks for `openid`, `email` and `profile`. The Gmail connector below
is a separate consent and is not enabled by this step.

### Gmail connector (optional)

Gmail is real and read-only, but it stays off until all of these are set:

- `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` in `.env`, with
  `http://localhost:5173/api/integrations/google/callback` added to the same
  Google OAuth client's authorized redirect URIs.
- `TOKEN_ENCRYPTION_KEY` (generated once; losing it means users reconnect).
- `SENSITIVE_LLM_API_KEY` for a no-training provider (Groq by default), because
  mailbox content must never go to a provider that trains on inputs.

The Connections panel lets each user choose the timezone used for Gmail date
questions. Exact one-day count questions page through matching message IDs
instead of fetching a small sample of email bodies. Counts exclude spam, trash
and drafts; a “received” count also excludes sent mail.

While the OAuth app is in *Testing*, only test users can connect, and
`gmail.readonly` is a restricted scope: public use needs Google verification
and likely a CASA assessment.

### Notion and Jira connectors (optional)

Both connectors use per-user OAuth, request read-only access, and store only
encrypted provider credentials. Source content is fetched for the current
question and is not copied into the vector database. Register these exact
callback URLs with the providers and configure the matching server variables:

- Notion: `NOTION_CLIENT_ID`, `NOTION_CLIENT_SECRET`, and
  `NOTION_OAUTH_REDIRECT_URI` (`http://localhost:5173/api/integrations/notion/callback` locally).
- Jira Cloud: `JIRA_CLIENT_ID`, `JIRA_CLIENT_SECRET`, and
  `JIRA_OAUTH_REDIRECT_URI` (`http://localhost:5173/api/integrations/jira/callback` locally).
- Both require `TOKEN_ENCRYPTION_KEY` and `SENSITIVE_LLM_API_KEY`. Connectors
  stay unavailable when the no-training answer model is not configured.

Notion can search pages shared with its integration. Jira searches issues visible
to the authorizing Atlassian account across up to five accessible Jira sites.
The user can disconnect either provider in Connections; this deletes the local
encrypted credential. Provider consent can also be revoked in the provider's
account settings.

### Database and demo data

```bash
.venv/bin/python backend/scripts/init_db.py     # create or migrate the schema
.venv/bin/python backend/scripts/seed_demo.py   # 14 fictional documents
```

`init_db.py` is a thin wrapper around Alembic. An empty database gets
`alembic upgrade head`; a database created before migrations existed is stamped
at the baseline revision and then upgraded; a current database is a no-op. The
schema lives in `backend/migrations/versions/`, so there is only one source of
DDL truth.

To change the schema, edit `app/db/models.py` and generate a revision:

```bash
cd backend
../.venv/bin/alembic revision --autogenerate -m "add x"
../.venv/bin/alembic upgrade head
../.venv/bin/alembic check          # fails if the DB has drifted from the models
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
| `GET`/`POST` | `/api/documents` | List / ingest text (private to the user) |
| `POST` | `/api/documents/pdf` | Upload a PDF; text layer is read, scans are OCR'd |
| `DELETE` | `/api/documents/{doc_id}` | Remove one upload and all its chunks |

`POST /api/ask` event sequence:

```
{"type":"thread","thread_id":"…"}          once
{"type":"sources","sources":[…]}           evidence found, before generation
{"type":"token","text":"The "}             many
{"type":"done","result":{…}}               verified answer + citations
```

The `done` event is authoritative: tokens are the raw draft, `result.answer` is
the version whose citation markers passed verification.

### PDFs and scans

`POST /api/documents/pdf` accepts multipart uploads up to 20 MB. Text layers are
read with `pypdf`; pages without one (scans, photos, screenshots) are rendered
with `pypdfium2` and OCR'd by Tesseract, which the Docker image installs. The
result is chunked and embedded exactly like pasted text.

OCR is deliberately bounded so a free 0.1-CPU instance cannot hang a request:
180 DPI, at most 20 pages per upload, 45 s per page and a 75 s total budget.
The knobs are `OCR_ENABLED`, `OCR_LANGUAGES` (the image ships `eng`),
`OCR_DPI`, `OCR_MAX_PAGES`, `OCR_PAGE_TIMEOUT_S` and `OCR_TIME_BUDGET_S`.
Larger scans should be split into separate uploads.

---

## Tests

```bash
cd backend
../.venv/bin/python -m pytest                     # 54 offline tests, no key, no network
RUN_DB_TESTS=1 ../.venv/bin/python -m pytest      # + 9 tests against real Postgres
../.venv/bin/python -m ruff check .
```

The offline suite uses a deterministic `FakeLLM`, so the full nine-node graph
runs in about two seconds. The integration suite exercises the real database,
pgvector, JWT claims and SSE serialisation; it creates and deletes one
throwaway user.

### Evaluation

```bash
cd backend
../.venv/bin/python -m evals              # 22 questions against the real model + database
../.venv/bin/python -m evals --offline    # harness check, no network
```

The golden set (`evals/golden.py`) pairs questions with the documents that must
be retrieved, plus four questions the corpus cannot answer. Nothing is graded
by another model: every number comes from what the pipeline actually returned.

Latest run over the 13-document demo workspace:

| Metric | Result | Meaning |
|---|---|---|
| recall@k | **1.00** | every expected document was retrieved |
| MRR | **0.94** | the right document was usually ranked first |
| refusal accuracy | **1.00** | all four unanswerable questions were refused |
| citation coverage | **1.00** | every answer sentence carried a marker |
| invalid markers | **0** | no invented citation survived verification |
| latency p50 / p95 | **6.7 s / 27 s** | p95 is a saturated primary timing out before the fallback |

Two failures in the first run were real bugs, not model noise, and both are
fixed: titles were not embedded (so a ticket id like `ATLAS-155` matched
nothing), and evidence was ordered by source round-robin, which buried the
relevant document at position four. A third was the golden set being too
strict: the handover notes answer the `ATLAS-142` question just as well as the
ticket does.

This is a regression harness on a small corpus, not a benchmark. It says the
retrieval and grounding paths work and stay working; it does not prove
answer quality on an arbitrary mailbox.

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
    demo_data.py the fictional Northwind Labs workspace (14 documents)
    main.py      FastAPI app
  evals/         golden set, scoring, runner (python -m evals)
  migrations/    Alembic environment + schema revisions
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

- **Notion and Jira require provider OAuth configuration.** Their real read-only
  connectors are **off until configured and connected** (`USE_MOCK_CONNECTORS=false`). Gmail is different: it is a
  real, read-only OAuth connector, disabled until the credentials and the
  no-training provider are configured.
- **The per-IP limiter is in-process.** It assumes one API instance, which is
  what the free tier provides. Horizontal scaling needs Redis or Postgres.
- **The free Gemini tier may use inputs to improve Google's products.** Demo
  data is fictional. Gmail answers deliberately use a separate no-training
  provider and stay disabled if it is not configured.
- **The eval set is small.** 25 cases over 14 documents catches regressions
  and grounding failures, but it is not a benchmark of answer quality.
- **Citation support is checked structurally, not semantically.** The server
  proves a marker points at retrieved evidence; it does not prove the
  sentence is entailed by that evidence. That needs an entailment model and
  is deliberately out of scope.
- **OCR is bounded, and it is not a document parser.** Tesseract handles printed
  text; handwriting, dense tables and badly rotated scans come out poorly, and
  uploads over the OCR page/time budget must be split. The image ships English
  trained data only.
- **Tool results are not persisted to the vector store**, so they are only
  searchable within the turn that fetched them.

---

## Engineering notes

`docs/PROJECT_REPORT.md` records the baseline, the ten bugs found by running the
system, and the measured results. `PROGRESS.md` is the current handoff.
