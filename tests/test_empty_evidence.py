"""Phase 2b item 4: a run with no evidence or no claims must not look
confident, and 'nothing to check' must never count as a pass."""

from __future__ import annotations

import pytest

from app.api.main import _build_result
from app.core import evaluation
from app.core.graph import route_after_verify, run_pipeline
from app.core.models import (
    Evidence,
    FusedKnowledge,
    JobStatus,
    LLMCallRecord,
    PipelineState,
    ReasoningOutput,
    ResearchJob,
)
from app.core.reflection import reflect
from app.core.verification import verify

FUSED = FusedKnowledge(
    topic="t",
    clusters={"T": [Evidence(claim=f"claim {i}", source=f"s{i}", source_detail="d") for i in range(5)]},
    agreements=["T: corroborated"],
)


@pytest.fixture
def sourdough(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return run_pipeline("What is the best way to bake sourdough bread?", user_id="empty")


def test_no_claims_is_not_a_pass():
    result = verify(ReasoningOutput(), FUSED)
    assert result.no_claims is True
    assert result.all_claims_supported is False
    assert result.unsupported_claims == []
    assert result.notes == "No claims to check."


def test_real_claims_are_not_marked_as_no_claims():
    assert verify(ReasoningOutput(claims=["claim 1 holds"]), FUSED).no_claims is False


def test_no_claims_goes_to_reflection_without_a_retry():
    """Even when an earlier attempt used a different query."""
    state = PipelineState(query="q", run_id="r", agent_query="q extra terms")
    state.verification = verify(ReasoningOutput(), FUSED)
    assert route_after_verify(state) == "reflect"


def test_no_claims_fails_the_quality_gate_even_with_a_real_model():
    model = "claude:claude-sonnet-5"
    state = PipelineState(query="q", run_id="r", final_report_markdown="# report")
    state.reasoning = ReasoningOutput(model_used=model)
    state.llm_calls = [LLMCallRecord(model=model, stage="direct", input_tokens=1, output_tokens=1, cost_usd=0.0)]
    state.fused_knowledge = FUSED
    # What a model-based check of zero claims would be labelled.
    state.verification = verify(ReasoningOutput(), FUSED).model_copy(
        update={"verification_method": "llm_entailment"})
    gate = _build_result(state)["quality_gate"]
    assert gate["llm_inference_succeeded"] is True
    assert gate["grounding_verified"] is False and gate["passed"] is False


def test_no_claims_gives_no_confidence_bonus_and_is_reported_as_its_own_gap():
    none = reflect(ReasoningOutput(), FUSED, False, no_claims=True)
    passed = reflect(ReasoningOutput(), FUSED, True)
    assert none.final_confidence < passed.final_confidence
    gaps = " | ".join(none.remaining_gaps)
    assert "no claims to check" in gaps.lower()
    assert "could not be verified" not in gaps  # there was no claim to fail


def test_confidence_with_zero_evidence_is_at_most_a_tenth():
    empty = FusedKnowledge(topic="t", agreements=["a", "b", "c"])
    table = [{"topic": str(i)} for i in range(5)]
    assert reflect(ReasoningOutput(comparison_table=table), empty, True).final_confidence <= 0.1


def test_sourdough_report_is_not_confident(sourdough):
    report = sourdough.final_report_markdown
    assert sourdough.reflection.final_confidence <= 0.1
    assert sourdough.verification.no_claims is True
    assert "No claims to check" in report
    assert "Claims consistent with evidence" not in report
    assert "All claims verified" not in report
    assert "No relevant evidence found" in report


def test_fleet_stats_do_not_count_no_claims_as_a_verification_pass(sourdough):
    job = ResearchJob(run_id="r", query="q", user_id="u", status=JobStatus.COMPLETED,
                      result=_build_result(sourdough))
    assert evaluation.compute_fleet_stats([job])["verification_pass_rate"] == 0.0


def test_dashboard_has_a_no_claims_label_checked_before_the_flagged_one():
    from app.api.dashboard import DASHBOARD_HTML
    body = DASHBOARD_HTML[DASHBOARD_HTML.index("function verificationLabel"):]
    body = body[:body.index("\n}\n")]
    assert body.index("v.no_claims") < body.index("!v.all_claims_supported")
    assert "No claims to check" in body
