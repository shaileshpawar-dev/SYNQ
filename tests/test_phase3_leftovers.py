"""Phase 3, item A: leftovers from Phase 2b (N23, N25, the built-in corpus
domain anchor, and recall)."""

from __future__ import annotations

import pytest

from app.core import evaluation, relevance
from app.core.models import (
    AgentResult,
    Evidence,
    FusedKnowledge,
    JobStatus,
    ReasoningOutput,
    ResearchJob,
)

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


# --- A2 / N25: short technical terms are content terms ------------------------

def _keeps(query: str, claim: str, source: str = "web_search_api", llm=None) -> bool:
    result = AgentResult(agent_name="a", task_id="t", success=True,
                         evidence=[Evidence(claim=claim, source=source, source_detail="d")])
    filtered, _ = relevance.filter_agent_results(query, [result], llm=llm)
    return bool(filtered[0].evidence)


def test_tokenizer_keeps_allowlisted_short_terms():
    terms = relevance.content_terms("C++ and C# vs Go, AI/ML on k8s with JS, TS, R, UI, UX, DB, OS")
    for t in ("c++", "c#", "go", "ai", "ml", "k8s", "js", "ts", "r", "ui", "ux", "db", "os"):
        assert t in terms, t
    # Only the allowlist: other two-letter words and stray symbols are not terms.
    assert "an" not in relevance.content_terms("an example")
    assert relevance.content_terms("foo++ bar#") == ["foo", "bar"]


@pytest.mark.parametrize("query, claim", [
    ("Should I learn Go or Rust?", "Go compiles quickly to a single binary."),
    ("How is AI used in radiology?", "AI triage tools flag urgent scans."),
    ("Is C# good for games?", "C# is the scripting language of Unity."),
])
def test_short_term_alone_can_make_an_item_relevant(query, claim):
    assert _keeps(query, claim)


def test_c_sharp_and_c_plus_plus_stay_distinct():
    assert not _keeps("What is new in C#?", "C++ templates are resolved at compile time.")
