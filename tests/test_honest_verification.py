"""Review items #8 and #9: verification and recommendations are labelled
honestly. Only an LLM entailment check can "verify"; the keyword check is a
heuristic. The template recommendation is labelled a heuristic and withheld
when its evidence comes from fewer than two sources."""

from __future__ import annotations

import json

import pytest

from app.api.main import _build_result
from app.core import verification
from app.core.models import (
    Evidence,
    FusedKnowledge,
    LLMCallRecord,
    PipelineState,
    ReasoningOutput,
    ReflectionResult,
    VerificationResult,
)
from app.core.reasoning import HEURISTIC_RECOMMENDATION_LABEL, _template_fallback
from app.core.report import build_report


def _fused(*items) -> FusedKnowledge:
    clusters = {}
    for i, (cluster, claim, source) in enumerate(items):
        ev = Evidence(claim=claim, source=source, source_detail="d")
        ev.evidence_id = f"EV{i + 1:03d}"
        clusters.setdefault(cluster, []).append(ev)
    return FusedKnowledge(topic="t", clusters=clusters)


FUSED = _fused(("Raft", "Raft elects a leader using randomized timeouts.", "doc"),
               ("Raft", "Raft replicates a log to a majority quorum.", "paper"))
REASONING = ReasoningOutput(claims=["Raft elects a leader with randomized timeouts.",
                                    "Raft guarantees linearizable reads without a quorum."],
                            model_used="claude:claude-sonnet-5")


class _EntailLLM:
    name = "claude:mock-entailment"

    def __init__(self, verdicts=None, fail=False):
        self.verdicts, self.fail, self.calls = verdicts or {}, fail, 0

    def complete(self, system, prompt, max_tokens=900):
        self.calls += 1
        if self.fail:
            raise RuntimeError("503 UNAVAILABLE")
        return json.dumps({k: {"verdict": v, "evidence": ["EV001"]} for k, v in self.verdicts.items()})


def test_llm_entailment_is_one_batched_call_and_flags_unsupported():
    llm = _EntailLLM({"1": "supported", "2": "unsupported"})
    result = verification.verify(REASONING, FUSED, llm=llm)
    assert llm.calls == 1
    assert result.verification_method == "llm_entailment"
    assert result.all_claims_supported is False
    assert result.unsupported_claims == [REASONING.claims[1]]


def test_llm_entailment_partial_counts_as_supported_but_is_listed():
    result = verification.verify(REASONING, FUSED, llm=_EntailLLM({"1": "supported", "2": "partial"}))
    assert result.all_claims_supported is True
    assert result.partial_claims == [REASONING.claims[1]]


def test_no_llm_uses_labelled_heuristic():
    result = verification.verify(REASONING, FUSED)
    assert result.verification_method == "heuristic_keyword"
    assert "heuristic" in result.notes.lower()


def test_stub_llm_uses_heuristic():
    class _Stub(_EntailLLM):
        name = "stub:deterministic"
    llm = _Stub()
    assert verification.verify(REASONING, FUSED, llm=llm).verification_method == "heuristic_keyword"
    assert llm.calls == 0


def test_llm_error_falls_back_to_heuristic_and_records_it():
    result = verification.verify(REASONING, FUSED, llm=_EntailLLM(fail=True))
    assert result.verification_method == "heuristic_keyword"
    assert "503" in result.llm_error


def test_malformed_llm_reply_falls_back_to_heuristic():
    result = verification.verify(REASONING, FUSED, llm=_EntailLLM({"1": "supported"}))  # claim 2 missing
    assert result.verification_method == "heuristic_keyword"
    assert result.llm_error


def _gate(method: str, supported: bool) -> dict:
    state = PipelineState(query="q", run_id="r", final_report_markdown="# r")
    state.reasoning = ReasoningOutput(model_used="claude:claude-sonnet-5")
    state.llm_calls = [LLMCallRecord(model="claude:claude-sonnet-5", stage="direct",
                                     input_tokens=1, output_tokens=1, cost_usd=0.0)]
    state.verification = VerificationResult(all_claims_supported=supported, verification_method=method)
    return _build_result(state)["quality_gate"]


@pytest.mark.parametrize("method, supported, expected", [
    ("llm_entailment", True, True),
    ("llm_entailment", False, False),
    ("heuristic_keyword", True, False),
    ("heuristic_keyword", False, False),
])
def test_grounding_verified_only_with_llm_entailment(method, supported, expected):
    gate = _gate(method, supported)
    assert gate["grounding_verified"] is expected
    assert gate["verification_method"] == method
    assert gate["passed"] is expected


def _report(verif: VerificationResult, reasoning: ReasoningOutput) -> str:
    return build_report("r", "q", 0, FUSED, reasoning, verif,
                        ReflectionResult(final_confidence=0.5), "direct")


def test_report_never_says_verified_for_the_heuristic():
    md = _report(VerificationResult(all_claims_supported=True, verification_method="heuristic_keyword"),
                 ReasoningOutput(model_used="template:deterministic"))
    assert "not verified" in md
    assert "Claims consistent with evidence (heuristic): **yes**" in md
    assert "All claims verified" not in md


def test_report_says_verified_for_llm_entailment():
    md = _report(VerificationResult(all_claims_supported=True, verification_method="llm_entailment"),
                 ReasoningOutput(model_used="claude:claude-sonnet-5"))
    assert "All claims verified against the evidence: **True**" in md


# --- #9 -----------------------------------------------------------------------

def test_template_recommendation_is_labelled_heuristic_with_two_sources():
    out = _template_fallback(FUSED, requires_recommendation=True)
    assert out.recommendation == "Raft"
    assert out.recommendation_rationale.startswith(HEURISTIC_RECOMMENDATION_LABEL)
    md = _report(VerificationResult(all_claims_supported=True), out)
    assert "Recommendation (heuristic — most evidence, not a model judgement):** Raft" in md


def test_template_recommendation_is_withheld_with_one_source():
    single = _fused(("Raft", "Raft elects a leader.", "doc"), ("Raft", "Raft uses a log.", "doc"))
    out = _template_fallback(single, requires_recommendation=True)
    assert out.recommendation == ""
    assert "single source" in out.recommendation_rationale


def test_dashboard_only_says_verified_for_llm_entailment():
    from app.api.dashboard import DASHBOARD_HTML
    assert "v.verification_method === 'llm_entailment'" in DASHBOARD_HTML
    assert "Consistent with evidence (heuristic)" in DASHBOARD_HTML
