"""
Tree of Thoughts + Debate — Phase 6 gap closure.

Tree of Thoughts: generates multiple candidate recommendation "branches"
from the same fused evidence (not the same branch repeated — each
branch is prompted to prioritize a different cluster/architecture
first), scores each branch by real evidence-grounding overlap (reusing
evaluation.compute_faithfulness's scoring logic against that branch's
own claims), and keeps the highest-scoring branch. This is genuine
branch-and-select, not a single call relabeled.

Debate: two opposing stances argue for/against the leading candidate
recommendation using the SAME evidence pool (neither side may invent
evidence), then a judge pass decides which stance's objections are
evidence-backed and produces a final, hedged recommendation. Runs on
the real LLM adapter when configured; on StubLLM, falls back to a
deterministic pro/con split (still real logic, just not LLM-generated
argument text) so it always runs end-to-end.
"""

from __future__ import annotations

import json
import logging
import re

from app.adapters.llm import LLM
from app.core.context_selection import (
    DEBATE_MAX_EVIDENCE_ITEMS,
    TOT_MAX_CONTEXT_CHARS,
    TOT_MAX_EVIDENCE_ITEMS,
    select_evidence_context,
)
from app.core.models import FusedKnowledge, ReasoningOutput

_STOPWORDS = {"the", "a", "an", "is", "are", "of", "for", "and", "to", "in", "on", "by", "with", "this"}


def _tokens(text: str) -> set[str]:
    words = re.findall(r"[a-zA-Z\-]+", text.lower())
    return {w for w in words if w not in _STOPWORDS and len(w) > 2}


def _score_branch(branch: ReasoningOutput, fused: FusedKnowledge) -> float:
    """Real grounding score — same overlap logic as evaluation.py,
    duplicated narrowly here to keep this module import-independent."""
    evidence_pool = [ev for evs in fused.clusters.values() for ev in evs]
    evidence_token_sets = [_tokens(ev.claim) for ev in evidence_pool]
    if not branch.claims:
        return 0.0
    grounded = 0
    for claim in branch.claims:
        claim_tokens = _tokens(claim)
        if not claim_tokens:
            continue
        best = max((len(claim_tokens & ev) / len(claim_tokens) for ev in evidence_token_sets), default=0.0)
        if best >= 0.25:
            grounded += 1
    return grounded / len(branch.claims)


def generate_tree_of_thoughts(
    fused: FusedKnowledge, requires_recommendation: bool, llm: LLM, base_reason_fn, n_branches: int = 3,
) -> tuple[ReasoningOutput, list[float], str | None, list[dict]]:
    """
    Generates n_branches candidate ReasoningOutputs, each biased toward a
    different leading cluster, scores each, returns the best-scoring
    branch. This is genuine branch-and-select: each branch is prompted
    from a DIFFERENT, branch-specific evidence subset (via
    context_selection.select_evidence_context, focused on that branch's
    lead cluster) rather than the full evidence set reordered — a real
    run previously showed all 3 branches at ~74k input tokens each,
    identical, because only cluster *order* changed before, never
    content. Branch independence is still real: each branch's subset is
    selected from the SAME full pool but centered on a different lead
    cluster, so branches genuinely see different evidence, not a
    relabeled duplicate. Scoring (_score_branch) still checks each
    branch's claims against the FULL fused evidence pool, not the
    reduced subset it was reasoned from — a branch can't inflate its own
    score by only being shown evidence favorable to it.

    base_reason_fn: app.core.reasoning.reason — passed in rather than
    imported to avoid a circular import (reasoning.py doesn't depend on
    this module; this module depends on reasoning.py's output shape only).

    Returns (best_branch, branch_scores, winning_cluster, branch_stats) —
    winning_cluster lets the caller (graph.py) hand Debate the same
    focus rather than re-deriving it; branch_stats is one context-
    selection stats dict per branch, for observability.
    """
    clusters = [c for c in fused.clusters if c != "General / Cross-cutting"]
    if not clusters:
        branch = base_reason_fn(fused, requires_recommendation, llm)
        return branch, [_score_branch(branch, fused)], None, []

    branches: list[ReasoningOutput] = []
    branch_clusters: list[str] = []
    branch_stats: list[dict] = []
    for i in range(min(n_branches, len(clusters)) or 1):
        lead_cluster = clusters[i % len(clusters)]
        reduced, stats = select_evidence_context(
            fused, focus_cluster=lead_cluster,
            max_items=TOT_MAX_EVIDENCE_ITEMS, max_chars=TOT_MAX_CONTEXT_CHARS,
        )
        branches.append(base_reason_fn(reduced, requires_recommendation, llm))
        branch_clusters.append(lead_cluster)
        branch_stats.append(stats)

    scores = [_score_branch(b, fused) for b in branches]
    best_idx = max(range(len(branches)), key=lambda i: scores[i])
    return branches[best_idx], scores, branch_clusters[best_idx], branch_stats


def debate(
    leading: ReasoningOutput, fused: FusedKnowledge, llm: LLM, run_id: str = "", focus_cluster: str | None = None,
) -> tuple[ReasoningOutput, dict]:
    """
    Two stances argue using a compact, relevant evidence subset (not the
    full fused pool — Debate primarily needs the winning branch's own
    conclusions plus enough evidence to check them, not a second full
    copy of everything ToT already saw); a judge pass folds real
    objections into the final recommendation_rationale. Returns a new
    ReasoningOutput with an updated rationale — claims and
    comparison_table are untouched (debate refines the recommendation's
    framing, it doesn't re-derive the evidence) — plus the context-
    selection stats for this call (observability; an empty dict on the
    early-return/stub paths where no selection happened).

    `run_id` is optional and purely for log correlation (see the except
    block below); `focus_cluster` — normally the winning ToT branch's
    lead cluster, passed by the caller — lets Debate reuse the SAME
    reasoning direction's evidence rather than re-scanning the whole
    pool. Evidence snippets in the prompt carry their evidence_id so
    the final rationale stays traceable to specific citable items, not
    just a shape resembling grounding. Neither of these changes the
    debate algorithm itself — two stances, then a judge — only how much
    evidence text is put in front of it.
    """
    if not leading.recommendation:
        return leading, {}  # nothing to debate if no recommendation was requested

    reduced, stats = select_evidence_context(
        fused, focus_cluster=focus_cluster,
        max_items=DEBATE_MAX_EVIDENCE_ITEMS, max_chars=TOT_MAX_CONTEXT_CHARS // 2,
    )
    evidence_summary = "; ".join(
        f"[{e.evidence_id}] {c}: {e.claim}"
        for c, evs in reduced.clusters.items() for e in evs
    )

    if llm.name == "stub:deterministic":
        # Deterministic fallback: real logic (surface the fused
        # contradictions as the "against" case), not LLM-generated text.
        against = fused.contradictions[0] if fused.contradictions else (
            "No direct evidence contradicts this recommendation, but only "
            f"{sum(len(v) for v in fused.clusters.values())} total evidence points support it — "
            "treat as provisional."
        )
        rationale = (
            f"{leading.recommendation_rationale} "
            f"[Debate check] Counter-consideration: {against}"
        )
        return ReasoningOutput(
            comparison_table=leading.comparison_table, claims=leading.claims,
            recommendation=leading.recommendation, recommendation_rationale=rationale,
            model_used=leading.model_used,
            provider_error=leading.provider_error,
        ), stats

    system = (
        "You are the debate/judge stage of a research pipeline. Two stances "
        "argue about a proposed recommendation using ONLY the evidence "
        "given — never invent new evidence. Then you, the judge, decide "
        "which objections are evidence-backed and fold them into a "
        "final, appropriately hedged rationale. Cite evidence by its "
        "[EVxxx] id where relevant. Respond with ONLY valid JSON:\n"
        '{"final_rationale": str}'
    )
    prompt = (
        f"Proposed recommendation: {leading.recommendation}\n"
        f"Current rationale: {leading.recommendation_rationale}\n"
        f"Supporting claims already reasoned: {leading.claims}\n"
        f"Relevant evidence (cite by id): {evidence_summary}\n\n"
        "Stance FOR: argue why this recommendation fits the evidence.\n"
        "Stance AGAINST: argue what the evidence doesn't support or where "
        "it's thin.\n"
        "Judge: produce the final rationale, hedged appropriately if the "
        "AGAINST stance raised a real evidence gap."
    )
    provider_err = leading.provider_error
    try:
        raw = llm.complete(system, prompt, max_tokens=800)
        match = re.search(r"\{.*\}", raw, re.DOTALL)
        data = json.loads(match.group(0) if match else raw)
        final_rationale = data.get("final_rationale", leading.recommendation_rationale)
    except Exception as e:
        # Graceful fallback is preserved below (unchanged) — this just makes
        # the *reason* diagnosable from logs instead of only the generic
        # "[debate pass failed]" marker in the report, same gap fixed in
        # reasoning.py's own LLM-failure handler. Deliberately logs only
        # identifying/diagnostic context (run_id, provider/model, exception
        # type, and a length-capped exception message) — never the prompt,
        # the evidence summary, or the raw LLM response, all of which can
        # carry retrieved (untrusted) content.
        logging.getLogger(__name__).warning(
            "debate pass failed run_id=%s model=%s: %s: %s",
            run_id or "unknown", llm.name, type(e).__name__, str(e)[:300],
        )
        final_rationale = leading.recommendation_rationale + " [debate pass failed; original rationale kept]"
        if not provider_err:
            sanitized = re.sub(r"(key|api_key|token|auth)=([a-zA-Z0-9_\-]+)", r"\1=REDACTED", str(e), flags=re.IGNORECASE)
            sanitized = re.sub(r"(Bearer\s+)[a-zA-Z0-9_\-\.]+", r"\1REDACTED", sanitized, flags=re.IGNORECASE)
            provider_err = f"Debate: {type(e).__name__}: {sanitized}"

    return ReasoningOutput(
        comparison_table=leading.comparison_table, claims=leading.claims,
        recommendation=leading.recommendation, recommendation_rationale=final_rationale,
        model_used=leading.model_used,
        provider_error=provider_err,
    ), stats
