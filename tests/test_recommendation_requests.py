"""Phase 2b item 3: recommendation questions are recognised, and reflection
says why there is no recommendation instead of always 'not requested'."""

from __future__ import annotations

import pytest

from app.core.graph import run_pipeline
from app.core.intent_analyzer import analyze
from app.core.models import Evidence, FusedKnowledge, IntentType, ReasoningOutput
from app.core.reflection import reflect


@pytest.mark.parametrize("query", [
    "Which should I choose, Kubernetes or Nomad? Recommend one.",
    "Should we use Postgres or MongoDB for our startup?",
    "Kubernetes or Nomad for a small team?",
    "Is Kafka or RabbitMQ better for event streaming?",
    "Compare Kubernetes vs Nomad",
    "Kafka versus RabbitMQ",
    "Which database should we pick for analytics?",
    "Help me choose a message queue",
    "Should I use GraphQL?",
])
def test_recommendation_requests_are_detected(query):
    assert analyze(query).requires_recommendation is True


@pytest.mark.parametrize("query", [
    "Should we use Postgres or MongoDB for our startup?",
    "Which should I choose, Kubernetes or Nomad? Recommend one.",
])
def test_choices_between_options_are_comparisons_not_general_qa(query):
    assert analyze(query).primary_type == IntentType.COMPARISON


@pytest.mark.parametrize("query", [
    "Explain how photosynthesis works",
    "What is the latency of Postgres?",
    "How do I install Python on Mac or Linux?",
    "What causes a deadlock or race condition?",
    "Explain whether or not TCP guarantees delivery",
    "Summarize the causes of inflation",
])
def test_plain_questions_are_not_recommendation_requests(query):
    assert analyze(query).requires_recommendation is False


def _fused(*sources: str, agreements=()) -> FusedKnowledge:
    evs = [Evidence(claim=f"claim {i}", source=s, source_detail="d") for i, s in enumerate(sources)]
    return FusedKnowledge(topic="t", clusters={"T": evs} if evs else {}, agreements=list(agreements))


TEMPLATE = "template:deterministic"


def _gaps(reasoning, fused, requested):
    return " | ".join(reflect(reasoning, fused, True, recommendation_requested=requested).remaining_gaps)


def test_gap_says_not_requested_when_it_was_not():
    gaps = _gaps(ReasoningOutput(model_used=TEMPLATE), _fused("a", "b"), False)
    assert "No recommendation was requested" in gaps and "withheld" not in gaps


def test_gap_says_withheld_and_why_without_a_model():
    gaps = _gaps(ReasoningOutput(model_used=TEMPLATE), _fused("a"), True)
    assert "requested but withheld" in gaps
    assert "no real model" in gaps and "independent sources" in gaps
    assert "No recommendation was requested" not in gaps


def test_gap_says_withheld_for_lack_of_evidence():
    assert "requested but withheld: no relevant evidence" in _gaps(ReasoningOutput(model_used=TEMPLATE), _fused(), True)


def test_gap_does_not_blame_a_missing_model_when_one_ran():
    gaps = _gaps(ReasoningOutput(model_used="claude:claude-sonnet-5"), _fused("a"), True)
    assert "requested but withheld" in gaps and "no real model" not in gaps


def test_cross_source_gap_only_appears_with_a_recommendation():
    without = _gaps(ReasoningOutput(model_used=TEMPLATE), _fused("a"), True)
    assert "cross-source agreement" not in without
    with_rec = _gaps(ReasoningOutput(model_used=TEMPLATE, recommendation="T"), _fused("a"), True)
    assert "No cross-source agreement" in with_rec and "withheld" not in with_rec


def test_pipeline_reports_a_requested_recommendation_as_withheld(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    state = run_pipeline("Which should I choose, Kubernetes or Nomad? Recommend one.", user_id="rec")
    gaps = " | ".join(state.reflection.remaining_gaps)
    assert "requested but withheld" in gaps
    assert "requested but withheld" in state.final_report_markdown
