"""Memory: short-term conversation buffer + persistent long-term facts.

Two different jobs, deliberately kept separate:

  ShortTermMemory  — the last N turns of the current conversation. Volatile,
                     cheap, bounded. Lives in RAM (and in the LangGraph
                     checkpointer once the orchestrator runs).

  LongTermMemory   — keyed facts that outlive a session ("project alpha maps
                     to Jira key PROJ"). Every fact carries its provenance
                     and timestamps so it can be audited or deleted.

Fixes vs. the previous version:
  * `MemoryManager.get_conversation_context()` passed `n` into
    `get_context_string(separator=...)`, so every call raised TypeError.
  * `get_context_for_llm()` read a `"_key"` field that never existed, so
    long-term memory always rendered as empty.
  * `list_facts()` omitted values, making the context builder useless.
  * `from_dict()` used a relative import (`from .memory import ...`) that
    fails in a flat, non-package layout, and wrote to disk as a side effect.
  * Saves are now atomic (temp file + rename), so a crash mid-write cannot
    corrupt the memory file.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
import time
from typing import Any

from app.core.config import settings as default_settings

log = logging.getLogger(__name__)


# ── Short-term ───────────────────────────────────────────────────────

class ShortTermMemory:
    """Bounded rolling window of conversation turns."""

    def __init__(self, limit: int | None = None):
        self.limit = limit or default_settings.short_term_limit
        if self.limit < 1:
            raise ValueError("limit must be >= 1")
        self._conversation: list[dict[str, str]] = []
        self._creation_time = time.time()

    def add(self, role: str, content: str) -> None:
        if role not in {"user", "assistant", "system", "tool"}:
            raise ValueError(f"Unknown role: {role!r}")
        if not isinstance(content, str):
            raise TypeError(f"content must be str, got {type(content).__name__}")

        self._conversation.append({"role": role, "content": content, "ts": time.time()})
        if len(self._conversation) > self.limit:
            self._conversation = self._conversation[-self.limit :]

    def get_recent(self, n: int | None = None) -> list[dict[str, str]]:
        return self._conversation[-(n or self.limit) :]

    def clear(self) -> None:
        self._conversation = []

    def get_context_string(self, n: int | None = None, separator: str = "\n") -> str:
        """Render recent turns as plain text for a prompt."""
        return separator.join(
            f"{m['role'].capitalize()}: {m['content']}" for m in self.get_recent(n)
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "limit": self.limit,
            "conversation": self._conversation,
            "created_at": self._creation_time,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ShortTermMemory:
        memory = cls(limit=data.get("limit"))
        memory._conversation = list(data.get("conversation", []))
        memory._creation_time = data.get("created_at", time.time())
        return memory


# ── Long-term ────────────────────────────────────────────────────────

class LongTermMemory:
    """Keyed facts persisted to a JSON file.

    Intentionally a keyed store, not a vector index. Resolving "Project X"
    to `PROJ` must be deterministic; fuzzy matching belongs in a later layer.
    """

    def __init__(self, db_path: str | None = None):
        self.db_path = db_path or default_settings.long_term_db_path
        self._facts: dict[str, dict[str, Any]] = {}
        self._lock = threading.RLock()
        self._load()

    # ── persistence ──────────────────────────────────────────────────

    def _load(self) -> None:
        if not os.path.exists(self.db_path):
            return
        try:
            with open(self.db_path, encoding="utf-8") as handle:
                data = json.load(handle)
            self._facts = data.get("facts", {})
            log.info("Loaded %d facts from %s", len(self._facts), self.db_path)
        except (json.JSONDecodeError, OSError) as exc:
            log.warning("Could not load long-term memory (%s); starting empty", exc)
            self._facts = {}

    def _save(self) -> None:
        """Atomic write: serialize to a temp file, then rename over the original."""
        directory = os.path.dirname(os.path.abspath(self.db_path))
        os.makedirs(directory, exist_ok=True)
        payload = {"version": 1, "facts": self._facts, "saved_at": time.time()}
        try:
            fd, tmp_path = tempfile.mkstemp(dir=directory, suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, ensure_ascii=False)
            os.replace(tmp_path, self.db_path)
        except OSError as exc:
            log.error("Could not save long-term memory: %s", exc)

    # ── writes ───────────────────────────────────────────────────────

    def add_fact(
        self,
        key: str,
        value: str,
        source: str | None = None,
        importance: float = 0.5,
    ) -> None:
        if not key or not key.strip():
            raise ValueError("key must be a non-empty string")
        if not isinstance(value, str):
            raise TypeError(f"value must be str, got {type(value).__name__}")

        key_lower = key.strip().lower()
        now = time.time()
        with self._lock:
            existing = self._facts.get(key_lower)
            self._facts[key_lower] = {
                "value": value,
                "source": source,
                "importance": max(0.0, min(1.0, importance)),
                "created_at": existing["created_at"] if existing else now,
                "updated_at": now,
                "confirmed_count": (existing.get("confirmed_count", 1) + 1) if existing else 1,
            }
            self._save()

    def delete_fact(self, key: str) -> bool:
        with self._lock:
            if self._facts.pop(key.strip().lower(), None) is None:
                return False
            self._save()
            return True

    # ── reads ────────────────────────────────────────────────────────

    def get_fact(self, key: str) -> dict[str, Any] | None:
        return self._facts.get(key.strip().lower())

    def search_facts(self, query: str, limit: int = 10) -> list[dict[str, Any]]:
        """Substring search over keys and values, most important first."""
        needle = query.strip().lower()
        if not needle:
            return []

        matches = [
            {"key": key, **fact}
            for key, fact in self._facts.items()
            if needle in key or needle in str(fact.get("value", "")).lower()
        ]
        matches.sort(key=lambda f: (f.get("importance", 0.0), f.get("updated_at", 0.0)), reverse=True)
        return matches[:limit]

    def list_facts(self, include_values: bool = True) -> list[dict[str, Any]]:
        facts = [{"key": key, **fact} for key, fact in self._facts.items()]
        facts.sort(key=lambda f: (f.get("importance", 0.0), f.get("updated_at", 0.0)), reverse=True)
        if not include_values:
            for fact in facts:
                fact.pop("value", None)
        return facts

    def get_context_for_llm(self, max_facts: int = 8) -> str:
        """Render the most important facts as prompt context."""
        facts = self.list_facts()[:max_facts]
        if not facts:
            return ""
        lines = ["Known context (long-term memory):"]
        for fact in facts:
            key = fact["key"].replace("_", " ").replace(".", " > ")
            lines.append(f"- {key}: {fact.get('value', '')}")
        return "\n".join(lines)

    def to_dict(self) -> dict[str, Any]:
        return {"db_path": self.db_path, "facts": self._facts}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LongTermMemory:
        memory = cls(db_path=data.get("db_path"))
        memory._facts = dict(data.get("facts", {}))
        return memory


# ── Facade ───────────────────────────────────────────────────────────

class MemoryManager:
    """Unified interface used by the orchestrator."""

    def __init__(self, short_limit: int | None = None, long_db_path: str | None = None):
        self.short_term = ShortTermMemory(limit=short_limit)
        self.long_term = LongTermMemory(db_path=long_db_path)

    # conversation
    def add_message(self, role: str, content: str) -> None:
        self.short_term.add(role, content)

    def get_conversation_context(self, n: int | None = None) -> str:
        return self.short_term.get_context_string(n)

    # facts
    def add_fact(self, key: str, value: str, source: str | None = None, importance: float = 0.5) -> None:
        self.long_term.add_fact(key, value, source, importance)

    def get_fact(self, key: str) -> dict[str, Any] | None:
        return self.long_term.get_fact(key)

    def search_facts(self, query: str, limit: int = 10) -> list[dict[str, Any]]:
        return self.long_term.search_facts(query, limit)

    def get_full_context(self, max_facts: int = 8) -> str:
        parts = []
        conversation = self.short_term.get_context_string()
        if conversation:
            parts.append(f"Recent conversation:\n{conversation}")
        long_context = self.long_term.get_context_for_llm(max_facts)
        if long_context:
            parts.append(long_context)
        return "\n\n".join(parts)

    def to_dict(self) -> dict[str, Any]:
        return {"short_term": self.short_term.to_dict(), "long_term": self.long_term.to_dict()}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MemoryManager:
        manager = cls()
        manager.short_term = ShortTermMemory.from_dict(data.get("short_term", {}))
        manager.long_term = LongTermMemory.from_dict(data.get("long_term", {}))
        return manager
