"""Review item #5: /health reports the configured LLM backend from config
alone — no provider client is constructed and no network call is made."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.adapters import llm as llm_module
from app.api.main import app


@pytest.fixture
def no_clients(monkeypatch):
    """Fail loudly if /health tries to construct any provider client."""
    def boom(*a, **k):
        raise AssertionError("/health must not construct a provider client")
    for cls in ("ClaudeLLM", "GeminiLLM", "BedrockLLM"):
        monkeypatch.setattr(llm_module, cls, boom)
    monkeypatch.setattr(llm_module, "get_llm", boom)


@pytest.mark.parametrize("env, expected", [
    ({"LLM_BACKEND": "gemini", "GEMINI_API_KEY": "k", "GEMINI_MODEL": "gemini-x"},
     {"llm_backend": "gemini", "active_llm": "gemini:gemini-x", "credentials_present": True}),
    ({"LLM_BACKEND": "gemini"},
     {"llm_backend": "gemini", "active_llm": "stub:deterministic", "credentials_present": False}),
    ({"LLM_BACKEND": "anthropic", "ANTHROPIC_API_KEY": "k", "CLAUDE_MODEL": "claude-sonnet-5"},
     {"llm_backend": "anthropic", "active_llm": "claude:claude-sonnet-5", "credentials_present": True}),
    ({"LLM_BACKEND": "bedrock", "BEDROCK_MODEL_ID": "global.anthropic.claude-sonnet-4-6"},
     {"llm_backend": "bedrock", "active_llm": "bedrock:global.anthropic.claude-sonnet-4-6",
      "credentials_present": None}),
])
def test_health_reports_configured_backend_without_clients(no_clients, monkeypatch, env, expected):
    for name in ("GEMINI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_MODEL", "CLAUDE_MODEL", "BEDROCK_MODEL_ID"):
        monkeypatch.delenv(name, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    body = TestClient(app).get("/health").json()
    # Phase 3 (B) added the search provider list; tested in test_search_providers.py.
    assert body.pop("search_providers")["enabled"] == []
    assert body == {"status": "ok", **expected}


def test_health_contains_no_key_material(no_clients, monkeypatch):
    monkeypatch.setenv("LLM_BACKEND", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "super-secret-gemini-key")
    assert "super-secret-gemini-key" not in TestClient(app).get("/health").text
