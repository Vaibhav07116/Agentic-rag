"""LLM access layer.

One client, many providers. Every provider we care about (Google Gemini,
Groq, OpenRouter, and local Ollama) exposes an OpenAI-compatible endpoint,
so we use the `openai` SDK with a configurable base_url instead of a
different SDK per vendor.

Swap providers with two env vars:

    LLM_PRESET=gemini      # gemini | groq | openrouter | ollama | custom
    LLM_API_KEY=...

Everything above this layer talks to `LLMClient` only, so the rest of the
system never learns which vendor is behind it.

Design rules:
  * Fail loudly with an actionable message (missing key, bad model name).
  * Retry transient errors (429 / 5xx / timeouts) with backoff.
  * Never let the model's output shape break the caller: `generate_json`
    extracts JSON from prose/code fences.
  * Embeddings degrade instead of crashing (see `embed`).
"""

from __future__ import annotations

import hashlib
import inspect
import itertools
import json
import logging
import math
import os
import re
import threading
import time
from collections.abc import Iterable, Iterator, Sequence
from typing import Any

from openai import APIConnectionError, APIError, APIStatusError, OpenAI, RateLimitError

from app.core.config import Settings
from app.core.config import settings as default_settings

log = logging.getLogger(__name__)


class LLMError(RuntimeError):
    """Raised when the model cannot produce a usable response."""


# ── Provider presets ─────────────────────────────────────────────────
# base_url / model / embedding model for each supported free-tier provider.
PRESETS: dict[str, dict[str, str]] = {
    "gemini": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "model": "gemini-3.8-flash",
        "embedding_model": "gemini-embedding-001",
        "key_hint": "https://aistudio.google.com/apikey",
    },
    "groq": {
        "base_url": "https://api.groq.com/openai/v1",
        # Groq shut down llama-3.3-70b-versatile on 2026-08-16. GPT-OSS 120B
        # is their documented replacement and supports JSON object mode used
        # by the planner and document-question suggestions.
        "model": "openai/gpt-oss-120b",
        "embedding_model": "",  # Groq serves no embeddings
        "key_hint": "https://console.groq.com/keys",
    },
    "openrouter": {
        "base_url": "https://openrouter.ai/api/v1",
        "model": "meta-llama/llama-3.3-70b-instruct:free",
        "embedding_model": "",
        "key_hint": "https://openrouter.ai/keys",
    },
    "ollama": {
        "base_url": "http://localhost:11434/v1",
        "model": "gemma4:latest",
        "embedding_model": "nomic-embed-text",
        "key_hint": "run: ollama serve",
    },
}


def _resolve(settings: Settings) -> tuple[str, str, str, str]:
    """Return (base_url, model, embedding_model, api_key) for the active preset."""
    preset_name = (settings.llm_preset or "custom").lower()
    preset = PRESETS.get(preset_name, {})

    base_url = settings.llm_base_url or preset.get("base_url", "")
    model = settings.llm_model or preset.get("model", "")
    embedding_model = settings.embedding_model or preset.get("embedding_model", "")
    api_key = settings.llm_api_key or "ollama"  # Ollama ignores the key

    if not base_url:
        raise LLMError(
            "No LLM endpoint configured. Set LLM_PRESET (gemini|groq|openrouter|ollama) "
            "or set LLM_BASE_URL explicitly."
        )
    if not model:
        raise LLMError(f"No model configured for preset '{preset_name}'. Set LLM_MODEL.")
    return base_url, model, embedding_model, api_key


# ── JSON extraction ──────────────────────────────────────────────────

_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def extract_json(text: str) -> Any:
    """Pull the first JSON value out of a model response.

    Handles the three things models actually do: code fences, leading prose
    ("Here is the JSON:"), and trailing prose. Raises LLMError if nothing
    parses.
    """
    if not text or not text.strip():
        raise LLMError("Model returned an empty response where JSON was required.")

    candidates: list[str] = []

    fenced = _FENCE_RE.search(text)
    if fenced:
        candidates.append(fenced.group(1).strip())

    candidates.append(text.strip())

    # Slice from the FIRST opening bracket to the matching last one. Order
    # matters: a reply like `Here you go: {"items": [1, 2]}` must yield the
    # object, not the inner array, so we start at whichever bracket type
    # appears first rather than trying `[` before `{`.
    openers = [pos for pos in (text.find("{"), text.find("[")) if pos != -1]
    if openers:
        start = min(openers)
        closer = "}" if text[start] == "{" else "]"
        end = text.rfind(closer)
        if end > start:
            candidates.append(text[start : end + 1])

    for candidate in candidates:
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue

    raise LLMError(f"Could not parse JSON from model output: {text[:300]!r}")


# ── Deterministic fallback embedder ──────────────────────────────────

class HashingEmbedder:
    """Last-resort embedder: hashed character n-grams, no model, no network.

    It is *not* semantic. It preserves lexical overlap, which keeps the
    pipeline functional (and testable offline) when no embedding API is
    reachable. Retrieval quality is explicitly reported as degraded.
    """

    dims = 384

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:
            vec = [0.0] * self.dims
            normalized = re.sub(r"\s+", " ", text.lower())
            tokens = re.findall(r"[a-z0-9]+", normalized)
            grams = tokens + [f"{a}_{b}" for a, b in itertools.pairwise(tokens)]
            for gram in grams:
                digest = hashlib.blake2b(gram.encode("utf-8"), digest_size=8).digest()
                idx = int.from_bytes(digest[:4], "little") % self.dims
                sign = 1.0 if digest[4] % 2 else -1.0
                vec[idx] += sign
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            vectors.append([v / norm for v in vec])
        return vectors


# ── Client ───────────────────────────────────────────────────────────

class LLMClient:
    """Thin, provider-agnostic wrapper with retries and JSON helpers."""

    def __init__(self, settings: Settings | None = None):
        self.settings = settings or default_settings
        self.base_url, self.model, self.embedding_model, api_key = _resolve(self.settings)

        if not api_key:
            hint = PRESETS.get(self.settings.llm_preset, {}).get("key_hint", "")
            raise LLMError(
                f"No API key for provider '{self.settings.llm_preset}'. "
                f"Set LLM_API_KEY in .env. Get one at: {hint}"
            )

        self._client = OpenAI(
            base_url=self.base_url,
            api_key=api_key,
            timeout=self.settings.request_timeout_s,
            max_retries=0,  # we implement retries ourselves to control backoff
        )

        # Free tiers get capacity-constrained without warning ("503 high
        # demand"). A fallback chain keeps the system usable instead of just
        # failing. Order: configured primary, then the fallbacks in order.
        self.fallback_models = [
            m.strip()
            for m in (self.settings.llm_fallback_models or "").split(",")
            if m.strip()
        ]
        self._preferred_model: str | None = None
        self._preferred_until: float = 0.0
        self._load_model_state()

        self._embedder: Any | None = None
        self._embedding_degraded = False

        # Whether the installed openai SDK knows `reasoning_effort` natively.
        # Older SDKs reject unknown kwargs, so we fall back to `extra_body`.
        self._supports_reasoning_kwarg = (
            "reasoning_effort"
            in inspect.signature(self._client.chat.completions.create).parameters
        )

    # ── request building ─────────────────────────────────────────────

    def _thinking_params(self) -> dict[str, Any]:
        """Thinking controls for reasoning models (Gemini 3+ and OpenAI GPT-OSS).

        These models spend output budget on internal reasoning, so an uncapped
        planner call can exhaust `max_tokens` before emitting any text.
        """
        lowered = self.model.lower()
        is_gemini = "gemini" in lowered
        is_gpt_oss = "gpt-oss" in lowered
        if not (is_gemini or is_gpt_oss):
            return {}
        effort = self.settings.reasoning_effort
        if not effort:
            return {}
        if is_gpt_oss and effort == "minimal":
            # Groq's gpt-oss models accept low/medium/high only.
            effort = "low"
        if self._supports_reasoning_kwarg:
            return {"reasoning_effort": effort}
        return {"extra_body": {"reasoning_effort": effort}}

    # ── chat / generate ──────────────────────────────────────────────

    def _model_chain(self) -> list[str]:
        """Models to try, in order.

        If a fallback succeeded recently it goes first, so a saturated primary
        does not cost a full timeout on every call. The rest of the chain still
        follows: a single-element chain would mean "no fallback at all" if the
        previously-good model also went down.
        """
        chain = [self.model, *self.fallback_models]
        if self._preferred_model and time.time() < self._preferred_until:
            chain.insert(0, self._preferred_model)

        seen: set[str] = set()
        return [m for m in chain if not (m in seen or seen.add(m))]

    def _remember_model(self, model: str) -> None:
        if model == self.model:
            if self._preferred_model is not None:
                log.info("Primary model %s is serving again", self.model)
            self._preferred_model = None
            self._preferred_until = 0.0
            self._save_model_state()
            return
        if self._preferred_model != model:
            log.info("Switching to fallback model %s (primary %s unavailable)", model, self.model)
        self._preferred_model = model
        self._preferred_until = time.time() + self.settings.model_preference_ttl_s
        self._save_model_state()

    # ── preferred-model persistence ──────────────────────────────────
    # Without this, every one-shot CLI run starts cold, pays a full timeout
    # against the saturated primary, and only then falls back. A tiny JSON
    # file makes the discovery stick across processes. Failures here are
    # ignored: a cache must never break the thing it caches.

    def _load_model_state(self) -> None:
        try:
            with open(self.settings.model_state_path, encoding="utf-8") as handle:
                data = json.load(handle)
            model = data.get("model")
            until = float(data.get("until", 0))
        except (OSError, ValueError, TypeError, AttributeError):
            return
        if model and until > time.time():
            self._preferred_model = str(model)
            self._preferred_until = until
            log.info("Using remembered model %s (primary %s)", model, self.model)

    def _save_model_state(self) -> None:
        path = self.settings.model_state_path
        try:
            directory = os.path.dirname(path)
            if directory:
                os.makedirs(directory, exist_ok=True)
            tmp = f"{path}.tmp"
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump(
                    {"model": self._preferred_model, "until": self._preferred_until}, handle
                )
            os.replace(tmp, path)
        except OSError as exc:
            log.debug("Could not persist model preference: %s", exc)

    @property
    def active_model(self) -> str:
        """The model that will be tried first, honouring the preference TTL."""
        if self._preferred_model and time.time() < self._preferred_until:
            return self._preferred_model
        return self.model

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> str:
        """Send a chat-completion request and return the assistant text."""
        base_payload: dict[str, Any] = {
            "messages": messages,
            "temperature": self.settings.temperature if temperature is None else temperature,
            "max_tokens": self.settings.max_tokens if max_tokens is None else max_tokens,
        }
        base_payload.update(self._thinking_params())

        last_error: Exception | None = None

        for attempt in range(self.settings.max_retries + 1):
            for model in self._model_chain():
                try:
                    response = self._client.chat.completions.create(
                        model=model, **base_payload
                    )
                    content = (response.choices[0].message.content or "").strip()
                    if not content:
                        # Thinking models can spend the whole budget on
                        # thoughts and return nothing. Treat as a failed attempt.
                        raise LLMError(
                            f"{model} returned no content "
                            f"(finish_reason={response.choices[0].finish_reason!r})"
                        )
                    self._remember_model(model)
                    return content
                except (RateLimitError, APIConnectionError) as exc:
                    last_error = exc
                except APIStatusError as exc:
                    # 5xx is transient (including 503 "high demand");
                    # 4xx (bad key, unknown model) will not fix itself.
                    if exc.status_code < 500:
                        raise LLMError(
                            f"{type(exc).__name__} (HTTP {exc.status_code}) "
                            f"from {self.base_url} for model {model}: {exc.message}"
                        ) from exc
                    last_error = exc
                except APIError as exc:
                    last_error = exc

                log.warning("Model %s failed (%s); trying next", model, last_error)

            if attempt < self.settings.max_retries:
                delay = 2**attempt
                log.warning("All models failed; retrying the chain in %ss", delay)
                time.sleep(delay)

        tried = ", ".join(self._model_chain())
        raise LLMError(
            f"All models failed after {self.settings.max_retries + 1} attempt(s) "
            f"[{tried}]: {last_error}"
        )

    def chat_stream(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> Iterator[str]:
        """Stream an answer token by token.

        Fallback across models only happens *before* the first token: once text
        has been sent to the client, switching models would splice two different
        answers together. A mid-stream failure is therefore raised, not retried.
        """
        base_payload: dict[str, Any] = {
            "messages": messages,
            "temperature": self.settings.temperature if temperature is None else temperature,
            "max_tokens": self.settings.max_tokens if max_tokens is None else max_tokens,
            "stream": True,
        }
        base_payload.update(self._thinking_params())

        last_error: Exception | None = None

        chain = self._model_chain()
        for attempt in range(self.settings.max_retries + 1):
            for index, model in enumerate(chain):
                started = False
                try:
                    # Only the very first attempt is time-boxed aggressively:
                    # after that, a slow answer is preferable to another retry.
                    timeout = (
                        self.settings.first_token_timeout_s
                        if attempt == 0 and index == 0
                        else self.settings.request_timeout_s
                    )
                    stream = self._client.chat.completions.create(
                        model=model, timeout=timeout, **base_payload
                    )
                    for chunk in stream:
                        if not chunk.choices:
                            continue
                        delta = chunk.choices[0].delta.content
                        if delta:
                            started = True
                            yield delta

                    if not started:
                        raise LLMError(f"{model} streamed no content")
                    self._remember_model(model)
                    return
                except (RateLimitError, APIConnectionError) as exc:
                    if started:
                        raise LLMError(f"Stream from {model} broke mid-answer: {exc}") from exc
                    last_error = exc
                except APIStatusError as exc:
                    if started:
                        raise LLMError(f"Stream from {model} broke mid-answer: {exc}") from exc
                    if exc.status_code < 500:
                        raise LLMError(
                            f"{type(exc).__name__} (HTTP {exc.status_code}) "
                            f"from {self.base_url} for model {model}: {exc.message}"
                        ) from exc
                    last_error = exc
                except APIError as exc:
                    if started:
                        raise LLMError(f"Stream from {model} broke mid-answer: {exc}") from exc
                    last_error = exc

                log.warning("Streaming model %s failed (%s); trying next", model, last_error)

            if attempt < self.settings.max_retries:
                time.sleep(2**attempt)

        raise LLMError(f"All models failed to start a stream: {last_error}")

    def generate(self, prompt: str, *, system: str | None = None, **kwargs: Any) -> str:
        """Single-turn convenience wrapper around `chat`."""
        messages: list[dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        return self.chat(messages, **kwargs)

    def generate_json(
        self,
        prompt: str,
        *,
        system: str | None = None,
        temperature: float = 0.0,
        max_tokens: int | None = None,
    ) -> Any:
        """Generate and parse JSON. Temperature defaults to 0 for determinism."""
        text = self.generate(
            prompt, system=system, temperature=temperature, max_tokens=max_tokens
        )
        return extract_json(text)

    # ── embeddings ───────────────────────────────────────────────────

    def embed(self, texts: Iterable[str]) -> list[list[float]]:
        """Embed a batch of texts.

        Order of preference:
          1. configured API embedding model (if the provider has one)
          2. local sentence-transformers (if installed)
          3. deterministic hashing (always works, degraded quality)

        We degrade instead of raising because a working system with weaker
        retrieval beats a dead system. Degradation is logged and surfaced in
        `embedding_status`.
        """
        batch = list(texts)
        if not batch:
            return []

        if self.embedding_model and not self._embedding_degraded:
            try:
                vectors: list[list[float]] = []
                # Providers cap the number of inputs per request (Gemini's
                # batch endpoint is 100). A long PDF is hundreds of chunks, so
                # send bounded batches instead of one oversized request.
                for start in range(0, len(batch), 64):
                    request: dict[str, Any] = {
                        "model": self.embedding_model,
                        "input": batch[start : start + 64],
                    }
                    # Truncating the embedding (Matryoshka) keeps the vector narrow
                    # enough for pgvector to index. Not every provider accepts the
                    # parameter, so it is only sent to the model that documents it.
                    if self.settings.embedding_dimensions and "gemini" in self.embedding_model.lower():
                        request["dimensions"] = self.settings.embedding_dimensions
                    response = self._client.embeddings.create(**request)
                    vectors.extend(item.embedding for item in response.data)
                if len(vectors) != len(batch):
                    raise RuntimeError(
                        f"Embedding count mismatch: {len(vectors)} vectors for {len(batch)} texts"
                    )
                return vectors
            except Exception as exc:  # noqa: BLE001 - any failure means "fall back"
                log.warning(
                    "Embedding API failed (model=%s): %s. Falling back.",
                    self.embedding_model,
                    exc,
                )
                self._embedding_degraded = True

        if self._embedder is None:
            self._embedder = self._build_local_embedder()

        return self._embedder.embed(batch)

    def _build_local_embedder(self) -> Any:
        try:
            from sentence_transformers import SentenceTransformer  # type: ignore

            log.info("Loading local embedding model %s", self.settings.st_embedding_model)
            return SentenceTransformer(self.settings.st_embedding_model)
        except Exception:  # noqa: BLE001
            log.warning(
                "sentence-transformers unavailable; using deterministic hashing embedder "
                "(retrieval quality will be degraded)."
            )
            return HashingEmbedder()

    @property
    def embedding_status(self) -> str:
        if self._embedding_degraded or isinstance(self._embedder, HashingEmbedder):
            return "degraded (hashing embedder)"
        if self.embedding_model:
            return f"api ({self.embedding_model})"
        return "unknown"

    # ── health ───────────────────────────────────────────────────────

    def health(self) -> dict[str, Any]:
        """Ping the provider with a short request. Never raises."""
        started = time.time()
        try:
            reply = self.chat(
                [{"role": "user", "content": "Reply with the single word: ok"}],
                max_tokens=256,  # thinking models need headroom before any output
            )
            return {
                "ok": True,
                "provider": self.settings.llm_preset,
                "configured_model": self.model,
                "active_model": self.active_model,
                "base_url": self.base_url,
                "latency_ms": round((time.time() - started) * 1000),
                "reply": reply[:40],
                "embeddings": self.embedding_status,
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "provider": self.settings.llm_preset,
                "configured_model": self.model,
                "base_url": self.base_url,
                "error": str(exc),
            }


# ── Module-level convenience ─────────────────────────────────────────

_default_client: LLMClient | None = None


def get_llm() -> LLMClient:
    """Process-wide singleton client (lazy, so importing config never needs a key)."""
    global _default_client
    if _default_client is None:
        _default_client = LLMClient()
    return _default_client


_sensitive_client: LLMClient | None = None
_sensitive_lock = threading.Lock()


def get_sensitive_llm() -> LLMClient:
    """The no-training provider used whenever real connector data is present.

    Kept as a separate client (and separate fallback-model state file) so that
    routing a Gmail answer to Groq cannot silently fall back to the demo
    provider if the sensitive key is missing. `sensitive_llm_configured` gates
    connection setup for the same reason: it is better to refuse to connect a
    mailbox than to send its contents somewhere that trains on inputs.
    """
    global _sensitive_client
    if _sensitive_client is None:
        with _sensitive_lock:
            if _sensitive_client is None:
                if not default_settings.sensitive_llm_configured:
                    raise LLMError(
                        "No sensitive-data LLM is configured. Set "
                        "SENSITIVE_LLM_API_KEY (or SENSITIVE_LLM_PRESET=ollama) "
                        "before connecting Gmail."
                    )
                state_path = default_settings.model_state_path
                if state_path:
                    state_path = f"{state_path}.sensitive"
                sensitive = default_settings.model_copy(
                    update={
                        "llm_preset": default_settings.sensitive_llm_preset,
                        "llm_api_key": default_settings.sensitive_llm_api_key,
                        "llm_model": default_settings.sensitive_llm_model,
                        "llm_base_url": default_settings.sensitive_llm_base_url,
                        "llm_fallback_models": default_settings.sensitive_llm_fallback_models,
                        # Embeddings stay with the demo client; Groq has none.
                        "embedding_model": "",
                        "model_state_path": state_path,
                    }
                )
                _sensitive_client = LLMClient(sensitive)
    return _sensitive_client
