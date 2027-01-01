"""Health endpoint checks that do not need a live database or provider."""

from __future__ import annotations

from contextlib import contextmanager

from app.api import routes_health
from app.core.config import settings


def _stub_database(monkeypatch):
    class Result:
        def __init__(self, value=None):
            self.value = value

        def scalar_one(self):
            return self.value

    class Session:
        def __init__(self):
            self.values = iter([None, 0, 0, "PostgreSQL test"])

        def execute(self, _statement):
            return Result(next(self.values))

    @contextmanager
    def session_scope():
        yield Session()

    monkeypatch.setattr(routes_health, "session_scope", session_scope)


def test_production_health_does_not_call_the_model(monkeypatch):
    _stub_database(monkeypatch)
    monkeypatch.setattr(settings, "app_env", "prod")

    def fail_if_called():
        raise AssertionError("public production health must not spend provider quota")

    monkeypatch.setattr(routes_health, "get_llm", fail_if_called)

    response = routes_health.health(probe="llm")

    assert response == {"ok": True, "version": routes_health.VERSION}


def test_development_health_can_probe_the_model(monkeypatch):
    _stub_database(monkeypatch)
    monkeypatch.setattr(settings, "app_env", "dev")

    class FakeLLM:
        def health(self):
            return {"ok": True, "active_model": "test-model"}

    monkeypatch.setattr(routes_health, "get_llm", FakeLLM)

    response = routes_health.health(probe="llm")

    assert response["llm"]["ok"] is True
    assert response["llm"]["active_model"] == "test-model"
