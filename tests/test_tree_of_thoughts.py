"""
SYNQ hardening — Debate fallback diagnosability.

tree_of_thoughts.debate() has always gracefully degraded on an LLM/
parsing failure (real, correct behavior — a Debate hiccup shouldn't
fail the whole run), but previously swallowed the actual exception
with no logging, identical to the gap fixed in reasoning.py's own
LLM-failure handler. This tests that the failure is now diagnosable
from logs while confirming the fallback result itself is unchanged.
"""

from __future__ import annotations

import logging as _logging
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from app.adapters.llm import LLM
from app.core.models import Evidence, FusedKnowledge, ReasoningOutput
from app.core.tree_of_thoughts import debate


def _fused_with_contradiction() -> FusedKnowledge:
    return FusedKnowledge(
        topic="t",
        clusters={"Vector Search": [Evidence(claim="Vector search is fast.", source="curated_paper_corpus",
                                              source_detail="d", confidence=0.8, agent="research_agent")]},
        contradictions=["Vector Search: some sources disagree on latency."],
    )


class _FailingLLM(LLM):
    name = "gemini:gemini-3.6-flash"

    def complete(self, system, prompt, max_tokens=1500):
        raise RuntimeError("503 UNAVAILABLE. {'error': {'code': 503, 'message': 'high demand'}}")


class _BadJSONLLM(LLM):
    name = "claude:claude-sonnet-5"

    def complete(self, system, prompt, max_tokens=1500):
        self._record_usage(50, 10)
        return "this is not valid JSON at all"


def _leading() -> ReasoningOutput:
    return ReasoningOutput(
        comparison_table=[{"topic": "Vector Search", "evidence_count": "1"}],
        claims=["Vector search is fast."],
        recommendation="Vector Search",
        recommendation_rationale="It performed best on retrieved evidence.",
        model_used="gemini:gemini-3.6-flash",
    )


def test_debate_failure_is_logged_with_diagnostic_context(caplog):
    fused = _fused_with_contradiction()
    with caplog.at_level(_logging.WARNING):
        result, stats = debate(_leading(), fused, _FailingLLM(), run_id="run_abc123")

    # Fallback result must remain correct — unchanged behavior.
    assert result.recommendation == "Vector Search"
    assert stats["selected_evidence_count"] >= 1
    assert "[debate pass failed; original rationale kept]" in result.recommendation_rationale
    assert result.comparison_table == _leading().comparison_table
    assert result.claims == _leading().claims

    # The real failure must now be diagnosable, not silently swallowed.
    assert "run_abc123" in caplog.text
    assert "gemini:gemini-3.6-flash" in caplog.text
    assert "RuntimeError" in caplog.text
    assert "503" in caplog.text or "high demand" in caplog.text


def test_debate_failure_logged_without_run_id_still_works(caplog):
    """run_id is optional (backward compatible with any caller that
    doesn't have one handy) — must not crash or omit the log entirely."""
    fused = _fused_with_contradiction()
    with caplog.at_level(_logging.WARNING):
        result, _stats = debate(_leading(), fused, _FailingLLM())

    assert "[debate pass failed" in result.recommendation_rationale
    assert "unknown" in caplog.text  # the run_id placeholder when none is given
    assert "RuntimeError" in caplog.text


def test_debate_malformed_json_response_also_logged(caplog):
    """The failure mode actually hit in this session's live Gemini run
    wasn't a raised exception from the SDK — it was a response that
    doesn't parse as JSON. Confirms that path is diagnosable too."""
    fused = _fused_with_contradiction()
    with caplog.at_level(_logging.WARNING):
        result, _stats = debate(_leading(), fused, _BadJSONLLM(), run_id="run_json_fail")

    assert "[debate pass failed" in result.recommendation_rationale
    assert "run_json_fail" in caplog.text
    assert "claude:claude-sonnet-5" in caplog.text


def test_debate_log_does_not_contain_prompt_or_evidence_content(caplog):
    """The log must identify enough to diagnose (run_id, model, exception
    type/message) without leaking full sensitive prompts or retrieved
    evidence content into logs."""
    fused = _fused_with_contradiction()
    with caplog.at_level(_logging.WARNING):
        debate(_leading(), fused, _FailingLLM(), run_id="run_privacy_check")

    # The evidence claim text and the debate system/judge prompt wording
    # must not appear in the log record — only identifying/diagnostic
    # fields do.
    assert "Vector search is fast" not in caplog.text
    assert "Stance FOR" not in caplog.text
    assert "Stance AGAINST" not in caplog.text


def test_debate_success_path_is_unaffected(caplog):
    """A working Debate call must produce the LLM-generated rationale
    and log nothing at WARNING+ — the logging addition must not fire
    (or otherwise interfere) on the success path."""
    class _WorkingLLM(LLM):
        name = "claude:claude-sonnet-5"

        def complete(self, system, prompt, max_tokens=1500):
            self._record_usage(80, 40)
            return '{"final_rationale": "Vector search remains the best choice given the evidence."}'

    fused = _fused_with_contradiction()
    with caplog.at_level(_logging.WARNING):
        result, stats = debate(_leading(), fused, _WorkingLLM(), run_id="run_success")

    assert result.recommendation_rationale == "Vector search remains the best choice given the evidence."
    assert "debate pass failed" not in result.recommendation_rationale
    assert not any("debate pass failed" in r.message for r in caplog.records)
    assert stats["selected_evidence_count"] >= 1


def test_debate_stub_deterministic_path_unaffected():
    """The stub path (llm.name == 'stub:deterministic') has its own
    separate real-logic fallback, untouched by this change."""
    from app.adapters.llm import StubLLM
    fused = _fused_with_contradiction()
    result, stats = debate(_leading(), fused, StubLLM())
    assert "[Debate check]" in result.recommendation_rationale
    assert "some sources disagree on latency" in result.recommendation_rationale
    assert stats["selected_evidence_count"] >= 1  # selection still runs before the stub-vs-real branch
