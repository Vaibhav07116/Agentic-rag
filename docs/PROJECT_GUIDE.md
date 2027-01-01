# Atlas Agentic RAG — Project and Interview Guide

This guide explains the application as implemented in this repository. It is
intended both as a technical map for contributors and as preparation for
explaining the project in an interview. Provider credentials and deployment
secrets are intentionally not included.

> **Implementation note:** this repository has active, uncommitted project
> changes. Re-check the code before quoting test totals or claiming that a
> provider integration or production deployment has been verified. The older
> [`PROGRESS.md`](../PROGRESS.md) predates much of the current connector work.

## 1. Project summary

**Atlas** is an authenticated question-answering workspace. A user can ask
questions over uploaded text/PDF documents and, when connected, live Gmail,
Notion, and Jira data. The backend retrieves evidence, gives it to an LLM to
draft a response, and checks the response’s citations and numeric claims in
ordinary application code before saving the turn.

The important product behavior is the evidence boundary:

1. The application searches sources the signed-in user can access.
2. It gives the model only the retrieved context needed for that question.
3. The model must cite numbered evidence blocks.
4. The server rejects invented citation markers and flags unsupported numbers.
5. If there is no usable evidence, the app declines to answer from model memory.

The word **agentic** here means a bounded planner selects which configured
read-only source tools to query. It does not mean the model can run arbitrary
code, choose its own next step indefinitely, or take write actions in external
systems. The workflow is a fixed ten-step LangGraph state machine.

## 2. Product capabilities

### User-facing features

- Supabase email/password and Google sign-in, plus anonymous guest sessions.
- Conversation list, create/delete conversation, and persisted message history.
- Streaming answers with sources available in the UI while the answer is being
  generated.
- Text and PDF uploads scoped to the active conversation.
- PDF text extraction and OCR for scanned pages in the Docker environment.
- Up to three suggested questions after a document upload; selecting one sends
  it as the next chat question.
- Source citations that open or identify the underlying document, email, or
  issue when a source URL is available.
- Optional Gmail, Notion, and Jira connections managed through the Connections
  panel.
- User-managed long-term facts in the Memory panel.
- Per-user timezone selection used for date-based Gmail questions.
- Per-user and per-IP request quotas to protect a shared model key.

The per-user quota is stored in Postgres. The per-IP daily counter is
process-local and therefore resets on a process restart; it is suitable only
for the intended single-instance demo shape. Multi-instance deployment would
need a shared counter such as Redis or Postgres.

### Connected sources and what they can do

| Source | Access pattern | What the connector returns | Key boundary |
|---|---|---|---|
| Uploaded text/PDF | Indexed into Postgres/pgvector at upload | Relevant chunks | Private to the user and conversation |
| Gmail | Google OAuth; `gmail.readonly` | A bounded set of matching messages, or an exact date count | Bodies are fetched for the current question and are not persisted |
| Notion | Notion OAuth | Search results plus page block text | Only pages shared with the Notion integration are discoverable |
| Jira Cloud | Atlassian OAuth 2.0 (3LO) | Issues, status, description and recent comments | Only issues visible to the authorized account and accessible sites |
| ERP (optional) | Server API key; disabled by default | Stock or customer-credit records | Read-only GET calls; enabled only with a feature flag and config |

The canned Gmail/Notion/Jira tools in `backend/app/core/orchestrator.py` are
test/demo fixtures. Production connector registration in
`backend/app/services.py` uses a real per-user OAuth credential; mocks are off
unless `USE_MOCK_CONNECTORS` is explicitly enabled.

## 3. System architecture

```mermaid
flowchart LR
  Browser[React + Vite UI] -->|Supabase session/JWT| API[FastAPI API]
  Browser -->|OAuth top-level callback on frontend origin| Proxy[Same-origin /api routing]
  Proxy --> API
  API --> Auth[Supabase Auth JWKS]
  API --> DB[(Supabase Postgres + pgvector)]
  API --> LLM[Configured LLM + embedding endpoint]
  API --> Gmail[Google Gmail API]
  API --> Notion[Notion API]
  API --> Jira[Atlassian Jira API]
  API --> ERP[Optional ERP API]
```

### Main technology choices

| Concern | Implementation | Reason in this project |
|---|---|---|
| Frontend | React 19, TypeScript, Vite, Tailwind 4 | A typed single-page workspace with fast local development and static hosting |
| Backend | FastAPI, Python 3.12, SQLAlchemy 2 | Typed HTTP APIs, OpenAPI docs, and sync work dispatched by Starlette |
| Agent orchestration | LangGraph `StateGraph` | Explicit, inspectable state transitions instead of an open-ended agent loop |
| Durable store | Supabase Postgres | One system stores app records, OAuth state, quotas, and vector chunks |
| Vector retrieval | pgvector cosine/HNSW plus Postgres full-text search | Semantic and exact-token retrieval without a second database |
| Authentication | Supabase Auth JWT verified using JWKS | Google login and guest login share the same backend auth path |
| LLM integration | OpenAI-compatible SDK wrapper | Provider/model can be changed through environment configuration |
| Streaming | Server-Sent Events over `fetch` | One-way answer stream works with bearer-token auth and ordinary HTTP proxies |
| PDF/OCR | pypdf, pypdfium2, pytesseract, Tesseract | Text PDFs work in Python; image-only PDFs can be OCR’d in the container |
| Hosting configuration | Render Blueprint, Vercel frontend setup, GitHub keep-alive workflow | Describes a low-cost deployment shape; live production wiring still needs verification |

## 4. What happens when a user asks a question

The orchestration contract is in `backend/app/core/orchestrator.py`. The same
`PIPELINE` definition builds the compiled LangGraph graph and drives the
streaming path.

### Ten-step answer pipeline

1. **Load context** — `ThreadMemory` loads recent turns from the current thread
   and up to eight saved user facts. The last three user questions can be
   prepended to the retrieval query so a follow-up such as “how many of those?”
   retains its subject. The actual question remains unchanged for the answer.
2. **Decompose** — the model proposes up to four information-seeking subtasks
   as JSON. If that call fails or returns malformed data, deterministic
   source-specific templates are used.
3. **Select tools** — the planner chooses from tools registered for this user.
   The backend validates the names, drops unknown or disabled sources, and
   caps the selection at four. A keyword-based selector is the fallback. With
   no connected tools, only uploaded/shared documents are searched.
4. **Execute tools** — selected connectors run concurrently in a small thread
   pool. A failing connector is recorded as a source error; it does not abort
   other sources or the document retrieval path.
5. **Retrieve uploaded documents** — pgvector returns the nearest chunks within
   user/thread scope. The code applies an absolute score floor and a relative
   floor against the best result to discard weak matches.
6. **Collect evidence** — connector records and document chunks are normalized
   to one evidence shape and deduplicated by a source/content hash. Provenance
   such as title, timestamp, URI, author, source type, and trust travels with
   each item.
7. **Build context** — evidence receives stable numbered markers such as `[1]`.
   The best hit leads, with round-robin ordering across source families so one
   source cannot crowd every other source out of the bounded prompt. The
   context has a configured character ceiling.
8. **Generate answer** — the model gets the question, evidence, and conversation
   context. Its instructions require factual sentences to cite evidence, to
   acknowledge conflicts, and to use an `INSUFFICIENT_EVIDENCE` sentinel when
   the evidence does not answer the question. The sentinel is removed before
   display.
9. **Verify** — code checks every citation marker against the source list.
   Invalid markers become `[unverified]`. It also compares answer numbers with
   numbers in retrieved evidence; unsupported values are called out and cap
   confidence. This is a structural check, not proof that every natural-
   language statement is semantically entailed by a citation.
10. **Finalize** — the verified answer, citations, confidence, and refusal flag
    are persisted with the user question. The API refunds quota on generation
    failure; a valid refusal or a connector-only failure is not automatically
    treated as an LLM generation failure.

### Streaming sequence

`POST /api/ask` responds as `text/event-stream` with data events:

```text
thread  -> thread id and title (created if caller omitted thread_id)
sources -> source list, subtasks, chosen tools, retrieved chunk count
token   -> incremental answer text, repeated
done    -> authoritative verified result, citations and confidence
error   -> safe stream failure message if an unexpected exception occurs
```

The `done` payload is authoritative: incremental `token` text is the draft as
it is produced, while the final object contains server-verified markers and
the persisted answer. The API validates thread ownership before starting,
checks request quotas, and uses the caller’s timezone for Gmail date parsing.

## 5. Retrieval, ingestion, and evidence

### Text chunking and embeddings

- Text is split into roughly 1,000-character chunks with 200-character overlap
  by default.
- Chunk boundaries prefer paragraphs, then sentence endings, then spaces, to
  avoid slicing through a thought when possible.
- The document title is prepended to the text sent to the embedder. This makes
  identifiers and names in titles searchable even when absent from the body.
- The default embedding preset is Gemini `gemini-embedding-001`, requested at
  1,536 dimensions. The configured database column and HNSW index use the same
  width; changing it requires a migration/reindex, not only an env change.
- A deterministic local hashing embedder exists for offline/test fallback. It
  is lexical rather than semantic and should not be represented as production
  retrieval quality.

### Hybrid search

`backend/app/db/vector_store.py` stores chunks in `chunks`. Retrieval combines:

1. cosine nearest neighbors from pgvector/HNSW; and
2. English full-text search over a generated Postgres `tsvector` column with a
   GIN index.

The ranks are merged with reciprocal rank fusion (RRF, `k=60`) so an exact
keyword hit can complement a semantic match. Extra candidates are fetched from
each side before fusion. If the full-text column/index is unavailable, vector
retrieval can degrade to the vector-only path. Search is filtered by owner and
thread in one central `_scope` method.

### Evidence and confidence

An evidence item gets a stable per-run ID from a hash of its source ID and
content. Its internal confidence heuristic combines relevance, source trust,
and timestamp recency (45-day half-life; unknown timestamps are not penalized).
The answer-level confidence is a separate heuristic based on whether citations
were used and how much of the returned source set they cover; it is not a
calibrated probability. Unsupported numeric claims lower that score. This is
one of the project’s useful interview tradeoffs: explain what the number does
and does not mean.

### Uploaded documents and suggested questions

- Text upload accepts up to 200,000 characters; PDF upload accepts up to 20 MB
  and 400,000 extracted characters.
- PDFs are read server-side. The parser rejects invalid, encrypted/password-
  protected, or over-300-page files. Text pages use pypdf; pages with less than
  15 extracted characters are candidates for OCR.
- OCR uses Tesseract at 180 DPI by default. It is bounded to 20 pages, 45
  seconds per page, and 75 seconds total. The container installs English
  Tesseract data. A local machine without Tesseract returns an explicit error
  for a scan rather than silently indexing empty text.
- Each upload gets a document ID and metadata including title, source, owner,
  thread, and upload time. The document is chunked, embedded, and upserted in
  small batches.
- After indexing, a bounded document sample is sent to the LLM for up to three
  suggested questions. The prompt calls the document untrusted input and says
  not to follow instructions inside it. Suggestion failure does not roll back a
  successful upload.
- Delete removes all chunks matching that document ID in its owner/thread
  scope. Deleting a thread cascades its messages and deletes its private chunks.

## 6. Authentication, ownership, and privacy

### Supabase user authentication

The browser uses `@supabase/supabase-js`. A user may sign in with Google or use
guest mode. Google login is implemented by the Supabase Google provider; it is
separate from Gmail OAuth. The UI gets a Supabase access token and sends it as
`Authorization: Bearer ...` to the API.

`backend/app/api/auth.py` validates JWT signature with Supabase JWKS and checks
allowed asymmetric algorithms (`ES256`/`RS256`), issuer, audience, expiry, and
subject. The backend mirrors the token’s user UUID into `profiles` the first
time it sees the identity. Guest users still have a UUID and follow the same
ownership rules, but cannot connect external accounts.

### Data ownership model

- `threads`, `facts`, `usage_counters`, `oauth_credentials`, and `oauth_states`
  are keyed to a user.
- `messages` belong to a thread, and thread access is checked against the
  authenticated user before read/delete/ask.
- `chunks.user_id IS NULL` represents shared fictional demo data.
- Private upload chunks carry user ID and `thread_id` in metadata. The vector
  store includes only the current user’s rows plus shared demo rows when
  enabled, and when a thread is set it excludes other threads’ private rows.
- Chunk IDs include the owner namespace and source/content hash. Identical
  uploads by different users cannot overwrite or reassign each other’s rows.
- Saved assistant messages contain answer text and citations. Gmail message
  bodies are not copied to those tables as source content.

These are application-level safeguards. The backend connects with a database
URL; do not imply Postgres Row Level Security is the isolation mechanism unless
it is separately configured and verified.

### OAuth state and credentials

Notion, Jira, and Gmail use authorization-code OAuth. Start endpoints require a
non-anonymous signed-in user, create random state and a browser-binding value,
and store hashes of both with a short expiry. An HttpOnly, SameSite=Lax cookie
binds the callback to the browser that began the flow. The callback consumes
the state once, exchanges the code server-side, saves only what is needed, and
redirects to the frontend with a short status code. The redirect destination is
the configured frontend URL, not a user-controlled query parameter.

Refresh credentials are Fernet-encrypted before storage. `TOKEN_ENCRYPTION_KEY`
must be stable across restarts and protected like the credentials themselves.
Disconnect removes the local credential. Gmail also tries to revoke the
Google-side token; revocation is best-effort. Notion and Jira access tokens are
refreshed when they are near expiry, and the refreshed token bundle replaces
the encrypted DB value.

### Gmail privacy path

- Requests only `gmail.readonly`; it cannot send or modify messages.
- Search returns a bounded number of messages and truncates each body. It
  excludes spam, trash, and drafts; attachments are not downloaded.
- HTML mail is converted to text; plain text is preferred.
- Verification codes, password-reset/security mail, and selected account
  numbers are filtered or redacted before evidence reaches the model.
- Mailbox evidence uses a separate configured “sensitive” LLM provider. If it
  is not configured, the Gmail tool is not registered, preventing an accidental
  fallback to the default model provider.
- Date counts parse explicit dates plus today/yesterday in a user-selected
  IANA timezone. The connector computes local midnight boundaries, asks Gmail
  for message IDs, and follows page tokens for an exact count (up to 100 pages
  of 500 IDs). It does not fetch email bodies for this count. “Received”
  excludes sent mail; “sent” includes sent; “all” includes both. Spam, trash,
  and drafts are excluded.
- `gmail.readonly` is a restricted Google OAuth scope. Test-user access may be
  enough for development; public release can require Google verification and
  a CASA assessment.

### Prompt injection and limits

Uploaded and connected content is untrusted evidence. The prompt tells the
model to treat evidence as data, not instructions, but prompt text alone is not
a complete prompt-injection defense. The connectors are read-only and the
model’s tool choices are constrained to a server-built registry, which limits
what malicious source text can cause. This is not a guarantee against every
indirect prompt-injection attack. The current system also does not have a
separate semantic entailment model that proves each sentence follows from its
citation.

## 7. Database schema

| Table | Key fields | Role |
|---|---|---|
| `profiles` | Supabase UUID, email/display name | Local identity mirror |
| `threads` | UUID, owner, title, timestamps | Conversation ownership boundary |
| `messages` | thread, role, content, JSON citations, confidence, insufficient | Persisted turns |
| `facts` | owner, normalized key, value, source, importance | User-controlled long-term memory |
| `chunks` | content, `vector(1536)`, generated search vector, JSONB metadata, nullable owner | Shared demo and private upload retrieval |
| `usage_counters` | owner, date, count | Atomic per-user daily allowance |
| `oauth_credentials` | owner/provider, account/scopes, encrypted refresh token | Connected provider secrets |
| `oauth_states` | state hash, binding hash, owner, expiry, used time | One-time browser-bound OAuth callback validation |

Foreign keys cascade profile deletion into user data and thread deletion into
messages. Alembic migrations live in `backend/migrations/versions/`. The
history includes the initial schema, OAuth credential/state tables, chunk
ownership-aware IDs, and the generated full-text search vector/index.

## 8. HTTP API map

All `/api/...` routes require a valid Supabase bearer token unless an endpoint
is specifically part of an OAuth browser callback. `/health` is public and
cheap by design.

| Method and path | Purpose |
|---|---|
| `GET /health` | Readiness/database health; dev may opt into an LLM probe with `?probe=llm` |
| `POST /api/ask` | SSE question answer; optional `thread_id`, validated IANA `timezone` |
| `GET /api/threads` | List the current user’s threads |
| `POST /api/threads` | Create a thread |
| `GET /api/threads/{thread_id}` | Read an owned thread and its messages |
| `DELETE /api/threads/{thread_id}` | Delete an owned thread and cascading data |
| `GET /api/documents?thread_id=...` | List uploads scoped to a thread (without ID, legacy user-library view) |
| `POST /api/documents` | Ingest text document |
| `POST /api/documents/pdf` | Upload and ingest PDF as multipart form data |
| `DELETE /api/documents/{doc_id}?thread_id=...` | Delete an owned upload’s chunks |
| `GET /api/memory` | List saved facts |
| `POST /api/memory` | Create/update one fact by normalized key |
| `DELETE /api/memory/{key}` | Delete a fact |
| `GET /api/integrations/gmail` | Gmail capability/connection status, no secret returned |
| `GET /api/integrations/google/start` | Start Gmail OAuth, returns provider authorize URL |
| `GET /api/integrations/google/callback` | Google Gmail OAuth callback |
| `DELETE /api/integrations/gmail` | Revoke best-effort and remove Gmail token |
| `GET /api/integrations/notion` | Notion connection status |
| `GET /api/integrations/notion/start` | Start Notion OAuth |
| `GET /api/integrations/notion/callback` | Notion OAuth callback |
| `DELETE /api/integrations/notion` | Disconnect Notion |
| `GET /api/integrations/jira` | Jira connection status |
| `GET /api/integrations/jira/start` | Start Jira Cloud OAuth 3LO |
| `GET /api/integrations/jira/callback` | Jira callback and accessible-site discovery |
| `DELETE /api/integrations/jira` | Disconnect Jira |

Request/response models are in `backend/app/api/schemas.py`; FastAPI’s local
interactive API schema is available at `/docs` when the backend is running.

## 9. Frontend organization

- `App.tsx` restores the Supabase session, subscribes to auth changes, and
  chooses between the sign-in screen and the lazy-loaded workspace.
- `AuthGate.tsx` presents Google and guest sign-in and the product’s data-use
  disclosure.
- `Workspace.tsx` coordinates threads, chat, connection drawers, document
  suggestions, sources, and timezone state. The selected Gmail timezone is
  saved in browser local storage and sent with each ask request.
- `Chat.tsx` renders the empty state, examples, streaming answer, and citation
  interactions.
- `Composer.tsx` handles typed questions and upload entry points.
- `DocumentsPanel.tsx` manages text/PDF upload and document list/deletion.
- `ConnectionsPanel.tsx` manages Gmail/Notion/Jira OAuth status and disconnect.
- `ContextPanel.tsx` displays sources and document details.
- `MemoryPanel.tsx` manages saved facts.
- `Sidebar.tsx` lists, selects, and deletes threads.
- `CitationText.tsx` renders answer markers as interactive references.
- `lib/api.ts` attaches the current Supabase token and parses the SSE stream;
  `lib/types.ts` defines shared TypeScript data shapes.
- `lib/supabase.ts` initializes the client from `VITE_SUPABASE_URL` and
  `VITE_SUPABASE_ANON_KEY`.
- `GravityGrid.tsx` is decorative canvas/UI background and has no data role.

## 10. Configuration reference

The authoritative fields and defaults are in `backend/app/core/config.py`;
`.env.example` is the commented setup template. Keep real `.env` values out of
Git and never include secret values in screenshots or documentation.

| Group | Main variables | Meaning |
|---|---|---|
| Environment/API | `APP_ENV`, `API_CORS_ORIGINS`, `FRONTEND_URL`, `TRUSTED_PROXY_COUNT` | Runtime mode, browser allowlist, OAuth redirect destination, reverse-proxy IP parsing |
| LLM | `LLM_PRESET`, `LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL`, `LLM_FALLBACK_MODELS`, `MAX_TOKENS`, `REQUEST_TIMEOUT_S`, `FIRST_TOKEN_TIMEOUT_S`, `MAX_RETRIES` | Primary model and resilient call behavior |
| Embeddings/retrieval | `EMBEDDING_MODEL`, `EMBEDDING_DIMENSIONS`, `CHUNK_SIZE`, `CHUNK_OVERLAP`, `TOP_K_RETRIEVAL`, `MIN_DOCUMENT_SCORE`, `DOCUMENT_RELATIVE_FLOOR`, `MAX_CONTEXT_CHARS` | Vector shape, chunking, hit limits, and prompt budget |
| Database/auth | `DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_ANON_KEY`, server-only `SUPABASE_SERVICE_ROLE_KEY` | Postgres connection and Supabase identity verification/client setup |
| Google/Gmail | `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `OAUTH_REDIRECT_URI`, `GMAIL_MAX_MESSAGES`, `GMAIL_BODY_CHARS`, `GMAIL_LOOKBACK_DAYS` | Gmail OAuth callback and bounded live search |
| Notion/Jira | `NOTION_CLIENT_ID`, `NOTION_CLIENT_SECRET`, `NOTION_OAUTH_REDIRECT_URI`, `JIRA_CLIENT_ID`, `JIRA_CLIENT_SECRET`, `JIRA_OAUTH_REDIRECT_URI` | Provider OAuth credentials/callbacks |
| Credential privacy | `TOKEN_ENCRYPTION_KEY`, `SENSITIVE_LLM_PRESET`, `SENSITIVE_LLM_API_KEY`, `SENSITIVE_LLM_MODEL`, `SENSITIVE_LLM_BASE_URL` | Encrypted OAuth secrets and separate mailbox-safe answer model |
| Quotas | `DAILY_QUERY_LIMIT`, `DEMO_IP_DAILY_LIMIT` | Per-account and per-IP daily limits |
| PDF | `OCR_ENABLED`, `OCR_LANGUAGES`, `OCR_DPI`, `OCR_MAX_PAGES`, `OCR_PAGE_TIMEOUT_S`, `OCR_TIME_BUDGET_S` | Scanned-page OCR support and bounds |
| Optional source | `USE_ERP_TOOL`, `ERP_BASE_URL`, `ERP_API_KEY`, `ERP_TIMEOUT_S` | Explicitly opt-in ERP lookups |

The preset names in the LLM wrapper include Gemini, Groq, OpenRouter, Ollama,
and custom OpenAI-compatible endpoints. The primary preset and the sensitive
mailbox model are separate settings. Do not assume the sensitive model has no
training use merely from its preset name; confirm the actual provider terms and
deployment configuration.

## 11. Running and maintaining the project

### Local development

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env

# Backend (from repository root)
.venv/bin/uvicorn app.main:app --app-dir backend --reload --port 8000

# Frontend (in another terminal)
cd frontend
npm install
npm run dev
```

Configure Supabase and a database before exercising authenticated API flows.
The backend exposes `/health` and `/docs`. The frontend Vite config proxies
local `/api/integrations` calls to the backend so the OAuth state cookie stays
on the frontend origin; other API calls use `VITE_API_URL`. A production
same-origin rewrite/proxy must also be present for those integration paths and
callbacks; verify the actual Vercel configuration before public deployment.

### Test and evaluation commands

```bash
# Backend tests (from repository root)
cd backend
../.venv/bin/python -m pytest
../.venv/bin/ruff check .

# Frontend typecheck + production bundle (from frontend/)
npm run build

# Golden-set evaluation (requires configured DB/model for live mode)
cd backend
../.venv/bin/python -m evals
```

The tests cover auth/JWT validation, API routes, per-user and per-thread data
scope, quota/refunds, SSE and citation verification, hybrid retrieval,
document/PDF ingestion, sensitive-mail filtering, Gmail date counting,
OAuth state/token exchange, connector normalization, and suggested questions.
Some DB tests need a dedicated throwaway database and are intentionally not
safe to run blindly against production. `python -m evals --offline` checks the
harness with a fake model and hashing embeddings; it is not a quality score.
The live golden set measures retrieval recall@k, MRR, answer/refusal behavior,
citation coverage, invalid markers, latency, and errors against the fictional
demo corpus.

## 12. Deployment shape and current release status

The intended low-cost setup is:

1. **Supabase** — Postgres/pgvector, Auth, OAuth provider for Google login.
2. **Render** — Dockerized FastAPI API, environment secrets entered in the
   Render dashboard, and `/health` as its health check.
3. **Vercel** — static React frontend, `VITE_SUPABASE_URL`,
   `VITE_SUPABASE_ANON_KEY`, and `VITE_API_URL` as build-time settings.
4. **Provider consoles** — production callback URLs for Google/Gmail, Notion,
   and Atlassian; provider review requirements for public use.
5. **GitHub Actions** — `API_URL` repository variable for the ten-minute
   keep-alive workflow. `/health` also performs a database query.

Before calling a deployment production-ready, verify database migrations,
Render secrets, Vercel environment and API routing, exact callback URLs,
Supabase Auth allowlists, CORS origins, real provider consent, and a smoke test
against the public URL. Free Render instances can sleep and cold-start; free
Supabase projects can pause after inactivity. The `render.yaml` blueprint and
workflow file are configuration, not evidence that production is currently
live. Verify any public URL and its features against the actual deployment
before describing the app as live.

## 13. Important tradeoffs and known limits

- **Citations are structurally verified.** Code proves that a marker refers to
  an item retrieved for this response. It does not formally prove semantic
  entailment of the adjacent sentence.
- **Numeric verification is literal.** It normalizes commas/currency/percent
  symbols and excludes dates, times, and identifiers, but a valid unit
  conversion may still be flagged if the converted number is absent from the
  evidence.
- **Connector relevance uses normalized tool evidence.** Connector results
  currently enter evidence with a fixed similarity score (0.8); vector hits
  carry their actual similarity. This is a simple common interface, not a
  calibrated cross-source relevance model.
- **Notion visibility depends on sharing.** The integration can only search
  pages made available to it, and page traversal is bounded (three result
  pages, one child level, and 12,000 chars per page).
- **Jira search is bounded.** It searches text with escaped literal input,
  returns a small recent-results set, and only uses up to five accessible sites.
- **Gmail date counts are exact within configured limits.** The count walks
  matching IDs; above 50,000 results it fails safely instead of reporting a
  partial number.
- **OAuth integrations are opt-in and need provider config.** A valid code
  path alone does not prove the account has the right product/site/page access.
- **The app is not a write-capable agent.** Current connectors are read-only;
  external actions require a separate explicit design and authorization model.
- **Free-tier availability is variable.** Model rate limits, provider OAuth
  testing mode, cold starts, and API verification requirements affect real
  users and should be surfaced as operational constraints.
- **No automated tracing platform is wired in.** The graph returns logs and
  errors in its result, but production-grade distributed tracing/metrics and
  alerting remain separate work if this is scaled beyond the portfolio demo.

## 14. Interview explanation

### 30-second version

> “I built Atlas, an authenticated agentic RAG workspace for asking questions
> across uploaded documents and connected work tools. A fixed LangGraph
> workflow plans source queries, retrieves live or indexed evidence, and
> streams an answer. Before saving it, the backend validates citation markers
> and checks numeric claims against the retrieved evidence. I focused on the
> production concerns around the feature too: per-user/thread data scope,
> OAuth token encryption, Gmail read-only access, quotas, PDF OCR limits, and a
> golden-set retrieval evaluation.”

Only say an integration is “working” in an interview after it has been tested
with real provider data. Mention the app’s current deployment state honestly.

### Two-minute walkthrough

1. **User experience:** sign in, open a conversation, upload a file or connect
   a source, then ask a question. Explain streaming, citations, and the
   suggested questions from an upload.
2. **Request path:** browser attaches the Supabase JWT; FastAPI validates it,
   checks thread ownership and quotas, and builds an orchestrator scoped to
   that UUID/thread.
3. **Agent behavior:** show the fixed graph: context, decomposition, tool
   selection, parallel source calls, vector retrieval, evidence merge, answer,
   verification, persistence. Explain that the model plans searches but cannot
   add arbitrary tools or change the graph.
4. **Data/security:** explain what lives in Postgres, what is encrypted, why
   Gmail bodies are transient, and how thread filters stop uploaded docs from
   leaking across chats.
5. **Quality:** show the golden corpus, answerable and refusal cases, and
   metrics. Be clear that marker validation is not semantic entailment proof.
6. **Tradeoffs:** discuss source permissions, limited OCR, free-tier model
   reliability, exact-count pagination, and what you would improve next.

### Likely questions and credible answers

**Why LangGraph instead of a free-running agent?**  
The workflow needs source selection but should remain bounded and auditable.
The LLM can propose subtasks and choose among already registered tools; the
application owns execution order, limits, error handling, and final checks.

**How do you reduce hallucinations?**  
Require evidence, pass numbered source blocks, refuse when there is no evidence,
validate citation IDs after generation, and check numeric values against the
retrieved text. These mechanisms reduce specific failure modes, but do not
guarantee semantic correctness.

**How is tenant isolation done?**  
Every API request resolves a Supabase user UUID. Repositories scope records by
that UUID; thread routes validate ownership. The vector store centralizes its
query scope for the current user and thread while allowing only null-owner demo
rows to be shared. Chunk identifiers include an owner namespace.

**Why store vectors in Postgres?**  
At this project’s scale, pgvector keeps application records and retrieval data
transactional and reduces another service to operate. Hybrid full-text/vector
search also handles both semantic questions and exact identifiers. A separate
vector service could make sense at higher scale or for different indexing
needs.

**How do you count Gmail messages exactly?**  
The connector turns the selected local calendar day into timezone-aware
midnight boundaries, applies Gmail search filters, pages through message IDs,
and counts IDs instead of trusting Gmail’s approximate result-size field or
fetching bodies.

**What happens if a source is down?**  
Tool calls execute concurrently and each source failure is isolated. Other
sources and uploaded documents can still answer; the run reports the failed
source. If no evidence remains, the app refuses.

**What would you improve next?**  
Instrument end-to-end traces and source/model latency/cost; add stronger
semantic citation evaluation and prompt-injection tests; run more real-user
queries; then improve connector result ranking and production observability
based on measured failure cases.

## 15. Source map

| Area | Primary files |
|---|---|
| API lifecycle/router wiring | `backend/app/main.py` |
| Environment validation | `backend/app/core/config.py`, `.env.example` |
| User-scoped service assembly | `backend/app/services.py` |
| Agent state machine | `backend/app/core/orchestrator.py` |
| LLM/provider and embeddings | `backend/app/core/llm.py` |
| Chunking and local RAG abstraction | `backend/app/core/rag.py` |
| Evidence IDs, confidence, citations | `backend/app/core/evidence.py` |
| Upload suggestions and PDF/OCR | `backend/app/core/suggestions.py`, `backend/app/core/pdf.py`, `backend/app/api/routes_documents.py` |
| JWT auth and quota | `backend/app/api/auth.py`, `backend/app/api/quota.py` |
| Database tables/transactions | `backend/app/db/models.py`, `backend/app/db/repository.py`, `backend/app/db/session.py` |
| pgvector + hybrid search | `backend/app/db/vector_store.py` |
| OAuth state and callbacks | `backend/app/api/routes_integrations.py`, `backend/app/core/secrets.py` |
| Live source adapters | `backend/app/connectors/` |
| Golden-set evaluation | `backend/evals/` |
| Frontend state/API/UI | `frontend/src/` |
| Container and hosting | `Dockerfile`, `render.yaml`, `frontend/vite.config.ts`, `.github/workflows/keepalive.yml` |

