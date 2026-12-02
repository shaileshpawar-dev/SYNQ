"""Phase 3, item A: leftovers from Phase 2b (N23, N25, the built-in corpus
domain anchor, and recall)."""

from __future__ import annotations

from app.core import evaluation
from app.core.models import FusedKnowledge, JobStatus, ReasoningOutput, ResearchJob

# --- A1 / N23: faithfulness is n/a when there is nothing to check -----------


def test_faithfulness_is_none_without_claims():
    fused = FusedKnowledge(topic="t", clusters={})
    faithfulness, hallucination = evaluation.compute_faithfulness(ReasoningOutput(claims=[]), fused)
    assert faithfulness is None
    assert hallucination is None


def test_evaluate_reports_none_for_a_run_without_claims():
    scores, _ = evaluation.evaluate(ReasoningOutput(), FusedKnowledge(topic="t"), [], 10)
    assert scores.faithfulness is None and scores.hallucination_rate is None


def _job(i: int, faithfulness):
    return ResearchJob(run_id=f"r{i}", query="q", status=JobStatus.COMPLETED,
                       result={"confidence": 0.5, "evidence": [],
                               "eval_scores": {"faithfulness": faithfulness, "latency_ms": 10}})


def test_fleet_stats_tolerate_runs_with_no_faithfulness():
    # /stats has no faithfulness average; a None score must not break it.
    stats = evaluation.compute_fleet_stats([_job(1, None), _job(2, 0.5)])
    assert stats["completed"] == 2 and stats["avg_latency_ms"] == 10


def test_quality_gate_does_not_pass_a_run_with_no_claims(tmp_path, monkeypatch):
    """None must not count as a pass: with no claims there is no grounding
    to verify, so the gate fails on grounding_verified, and faithfulness is
    reported as None (n/a), not 1.0."""
    monkeypatch.chdir(tmp_path)
    from app.api.main import _build_result
    from app.core.graph import run_pipeline
    state = run_pipeline("What is the best way to bake sourdough bread?", user_id="a1")
    gate = _build_result(state)["quality_gate"]
    assert gate["faithfulness"] is None
    assert gate["passed"] is False


def test_dashboard_shows_na_for_missing_faithfulness():
    from app.api.dashboard import DASHBOARD_HTML
    assert "ev.faithfulness == null ? 'n/a'" in DASHBOARD_HTML
