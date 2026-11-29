"""Step 11 — Final Report. Ported from the original prototype."""

from __future__ import annotations

from app.core.models import (
    FusedKnowledge,
    ReasoningOutput,
    ReflectionResult,
    VerificationResult,
)


def build_report(run_id: str, query: str, verification_loops: int, fused: FusedKnowledge,
                  reasoning: ReasoningOutput, verification: VerificationResult,
                  reflection: ReflectionResult, reasoning_strategy: str = "direct",
                  relevance_stats: dict | None = None) -> str:
    lines: list[str] = []
    lines.append(f"# Research Report: {query}\n")
    lines.append(f"*Run ID: {run_id} · Verification loops: {verification_loops} · "
                 f"Confidence: {reflection.final_confidence} · Reasoning model: {reasoning.model_used} · "
                 f"Reasoning strategy: {reasoning_strategy}*\n")

    evidence_total = sum(len(v) for v in fused.clusters.values())
    lines.append("## Executive Summary\n")
    if evidence_total == 0:
        # #7: never fall back to unrelated items — say plainly there's nothing.
        lines.append("**No relevant evidence found.** None of the retrieved items were relevant enough "
                     "to this question to use, so no findings or recommendation are given.\n")
    heuristic_pick = (reasoning.model_used or "").startswith("template:deterministic")
    if reasoning.recommendation:
        if heuristic_pick:
            lines.append(f"**Recommendation (heuristic — most evidence, not a model judgement):** "
                         f"{reasoning.recommendation}\n")
        else:
            lines.append(f"**Recommendation:** {reasoning.recommendation}\n")
    lines.append(
        f"Evidence was gathered from {len(set(e.source for evs in fused.clusters.values() for e in evs))} "
        f"distinct source types across {sum(len(v) for v in fused.clusters.values())} individual pieces of "
        f"evidence, covering {len([c for c in fused.clusters if c != 'General / Cross-cutting'])} "
        "topic(s).\n"
    )

    lines.append("## Comparison Table\n")
    lines.append("| Topic | Evidence Count | Key Point | Assessment |")
    lines.append("|---|---|---|---|")
    for row in reasoning.comparison_table:
        lines.append(f"| {row.get('topic','')} | {row.get('evidence_count','')} | "
                     f"{row.get('key_point','')} | {row.get('assessment','')} |")
    lines.append("")

    if reasoning.recommendation:
        lines.append("## Recommendation Rationale\n")
        lines.append(reasoning.recommendation_rationale + "\n")

    if fused.agreements:
        lines.append("## Cross-Source Agreement\n")
        for a in fused.agreements:
            lines.append(f"- {a}")
        lines.append("")

    if fused.contradictions:
        lines.append("## Contradictions Found & Reconciled\n")
        for c in fused.contradictions:
            lines.append(f"- {c}")
        lines.append("")

    if relevance_stats:
        lines.append(
            f"*Relevance filter ({relevance_stats.get('relevance_method')}, min score "
            f"{relevance_stats.get('min_score')}): kept {relevance_stats.get('kept')} of "
            f"{relevance_stats.get('considered')} retrieved items, dropped {relevance_stats.get('dropped')} "
            "as not relevant to the question.*\n"
        )

    lines.append("## Evidence Detail\n")
    for cluster, evs in fused.clusters.items():
        lines.append(f"### {cluster}")
        for e in evs:
            lines.append(f"- {e.claim}  \n  *Source: {e.source} — {e.source_detail} (confidence {e.confidence})*")
        lines.append("")

    lines.append("## Verification\n")
    if verification.no_claims:
        pass  # the note below says "No claims to check."; a yes/no would mislead
    elif verification.verification_method == "llm_entailment":
        lines.append("- Method: LLM entailment check (each claim judged against the evidence)")
        lines.append(f"- All claims verified against the evidence: **{verification.all_claims_supported}**")
        if verification.partial_claims:
            lines.append("- Only partially supported:")
            for c in verification.partial_claims:
                lines.append(f"  - {c}")
    else:
        lines.append("- Method: heuristic keyword overlap — no model checked these claims, so they are "
                     "**not verified**")
        lines.append("- Claims consistent with evidence (heuristic): "
                     f"**{'yes' if verification.all_claims_supported else 'no'}**")
        if verification.llm_error:
            lines.append(f"- LLM entailment check failed, heuristic used instead: {verification.llm_error}")
    if verification.unsupported_claims:
        lines.append("- Unsupported claims flagged:")
        for c in verification.unsupported_claims:
            lines.append(f"  - {c}")
    lines.append(f"- {verification.notes}\n")

    lines.append("## Reflection\n")
    lines.append("**Improvements confirmed:**")
    for i in reflection.improvements_made:
        lines.append(f"- {i}")
    if reflection.remaining_gaps:
        lines.append("\n**Remaining gaps / caveats:**")
        for g in reflection.remaining_gaps:
            lines.append(f"- {g}")
    lines.append("")

    lines.append("## References\n")
    seen = set()
    for evs in fused.clusters.values():
        for e in evs:
            key = (e.source, e.source_detail)
            if key in seen:
                continue
            seen.add(key)
            lines.append(f"- [{e.source}] {e.source_detail}")

    return "\n".join(lines)
