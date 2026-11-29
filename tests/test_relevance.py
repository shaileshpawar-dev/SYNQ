"""Review item #7: evidence is relevance-filtered before fusion, so the
built-in agent-memory seed corpus can't answer unrelated questions."""

from __future__ import annotations

import json

import pytest

from app.core import relevance
from app.core.graph import run_pipeline
from app.core.models import AgentResult, Evidence

MEMORY_WORDS = ("memory", "memories", "agent")


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)


def _evidence(state):
    return [e for evs in state.fused_knowledge.clusters.values() for e in evs]


@pytest.mark.parametrize("query", [
    "What is the best way to bake sourdough bread?",
    "Compare Kubernetes vs Nomad",
])
def test_off_topic_questions_get_no_agent_memory_evidence(isolated, query):
    state = run_pipeline(query, user_id="relevance-test")
    for e in _evidence(state):
        assert not any(w in e.claim.lower() for w in MEMORY_WORDS), e.claim
    assert "memory" not in (state.reasoning.recommendation or "").lower()
    assert state.relevance_stats["dropped"] >= 1
    assert state.relevance_stats["relevance_method"] == "lexical"


def test_off_topic_report_says_no_relevant_evidence(isolated):
    state = run_pipeline("What is the best way to bake sourdough bread?", user_id="relevance-test")
    assert _evidence(state) == []
    assert "No relevant evidence found" in state.final_report_markdown
    assert state.reasoning.recommendation == ""


def test_agent_memory_question_still_gets_seed_evidence(isolated):
    state = run_pipeline("How should an AI agent manage long-term memory?", user_id="relevance-test")
    evidence = _evidence(state)
    assert len(evidence) >= 3
    assert any("memory" in e.claim.lower() for e in evidence)


def test_relevance_stats_reach_result_and_trace(isolated):
    from app.adapters.trace_store import TraceStore
    from app.api.main import _build_result
    state = run_pipeline("Compare Kubernetes vs Nomad", user_id="relevance-test")
    result = _build_result(state)
    assert result["relevance"]["dropped"] == state.relevance_stats["dropped"]
    trace = TraceStore().get(state.run_id)
    assert trace["relevance"]["relevance_method"] == "lexical"


def test_score_is_bounded_and_ranks_on_topic_higher():
    on = Evidence(claim="Sourdough relies on a wild yeast starter and long fermentation.", source="s", source_detail="d")
    off = Evidence(claim="Agent memory is split into working and long-term tiers.", source="s", source_detail="d")
    s_on, s_off = relevance.score_many("How do I bake sourdough bread?", [on, off])
    assert 0.0 <= s_off < s_on <= 1.0
    assert s_off < relevance.DEFAULT_MIN_SCORE <= s_on


def test_threshold_is_configurable(monkeypatch):
    monkeypatch.setenv("RELEVANCE_MIN_SCORE", "0.9")
    assert relevance.min_score() == 0.9
    monkeypatch.setenv("RELEVANCE_MIN_SCORE", "nonsense")
    assert relevance.min_score() == relevance.DEFAULT_MIN_SCORE


def _results(*claims):
    return [AgentResult(agent_name="research_agent", task_id="t1", success=True,
                        evidence=[Evidence(claim=c, source="doc", source_detail="d") for c in claims])]


class _JudgeLLM:
    name = "claude:mock-judge"

    def __init__(self, verdicts=None, fail=False):
        self.verdicts, self.fail, self.calls = verdicts or {}, fail, 0

    def complete(self, system, prompt, max_tokens=800):
        self.calls += 1
        if self.fail:
            raise RuntimeError("503 UNAVAILABLE")
        ids = [line.split(":", 1)[0] for line in prompt.splitlines() if line.startswith("R")]
        return json.dumps({i: {"relevant": self.verdicts.get(i, True), "reason": "mock"} for i in ids})


def test_llm_check_is_one_batched_call_and_can_drop_items():
    results = _results("Sourdough needs a mature starter.", "Sourdough hydration affects crumb.")
    llm = _JudgeLLM(verdicts={"R0E1": False})
    filtered, stats = relevance.filter_agent_results("How to bake sourdough", results, llm=llm)
    assert llm.calls == 1
    assert stats["relevance_method"] == "llm+lexical"
    assert stats["dropped_llm"] == 1
    assert [e.claim for e in filtered[0].evidence] == ["Sourdough needs a mature starter."]


def test_llm_error_keeps_lexical_result_and_labels_it():
    results = _results("Sourdough needs a mature starter.")
    filtered, stats = relevance.filter_agent_results("How to bake sourdough", results, llm=_JudgeLLM(fail=True))
    assert stats["relevance_method"] == "lexical"
    assert "503" in stats["llm_error"]
    assert len(filtered[0].evidence) == 1


def test_stub_llm_never_triggers_the_llm_check():
    class _Stub(_JudgeLLM):
        name = "stub:deterministic"
    llm = _Stub()
    _, stats = relevance.filter_agent_results("How to bake sourdough", _results("Sourdough starter."), llm=llm)
    assert llm.calls == 0 and stats["relevance_method"] == "lexical"


def test_dashboard_shows_dropped_count():
    from app.api.dashboard import DASHBOARD_HTML
    assert "dropped as not relevant" in DASHBOARD_HTML
