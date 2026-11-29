"""Review item #22: verification retries replace evidence instead of
duplicating it, a retry must change the search query, and fusion
deduplicates evidence by (claim, source)."""

from __future__ import annotations

import pytest

from app.core import graph as graph_module
from app.core.fusion import dedupe_evidence, fuse
from app.core.graph import route_after_verify, run_pipeline
from app.core.models import (
    AgentResult,
    Evidence,
    PipelineState,
    ReasoningOutput,
    VerificationResult,
)
from app.core.reflection import reflect
from app.core.retry_query import augment_query

SOURDOUGH = "What is the best way to bake sourdough bread?"


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # fresh data/ for the vector/memory/trace stores


def _all_evidence(state: PipelineState) -> list[Evidence]:
    return [e for evs in state.fused_knowledge.clusters.values() for e in evs]


def test_sourdough_run_has_no_duplicate_evidence(isolated):
    state = run_pipeline(SOURDOUGH, user_id="retry-test")
    evidence = _all_evidence(state)
    unique = {(e.claim.strip().lower(), e.source.strip().lower()) for e in evidence}
    assert len(evidence) == len(unique)
    # agent_results holds only the latest attempt, never an accumulation
    assert len(state.agent_results) == len(state.agent_attempts[-1]["agents"])


def test_each_retry_uses_a_different_query(isolated):
    state = run_pipeline(SOURDOUGH, user_id="retry-test")
    queries = [a["query"] for a in state.agent_attempts]
    assert queries[0] == SOURDOUGH
    assert len(queries) == len(set(queries)), queries
    assert len(state.agent_attempts) == state.verification_loops + 1


def test_reflection_counts_distinct_evidence(isolated):
    state = run_pipeline(SOURDOUGH, user_id="retry-test")
    n = len(_all_evidence(state))
    text = " ".join(state.reflection.improvements_made + state.reflection.remaining_gaps)
    if n >= 4:
        assert f"Backed by {n} distinct pieces" in text


def test_no_retry_when_the_query_would_not_change():
    state = PipelineState(query="q", run_id="r")
    state.verification = VerificationResult(all_claims_supported=False, unsupported_claims=[], notes="")
    state.agent_query = augment_query("q", [])  # == "q"
    assert route_after_verify(state) == "reflect"


def test_retry_happens_when_the_query_changes():
    state = PipelineState(query="q", run_id="r", agent_query="q")
    state.verification = VerificationResult(
        all_claims_supported=False, unsupported_claims=["Fermentation timing matters"], notes="")
    assert route_after_verify(state) == "retry"


def test_retry_replaces_agent_results(isolated):
    state = run_pipeline("Compare Kubernetes vs Nomad", user_id="retry-test")
    # Every attempt's evidence count describes that attempt alone.
    for attempt in state.agent_attempts:
        assert attempt["evidence_count"] == sum(a["evidence_count"] for a in attempt["agents"] if a["success"])
    assert sum(len(r.evidence) for r in state.agent_results if r.success) == state.agent_attempts[-1]["evidence_count"]


def test_augment_query_adds_new_terms_deterministically():
    q = augment_query("compare kubernetes nomad", ["Scheduling latency is supported by 3 pieces of evidence."])
    assert q.startswith("compare kubernetes nomad ")
    assert "scheduling" in q and "latency" in q
    assert "supported" not in q and "evidence" not in q
    assert augment_query("compare kubernetes nomad", []) == "compare kubernetes nomad"


def test_dedupe_by_normalized_claim_and_source():
    evs = [
        Evidence(claim="Raft needs a quorum.", source="doc", source_detail="a"),
        Evidence(claim="  raft needs a QUORUM. ", source="DOC", source_detail="b"),
        Evidence(claim="Raft needs a quorum.", source="other", source_detail="c"),
    ]
    assert [e.source_detail for e in dedupe_evidence(evs)] == ["a", "c"]


def test_fuse_counts_a_finding_found_twice_once():
    ev = Evidence(claim="Sourdough needs a mature starter culture.", source="doc", source_detail="1")
    results = [
        AgentResult(agent_name="research_agent", task_id="t1", success=True, evidence=[ev]),
        AgentResult(agent_name="knowledge_agent", task_id="t2", success=True, evidence=[ev.model_copy()]),
    ]
    fused = fuse("q", results)
    assert sum(len(v) for v in fused.clusters.values()) == 1
    out = reflect(ReasoningOutput(), fused, verification_passed=True)
    assert any("Fewer than 4 distinct" in g for g in out.remaining_gaps)


def test_graph_module_exposes_attempt_query_helper():
    state = PipelineState(query="base", run_id="r")
    assert graph_module._next_search_query(state) == "base"
