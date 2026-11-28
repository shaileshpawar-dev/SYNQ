"""Step 8 — Verification. Ported from the original prototype."""

from __future__ import annotations

import re

from app.core.models import FusedKnowledge, ReasoningOutput, VerificationResult

_STOPWORDS = {"the", "a", "an", "is", "are", "of", "for", "and", "to", "in", "on", "by", "with", "this", "that"}

MIN_OVERLAP_TOKENS = 2
MIN_OVERLAP_RATIO = 0.25


def _tokens(text: str) -> set[str]:
    words = re.findall(r"[a-zA-Z\-]+", text.lower())
    return {w for w in words if w not in _STOPWORDS and len(w) > 2}


def verify(reasoning: ReasoningOutput, fused: FusedKnowledge) -> VerificationResult:
    evidence_pool = [ev for evs in fused.clusters.values() for ev in evs]
    evidence_token_sets = [_tokens(ev.claim) for ev in evidence_pool if _tokens(ev.claim)]

    if not reasoning.claims:
        return VerificationResult(
            all_claims_supported=True,
            unsupported_claims=[],
            notes="No reasoning claims to verify.",
        )

    if not evidence_token_sets:
        unsupported = [c for c in reasoning.claims if _tokens(c)]
        all_supported = len(unsupported) == 0
        notes = (
            "All claims trace back to at least one retrieved piece of evidence."
            if all_supported else
            f"No retrieved evidence available; {len(unsupported)} claim(s) could not be grounded."
        )
        return VerificationResult(
            all_claims_supported=all_supported,
            unsupported_claims=unsupported,
            notes=notes,
        )

    unsupported = []
    for claim in reasoning.claims:
        claim_tokens = _tokens(claim)
        if not claim_tokens:
            continue
        best_count = 0
        best_ratio = 0.0
        for ev in evidence_token_sets:
            overlap = len(claim_tokens & ev)
            if overlap > best_count:
                best_count = overlap
                best_ratio = overlap / len(claim_tokens)
        min_required = min(MIN_OVERLAP_TOKENS, len(claim_tokens))
        if best_count < min_required or best_ratio < MIN_OVERLAP_RATIO:
            unsupported.append(claim)

    all_supported = len(unsupported) == 0
    notes = (
        "All claims trace back to at least one retrieved piece of evidence."
        if all_supported else
        f"{len(unsupported)} claim(s) could not be grounded in retrieved evidence."
    )
    return VerificationResult(all_claims_supported=all_supported, unsupported_claims=unsupported, notes=notes)
