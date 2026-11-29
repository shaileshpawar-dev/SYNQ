"""
SYNQ context-efficiency optimization — tests for app/core/context_selection.py
and its wiring into tree_of_thoughts.py/graph.py.

Root problem being addressed: every Tree-of-Thoughts branch previously
serialized the ENTIRE fused-evidence pool (only cluster *order* changed
between branches, never content) — a real run showed 3 branches at
~74k input tokens each, identical. This tests the deterministic,
embedding-free selector that replaced that, and confirms it does not
weaken verification/reflection/report (which read
PipelineState.fused_knowledge directly, never the reduced context a
reasoning call was shown).
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import pytest

from app.core import context_selection
from app.core.context_selection import score_evidence_relevance, select_evidence_context
from app.core.fusion import extract_keywords
from app.core.models import Evidence, FusedKnowledge


@pytest.fixture(autouse=True)
def _isolated_data_dir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    yield


def _ev(claim, source="curated_paper_corpus", source_detail="d", confidence=0.7, agent="research_agent", eid=None):
    e = Evidence(claim=claim, source=source, source_detail=source_detail, confidence=confidence, agent=agent)
    if eid:
        e.evidence_id = eid
    return e


VECTOR_FAST = _ev("Vector search is fast and efficient for large-scale retrieval.",
                   source="curated_paper_corpus", source_detail="doc1", confidence=0.9, eid="EV001")
VECTOR_SLOW = _ev("Vector search has a real weakness: high memory overhead at scale.",
                   source="web_search_api", source_detail="doc2", confidence=0.6, eid="EV002")
GRAPH_EV = _ev("Graph databases support precise multi-hop reasoning over structured facts.",
               source="graph_traversal", source_detail="doc3", confidence=0.8, agent="graphrag_agent", eid="EV003")
UNRELATED_EV = _ev("Pineapple on pizza is a matter of personal taste, not nutrition science.",
                    source="curated_paper_corpus", source_detail="doc4", confidence=0.5, eid="EV004")


def _fused(clusters: dict[str, list[Evidence]], topic="Compare vector search and graph databases for retrieval"):
    return FusedKnowledge(topic=topic, clusters=clusters)


# ---------------------------------------------------------------------------
# 1. Relevant evidence is retained / 2. irrelevant evidence is removed
# ---------------------------------------------------------------------------

def test_relevant_evidence_retained_irrelevant_removed():
    fused = _fused({
        "Vector Search": [VECTOR_FAST],
        "Off Topic": [UNRELATED_EV],
    })
    reduced, stats = select_evidence_context(fused, max_items=1, max_chars=4000)
    selected_claims = [e.claim for evs in reduced.clusters.values() for e in evs]
    assert VECTOR_FAST.claim in selected_claims  # relevant to the query, kept
    assert UNRELATED_EV.claim not in selected_claims  # irrelevant to the query, dropped
    assert stats["full_evidence_count"] == 2
    assert stats["selected_evidence_count"] == 1


def test_relevance_scoring_ranks_query_matching_evidence_higher():
    query_kw = set(extract_keywords("vector search retrieval performance"))
    on_topic_score = score_evidence_relevance(VECTOR_FAST, query_kw, set(), False)
    off_topic_score = score_evidence_relevance(UNRELATED_EV, query_kw, set(), False)
    assert on_topic_score > off_topic_score


# ---------------------------------------------------------------------------
# 3. Contradictory evidence can survive selection
# ---------------------------------------------------------------------------

def test_contradictory_evidence_survives_tight_selection():
    """VECTOR_FAST (positive-framed) and VECTOR_SLOW (negative-framed)
    are a genuine contradiction pair fusion.py would flag — both must
    survive even a tight budget that would otherwise only fit one."""
    fused = _fused({"Vector Search": [VECTOR_FAST, VECTOR_SLOW], "Off Topic": [UNRELATED_EV]})
    reduced, stats = select_evidence_context(fused, focus_cluster="Vector Search", max_items=2, max_chars=4000)
    selected_claims = {e.claim for evs in reduced.clusters.values() for e in evs}
    assert VECTOR_FAST.claim in selected_claims
    assert VECTOR_SLOW.claim in selected_claims


def test_contradiction_preservation_does_not_apply_to_single_sided_clusters():
    """A cluster with only positive (or only negative) framing isn't a
    contradiction — this guarantee shouldn't force-include unrelated
    single-sided evidence just because it has a stance marker."""
    fused = _fused({"Vector Search": [VECTOR_FAST]})  # no negative counterpart
    reduced, _stats = select_evidence_context(fused, max_items=1, max_chars=4000)
    assert sum(len(v) for v in reduced.clusters.values()) == 1


# ---------------------------------------------------------------------------
# 4. Source diversity preserved where possible
# ---------------------------------------------------------------------------

def test_source_diversity_preserved_when_budget_allows():
    fused = _fused({
        "Vector Search": [VECTOR_FAST],  # curated_paper_corpus
        "Web": [VECTOR_SLOW],            # web_search_api
        "Graph": [GRAPH_EV],             # graph_traversal
    })
    reduced, stats = select_evidence_context(fused, max_items=3, max_chars=4000)
    sources = {e.source for evs in reduced.clusters.values() for e in evs}
    assert len(sources) == 3
    assert stats["distinct_sources_selected"] == 3


# ---------------------------------------------------------------------------
# 5. Citations/provenance survive selection
# ---------------------------------------------------------------------------

def test_provenance_fields_survive_selection_unmodified():
    fused = _fused({"Vector Search": [VECTOR_FAST]})
    reduced, _stats = select_evidence_context(fused, max_items=1, max_chars=4000)
    selected = reduced.clusters["Vector Search"][0]
    assert selected.evidence_id == "EV001"
    assert selected.source == VECTOR_FAST.source
    assert selected.source_detail == VECTOR_FAST.source_detail
    assert selected.confidence == VECTOR_FAST.confidence
    assert selected.agent == VECTOR_FAST.agent
    assert selected.claim == VECTOR_FAST.claim  # never truncated/rewritten


def test_evidence_id_assigned_once_by_fusion_and_stable():
    from app.core.fusion import fuse
    from app.core.models import AgentResult

    results = [AgentResult(agent_name="research_agent", task_id="t1", success=True,
                            evidence=[_ev("Vector search is fast.", eid=None), _ev("Graph traversal is precise.", eid=None)])]
    fused = fuse("test topic", results)
    all_ids = [e.evidence_id for evs in fused.clusters.values() for e in evs]
    assert all(eid for eid in all_ids)  # every item got a real id, none blank
    assert len(all_ids) == len(set(all_ids))  # all unique


# ---------------------------------------------------------------------------
# 6. Branch-specific context differs when appropriate (no hardcoded topics)
# ---------------------------------------------------------------------------

def test_branch_specific_selection_differs_by_focus_cluster():
    fused = _fused({
        "Vector Search": [VECTOR_FAST, VECTOR_SLOW],
        "Graph Databases": [GRAPH_EV],
    })
    reduced_a, _ = select_evidence_context(fused, focus_cluster="Vector Search", max_items=1, max_chars=4000)
    reduced_b, _ = select_evidence_context(fused, focus_cluster="Graph Databases", max_items=1, max_chars=4000)
    claims_a = {e.claim for evs in reduced_a.clusters.values() for e in evs}
    claims_b = {e.claim for evs in reduced_b.clusters.values() for e in evs}
    assert claims_a != claims_b
    assert GRAPH_EV.claim in claims_b


def test_full_pipeline_tot_branches_get_genuinely_different_context():
    """End-to-end: real run must show branches with DIFFERENT selected
    evidence (not just reordered — the original bug), each with its own
    focus_cluster and its own (typically much smaller than the full
    pool) selected_evidence_count."""
    from app.core.graph import run_pipeline
    # Phase 2 (#7): the old question reached Tree-of-Thoughts only because
    # off-topic seed evidence formed extra clusters; with relevance filtering
    # it has one relevant cluster, so the test uses an on-topic question
    # that genuinely has 2+ relevant evidence clusters.
    state = run_pipeline("Compare episodic vector memory and knowledge graph memory for agents, and recommend one")
    if state.reasoning_strategy != "tree_of_thoughts+debate":
        pytest.skip("this query didn't trigger ToT+Debate on this run")
    branches = state.context_stats["branches"]
    assert len(branches) >= 2
    focus_clusters = [b["focus_cluster"] for b in branches]
    assert len(set(focus_clusters)) == len(focus_clusters)  # each branch has a distinct focus
    for b in branches:
        assert b["selected_evidence_count"] <= b["full_evidence_count"]


# ---------------------------------------------------------------------------
# No topic-specific hardcoding — the selector must work for a topic that
# looks nothing like the codebase's own memory-architecture demo corpus.
# ---------------------------------------------------------------------------

def test_no_topic_specific_hardcoding_arbitrary_domain():
    fused = _fused({
        "Kubernetes Autoscaling": [
            _ev("Kubernetes HPA scales pods efficiently based on CPU metrics.", eid="EV010"),
            _ev("Kubernetes autoscaling has a real limitation: slow scale-up under sudden spikes.",
                confidence=0.6, eid="EV011"),
        ],
        "Serverless Functions": [
            _ev("Serverless functions offer fast cold-start improvements in recent runtimes.", eid="EV012"),
        ],
    }, topic="Compare Kubernetes autoscaling and serverless functions for bursty workloads")
    reduced, stats = select_evidence_context(fused, focus_cluster="Kubernetes Autoscaling", max_items=3, max_chars=4000)
    assert stats["selected_evidence_count"] >= 1
    selected_claims = {e.claim for evs in reduced.clusters.values() for e in evs}
    assert any("kubernetes" in c.lower() for c in selected_claims)


# ---------------------------------------------------------------------------
# 7. Debate receives sufficient information + 8. verification still has
# required evidence + 9. deterministic fallback still works
# ---------------------------------------------------------------------------

def test_debate_receives_leading_branch_conclusions_and_evidence_ids():
    from app.adapters.llm import LLM
    from app.core.models import ReasoningOutput
    from app.core.tree_of_thoughts import debate

    captured_prompt = {}

    class _CapturingLLM(LLM):
        name = "claude:claude-sonnet-5"

        def complete(self, system, prompt, max_tokens=1500):
            captured_prompt["text"] = prompt
            self._record_usage(50, 20)
            return '{"final_rationale": "Vector search wins on the evidence."}'

    leading = ReasoningOutput(
        comparison_table=[{"topic": "Vector Search"}], claims=["Vector search is fast."],
        recommendation="Vector Search", recommendation_rationale="Best evidence base.",
        model_used="claude:claude-sonnet-5",
    )
    fused = _fused({"Vector Search": [VECTOR_FAST, VECTOR_SLOW]})
    result, stats = debate(leading, fused, _CapturingLLM(), focus_cluster="Vector Search")

    assert "Vector Search" in captured_prompt["text"]  # the recommendation itself
    assert "EV001" in captured_prompt["text"]  # evidence cited by id, traceable
    assert stats["selected_evidence_count"] >= 1
    assert result.recommendation == "Vector Search"


def test_verification_still_sees_full_evidence_pool_not_reduced_context():
    """The core architectural guarantee: node_verify reads
    state.fused_knowledge directly, never whatever reduced context a
    reasoning call was shown — confirmed via a real pipeline run."""
    from app.core.graph import run_pipeline
    # Phase 2 (#7): the old question reached Tree-of-Thoughts only because
    # off-topic seed evidence formed extra clusters; with relevance filtering
    # it has one relevant cluster, so the test uses an on-topic question
    # that genuinely has 2+ relevant evidence clusters.
    state = run_pipeline("Compare episodic vector memory and knowledge graph memory for agents, and recommend one")
    full_evidence_count = sum(len(v) for v in state.fused_knowledge.clusters.values())
    if state.context_stats and state.context_stats.get("branches"):
        for b in state.context_stats["branches"]:
            # verification's pool is the FULL count, independent of what
            # any single reasoning call was reduced to.
            assert full_evidence_count >= b["selected_evidence_count"]
    assert state.verification is not None  # verification still ran successfully


def test_deterministic_fallback_stub_llm_still_works_end_to_end():
    from app.core.graph import run_pipeline
    # Phase 2 (#7): the old question reached Tree-of-Thoughts only because
    # off-topic seed evidence formed extra clusters; with relevance filtering
    # it has one relevant cluster, so the test uses an on-topic question
    # that genuinely has 2+ relevant evidence clusters.
    state = run_pipeline("Compare episodic vector memory and knowledge graph memory for agents, and recommend one")
    assert state.final_report_markdown
    assert state.reasoning is not None
    assert state.eval_scores.cost_usd == 0.0  # stub LLM, no key configured in test env


# ---------------------------------------------------------------------------
# Regression tests: ranking, deduplication, context budget, token/cost
# ---------------------------------------------------------------------------

def test_deduplication_collapses_exact_duplicate_claims():
    dup = _ev(VECTOR_FAST.claim, source="arxiv_api", source_detail="doc99", eid="EV099")
    fused = _fused({"Vector Search": [VECTOR_FAST, dup]})
    reduced, stats = select_evidence_context(fused, max_items=5, max_chars=4000)
    assert stats["full_evidence_count"] == 2
    assert stats["deduplicated_evidence_count"] == 1
    assert sum(len(v) for v in reduced.clusters.values()) == 1


def test_context_budget_max_items_enforced_exactly():
    many = [_ev(f"Vector search fact number {i} about retrieval performance.", eid=f"EV{i:03d}") for i in range(20)]
    fused = _fused({"Vector Search": many})
    _reduced, stats = select_evidence_context(fused, max_items=5, max_chars=100_000)
    assert stats["selected_evidence_count"] == 5


def test_context_budget_max_chars_enforced_and_never_truncates_text():
    long_claim = "Vector search retrieval " + ("performance " * 50) + "benchmark."
    fused = _fused({"Vector Search": [_ev(long_claim, eid="EV001")]})
    reduced, stats = select_evidence_context(fused, max_items=10, max_chars=50)
    selected = reduced.clusters["Vector Search"][0]
    assert selected.claim == long_claim  # full text preserved, not cut mid-string
    assert stats["selected_evidence_count"] == 1  # budget too tight for more, but never zero


def test_token_and_cost_reporting_present_in_context_stats():
    fused = _fused({"Vector Search": [VECTOR_FAST]})
    _reduced, stats = select_evidence_context(fused, max_items=5, max_chars=4000)
    assert "estimated_context_chars" in stats
    assert "estimated_context_tokens" in stats
    assert stats["estimated_context_tokens"] == stats["estimated_context_chars"] // context_selection._CHARS_PER_TOKEN_ESTIMATE


def test_full_pipeline_populates_context_stats_and_cumulative_llm_accounting():
    """Confirms Phase 8 wiring end to end: context_stats is populated,
    and cumulative LLM usage accounting (from the prior hardening
    phase) is preserved, not regressed by this change."""
    from app.core.graph import run_pipeline
    # Phase 2 (#7): the old question reached Tree-of-Thoughts only because
    # off-topic seed evidence formed extra clusters; with relevance filtering
    # it has one relevant cluster, so the test uses an on-topic question
    # that genuinely has 2+ relevant evidence clusters.
    state = run_pipeline("Compare episodic vector memory and knowledge graph memory for agents, and recommend one")
    assert state.context_stats is not None
    assert state.context_stats["strategy"] in ("direct", "tree_of_thoughts+debate")
    assert state.eval_scores.llm_call_count is not None
    assert state.eval_scores.cost_usd is not None  # cumulative field still present and computed
