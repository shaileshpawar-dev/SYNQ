"""Finding N3: the quality gate must not count the deterministic stub /
template fallback as successful LLM inference, and must derive that from
what the run recorded, not from a fresh get_llm() call."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.api import main
from app.core.models import LLMCallRecord, PipelineState, ReasoningOutput
from tests.conftest import AUTH_HEADERS, wait_for_completion


def _state(model_used: str, provider_error: str | None = None, calls: list[str] | None = None) -> PipelineState:
    state = PipelineState(query="q", run_id="r1")
    state.reasoning = ReasoningOutput(model_used=model_used, provider_error=provider_error)
    state.llm_calls = [LLMCallRecord(model=m, stage="direct", input_tokens=10, output_tokens=10, cost_usd=0.0)
                       for m in (calls or [])]
    return state


@pytest.mark.parametrize("model_used", [
    "stub:deterministic",
    "template:deterministic",
    "template:deterministic (llm call to gemini:gemini-3.6-flash failed)",
    "",
])
def test_deterministic_or_failed_reasoning_is_not_inference(model_used):
    assert main._llm_inference_succeeded(_state(model_used)) is False


def test_real_model_with_real_calls_is_inference():
    assert main._llm_inference_succeeded(
        _state("claude:claude-sonnet-5", calls=["claude:claude-sonnet-5"])) is True


def test_provider_error_is_not_inference():
    assert main._llm_inference_succeeded(
        _state("claude:claude-sonnet-5", provider_error="RuntimeError: 503")) is False


def test_only_stub_calls_recorded_is_not_inference():
    assert main._llm_inference_succeeded(
        _state("claude:claude-sonnet-5", calls=["stub:deterministic"])) is False


def test_no_reasoning_is_not_inference():
    assert main._llm_inference_succeeded(PipelineState(query="q", run_id="r1")) is False


def test_build_result_does_not_consult_current_llm_config(monkeypatch):
    """The gate reflects the run, not whatever LLM is configured now."""
    def _boom():
        raise AssertionError("_build_result must not call get_llm()")
    monkeypatch.setattr(main, "get_llm", _boom)
    result = main._build_result(_state("claude:claude-sonnet-5", calls=["claude:claude-sonnet-5"]))
    assert result["quality_gate"]["llm_inference_succeeded"] is True


def test_stub_run_through_api_fails_the_gate_and_stats_report_zero_real_inference(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    client = TestClient(main.app, headers=AUTH_HEADERS)
    run_id = client.post("/research", json={"query": "Compare RAG vs GraphRAG"}).json()["run_id"]
    status = wait_for_completion(client, run_id)
    assert status["status"] == "completed"
    assert status["quality_passed"] is False

    job = client.get(f"/research/{run_id}").json()
    gate = job["result"]["quality_gate"]
    assert gate["llm_inference_succeeded"] is False
    assert gate["workflow_completed"] is True
    assert job["result"]["reasoning_model_used"].startswith("template:deterministic")

    stats = client.get("/stats").json()
    assert stats["real_llm_inference_rate"] == 0.0
