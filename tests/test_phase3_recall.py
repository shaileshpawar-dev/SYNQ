"""Phase 3, item A4: recall (synonyms for coverage, LLM rescue of dropped items)."""

from __future__ import annotations

import re

import pytest

from app.core import relevance
from app.core.models import AgentResult, Evidence


def _keeps(query: str, claim: str, source: str = "web_search_api", llm=None) -> bool:
    result = AgentResult(agent_name="a", task_id="t", success=True,
                         evidence=[Evidence(claim=claim, source=source, source_detail="d")])
    filtered, _ = relevance.filter_agent_results(query, [result], llm=llm)
    return bool(filtered[0].evidence)


# --- A4: recall â€” synonyms and LLM rescue --------------------------------------

@pytest.mark.parametrize("query, claim", [
    ("Why do chatbots forget?", "Catastrophic forgetting affects fine-tuned models."),
    ("How do agents remember?", "Agent memory is split into tiers."),
    ("How do assistants recall facts?", "Retrieval adds 20-80ms at p50."),
])
def test_synonyms_count_for_coverage(query, claim):
    assert _keeps(query, claim)


def test_synonyms_are_documented_and_small():
    assert relevance.SYNONYMS["remember"] == ("memory",)
    assert len(relevance.SYNONYMS) <= 15


class _Judge:
    name = "claude:mock-judge"

    def __init__(self, verdicts=None):
        self.verdicts, self.calls, self.prompts = verdicts or {}, 0, []

    def complete(self, system, prompt, max_tokens=800):
        import json
        self.calls += 1
        self.prompts.append(prompt)
        ids = [line.split(":", 1)[0] for line in prompt.splitlines() if line.startswith("R")]
        return json.dumps({i: {"relevant": self.verdicts.get(i, True), "reason": "mock"} for i in ids})


def _result(*claims):
    return [AgentResult(agent_name="a", task_id="t", success=True,
                        evidence=[Evidence(claim=c, source="web_search_api", source_detail="d") for c in claims])]


def test_llm_can_rescue_a_lexically_dropped_item():
    # Only a generic word matches, so the lexical filter drops it.
    results = _result("Sourdough needs a mature starter.", "The cost of flour rose this year.")
    llm = _Judge()
    filtered, stats = relevance.filter_agent_results("What is the cost of sourdough?", results, llm=llm)
    assert llm.calls == 1
    assert stats["rescued"] == 1 and stats["relevance_method"] == "llm+lexical"
    assert len(filtered[0].evidence) == 2
    assert stats["kept"] == 2 and stats["dropped"] == 0


def test_rescue_sends_at_most_ten_dropped_items_and_none_without_overlap():
    claims = [f"The cost of item {i} rose." for i in range(15)] + ["Unrelated words entirely here."]
    llm = _Judge(verdicts={})
    _, stats = relevance.filter_agent_results("What is the cost of sourdough?", _result(*claims), llm=llm)
    sent = [line for line in llm.prompts[0].splitlines() if re.match(r"R\d+E\d+:", line)]
    assert len(sent) == 10
    assert not any("Unrelated" in line for line in sent)
    assert stats["rescued"] == 10


def test_llm_can_decline_to_rescue():
    results = _result("The cost of flour rose this year.")
    _, stats = relevance.filter_agent_results("What is the cost of sourdough?", results,
                                              llm=_Judge(verdicts={"R0E0": False}))
    assert stats["rescued"] == 0 and stats["kept"] == 0


def test_stub_llm_rescues_nothing():
    class _Stub(_Judge):
        name = "stub:deterministic"
    llm = _Stub()
    _, stats = relevance.filter_agent_results("What is the cost of sourdough?",
                                              _result("The cost of flour rose."), llm=llm)
    assert llm.calls == 0 and stats["rescued"] == 0


def test_ai_anchor_word_does_not_cost_built_in_items_coverage(tmp_path, monkeypatch):
    """N25 made "ai" a query term; the built-in corpus never says "AI", so
    it must not lower those items' coverage (this kept 3 instead of 8)."""
    monkeypatch.chdir(tmp_path)
    from app.core.graph import run_pipeline
    seed = {"curated_paper_corpus", "internal_doc", "benchmark", "graph_traversal"}
    state = run_pipeline("Compare memory architectures for AI agents", user_id="a4")
    kept = [e for evs in state.fused_knowledge.clusters.values() for e in evs if e.source in seed]
    assert len(kept) >= 8


def test_synonyms_widen_built_in_recall(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    from app.core.graph import run_pipeline
    state = run_pipeline("How do agents forget old information?", user_id="a4")
    assert state.relevance_stats["kept"] >= 1
