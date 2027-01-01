"""Central configuration.

Values come from, in order of precedence:

    1. real environment variables (how the deployed app is configured)
    2. the .env file at the repository root
    3. the defaults declared below

Import as:  from app.core.config import settings
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _find_env_file() -> str:
    """Locate the repository .env regardless of the current directory.

    pydantic-settings resolves `env_file` relative to the *process* working
    directory, which silently breaks when the app is started from `backend/`
    or by a process manager. Walking up from this module is deterministic.
    """
    for parent in Path(__file__).resolve().parents:
        candidate = parent / ".env"
        if candidate.is_file():
            return str(candidate)
    return ".env"


class Settings(BaseSettings):
    """All tunable knobs in one validated place."""

    # `model_*` is a protected namespace in pydantic v2; we use model_name, so
    # opt out of the warning rather than renaming a field the rest of the code
    # already refers to.
    model_config = SettingsConfigDict(
        env_file=_find_env_file(),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        protected_namespaces=(),
    )

    # ── Application ──────────────────────────────────────────────────
    app_env: Literal["dev", "prod"] = Field(
        default="dev",
        description="'prod' enables stricter CORS and hides debug output.",
    )
    api_cors_origins: str = Field(
        default="http://localhost:5173,http://127.0.0.1:5173",
        description="Comma-separated list of allowed browser origins.",
    )
    daily_query_limit: int = Field(
        default=50,
        ge=1,
        description=(
            "Questions a single user may ask per day. The public demo runs on a "
            "free LLM quota, so an uncapped endpoint would be drained by bots."
        ),
    )
    demo_ip_daily_limit: int = Field(
        default=60,
        ge=1,
        description=(
            "Questions allowed per network address per day, across all guest "
            "sessions. A secondary ceiling against scripted anonymous sign-ups."
        ),
    )
    trusted_proxy_count: int = Field(
        default=1,
        ge=0,
        description=(
            "Number of trusted reverse proxies in front of the API. The client "
            "address is read this many hops from the right of X-Forwarded-For, "
            "because a client can prepend spoofed addresses on the left. 0 trusts "
            "the socket peer only."
        ),
    )

    # ── LLM provider (free-tier API, OpenAI-compatible) ──────────────
    llm_preset: Literal["gemini", "groq", "openrouter", "ollama", "custom"] = Field(
        default="gemini",
        description="Provider preset. Sets base_url + default model; override with LLM_BASE_URL/LLM_MODEL.",
    )
    llm_api_key: str = Field(
        default="",
        description="API key. Leave empty for the ollama preset.",
    )
    llm_base_url: str = Field(
        default="",
        description="Override the preset's base URL (any OpenAI-compatible endpoint).",
    )
    llm_model: str = Field(
        default="",
        description="Override the preset's chat model.",
    )
    llm_fallback_models: str = Field(
        default="gemini-flash-lite-latest,gemini-3.5-flash-lite",
        description=(
            "Comma-separated fallback models, tried in order when the primary "
            "returns 429/503/timeout. Free tiers saturate without warning."
        ),
    )
    temperature: float = Field(
        default=0.2,
        ge=0.0,
        le=2.0,
        description="Low by default: this system must stay grounded in evidence.",
    )
    max_tokens: int = Field(
        default=2048,
        ge=1,
        description=(
            "Max output tokens per call. Gemini 3+ always thinks, and thinking "
            "tokens are billed as output, so leave headroom above the answer length."
        ),
    )
    reasoning_effort: Literal["minimal", "low", "medium", "high"] = Field(
        default="low",
        description=(
            "Thinking budget for Gemini 3+/4 models. Cannot be disabled. "
            "'low' is enough for decomposition and grounded summarisation."
        ),
    )
    request_timeout_s: float = Field(
        default=20.0,
        gt=0,
        description=(
            "Read timeout for LLM calls. With streaming this applies between "
            "chunks, so it bounds 'how long may the model stall', not the length "
            "of a healthy answer. 45s was long enough to make a hung primary "
            "model feel like a broken demo."
        ),
    )
    model_preference_ttl_s: float = Field(
        default=1800.0,
        gt=0,
        description="How long a working fallback model is preferred before the primary is retried.",
    )
    first_token_timeout_s: float = Field(
        default=12.0,
        gt=0,
        description=(
            "How long the first model in the chain may stall before the next is "
            "tried. Streaming only, and only on the first attempt: a healthy "
            "model emits its first token in a few seconds, while a saturated "
            "one can hang until the read timeout. Bounds the worst-case wait."
        ),
    )
    model_state_path: str = Field(
        default="./data/model_state.json",
        description="Tiny JSON file remembering which model last worked.",
    )
    max_retries: int = Field(
        default=2,
        ge=0,
        description="Retries for transient provider failures (429/5xx).",
    )

    # ── Embeddings / vector store ────────────────────────────────────
    embedding_model: str = Field(
        default="",
        description="Embedding model name. Empty = use the provider preset's default.",
    )
    embedding_dimensions: int = Field(
        default=1536,
        ge=1,
        description=(
            "Requested embedding width. gemini-embedding-001 outputs 3072 by "
            "default, but pgvector cannot index more than 2000 dimensions, so we "
            "truncate (Matryoshka) to a width that can be indexed."
        ),
    )
    st_embedding_model: str = Field(
        default="all-MiniLM-L6-v2",
        description="Local Sentence-Transformers model, used only as a fallback.",
    )
    # ── Database (Supabase Postgres + pgvector) ──────────────────────
    database_url: str = Field(
        default="",
        description="PostgreSQL connection URI. Supabase requires SSL.",
    )
    db_pool_size: int = Field(default=5, ge=1, description="SQLAlchemy pool size.")
    db_pool_recycle_s: int = Field(
        default=300,
        ge=0,
        description="Recycle connections before the pooler closes them.",
    )

    # ── Supabase (auth) ──────────────────────────────────────────────
    supabase_url: str = Field(default="", description="Project URL, used to fetch JWKS.")
    supabase_anon_key: str = Field(default="", description="Public anon key (safe to expose).")
    supabase_service_role_key: str = Field(
        default="",
        description="Bypasses row-level security. Server-side only, never sent to a client.",
    )

    # ── PDF OCR (scanned documents) ──────────────────────────────────
    ocr_enabled: bool = Field(
        default=True,
        description=(
            "Run Tesseract on PDF pages that have no text layer. The Docker image "
            "installs the binary; local checkouts without it fall back to a clear error."
        ),
    )
    ocr_languages: str = Field(
        default="eng",
        description=(
            "Tesseract language codes, '+' separated. The image ships 'eng' only; "
            "install additional traineddata to use more."
        ),
    )
    ocr_dpi: int = Field(
        default=180,
        ge=72,
        le=400,
        description=(
            "Render resolution for OCR. 180 DPI reads clean 10-12pt scans while "
            "staying affordable on a free 0.1-CPU instance."
        ),
    )
    ocr_max_pages: int = Field(
        default=20,
        ge=1,
        description=(
            "Pages per upload that may be OCR'd. A ceiling so one scan cannot "
            "occupy the request for minutes; larger PDFs must be split."
        ),
    )
    ocr_page_timeout_s: float = Field(
        default=45.0,
        gt=0,
        description="Tesseract wall-clock limit for a single page.",
    )
    ocr_time_budget_s: float = Field(
        default=75.0,
        gt=0,
        description=(
            "Overall OCR budget for one upload. Stops before the platform's "
            "request timeout instead of returning a 502 after minutes of work."
        ),
    )

    # ── Chunking / retrieval ─────────────────────────────────────────
    chunk_size: int = Field(default=1000, ge=100, description="Characters per chunk.")
    chunk_overlap: int = Field(default=200, ge=0, description="Character overlap between chunks.")
    top_k_retrieval: int = Field(default=5, ge=1, description="Chunks retrieved per query.")
    min_document_score: float = Field(
        default=0.1,
        ge=0.0,
        le=1.0,
        description=(
            "Absolute sanity floor for retrieved documents. Deliberately low: "
            "cosine similarity is compressed differently by every embedding model."
        ),
    )
    document_relative_floor: float = Field(
        default=0.5,
        ge=0.0,
        le=1.0,
        description="Also require a chunk to score at least this fraction of the best hit.",
    )
    max_context_chars: int = Field(
        default=8000,
        ge=500,
        description="Hard budget for evidence text placed in the prompt.",
    )

    # ── Memory ───────────────────────────────────────────────────────
    short_term_limit: int = Field(
        default=10, ge=1, description="Conversation turns kept in short-term memory."
    )
    long_term_db_path: str = Field(
        default="./data/memory.json",
        description="JSON file backing long-term memory in local/offline mode.",
    )

    # ── Real connectors: Google OAuth / Gmail ────────────────────────
    google_client_id: str = Field(
        default="",
        description="Google Cloud OAuth 2.0 Web client id. Empty disables Gmail.",
    )
    google_client_secret: str = Field(
        default="",
        description="Google OAuth client secret. Server-side only; never sent to the browser.",
    )
    oauth_redirect_uri: str = Field(
        default="http://localhost:5173/api/integrations/google/callback",
        description=(
            "Must match the Google console exactly. Kept on the frontend origin "
            "so the OAuth state cookie is first-party (Vite proxy in dev, Vercel "
            "rewrite in production)."
        ),
    )
    notion_client_id: str = ""
    notion_client_secret: str = ""
    notion_oauth_redirect_uri: str = "http://localhost:5173/api/integrations/notion/callback"
    jira_client_id: str = ""
    jira_client_secret: str = ""
    jira_oauth_redirect_uri: str = "http://localhost:5173/api/integrations/jira/callback"
    frontend_url: str = Field(
        default="http://localhost:5173",
        description="Where the OAuth callback sends the browser back to.",
    )
    token_encryption_key: str = Field(
        default="",
        description=(
            "Fernet key used to encrypt provider refresh tokens at rest. Generate: "
            'python -c "from cryptography.fernet import Fernet; '
            'print(Fernet.generate_key().decode())"'
        ),
    )
    oauth_state_ttl_s: int = Field(
        default=600,
        ge=60,
        le=3600,
        description="How long a Google consent round-trip may take.",
    )
    gmail_max_messages: int = Field(
        default=5,
        ge=1,
        le=10,
        description="Messages fetched per question. Bodies are never persisted.",
    )
    gmail_body_chars: int = Field(
        default=4000,
        ge=500,
        le=20000,
        description="Per-message text cap before it enters the evidence prompt.",
    )
    gmail_lookback_days: int = Field(
        default=365,
        ge=1,
        le=3650,
        description="Default Gmail search window for a question.",
    )

    # ── Sensitive-data LLM (real connectors) ─────────────────────────
    # Gmail snippets must not go to a provider that trains on inputs. Any
    # workspace with a connected mailbox is answered by this client instead of
    # the demo client. If it is not configured, Gmail refuses to connect.
    sensitive_llm_preset: Literal["gemini", "groq", "openrouter", "ollama", "custom"] = Field(
        default="groq",
        description="Provider for real-connector content. Groq free is the default.",
    )
    sensitive_llm_api_key: str = Field(
        default="",
        description="API key for the sensitive-data provider. Never the demo key.",
    )
    sensitive_llm_model: str = Field(
        default="",
        description="Override the sensitive provider's chat model.",
    )
    sensitive_llm_base_url: str = Field(
        default="",
        description="Override the sensitive provider's base URL.",
    )
    sensitive_llm_fallback_models: str = Field(
        default="",
        description="Comma-separated fallbacks for the sensitive provider.",
    )

    # ── Tool integrations ────────────────────────────────────────────
    enable_gmail: bool = True
    enable_notion: bool = True
    enable_jira: bool = True

    # ── Real connectors: ERP (read-only) ─────────────────────────────
    use_erp_tool: bool = Field(
        default=False,
        description=(
            "Register the read-only ERP stock/credit lookup. Off by default: "
            "an unconfigured ERP must not appear in the planner's options."
        ),
    )
    erp_base_url: str = Field(
        default="",
        description="Base URL of the ERP API, e.g. https://erp.internal/api.",
    )
    erp_api_key: str = Field(
        default="",
        description="ERP API key, sent as X-API-Key. Server-side only.",
    )
    erp_timeout_s: float = Field(
        default=10.0,
        gt=0,
        description="Per-request timeout for ERP lookups.",
    )

    # The connectors are still stubs; their canned items are *fabricated text*
    # that looks like evidence. A live check showed exactly why that matters:
    # asked about a refund policy, the model wrote "the policy is documented in
    # Notion [4]" citing an item whose body was "Search Notion documentation
    # for ...". Structurally valid citation, meaningless support.
    #
    # Off by default, so the demo answers only from documents that actually
    # exist. Tests turn it on to exercise the tool path; real connectors will
    # replace the mock registry rather than re-enable this flag.
    use_mock_connectors: bool = Field(
        default=False,
        description="Serve canned gmail/notion/jira items. Off: no fabricated evidence.",
    )

    # ── Misc ─────────────────────────────────────────────────────────
    debug_mode: bool = False

    @model_validator(mode="after")
    def _fill_api_key_from_provider_env(self) -> Settings:
        """Accept the vendor-native key names as a convenience.

        Users usually already have GEMINI_API_KEY / GROQ_API_KEY /
        OPENROUTER_API_KEY exported. We prefer LLM_API_KEY but fall back
        to the matching vendor variable so a single key "just works".
        """
        if self.llm_api_key:
            return self

        import os

        vendor_env = {
            "gemini": "GEMINI_API_KEY",
            "groq": "GROQ_API_KEY",
            "openrouter": "OPENROUTER_API_KEY",
        }.get(self.llm_preset)

        if vendor_env and os.getenv(vendor_env):
            object.__setattr__(self, "llm_api_key", os.environ[vendor_env])
        return self

    @property
    def enabled_sources(self) -> list[str]:
        """Sources the planner is allowed to choose, in a stable order."""
        mapping = {
            "gmail": self.enable_gmail,
            "notion": self.enable_notion,
            "jira": self.enable_jira,
        }
        return [name for name, enabled in mapping.items() if enabled]

    @property
    def cors_origins(self) -> list[str]:
        return [origin.strip() for origin in self.api_cors_origins.split(",") if origin.strip()]

    @property
    def gmail_oauth_configured(self) -> bool:
        """Whether the server can start a Google OAuth flow at all."""
        return bool(
            self.google_client_id and self.google_client_secret and self.token_encryption_key
        )

    @property
    def notion_oauth_configured(self) -> bool:
        return bool(
            self.notion_client_id and self.notion_client_secret and self.token_encryption_key
        )

    @property
    def jira_oauth_configured(self) -> bool:
        return bool(self.jira_client_id and self.jira_client_secret and self.token_encryption_key)

    @property
    def sensitive_llm_configured(self) -> bool:
        """The no-training provider used whenever real connector data is present."""
        return bool(self.sensitive_llm_api_key) or self.sensitive_llm_preset == "ollama"

    @property
    def oauth_cookie_secure(self) -> bool:
        return self.app_env == "prod"

    @property
    def sqlalchemy_url(self) -> str:
        """SQLAlchemy needs the driver named explicitly.

        Supabase hands out `postgresql://...`; SQLAlchemy would default to
        psycopg2, which is not installed. Rewriting the scheme keeps the
        connection string the user pasted unchanged.
        """
        url = self.database_url
        if url.startswith("postgresql://"):
            return url.replace("postgresql://", "postgresql+psycopg://", 1)
        if url.startswith("postgres://"):
            return url.replace("postgres://", "postgresql+psycopg://", 1)
        return url


settings = Settings()
