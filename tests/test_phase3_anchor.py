"""Phase 3, item A3: the built-in corpus needs an AI-system anchor term."""

from __future__ import annotations

import pytest

from app.core import relevance
from app.core.models import AgentResult, Evidence


def _keeps(query: str, claim: str, source: str = "web_search_api", llm=None) -> bool:
    result = AgentResult(agent_name="a", task_id="t", success=True,
                         evidence=[Evidence(claim=claim, source=source, source_detail="d")])
    filtered, _ = relevance.filter_agent_results(query, [result], llm=llm)
    return bool(filtered[0].evidence)


# --- A3: the built-in corpus needs an AI-system anchor term ---------------------

SEED = {"curated_paper_corpus", "internal_doc", "benchmark", "graph_traversal"}


def test_human_episodic_memory_keeps_no_agent_memory_items(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    from app.core.graph import run_pipeline
    state = run_pipeline("What is episodic memory in humans?", user_id="a3")
    seed = [e for evs in state.fused_knowledge.clusters.values() for e in evs if e.source in SEED]
    assert seed == []


@pytest.mark.parametrize("source", sorted(SEED))
def test_seed_items_need_an_anchor_term(source):
    claim = "Episodic memory stores past conversation turns for recall."
    assert not _keeps("What is episodic memory in humans?", claim, source=source)
    assert _keeps("What is episodic memory in AI agents?", claim, source=source)


def test_anchor_does_not_apply_to_live_sources():
    assert _keeps("What is episodic memory in humans?", "Episodic memory in humans is autobiographical.")


@pytest.mark.parametrize("query", [
    "How do LLMs remember things?", "Give a chatbot memory", "RAG memory design",
    "Memory for multi-agent systems", "MemGPT memory tiers", "retrieval-augmented memory",
    "Memory in LangGraph", "AI assistant memory",
])
def test_anchor_terms_are_recognised(query):
    assert relevance.has_domain_anchor(query)


def test_no_anchor_in_human_or_hardware_questions():
    for q in ("What is episodic memory in humans?", "Is DDR5 memory worth it?", "memory foam"):
        assert not relevance.has_domain_anchor(q)
