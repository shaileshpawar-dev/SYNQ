"""Step 8 — Verification. Ported from the original prototype."""

from __future__ import annotations

import re

from app.core.models import FusedKnowledge, ReasoningOutput, VerificationResult

_STOPWORDS = {"the", "a", "an", "is", "are", "of", "for", "and", "to", "in", "on", "by", "with", "this"}


def _tokens(text: str) -> set[str]:
    words = re.findall(r"[a-zA-Z\-]+", text.lower())
    return {w for w in words if w not in _STOPWORDS and len(w) > 2}


def verify(reasoning: ReasoningOutput, fused: FusedKnowledge) -> VerificationResult:
    evidence_pool = [ev for evs in fused.clusters.values() for ev in evs]
    evidence_token_sets = [_tokens(ev.claim) for ev in evidence_pool]

    unsupported = []
    for claim in reasoning.claims:
        claim_tokens = _tokens(claim)
        if not claim_tokens:
            continue
        best_overlap = max((len(claim_tokens & ev) for ev in evidence_token_sets), default=0)
        if best_overlap < 1:
            unsupported.append(claim)

    all_supported = len(unsupported) == 0
    notes = (
        "All claims trace back to at least one retrieved piece of evidence."
        if all_supported else
        f"{len(unsupported)} claim(s) could not be grounded in retrieved evidence."
    )
    return VerificationResult(all_claims_supported=all_supported, unsupported_claims=unsupported, notes=notes)
