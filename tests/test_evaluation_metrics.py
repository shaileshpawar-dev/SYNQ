"""
SYNQ evaluation-quality hardening — comprehensive tests for the
redesigned citation_accuracy and the three new metric families
(retrieval_quality, planning_efficiency, tool_usage_quality).

Root problem being fixed: citation_accuracy required exact string
equality between an LLM's own comparison_table topic wording and
fusion.py's cluster labels, so real-LLM output (which paraphrases
freely) could score 0.0 despite being genuinely evidence-grounded.
The redesign grades reasoning.claims against the real evidence pool by
keyword overlap (wording-agnostic) instead.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import pytest

from app.core import evaluation
from app.core.models import (
    AgentResult,
    Evidence,
    FusedKnowledge,
    LLMCallRecord,
    ReasoningOutput,
    ReflectionResult,
    ResearchPlan,
    SubTask,
    ToolCallRecord,
    VerificationResult,
)


@pytest.fixture(autouse=True)
def _isolated_data_dir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    yield


def _ev(claim, source="curated_paper_corpus", source_detail="d", confidence=0.8, agent="research_agent"):
    return Evidence(claim=claim, source=source, source_detail=source_detail, confidence=confidence, agent=agent)


VECTOR_EV = _ev("Vector search is fast and efficient for large-scale retrieval workloads.",
                source_detail="doc1")
GRAPH_EV = _ev("Graph databases support precise multi-hop reasoning over structured facts.",
               source="graph_traversal", source_detail="doc2", agent="graphrag_agent")


def _fused(evidence_by_cluster: dict[str, list[Evidence]]) -> FusedKnowledge:
    return FusedKnowledge(topic="t", clusters=evidence_by_cluster)


# ---------------------------------------------------------------------------
# citation_accuracy — 5 required scenarios
# ---------------------------------------------------------------------------

def test_1_correctly_paraphrased_claim_receives_credit():
    """Different sentence structure, same substantive keywords — the
    exact case that used to score 0.0 under exact-string cluster-label
    matching."""
    fused = _fused({"Vector Search": [VECTOR_EV]})
    reasoning = ReasoningOutput(claims=[
        "Large-scale retrieval workloads benefit from fast, efficient vector search.",
    ])
    acc, breakdown = evaluation.compute_citation_accuracy(reasoning, fused)
    assert acc == 1.0
    assert breakdown["claims"][0]["category"] == "supported"


def test_2_directly_supported_claim_receives_credit():
    fused = _fused({"Vector Search": [VECTOR_EV]})
    reasoning = ReasoningOutput(claims=[
        "Vector search is fast and efficient for large-scale retrieval workloads.",
    ])
    acc, breakdown = evaluation.compute_citation_accuracy(reasoning, fused)
    assert acc == 1.0
    assert breakdown["claims"][0]["category"] == "supported"
    assert breakdown["claims"][0]["overlap_ratio"] == 1.0


def test_3_unsupported_claim_receives_low_credit():
    """Shares a stray word with evidence (real overlap, not zero) but
    not enough to count as a real citation — distinct from 'missing'."""
    fused = _fused({"Vector Search": [VECTOR_EV]})
    reasoning = ReasoningOutput(claims=["Retrieval systems sometimes need careful tuning."])
    acc, breakdown = evaluation.compute_citation_accuracy(reasoning, fused)
    assert acc == 0.0
    assert breakdown["claims"][0]["category"] == "unsupported"
    assert 0 < breakdown["claims"][0]["overlap_ratio"] < evaluation.CITATION_PARTIAL_THRESHOLD


def test_4_claim_citing_unrelated_evidence_receives_low_credit():
    """Shares plenty of keywords with a real evidence item (would
    otherwise score 'supported') but asserts the OPPOSITE of what that
    evidence actually says — must be caught, not credited."""
    fused = _fused({"Vector Search": [VECTOR_EV]})
    reasoning = ReasoningOutput(claims=[
        "Vector search is slow and has a significant limitation for large-scale retrieval workloads.",
    ])
    acc, breakdown = evaluation.compute_citation_accuracy(reasoning, fused)
    assert acc == 0.0
    assert breakdown["claims"][0]["category"] == "cites_unrelated_evidence"
    assert breakdown["claims"][0]["overlap_ratio"] >= evaluation.CITATION_SUPPORTED_THRESHOLD


def test_5_missing_citation_is_detected():
    fused = _fused({"Vector Search": [VECTOR_EV]})
    reasoning = ReasoningOutput(claims=["Quantum entanglement enables instant communication across galaxies."])
    acc, breakdown = evaluation.compute_citation_accuracy(reasoning, fused)
    assert acc == 0.0
    assert breakdown["claims"][0]["category"] == "citation_missing"
    assert breakdown["claims"][0]["overlap_ratio"] == 0.0
    assert breakdown["claims"][0]["best_evidence"] is None


def test_citation_accuracy_averages_mixed_categories():
    fused = _fused({"Vector Search": [VECTOR_EV], "Graph": [GRAPH_EV]})
    reasoning = ReasoningOutput(claims=[
        "Vector search is fast and efficient for large-scale retrieval workloads.",  # supported (1.0)
        "Graph databases support precise multi-hop reasoning.",  # partially/fully supported
        "Quantum entanglement enables instant communication across galaxies.",  # missing (0.0)
    ])
    acc, breakdown = evaluation.compute_citation_accuracy(reasoning, fused)
    assert 0.0 < acc < 1.0
    assert breakdown["category_counts"].get("citation_missing") == 1


def test_citation_accuracy_no_claims_defaults_to_one():
    fused = _fused({"Vector Search": [VECTOR_EV]})
    acc, breakdown = evaluation.compute_citation_accuracy(ReasoningOutput(claims=[]), fused)
    assert acc == 1.0
    assert breakdown["note"]


# ---------------------------------------------------------------------------
# retrieval_quality (heuristic — explicitly labeled, not real precision/recall)
# ---------------------------------------------------------------------------

def test_retrieval_quality_is_labeled_heuristic():
    results = [AgentResult(agent_name="research_agent", task_id="t1", success=True, evidence=[VECTOR_EV])]
    _score, breakdown = evaluation.compute_retrieval_quality(results)
    assert breakdown["is_heuristic"] is True


def test_retrieval_quality_perfect_run_scores_high():
    results = [
        AgentResult(agent_name="research_agent", task_id="t1", success=True, evidence=[VECTOR_EV]),
        AgentResult(agent_name="graphrag_agent", task_id="t2", success=True, evidence=[GRAPH_EV]),
    ]
    score, breakdown = evaluation.compute_retrieval_quality(results)
    assert score > 0.7
    assert breakdown["retrieval_success_rate"] == 1.0
    assert breakdown["non_duplication_rate"] == 1.0
    assert breakdown["distinct_sources"] == 2


def test_retrieval_quality_penalizes_duplicate_evidence():
    dup = _ev("Vector search is fast and efficient for large-scale retrieval workloads.", source_detail="doc1")
    results = [AgentResult(agent_name="research_agent", task_id="t1", success=True, evidence=[VECTOR_EV, dup])]
    _score, breakdown = evaluation.compute_retrieval_quality(results)
    assert breakdown["non_duplication_rate"] == 0.5  # 1 distinct claim out of 2 items


def test_retrieval_quality_zero_evidence_scores_zero_not_fabricated():
    results = [AgentResult(agent_name="research_agent", task_id="t1", success=False, error="network down")]
    score, breakdown = evaluation.compute_retrieval_quality(results)
    assert score == 0.0
    assert breakdown["total_evidence_count"] == 0


def test_retrieval_quality_failed_agents_lower_success_rate():
    results = [
        AgentResult(agent_name="research_agent", task_id="t1", success=True, evidence=[VECTOR_EV]),
        AgentResult(agent_name="github_agent", task_id="t2", success=False, error="rate limited"),
    ]
    _score, breakdown = evaluation.compute_retrieval_quality(results)
    assert breakdown["retrieval_success_rate"] == 0.5


# ---------------------------------------------------------------------------
# planning_efficiency (deterministic, from real plan + execution state)
# ---------------------------------------------------------------------------

def _plan(subtasks):
    return ResearchPlan(goal="g", subtasks=subtasks)


def test_planning_efficiency_all_tasks_completed_and_useful():
    plan = _plan([
        SubTask(id="t1", assigned_agent="research_agent", description="d"),
        SubTask(id="t2", assigned_agent="fusion_engine", description="d", depends_on=["t1"]),
    ])
    results = [AgentResult(agent_name="research_agent", task_id="t1", success=True, evidence=[VECTOR_EV])]
    score, breakdown = evaluation.compute_planning_efficiency(
        plan, results, fused=_fused({}), reasoning=ReasoningOutput(),
        verification=VerificationResult(all_claims_supported=True), reflection=ReflectionResult(),
        verification_loops=0, max_verification_loops=2,
    )
    assert score == 1.0
    assert breakdown["completion_rate"] == 1.0
    assert breakdown["usefulness_rate"] == 1.0
    assert breakdown["retry_efficiency"] == 1.0
    assert breakdown["dependency_integrity"] == 1.0


def test_planning_efficiency_penalizes_failed_and_useless_tasks():
    plan = _plan([
        SubTask(id="t1", assigned_agent="research_agent", description="d"),
        SubTask(id="t2", assigned_agent="github_agent", description="d"),
    ])
    results = [
        AgentResult(agent_name="research_agent", task_id="t1", success=True, evidence=[]),  # completed, useless
        AgentResult(agent_name="github_agent", task_id="t2", success=False, error="down"),  # failed
    ]
    score, breakdown = evaluation.compute_planning_efficiency(
        plan, results, fused=None, reasoning=None, verification=None, reflection=None,
        verification_loops=0, max_verification_loops=2,
    )
    assert breakdown["failed_tasks"] == 1
    assert breakdown["useful_tasks"] == 0
    assert breakdown["usefulness_rate"] == 0.0
    assert score < 1.0


def test_planning_efficiency_retries_reduce_score():
    plan = _plan([SubTask(id="t1", assigned_agent="research_agent", description="d")])
    results = [AgentResult(agent_name="research_agent", task_id="t1", success=True, evidence=[VECTOR_EV])]
    score_no_retry, _ = evaluation.compute_planning_efficiency(
        plan, results, None, None, None, None, verification_loops=0, max_verification_loops=2)
    score_max_retry, breakdown = evaluation.compute_planning_efficiency(
        plan, results, None, None, None, None, verification_loops=2, max_verification_loops=2)
    assert breakdown["retry_efficiency"] == 0.0
    assert score_max_retry < score_no_retry


def test_planning_efficiency_detects_dangling_dependency():
    plan = _plan([
        SubTask(id="t1", assigned_agent="research_agent", description="d"),
        SubTask(id="t2", assigned_agent="fusion_engine", description="d", depends_on=["t1", "does_not_exist"]),
    ])
    results = [AgentResult(agent_name="research_agent", task_id="t1", success=True, evidence=[VECTOR_EV])]
    _score, breakdown = evaluation.compute_planning_efficiency(
        plan, results, _fused({}), ReasoningOutput(), None, None,
        verification_loops=0, max_verification_loops=2,
    )
    assert breakdown["dependency_integrity"] == 0.5  # 1 of 2 declared deps is valid


def test_planning_efficiency_no_plan_scores_zero_not_fabricated():
    score, breakdown = evaluation.compute_planning_efficiency(
        None, [], None, None, None, None, verification_loops=0, max_verification_loops=2)
    assert score == 0.0
    assert breakdown["total_planned_tasks"] == 0


def test_planning_efficiency_reports_replanning_and_parallelism_honestly():
    """This architecture never re-plans and always runs independent
    tasks concurrently — reported as fixed facts, not a measured signal
    that happens to always come out the same."""
    plan = _plan([
        SubTask(id="t1", assigned_agent="research_agent", description="d"),
        SubTask(id="t2", assigned_agent="github_agent", description="d"),
        SubTask(id="t3", assigned_agent="fusion_engine", description="d", depends_on=["t1", "t2"]),
    ])
    results = [
        AgentResult(agent_name="research_agent", task_id="t1", success=True, evidence=[VECTOR_EV]),
        AgentResult(agent_name="github_agent", task_id="t2", success=True, evidence=[]),
    ]
    _score, breakdown = evaluation.compute_planning_efficiency(
        plan, results, _fused({}), ReasoningOutput(), None, None,
        verification_loops=0, max_verification_loops=2,
    )
    assert breakdown["replanning_events"] == 0
    assert breakdown["parallelism_utilization"] == pytest.approx(2 / 3, abs=1e-3)


# ---------------------------------------------------------------------------
# tool_usage_quality (deterministic, from real ToolCallRecord data)
# ---------------------------------------------------------------------------

def _tool_call(tool_name, agent, success=True, error_category=None, input_summary="{}"):
    return ToolCallRecord(
        run_id="r1", task_id="t1", agent=agent, tool_name=tool_name,
        input_summary=input_summary, output_summary="{}",
        started_at="2026-01-01T00:00:00Z", finished_at="2026-01-01T00:00:01Z",
        latency_ms=10, success=success, error_category=error_category,
    )


def test_tool_usage_quality_perfect_run_scores_high():
    calls = [
        _tool_call("vector_search", "research_agent"),
        _tool_call("github_search", "github_agent"),
    ]
    score, breakdown = evaluation.compute_tool_usage_quality(calls)
    assert score == 1.0
    assert breakdown["success_rate"] == 1.0
    assert breakdown["appropriateness"] == 1.0


def test_tool_usage_quality_penalizes_failures_and_timeouts():
    calls = [
        _tool_call("vector_search", "research_agent", success=True),
        _tool_call("github_search", "github_agent", success=False, error_category="timeout"),
    ]
    score, breakdown = evaluation.compute_tool_usage_quality(calls)
    assert breakdown["failed_calls"] == 1
    assert breakdown["timeout_calls"] == 1
    assert score < 1.0


def test_tool_usage_quality_flags_inappropriate_tool_choice():
    """research_agent's documented tool is vector_search — calling a
    different tool is a real, checkable inappropriateness signal."""
    calls = [_tool_call("calculator", "research_agent")]
    _score, breakdown = evaluation.compute_tool_usage_quality(calls)
    assert breakdown["appropriateness"] == 0.0


def test_tool_usage_quality_excludes_uncovered_agents_from_appropriateness():
    """An agent this mapping doesn't cover shouldn't be penalized —
    conservative by construction, not a guess at intent."""
    calls = [_tool_call("memory_search", "some_future_agent")]
    _score, breakdown = evaluation.compute_tool_usage_quality(calls)
    assert breakdown["appropriateness"] == 1.0
    assert breakdown["appropriateness_calls_evaluated"] == 0


def test_tool_usage_quality_detects_repeated_identical_calls():
    calls = [
        _tool_call("vector_search", "research_agent", input_summary='{"query": "x"}'),
        _tool_call("vector_search", "research_agent", input_summary='{"query": "x"}'),
    ]
    _score, breakdown = evaluation.compute_tool_usage_quality(calls)
    assert breakdown["repeated_calls"] == 1
    assert breakdown["non_redundancy"] == 0.5


def test_tool_usage_quality_no_calls_scores_one_not_fabricated():
    score, breakdown = evaluation.compute_tool_usage_quality([])
    assert score == 1.0
    assert breakdown["total_tool_calls"] == 0


# ---------------------------------------------------------------------------
# Cumulative cost preservation (regression against the previous hardening
# phase — this task must not revert to last_usage-only accounting)
# ---------------------------------------------------------------------------

def test_evaluate_still_uses_cumulative_llm_calls_not_last_usage():
    reasoning = ReasoningOutput(claims=["Vector search is fast and efficient for large-scale retrieval workloads."])
    fused = _fused({"Vector Search": [VECTOR_EV]})
    model = "claude:claude-sonnet-5"
    calls = [
        LLMCallRecord(model=model, stage="tree_of_thoughts_branch_0", input_tokens=100_000,
                       output_tokens=50_000, cost_usd=evaluation.compute_cost_usd(
                           model, {"input_tokens": 100_000, "output_tokens": 50_000})),
        LLMCallRecord(model=model, stage="debate", input_tokens=200_000,
                      output_tokens=80_000, cost_usd=evaluation.compute_cost_usd(
                          model, {"input_tokens": 200_000, "output_tokens": 80_000})),
    ]
    scores, _breakdown = evaluation.evaluate(reasoning, fused, calls, latency_ms=100)
    last_call_only = evaluation.compute_cost_usd(model, {"input_tokens": 200_000, "output_tokens": 80_000})
    assert scores.cost_usd > last_call_only
    assert scores.llm_call_count == 2
    assert scores.input_tokens == 300_000
    assert scores.output_tokens == 130_000


# ---------------------------------------------------------------------------
# evaluate() end to end — all four families populated together, and
# graceful with-defaults behavior when the new keyword-only args are omitted
# ---------------------------------------------------------------------------

def test_evaluate_populates_all_new_metric_families():
    plan = _plan([SubTask(id="t1", assigned_agent="research_agent", description="d")])
    results = [AgentResult(agent_name="research_agent", task_id="t1", success=True, evidence=[VECTOR_EV])]
    calls = [_tool_call("vector_search", "research_agent")]
    reasoning = ReasoningOutput(claims=["Vector search is fast and efficient for large-scale retrieval workloads."])
    fused = _fused({"Vector Search": [VECTOR_EV]})

    scores, breakdown = evaluation.evaluate(
        reasoning, fused, [], latency_ms=100,
        agent_results=results, tool_calls=calls, plan=plan,
        verification=VerificationResult(all_claims_supported=True), reflection=ReflectionResult(),
        verification_loops=0, max_verification_loops=2,
    )
    assert scores.citation_accuracy == 1.0
    assert scores.retrieval_quality is not None and scores.retrieval_quality > 0
    assert scores.planning_efficiency is not None and scores.planning_efficiency > 0
    assert scores.tool_usage_quality == 1.0
    assert set(breakdown.keys()) == {"citation_accuracy", "retrieval_quality", "planning_efficiency", "tool_usage_quality"}


def test_evaluate_without_new_kwargs_defaults_honestly_not_crashing():
    """Backward compatibility: a caller passing only the original 4
    positional args (no agent_results/tool_calls/plan/...) must not
    crash — it gets honestly-zeroed/no-plan metrics, not a fabricated
    guess."""
    reasoning = ReasoningOutput(claims=[])
    fused = _fused({})
    scores, breakdown = evaluation.evaluate(reasoning, fused, [], latency_ms=50)
    assert scores.retrieval_quality == 0.0
    assert scores.planning_efficiency == 0.0
    assert scores.tool_usage_quality == 1.0  # no tool calls -> nothing to penalize
    assert breakdown["planning_efficiency"]["note"] == "no plan available"


# ---------------------------------------------------------------------------
# Dashboard serialization — static check that the dashboard actually reads
# and labels the new metrics (functional round-trip is covered in
# tests/test_api_async.py::test_completed_run_result_includes_new_evaluation_metrics)
# ---------------------------------------------------------------------------

def test_dashboard_renders_new_evaluation_metrics():
    from app.api.dashboard import DASHBOARD_HTML
    assert "technicalDetailsCard" in DASHBOARD_HTML
    for field in ("retrieval_quality", "planning_efficiency", "tool_usage_quality", "eval_breakdown"):
        assert field in DASHBOARD_HTML, f"dashboard doesn't reference {field}"
    # Heuristic metrics must say so in the UI, not just in code comments.
    assert "heuristic" in DASHBOARD_HTML.lower()


# ---------------------------------------------------------------------------
# Fleet stats — cross-run aggregation (portfolio-audit addition). Pure
# aggregation over already-stored ResearchJob.result data; no new
# instrumentation, so these tests build ResearchJob fixtures directly
# rather than running the full pipeline.
# ---------------------------------------------------------------------------

from app.core.models import JobStatus, ResearchJob  # noqa: E402


def _job(status: JobStatus, **result_fields) -> ResearchJob:
    result = None
    if result_fields or status == JobStatus.COMPLETED:
        result = {
            "confidence": 0.8, "verification": {"all_claims_supported": True},
            "evidence": [{"claim": "a"}, {"claim": "b"}],
            "eval_scores": {"latency_ms": 1000},
            "reasoning_model_used": "template:deterministic",
            **result_fields,
        }
    return ResearchJob(run_id="r", query="q", status=status, result=result)


def test_fleet_stats_empty_returns_none_averages_not_fabricated():
    stats = evaluation.compute_fleet_stats([])
    assert stats["total_runs"] == 0
    assert stats["completion_rate"] is None
    assert stats["avg_confidence"] is None


def test_fleet_stats_completion_rate_excludes_in_progress():
    jobs = [_job(JobStatus.COMPLETED), _job(JobStatus.FAILED), _job(JobStatus.QUEUED)]
    stats = evaluation.compute_fleet_stats(jobs)
    assert stats["total_runs"] == 3
    assert stats["completed"] == 1
    assert stats["failed"] == 1
    assert stats["in_progress"] == 1
    assert stats["completion_rate"] == 0.5  # 1 completed / (1 completed + 1 failed)


def test_fleet_stats_verification_pass_rate_and_confidence():
    jobs = [
        _job(JobStatus.COMPLETED, confidence=0.9, verification={"all_claims_supported": True}),
        _job(JobStatus.COMPLETED, confidence=0.5, verification={"all_claims_supported": False}),
    ]
    stats = evaluation.compute_fleet_stats(jobs)
    assert stats["avg_confidence"] == 0.7
    assert stats["verification_pass_rate"] == 0.5


def test_fleet_stats_real_llm_inference_rate_distinguishes_fallback():
    jobs = [
        _job(JobStatus.COMPLETED, reasoning_model_used="gemini:gemini-3.6-flash"),
        _job(JobStatus.COMPLETED, reasoning_model_used="template:deterministic"),
        _job(JobStatus.COMPLETED, reasoning_model_used="template:deterministic (llm call to bedrock failed)"),
    ]
    stats = evaluation.compute_fleet_stats(jobs)
    assert stats["real_llm_inference_rate"] == round(1 / 3, 3)


def test_fleet_stats_real_inference_agrees_with_quality_gate():
    """N3 follow-up: /stats uses the same rule as the per-run gate. Empty
    and stub labels never count; a recorded gate verdict wins."""
    jobs = [
        _job(JobStatus.COMPLETED, reasoning_model_used=""),
        _job(JobStatus.COMPLETED, reasoning_model_used="stub:deterministic"),
        _job(JobStatus.COMPLETED, reasoning_model_used="gemini:gemini-3.6-flash",
             quality_gate={"llm_inference_succeeded": False}),
        _job(JobStatus.COMPLETED, reasoning_model_used="gemini:gemini-3.6-flash",
             quality_gate={"llm_inference_succeeded": True}),
    ]
    stats = evaluation.compute_fleet_stats(jobs)
    assert stats["real_llm_inference_rate"] == 0.25


def test_fleet_stats_avg_evidence_and_latency():
    jobs = [
        _job(JobStatus.COMPLETED, evidence=[{"claim": "a"}], eval_scores={"latency_ms": 200}),
        _job(JobStatus.COMPLETED, evidence=[{"claim": "a"}, {"claim": "b"}, {"claim": "c"}],
             eval_scores={"latency_ms": 400}),
    ]
    stats = evaluation.compute_fleet_stats(jobs)
    assert stats["avg_evidence_count"] == 2.0
    assert stats["avg_latency_ms"] == 300
