"""
SYNQ hardening — cumulative LLM usage/cost accounting.

Root cause being regression-tested: LLM.last_usage is overwritten on
every complete() call, so a run with multiple LLM calls (Tree-of-
Thoughts branches + Debate all reuse one LLM instance) previously
reported only the final call's tokens/cost via state.llm_usage, wildly
undercounting anything beyond the simplest single-call "direct"
reasoning path.

Fix: every LLM.complete() call now goes through LLM._record_usage(),
which appends to self.call_log (in addition to updating last_usage,
unchanged) so nothing is lost. node_reason (graph.py) slices call_log
before/after each reasoning phase into LLMCallRecords (model, stage,
tokens, per-call cost via the existing compute_cost_usd), accumulated
onto PipelineState.llm_calls across the whole run (including across
verification retries, which re-invoke node_reason). evaluation.evaluate()
now sums that list for EvalScores.cost_usd/input_tokens/output_tokens/
total_tokens instead of costing a single usage dict.
"""

from __future__ import annotations

import json
import os
import sys
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import pytest

from app.adapters.llm import LLM, StubLLM
from app.core import evaluation
from app.core.models import Evidence, FusedKnowledge, LLMCallRecord, ReasoningOutput


@pytest.fixture(autouse=True)
def _isolated_data_dir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    yield


class _FakeLLM(LLM):
    """Test double — deterministic, incrementing usage per call, no
    network. Mirrors the real providers' contract: complete() always
    goes through self._record_usage()."""
    name = "claude:claude-sonnet-5"

    def __init__(self, usages: list[tuple[int, int]] | None = None):
        self._usages = usages or []
        self._n = 0

    def complete(self, system, prompt, max_tokens=1500):
        if self._n < len(self._usages):
            in_t, out_t = self._usages[self._n]
        else:
            in_t, out_t = (100, 50)  # default if more calls happen than pre-scripted
        self._n += 1
        self._record_usage(in_t, out_t)
        return json.dumps({"comparison_table": [{"topic": "X", "evidence_count": "1",
                                                    "key_point": "k", "assessment": "a"}],
                            "claims": ["claim"], "recommendation": "X",
                            "recommendation_rationale": "because"})


def _fused_multi_cluster() -> FusedKnowledge:
    return FusedKnowledge(
        topic="t",
        clusters={
            "Vector Search": [Evidence(claim="Vector search is fast.", source="curated_paper_corpus",
                                        source_detail="d", confidence=0.8, agent="research_agent")],
            "Graph Search": [Evidence(claim="Graph search is precise.", source="graph_traversal",
                                       source_detail="d", confidence=0.7, agent="graphrag_agent")],
        },
    )


# ---------------------------------------------------------------------------
# 1. Single LLM call
# ---------------------------------------------------------------------------

def test_single_call_records_one_entry_and_matches_last_usage():
    llm = _FakeLLM(usages=[(200, 100)])
    llm.complete("sys", "prompt")
    assert llm.call_log == [{"input_tokens": 200, "output_tokens": 100}]
    assert llm.last_usage == {"input_tokens": 200, "output_tokens": 100}


# ---------------------------------------------------------------------------
# 2. Multiple LLM calls on one instance
# ---------------------------------------------------------------------------

def test_multiple_calls_accumulate_without_losing_earlier_ones():
    llm = _FakeLLM(usages=[(100, 50), (200, 75), (300, 125)])
    for _ in range(3):
        llm.complete("sys", "prompt")
    assert llm.call_log == [
        {"input_tokens": 100, "output_tokens": 50},
        {"input_tokens": 200, "output_tokens": 75},
        {"input_tokens": 300, "output_tokens": 125},
    ]
    # last_usage's existing behavior is unchanged — still only the most recent call
    assert llm.last_usage == {"input_tokens": 300, "output_tokens": 125}


# ---------------------------------------------------------------------------
# 3. Tree-of-Thoughts + Debate: multiple real calls in one run, not double-counted
# ---------------------------------------------------------------------------

def test_full_pipeline_tot_debate_cumulative_usage_exceeds_last_call_alone():
    llm = _FakeLLM(usages=[(100, 50), (200, 100), (300, 150), (400, 200)])  # 3 branches + 1 debate

    with patch("app.core.graph.get_llm", return_value=llm):
        from app.core.graph import run_pipeline
        # Phase 2 (#7): the old question reached Tree-of-Thoughts only because
        # off-topic seed evidence formed extra clusters; with relevance filtering
        # it has one relevant cluster, so the test uses an on-topic question
        # that genuinely has 2+ relevant evidence clusters.
        state = run_pipeline("Compare episodic vector memory and knowledge graph memory for agents, and recommend one")

    assert state.reasoning_strategy == "tree_of_thoughts+debate"
    assert len(state.llm_calls) >= 2  # at minimum some branches + debate

    stages = {c.stage.rsplit("_", 1)[0] if c.stage.startswith("tree_of_thoughts_branch") else c.stage
              for c in state.llm_calls}
    assert "tree_of_thoughts_branch" in stages
    assert "debate" in stages

    cumulative_input = sum(c.input_tokens for c in state.llm_calls)
    cumulative_output = sum(c.output_tokens for c in state.llm_calls)
    # The bug being regression-tested: llm_usage (last-call-only) would
    # under-report whenever more than one call happened.
    assert cumulative_input > state.llm_usage["input_tokens"]
    assert cumulative_output > state.llm_usage["output_tokens"]
    assert state.eval_scores.input_tokens == cumulative_input
    assert state.eval_scores.output_tokens == cumulative_output
    assert state.eval_scores.total_tokens == cumulative_input + cumulative_output
    assert state.eval_scores.llm_call_count == len(state.llm_calls)


def test_verification_retry_accumulates_across_multiple_node_reason_invocations():
    """node_reason can run more than once per pipeline run (a
    verification retry re-invokes it). Calls from an earlier attempt
    must not be lost or double-counted when a later attempt adds more."""
    # Every branch/debate call returns unparseable claims relative to evidence,
    # so verification keeps failing and retries up to MAX_VERIFICATION_LOOPS.
    llm = _FakeLLM(usages=[(100, 50)] * 20)

    with patch("app.core.graph.get_llm", return_value=llm):
        from app.core.graph import run_pipeline
        # Phase 2 (#7): the old question reached Tree-of-Thoughts only because
        # off-topic seed evidence formed extra clusters; with relevance filtering
        # it has one relevant cluster, so the test uses an on-topic question
        # that genuinely has 2+ relevant evidence clusters.
        state = run_pipeline("Compare episodic vector memory and knowledge graph memory for agents, and recommend one")

    assert len(state.llm_calls) == llm._n  # every real call made ended up recorded exactly once
    assert sum(c.input_tokens for c in state.llm_calls) == 100 * llm._n


# ---------------------------------------------------------------------------
# 4. Mixed-provider calls: the architecture selects exactly one provider per
# run (get_llm() reads LLM_BACKEND once), so a single run never actually
# mixes providers — but the aggregation utility itself is provider-agnostic
# and must handle a mixed list correctly regardless, since nothing about it
# assumes a single model.
# ---------------------------------------------------------------------------

def test_cumulative_usage_aggregation_is_provider_agnostic():
    mixed_calls = [
        LLMCallRecord(model="claude:claude-sonnet-5", stage="direct", input_tokens=1_000_000,
                       output_tokens=1_000_000, cost_usd=evaluation.compute_cost_usd(
                           "claude:claude-sonnet-5", {"input_tokens": 1_000_000, "output_tokens": 1_000_000})),
        LLMCallRecord(model="gemini:gemini-3.6-flash", stage="debate", input_tokens=500,
                      output_tokens=200, cost_usd=evaluation.compute_cost_usd(
                          "gemini:gemini-3.6-flash", {"input_tokens": 500, "output_tokens": 200})),
    ]
    cost, in_tok, out_tok = evaluation.compute_cumulative_usage(mixed_calls)
    assert in_tok == 1_000_500
    assert out_tok == 1_000_200
    assert cost == pytest.approx(mixed_calls[0].cost_usd + mixed_calls[1].cost_usd, rel=1e-9)


# ---------------------------------------------------------------------------
# 5. Unavailable usage metadata
# ---------------------------------------------------------------------------

def test_zero_usage_call_contributes_zero_not_fabricated():
    """Mirrors GeminiLLM's real graceful-degradation path (usage_metadata
    absent -> 0/0) and StubLLM. Must not crash, must not invent a
    nonzero estimate."""
    calls = [LLMCallRecord(model="gemini:gemini-3.6-flash", stage="direct",
                            input_tokens=0, output_tokens=0, cost_usd=0.0)]
    cost, in_tok, out_tok = evaluation.compute_cumulative_usage(calls)
    assert (cost, in_tok, out_tok) == (0.0, 0, 0)


def test_empty_llm_calls_list_does_not_crash():
    """Stub-only runs never call llm.complete() at all (reasoning.reason()
    short-circuits for stub:deterministic before calling it) — llm_calls
    can legitimately be empty. Must still produce valid, zeroed EvalScores,
    not an error."""
    reasoning_out = ReasoningOutput(claims=[], comparison_table=[])
    fused = _fused_multi_cluster()
    scores, _breakdown = evaluation.evaluate(reasoning_out, fused, [], latency_ms=100)
    assert scores.cost_usd == 0.0
    assert scores.input_tokens == 0
    assert scores.output_tokens == 0
    assert scores.total_tokens == 0
    assert scores.llm_call_count == 0


def test_stub_llm_direct_call_records_zero_cost_usage():
    llm = StubLLM()
    llm.complete("sys", "prompt")
    assert llm.call_log == [{"input_tokens": 0, "output_tokens": 0}]
    assert evaluation.compute_cost_usd(llm.name, llm.call_log[0]) == 0.0


# ---------------------------------------------------------------------------
# 6. Cost aggregation
# ---------------------------------------------------------------------------

def test_cost_aggregation_matches_sum_of_individually_computed_costs():
    usages = [{"input_tokens": 100_000, "output_tokens": 50_000},
              {"input_tokens": 250_000, "output_tokens": 10_000},
              {"input_tokens": 0, "output_tokens": 0}]
    model = "claude:claude-sonnet-5"
    per_call_costs = [evaluation.compute_cost_usd(model, u) for u in usages]

    calls = [LLMCallRecord(model=model, stage=f"call_{i}", input_tokens=u["input_tokens"],
                            output_tokens=u["output_tokens"], cost_usd=c)
             for i, (u, c) in enumerate(zip(usages, per_call_costs))]
    total_cost, total_in, total_out = evaluation.compute_cumulative_usage(calls)

    assert total_cost == pytest.approx(sum(per_call_costs), rel=1e-9)
    assert total_in == sum(u["input_tokens"] for u in usages)
    assert total_out == sum(u["output_tokens"] for u in usages)


def test_evaluate_uses_cumulative_cost_not_single_call():
    reasoning_out = ReasoningOutput(claims=["Vector search is fast."], comparison_table=[])
    fused = _fused_multi_cluster()
    model = "claude:claude-sonnet-5"
    calls = [
        LLMCallRecord(model=model, stage="tree_of_thoughts_branch_0", input_tokens=100_000,
                       output_tokens=50_000, cost_usd=evaluation.compute_cost_usd(
                           model, {"input_tokens": 100_000, "output_tokens": 50_000})),
        LLMCallRecord(model=model, stage="debate", input_tokens=200_000,
                      output_tokens=80_000, cost_usd=evaluation.compute_cost_usd(
                          model, {"input_tokens": 200_000, "output_tokens": 80_000})),
    ]
    scores, _breakdown = evaluation.evaluate(reasoning_out, fused, calls, latency_ms=500)

    last_call_only_cost = evaluation.compute_cost_usd(model, {"input_tokens": 200_000, "output_tokens": 80_000})
    assert scores.cost_usd > last_call_only_cost  # cumulative, not last-call-only
    assert scores.cost_usd == pytest.approx(calls[0].cost_usd + calls[1].cost_usd, rel=1e-9)
    assert scores.llm_call_count == 2
