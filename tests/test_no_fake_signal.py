"""Review items #23, #24, #25: agents and reflection stop producing fake
signal — no hardcoded math, no traversal meta-text as evidence, failed
verification is reported as a gap, and no memory-domain bias."""

from __future__ import annotations

import asyncio

import pytest

from app.adapters.graph_store import NetworkXGraphStore, first_sentence
from app.agents.specialists import (
    BenchmarkMathAgent,
    GraphRAGAgent,
    extract_numeric_ranges,
)
from app.core.fusion import fuse
from app.core.intent_analyzer import analyze
from app.core.models import (
    AgentResult,
    Evidence,
    FusedKnowledge,
    ReasoningOutput,
    SubTask,
)
from app.core.reflection import reflect
from app.tools.calculator import CalculatorTool
from app.tools.graph_search import GraphSearchTool
from app.tools.registry import ToolRegistry


def _task(agent: str) -> SubTask:
    return SubTask(id="t1", description="d", assigned_agent=agent)


# --- #23 math agent -----------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ("p95 is 20-80 ms", [(20.0, 80.0, "ms")]),
    ("p95 is 20–80ms", [(20.0, 80.0, "ms")]),
    ("between 1,000 to 3,000 ms per pass", [(1000.0, 3000.0, "ms")]),
    ("between 5 and 10 seconds", [(5.0, 10.0, "seconds")]),
    ("What is the latency of Postgres?", []),
])
def test_extract_numeric_ranges(text, expected):
    assert extract_numeric_ranges(text) == expected


def _run_math(query: str):
    registry = ToolRegistry()
    registry.register(CalculatorTool())
    result = asyncio.run(BenchmarkMathAgent().run(_task("math_agent"), query, registry, "r"))
    return result, registry


def test_math_agent_returns_no_evidence_without_numbers():
    result, registry = _run_math("What is the latency of Postgres?")
    assert result.success and result.evidence == []
    assert "No numeric ranges" in result.raw_notes
    assert registry.call_log == []  # no calculator call at all


def test_math_agent_computes_midpoints_from_the_query_via_calculator():
    result, registry = _run_math("Our cache answers in 20-80 ms and the DB in 1,000 to 3,000 ms")
    claims = [e.claim for e in result.evidence]
    assert any("50 ms" in c for c in claims)
    assert any("2,000 ms" in c for c in claims)
    assert len([c for c in registry.call_log if c.tool_name == "calculator"]) == 2
    assert all("vector retrieval" not in c for c in claims)  # the old hardcoded text


# --- #24 GraphRAG ---------------------------------------------------------------

def _graph():
    g = NetworkXGraphStore()
    g.add_doc("d1", "Raft Consensus", "Raft elects a leader with randomized timeouts. Logs replicate.", "paper")
    g.add_doc("d2", "Paxos Notes", "Paxos reaches consensus with proposers and acceptors. It is subtle.", "paper")
    return g


def test_graphrag_evidence_is_the_linked_documents_own_content():
    registry = ToolRegistry()
    registry.register(GraphSearchTool(_graph()))
    result = asyncio.run(GraphRAGAgent().run(_task("graphrag_agent"), "consensus leader election",
                                             registry, "r"))
    assert result.evidence
    for e in result.evidence:
        assert "Graph traversal connects" not in e.claim
        assert e.claim in {first_sentence("Raft elects a leader with randomized timeouts. Logs replicate."),
                           first_sentence("Paxos reaches consensus with proposers and acceptors. It is subtle.")}
        assert "graph path via" in e.source_detail


def test_graphrag_duplicate_of_a_direct_hit_is_dropped_in_fusion():
    claim = "Raft elects a leader with randomized timeouts."
    results = [
        AgentResult(agent_name="research_agent", task_id="t1", success=True,
                    evidence=[Evidence(claim=claim, source="curated_paper_corpus", source_detail="Raft")]),
        AgentResult(agent_name="graphrag_agent", task_id="t2", success=True,
                    evidence=[Evidence(claim=claim, source="graph_traversal", source_detail="Raft (graph path)")]),
    ]
    fused = fuse("q", results)
    all_ev = [e for v in fused.clusters.values() for e in v]
    assert [e.source for e in all_ev] == ["curated_paper_corpus"]
    assert fused.agreements == []  # one finding is not two independent sources


# --- #25 reflection + intent ------------------------------------------------------

def test_failed_verification_is_reported_as_a_gap():
    out = reflect(ReasoningOutput(claims=["a", "b", "c"]), FusedKnowledge(topic="t"),
                  verification_passed=False, unverified_claims=2)
    assert "2 claims could not be verified against the retrieved evidence." in out.remaining_gaps


def test_passed_verification_adds_no_verification_gap():
    out = reflect(ReasoningOutput(claims=["a"]), FusedKnowledge(topic="t"), verification_passed=True)
    assert not any("could not be verified" in g for g in out.remaining_gaps)


def test_reflection_wording_is_topic_neutral():
    out = reflect(ReasoningOutput(), FusedKnowledge(topic="t"), verification_passed=True)
    assert not any("architecture" in s for s in out.remaining_gaps + out.improvements_made)


@pytest.mark.parametrize("query, expected", [
    ("What is the best way to bake sourdough bread?", ["bake", "sourdough", "bread"]),
    ("Compare Kubernetes vs Nomad", ["kubernetes", "nomad"]),
])
def test_intent_entities_come_from_the_query_not_a_memory_hint_list(query, expected):
    assert analyze(query).entities == expected


def test_intent_entities_have_no_memory_bias():
    assert not {"memory", "agent", "rag"} & set(analyze("Compare Kubernetes vs Nomad").entities)
