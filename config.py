"""Central configuration for the Agentic RAG system.

Uses pydantic-settings so values come from (in order of precedence):
    1. real environment variables
    2. the .env file next to this module
    3. the defaults declared below

Import as:  from config import settings
"""

import os
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All tunable knobs in one validated place."""

    # `model_*` is a protected namespace in pydantic v2; we use model_name, so
    # opt out of the warning rather than renaming a field the rest of the code
    # already refers to.
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        protected_namespaces=(),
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
        default=45.0,
        gt=0,
        description=(
            "Per-request timeout for LLM calls. Kept well under two minutes: "
            "a saturated free-tier model times out rather than answering, and "
            "every second spent waiting is a second not spent on the fallback."
        ),
    )
    model_preference_ttl_s: float = Field(
        default=1800.0,
        gt=0,
        description=(
            "How long a working fallback model is preferred before the primary "
            "is retried. Persisted to MODEL_STATE_PATH so one-shot CLI runs do "
            "not each pay a timeout against a saturated model."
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
    st_embedding_model: str = Field(
        default="all-MiniLM-L6-v2",
        description="Local Sentence-Transformers model, used only as a fallback.",
    )
    chroma_dir: str = Field(
        default="./data/chroma",
        description="Persistent directory for the ChromaDB collection.",
    )
    chroma_collection: str = Field(
        default="agentic_rag",
        description="ChromaDB collection name.",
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
            "Absolute sanity floor for ingested documents. Deliberately low: "
            "cosine similarity is compressed differently by every embedding "
            "model (Gemini unrelated pairs score ~0.5, the hashing fallback "
            "~0.0), so an absolute threshold cannot be the only filter."
        ),
    )
    document_relative_floor: float = Field(
        default=0.5,
        ge=0.0,
        le=1.0,
        description=(
            "Also require a chunk to score at least this fraction of the best "
            "hit. This adapts to the embedder's scale, which an absolute "
            "threshold cannot do."
        ),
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
        description="JSON file backing long-term memory.",
    )

    # ── Tool integrations ────────────────────────────────────────────
    enable_gmail: bool = True
    enable_notion: bool = True
    enable_jira: bool = True

    # ── Misc ─────────────────────────────────────────────────────────
    debug_mode: bool = False

    @model_validator(mode="after")
    def _fill_api_key_from_provider_env(self) -> "Settings":
        """Accept the vendor-native key names as a convenience.

        Users usually already have GEMINI_API_KEY / GROQ_API_KEY /
        OPENROUTER_API_KEY exported. We prefer LLM_API_KEY but fall back
        to the matching vendor variable so a single key "just works".
        """
        if self.llm_api_key:
            return self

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


settings = Settings()
