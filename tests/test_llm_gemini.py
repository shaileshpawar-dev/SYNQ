"""
GeminiLLM tests — adds Google Gemini as a third LLM provider alongside
ClaudeLLM/BedrockLLM.

No real API call is made anywhere in this file: genai.Client is always
mocked (google-genai *is* a real installed dependency here — the
request shape is being checked against its real types — only the
network call itself is mocked, same pattern test_phase4.py already
uses for BedrockLLM against boto3).

Deliberately NOT in test_phase4.py: that whole module is gated behind
`pytest.importorskip("pgserver", ...)` at import time (needed for its
Postgres integration tests), which means its existing BedrockLLM
dispatch tests also skip on any machine without pgserver — this file
stays independent of that gate so Gemini's tests actually run here.
"""

from __future__ import annotations

import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import pytest

from app.adapters.llm import BedrockLLM, ClaudeLLM, GeminiLLM, StubLLM, get_llm


def _fake_gemini_response(text: str, prompt_tokens: int | None = 12, output_tokens: int | None = 34):
    usage = None
    if prompt_tokens is not None or output_tokens is not None:
        usage = SimpleNamespace(prompt_token_count=prompt_tokens, candidates_token_count=output_tokens)
    return SimpleNamespace(text=text, usage_metadata=usage)


# ---------------------------------------------------------------------------
# Construction
# ---------------------------------------------------------------------------

def test_gemini_llm_construction_uses_configured_model(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.1-pro-preview")
    with patch("google.genai.Client") as mock_client_cls:
        llm = GeminiLLM()
    assert llm.name == "gemini:gemini-3.1-pro-preview"
    assert llm.model == "gemini-3.1-pro-preview"
    mock_client_cls.assert_called_once_with(api_key="fake-key")


def test_gemini_llm_defaults_to_flash_when_model_unset(monkeypatch):
    """Regression for the live-debugging session that found the
    original default (gemini-2.5-flash) had been deprecated for new API
    keys — Google's API returned a 404 naming gemini-3.6-flash as the
    replacement, confirmed working with a real key/call. This pins the
    corrected default so a future revert (e.g. merge conflict, copy-
    paste from old docs) fails loudly here instead of silently shipping
    a model that 404s against a live account."""
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    with patch("google.genai.Client"):
        llm = GeminiLLM()
    assert llm.model == "gemini-3.6-flash"
    assert llm.name == "gemini:gemini-3.6-flash"


def test_gemini_llm_missing_api_key_raises(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        GeminiLLM()


# ---------------------------------------------------------------------------
# complete() — mocked call, response parsing, usage extraction
# ---------------------------------------------------------------------------

def test_gemini_llm_complete_returns_text_and_calls_correct_shape(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.6-flash")
    mock_client = MagicMock()
    mock_client.models.generate_content.return_value = _fake_gemini_response("Gemini-backed reasoning output.")

    with patch("google.genai.Client", return_value=mock_client):
        llm = GeminiLLM()
        result = llm.complete("system prompt", "user prompt", max_tokens=800)

    assert result == "Gemini-backed reasoning output."

    call_kwargs = mock_client.models.generate_content.call_args.kwargs
    assert call_kwargs["model"] == "gemini-3.6-flash"
    assert call_kwargs["contents"] == "user prompt"
    config = call_kwargs["config"]
    assert config.system_instruction == "system prompt"
    assert config.max_output_tokens == 800


def test_gemini_llm_populates_last_usage_from_usage_metadata(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    mock_client = MagicMock()
    mock_client.models.generate_content.return_value = _fake_gemini_response(
        "text", prompt_tokens=120, output_tokens=45)

    with patch("google.genai.Client", return_value=mock_client):
        llm = GeminiLLM()
        llm.complete("sys", "prompt")

    assert llm.last_usage == {"input_tokens": 120, "output_tokens": 45}


def test_gemini_llm_usage_extraction_degrades_gracefully_when_metadata_missing(monkeypatch):
    """Real API behavior: usage_metadata can be absent/None for some
    response types. Must not crash — falls back to zeros, same
    'zero when there's nothing to report' pattern evaluation.py already
    uses elsewhere for cost_usd."""
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    mock_client = MagicMock()
    mock_client.models.generate_content.return_value = _fake_gemini_response(
        "text", prompt_tokens=None, output_tokens=None)

    with patch("google.genai.Client", return_value=mock_client):
        llm = GeminiLLM()
        llm.complete("sys", "prompt")

    assert llm.last_usage == {"input_tokens": 0, "output_tokens": 0}


def test_gemini_llm_handles_missing_text_gracefully(monkeypatch):
    """A safety-blocked or empty-candidate response can have text=None."""
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    mock_client = MagicMock()
    mock_client.models.generate_content.return_value = SimpleNamespace(text=None, usage_metadata=None)

    with patch("google.genai.Client", return_value=mock_client):
        llm = GeminiLLM()
        result = llm.complete("sys", "prompt")

    assert result == ""


# ---------------------------------------------------------------------------
# get_llm() factory routing
# ---------------------------------------------------------------------------

def test_get_llm_dispatches_to_gemini_when_configured(monkeypatch):
    monkeypatch.setenv("LLM_BACKEND", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    with patch("google.genai.Client"):
        llm = get_llm()
    assert isinstance(llm, GeminiLLM)
    assert llm.name.startswith("gemini:")


def test_get_llm_falls_back_to_stub_when_gemini_backend_has_no_api_key(monkeypatch):
    monkeypatch.setenv("LLM_BACKEND", "gemini")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    llm = get_llm()
    assert isinstance(llm, StubLLM)
    assert llm.name == "stub:deterministic"


def test_get_llm_falls_back_to_stub_when_gemini_client_construction_fails(monkeypatch):
    monkeypatch.setenv("LLM_BACKEND", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    with patch("google.genai.Client", side_effect=Exception("network unreachable")):
        llm = get_llm()
    assert isinstance(llm, StubLLM)


def test_get_llm_gemini_backend_does_not_fall_through_to_anthropic(monkeypatch):
    """Matches BedrockLLM's existing precedent: if the explicitly-selected
    backend's own construction fails, get_llm() goes straight to StubLLM
    rather than silently trying a different provider whose key happens
    to also be set — the selected backend is what the caller asked for."""
    monkeypatch.setenv("LLM_BACKEND", "gemini")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-fake-anthropic-key")
    llm = get_llm()
    assert isinstance(llm, StubLLM)


# ---------------------------------------------------------------------------
# Existing Anthropic/Bedrock behavior preserved (release-audit discipline:
# a provider addition must not change dispatch for the other two)
# ---------------------------------------------------------------------------

def test_get_llm_still_defaults_to_anthropic_when_backend_unset(monkeypatch):
    monkeypatch.delenv("LLM_BACKEND", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-fake-key")
    with patch("anthropic.Anthropic"):
        llm = get_llm()
    assert isinstance(llm, ClaudeLLM)


def test_get_llm_still_falls_back_to_stub_with_no_credentials_at_all(monkeypatch):
    monkeypatch.delenv("LLM_BACKEND", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    llm = get_llm()
    assert isinstance(llm, StubLLM)


def test_get_llm_still_dispatches_to_bedrock_when_configured(monkeypatch):
    monkeypatch.setenv("LLM_BACKEND", "bedrock")
    with patch("boto3.client") as mock_boto:
        mock_boto.return_value = MagicMock()
        llm = get_llm()
    assert isinstance(llm, BedrockLLM)


# ---------------------------------------------------------------------------
# Diagnosability regression: reasoning.py's LLM-failure fallback previously
# swallowed the real exception completely (a bare `except Exception:` with
# no logging), which is exactly what made this incident hard to debug —
# `docker logs` showed only the generic "template:deterministic (llm call
# to gemini:... failed)" string, zero detail about the actual 404. Fixed by
# logging the real exception before falling back; this locks that in
# without a real network call by mocking the LLM to fail the same way a
# live provider error would.
# ---------------------------------------------------------------------------

def test_reasoning_logs_the_real_exception_on_llm_failure(caplog):
    import logging as _logging

    from app.core import reasoning
    from app.core.models import Evidence, FusedKnowledge

    fused = FusedKnowledge(
        topic="t", clusters={"Vector Search": [Evidence(
            claim="Vector search is fast.", source="curated_paper_corpus",
            source_detail="d", confidence=0.8, agent="research_agent")]},
    )

    class _FailingLLM:
        name = "gemini:gemini-2.5-flash"

        def complete(self, system, prompt, max_tokens=1500):
            raise RuntimeError(
                "404 NOT_FOUND. {'error': {'code': 404, 'message': "
                "'This model models/gemini-2.5-flash is no longer available "
                "to new users.'}}"
            )

    with caplog.at_level(_logging.WARNING):
        out = reasoning.reason(fused, requires_recommendation=False, llm=_FailingLLM())

    # The run still degrades gracefully (existing, correct behavior) ...
    assert out.model_used == "template:deterministic (llm call to gemini:gemini-2.5-flash failed)"
    # ... but the actual failure reason must now be visible somewhere,
    # not just the generic fallback label.
    assert "404" in caplog.text or "NOT_FOUND" in caplog.text, \
        "the real exception must be logged, not silently swallowed"
    assert "RuntimeError" in caplog.text


# ---------------------------------------------------------------------------
# Transient-error retry (local-run prompt, Mode A smoke check 3)
# ---------------------------------------------------------------------------
# The live smoke run on 3 Dec 2026 got "503 UNAVAILABLE ... high demand" on
# every Gemini call and each run fell back to the deterministic template:
# complete() made exactly one attempt. Transient statuses are now retried a
# bounded number of times with backoff; real client errors are not.

def _api_error(code: int, status: str):
    from google.genai import errors

    cls = errors.ServerError if code >= 500 else errors.ClientError
    return cls(code, {"error": {"code": code, "message": "x", "status": status}})


def _gemini_with(monkeypatch, side_effect):
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    monkeypatch.delenv("GEMINI_RETRY_ATTEMPTS", raising=False)
    with patch("google.genai.Client") as mock_client_cls:
        llm = GeminiLLM()
    generate = mock_client_cls.return_value.models.generate_content
    generate.side_effect = side_effect
    return llm, generate


def test_gemini_retries_a_transient_503_then_succeeds(monkeypatch):
    llm, generate = _gemini_with(monkeypatch, [_api_error(503, "UNAVAILABLE"), _api_error(503, "UNAVAILABLE"),
                                               _fake_gemini_response("ok")])
    sleeps = []
    with patch("app.adapters.llm.time.sleep", sleeps.append):
        assert llm.complete("sys", "prompt") == "ok"
    assert generate.call_count == 3
    assert sleeps == [2.0, 4.0]


@pytest.mark.parametrize("code, status", [(429, "RESOURCE_EXHAUSTED"), (500, "INTERNAL"), (504, "DEADLINE_EXCEEDED")])
def test_gemini_retries_every_transient_status(monkeypatch, code, status):
    llm, generate = _gemini_with(monkeypatch, [_api_error(code, status), _fake_gemini_response("ok")])
    with patch("app.adapters.llm.time.sleep", lambda s: None):
        assert llm.complete("sys", "prompt") == "ok"
    assert generate.call_count == 2


def test_gemini_gives_up_after_the_bounded_attempts_and_raises_the_real_error(monkeypatch):
    from google.genai import errors

    llm, generate = _gemini_with(monkeypatch, _api_error(503, "UNAVAILABLE"))
    with patch("app.adapters.llm.time.sleep", lambda s: None), pytest.raises(errors.ServerError, match="503"):
        llm.complete("sys", "prompt")
    assert generate.call_count == 3  # default GEMINI_RETRY_ATTEMPTS


def test_gemini_does_not_retry_a_client_error(monkeypatch):
    from google.genai import errors

    llm, generate = _gemini_with(monkeypatch, _api_error(400, "INVALID_ARGUMENT"))
    with patch("app.adapters.llm.time.sleep", lambda s: pytest.fail("must not sleep")), \
            pytest.raises(errors.ClientError):
        llm.complete("sys", "prompt")
    assert generate.call_count == 1


def test_gemini_retry_attempts_are_configurable(monkeypatch):
    llm, generate = _gemini_with(monkeypatch, _api_error(503, "UNAVAILABLE"))
    monkeypatch.setenv("GEMINI_RETRY_ATTEMPTS", "1")
    with patch("app.adapters.llm.time.sleep", lambda s: None), pytest.raises(Exception):
        llm.complete("sys", "prompt")
    assert generate.call_count == 1


def _quota_error(retry_delay: str):
    from google.genai import errors

    return errors.ClientError(429, {"error": {"code": 429, "message": "quota", "status": "RESOURCE_EXHAUSTED",
                                              "details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo",
                                                           "retryDelay": retry_delay}]}})


def test_gemini_does_not_retry_an_exhausted_daily_quota(monkeypatch):
    """The live run hit the free tier's 20 requests/day; Google answered 429
    with retryDelay '79369s'. Retrying only burns the next day's quota."""
    from google.genai import errors

    llm, generate = _gemini_with(monkeypatch, _quota_error("79369s"))
    with patch("app.adapters.llm.time.sleep", lambda s: pytest.fail("must not sleep")), \
            pytest.raises(errors.ClientError, match="429"):
        llm.complete("sys", "prompt")
    assert generate.call_count == 1


def test_gemini_honours_a_short_server_retry_delay(monkeypatch):
    llm, generate = _gemini_with(monkeypatch, [_quota_error("7s"), _fake_gemini_response("ok")])
    sleeps = []
    with patch("app.adapters.llm.time.sleep", sleeps.append):
        assert llm.complete("sys", "prompt") == "ok"
    assert sleeps == [7.0]
