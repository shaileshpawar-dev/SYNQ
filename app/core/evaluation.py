"""
Evaluation layer — Phase 3 item from the spec.

Every score here is computed from data the pipeline actually produced
in this run (no synthetic/placeholder numbers):
  - faithfulness / hallucination_rate : continuous token-overlap grounding
    score across every reasoning claim against the fused evidence pool
    (a graded generalization of verification.py's binary pass/fail).
  - citation_accuracy                 : fraction of comparison-table rows
    whose "architecture" name actually exists as a real evidence cluster
    — catches the reasoning stage inventing an architecture name that
    wasn't in the retrieved evidence.
  - latency_ms                        : real wall-clock node timings,
    captured by the @timed_node wrapper in graph.py.
  - cost_usd                          : real token counts from the
    Claude API response (LLM.last_usage) times published per-token
    pricing. Zero when the stub LLM ran (no real API call was made).

Pricing note: Claude Sonnet 5 is $2/$10 per million input/output tokens
as introductory pricing through Aug 31, 2026; standard pricing of
$3/$15 begins Sep 1, 2026 (source: platform.claude.com/docs/en/about-
claude/pricing, checked 2026-08-22). PRICING_PER_MILLION below is a
best-effort snapshot — verify current rates there before trusting
cost_usd for real budgeting.
"""

from __future__ import annotations

import re

from app.core.models import EvalScores, FusedKnowledge, LLMCallRecord, ReasoningOutput

_STOPWORDS = {"the", "a", "an", "is", "are", "of", "for", "and", "to", "in", "on", "by", "with", "this", "that"}

PRICING_PER_MILLION = {
    # {model_name_substring: (input_$/M, output_$/M)}
    "claude-sonnet-5": (2.00, 10.00),   # intro pricing through 2026-08-31; $3/$15 standard from 2026-09-01
    "claude-opus": (5.00, 25.00),
    "claude-haiku": (1.00, 5.00),
    "claude-fable": (10.00, 50.00),
}
_DEFAULT_PRICING = (3.00, 15.00)  # conservative fallback if model name doesn't match a known tier


def _tokens(text: str) -> set[str]:
    words = re.findall(r"[a-zA-Z\-]+", text.lower())
    return {w for w in words if w not in _STOPWORDS and len(w) > 2}


def compute_faithfulness(reasoning: ReasoningOutput, fused: FusedKnowledge) -> tuple[float, float]:
    """Returns (faithfulness_score, hallucination_rate), both in [0, 1]."""
    evidence_pool = [ev for evs in fused.clusters.values() for ev in evs]
    evidence_token_sets = [_tokens(ev.claim) for ev in evidence_pool]
    if not reasoning.claims:
        return 1.0, 0.0

    grounded = 0
    for claim in reasoning.claims:
        claim_tokens = _tokens(claim)
        if not claim_tokens:
            continue
        best_overlap_ratio = max(
            (len(claim_tokens & ev) / len(claim_tokens) for ev in evidence_token_sets),
            default=0.0,
        )
        if best_overlap_ratio >= 0.25:  # same threshold-of-grounding used elsewhere, made explicit here
            grounded += 1

    faithfulness = round(grounded / len(reasoning.claims), 3)
    return faithfulness, round(1 - faithfulness, 3)


def compute_citation_accuracy(reasoning: ReasoningOutput, fused: FusedKnowledge) -> float:
    """Fraction of comparison-table topic names that correspond to a
    real evidence cluster — catches invented topic/architecture names."""
    if not reasoning.comparison_table:
        return 1.0
    real_clusters = set(fused.clusters.keys())
    correct = sum(1 for row in reasoning.comparison_table if row.get("topic") in real_clusters)
    return round(correct / len(reasoning.comparison_table), 3)


def compute_cost_usd(model_name: str, usage: dict | None) -> float:
    if not usage or usage.get("input_tokens", 0) == 0 and usage.get("output_tokens", 0) == 0:
        return 0.0
    input_rate, output_rate = _DEFAULT_PRICING
    for key, rates in PRICING_PER_MILLION.items():
        if key in model_name:
            input_rate, output_rate = rates
            break
    cost = (usage.get("input_tokens", 0) / 1_000_000 * input_rate
            + usage.get("output_tokens", 0) / 1_000_000 * output_rate)
    return round(cost, 6)


def compute_cumulative_usage(llm_calls: list[LLMCallRecord]) -> tuple[float, int, int]:
    """Sums cost/tokens across every LLM call this run made (each
    call's own cost_usd was already computed per-call, via
    compute_cost_usd, at the point the LLMCallRecord was created — see
    graph.py:node_reason). A run with zero LLM calls (shouldn't happen
    in practice, but not assumed) or all-stub calls correctly sums to
    zero rather than erroring."""
    total_cost = round(sum(c.cost_usd for c in llm_calls), 6)
    total_input = sum(c.input_tokens for c in llm_calls)
    total_output = sum(c.output_tokens for c in llm_calls)
    return total_cost, total_input, total_output


def evaluate(reasoning: ReasoningOutput, fused: FusedKnowledge,
             llm_calls: list[LLMCallRecord], latency_ms: int) -> EvalScores:
    faithfulness, hallucination_rate = compute_faithfulness(reasoning, fused)
    citation_accuracy = compute_citation_accuracy(reasoning, fused)
    cost, input_tokens, output_tokens = compute_cumulative_usage(llm_calls)
    return EvalScores(
        faithfulness=faithfulness,
        hallucination_rate=hallucination_rate,
        citation_accuracy=citation_accuracy,
        latency_ms=latency_ms,
        cost_usd=cost,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=input_tokens + output_tokens,
        llm_call_count=len(llm_calls),
    )
