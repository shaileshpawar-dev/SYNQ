"""Step 8 — Verification (review item #8).

Two methods, always labelled in VerificationResult.verification_method:
  - llm_entailment: with a real LLM, ONE batched call asks, for every
    claim, whether the cited evidence supports it (supported / partial /
    unsupported). Only this method counts as "verified".
  - heuristic_keyword: without a real model (or if the LLM call fails),
    the original token-overlap check. It can say a claim is consistent
    with the evidence (heuristic), never that it is verified.
"""

from __future__ import annotations

import json
import logging
import re

from app.core.models import FusedKnowledge, ReasoningOutput, VerificationResult

logger = logging.getLogger(__name__)

LLM_ENTAILMENT = "llm_entailment"
HEURISTIC_KEYWORD = "heuristic_keyword"

_STOPWORDS = {"the", "a", "an", "is", "are", "of", "for", "and", "to", "in", "on", "by", "with", "this", "that"}

MIN_OVERLAP_TOKENS = 2
MIN_OVERLAP_RATIO = 0.25


def _tokens(text: str) -> set[str]:
    words = re.findall(r"[a-zA-Z\-]+", text.lower())
    return {w for w in words if w not in _STOPWORDS and len(w) > 2}


def _llm_entailment(reasoning: ReasoningOutput, fused: FusedKnowledge, llm) -> VerificationResult:
    evidence_pool = [ev for evs in fused.clusters.values() for ev in evs]
    evidence_lines = "\n".join(f"{ev.evidence_id or f'EV{i + 1:03d}'}: {ev.claim[:400]}"
                               for i, ev in enumerate(evidence_pool))
    claim_lines = "\n".join(f"{i + 1}. {c}" for i, c in enumerate(reasoning.claims))
    system = ("You check whether research claims are supported by the given evidence. "
              "Judge only from the evidence text. Reply with JSON only.")
    prompt = (
        f"Evidence:\n{evidence_lines or '(none)'}\n\nClaims:\n{claim_lines}\n\n"
        'Return {"<claim number>": {"verdict": "supported"|"partial"|"unsupported", '
        '"evidence": ["EV001", ...]}} for every claim number.'
    )
    raw = llm.complete(system, prompt, max_tokens=900)
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    data = json.loads(match.group(0)) if match else {}
    unsupported, partial = [], []
    for i, claim in enumerate(reasoning.claims):
        entry = data.get(str(i + 1))
        verdict = entry.get("verdict") if isinstance(entry, dict) else None
        if verdict not in ("supported", "partial", "unsupported"):
            raise ValueError(f"entailment verdict missing or invalid for claim {i + 1}")
        if verdict == "unsupported":
            unsupported.append(claim)
        elif verdict == "partial":
            partial.append(claim)
    all_supported = not unsupported
    notes = (
        f"LLM entailment check: all {len(reasoning.claims)} claim(s) supported by the evidence"
        + (f" ({len(partial)} only partially)." if partial else ".")
        if all_supported else
        f"LLM entailment check: {len(unsupported)} claim(s) not supported by the evidence."
    )
    return VerificationResult(all_claims_supported=all_supported, unsupported_claims=unsupported,
                              partial_claims=partial, notes=notes, verification_method=LLM_ENTAILMENT)


def verify(reasoning: ReasoningOutput, fused: FusedKnowledge, llm=None) -> VerificationResult:
    """llm_entailment when a real LLM is given (one batched call), else the
    labelled heuristic. An LLM failure falls back to the heuristic and
    records the error rather than failing the run."""
    if llm is not None and getattr(llm, "name", "") != "stub:deterministic" and reasoning.claims:
        try:
            return _llm_entailment(reasoning, fused, llm)
        except Exception as e:
            err = f"{type(e).__name__}: {str(e)[:200]}"
            logger.warning("LLM entailment check failed; using the keyword heuristic: %s", err)
            result = _heuristic(reasoning, fused)
            result.llm_error = err
            return result
    return _heuristic(reasoning, fused)


def _heuristic(reasoning: ReasoningOutput, fused: FusedKnowledge) -> VerificationResult:
    evidence_pool = [ev for evs in fused.clusters.values() for ev in evs]
    evidence_token_sets = [_tokens(ev.claim) for ev in evidence_pool if _tokens(ev.claim)]

    if not reasoning.claims:
        return VerificationResult(
            all_claims_supported=False,
            no_claims=True,
            unsupported_claims=[],
            notes="No claims to check.",
            verification_method=HEURISTIC_KEYWORD,
        )

    if not evidence_token_sets:
        unsupported = [c for c in reasoning.claims if _tokens(c)]
        all_supported = len(unsupported) == 0
        notes = (
            "Heuristic keyword check: claims are consistent with the retrieved evidence (not verified)."
            if all_supported else
            f"No retrieved evidence available; {len(unsupported)} claim(s) could not be grounded (heuristic check)."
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
        "Heuristic keyword check: every claim shares key terms with retrieved evidence — "
        "consistent with the evidence (heuristic), not verified."
        if all_supported else
        f"Heuristic keyword check: {len(unsupported)} claim(s) share too few key terms with any retrieved evidence."
    )
    return VerificationResult(all_claims_supported=all_supported, unsupported_claims=unsupported, notes=notes)
