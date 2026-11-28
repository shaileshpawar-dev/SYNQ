"""Step 9 — Reflection. Ported from the original prototype."""

from __future__ import annotations

from app.core.models import FusedKnowledge, ReasoningOutput, ReflectionResult


def reflect(reasoning: ReasoningOutput, fused: FusedKnowledge, verification_passed: bool,
            unverified_claims: int = 0) -> ReflectionResult:
    improvements = []
    gaps = []

    # #25: a failed verification is a gap, never silently ignored.
    if not verification_passed:
        n = unverified_claims or len(reasoning.claims) or 1
        gaps.append(f"{n} claim{'s' if n != 1 else ''} could not be verified against the retrieved evidence.")

    if len(reasoning.comparison_table) < 3:
        gaps.append("Comparison table covers fewer than 3 topics; consider broadening retrieval.")
    else:
        improvements.append("Comparison table covers a sufficiently broad set of topics.")

    if not fused.agreements:
        gaps.append("No cross-source agreement found — recommendation rests on fewer independent sources than ideal.")
    else:
        improvements.append(f"Cross-source agreement found on {len(fused.agreements)} point(s), strengthening confidence.")

    if fused.contradictions:
        improvements.append("Identified and explicitly reconciled a contradiction rather than silently picking a side.")

    if not reasoning.recommendation:
        gaps.append("No recommendation was requested/produced (comparison-only mode).")

    citation_count = sum(len(v) for v in fused.clusters.values())
    if citation_count < 4:
        gaps.append("Fewer than 4 distinct pieces of evidence retrieved overall — treat conclusions as preliminary.")
    else:
        improvements.append(f"Backed by {citation_count} distinct pieces of retrieved evidence across sources.")

    base_confidence = 0.55
    base_confidence += 0.1 if verification_passed else -0.15
    base_confidence += 0.05 * min(len(fused.agreements), 3)
    base_confidence -= 0.05 * len(gaps)
    final_confidence = max(0.1, min(0.95, round(base_confidence, 2)))

    return ReflectionResult(improvements_made=improvements, remaining_gaps=gaps, final_confidence=final_confidence)
