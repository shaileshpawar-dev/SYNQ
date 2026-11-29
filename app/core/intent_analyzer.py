"""
Step 1 — Intent Analyzer.

Rule-based classifier, ported from the original prototype. This is the
first LLM-swap seam called out in the README: replace the body of
analyze() with a Claude call ("classify this query into {types}") and
nothing downstream changes, since the contract is just "return an
Intent". Kept rule-based for now so classification is free and instant.
"""

from __future__ import annotations

import re

from app.core.models import Intent, IntentType

_KEYWORDS = {
    IntentType.COMPARISON: ["compare", "vs", "versus", "trade-off", "tradeoff", "pros and cons", "better"],
    IntentType.CODING: ["implement", "code", "write a function", "bug", "repository", "repo"],
    IntentType.MATH: ["calculate", "compute", "latency", "benchmark numbers", "how much", "cost of"],
    IntentType.LITERATURE_REVIEW: ["papers", "literature", "state of the art", "survey", "arxiv"],
    IntentType.RESEARCH: ["latest", "techniques", "research", "architecture", "approach", "methods"],
}

# Phase 2b item 3. "X vs Y" always asks for a choice. "X or Y" does too,
# unless the question opens like a factual one ("How do I install it on Mac
# or Linux?") or "or" is part of a set phrase ("whether or not").
_REQUEST = re.compile(r"\brecommend|\bbest\b|\bsuggest|\bchoos(?:e|ing)\b|\bshould (?:i|we)\b")
_VERSUS = re.compile(r"\b(?:vs|versus)\b")
_OR = re.compile(r"\w\s+or\s+\w")
_OR_PHRASES = re.compile(r"\b(?:whether or not|more or less|one or more|or not|or so)\b")
_FACTUAL_OPENING = re.compile(r"\s*(?:how|why|what|when|where|who|explain|describe|summari[sz]e|list|define"
                              r"|can|could|do|does|did)\b")


def is_choice_between_options(query: str) -> bool:
    q = query.lower()
    if _VERSUS.search(q):
        return True
    return bool(_OR.search(_OR_PHRASES.sub(" ", q))) and not _FACTUAL_OPENING.match(q)


def requests_recommendation(query: str) -> bool:
    return bool(_REQUEST.search(query.lower())) or is_choice_between_options(query)


MAX_ENTITIES = 6


def extract_entities(query: str) -> list[str]:
    """Topic-neutral key terms from the query itself (review item #25): the
    old fixed hint list (memory, agent, rag, ...) only ever recognised the
    original demo domain. Content words, de-duplicated, in query order."""
    from app.core.relevance import content_terms
    seen: list[str] = []
    for term in content_terms(query):
        if term not in seen:
            seen.append(term)
    return seen[:MAX_ENTITIES]


def analyze(query: str) -> Intent:
    q = query.lower()

    scores: dict[IntentType, int] = {t: 0 for t in IntentType}
    for itype, kws in _KEYWORDS.items():
        for kw in kws:
            if kw in q:
                scores[itype] += 1

    if scores[IntentType.COMPARISON] == 0 and is_choice_between_options(query):
        scores[IntentType.COMPARISON] += 1  # "X or Y" with no comparison keyword

    entities = extract_entities(query)

    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    primary, primary_score = ranked[0]
    if primary_score == 0:
        primary = IntentType.GENERAL_QA

    secondary = [t for t, s in ranked[1:] if s > 0]
    requires_recommendation = requests_recommendation(query)
    confidence = min(0.5 + 0.1 * primary_score, 0.95)

    return Intent(
        raw_query=query,
        primary_type=primary,
        secondary_types=secondary,
        entities=entities,
        requires_recommendation=requires_recommendation,
        confidence=round(confidence, 2),
    )
