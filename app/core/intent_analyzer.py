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

    entities = extract_entities(query)

    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    primary, primary_score = ranked[0]
    if primary_score == 0:
        primary = IntentType.GENERAL_QA

    secondary = [t for t, s in ranked[1:] if s > 0]
    requires_recommendation = bool(re.search(r"\brecommend|\bbest\b|\bsuggest\b|\bshould i\b", q))
    confidence = min(0.5 + 0.1 * primary_score, 0.95)

    return Intent(
        raw_query=query,
        primary_type=primary,
        secondary_types=secondary,
        entities=entities,
        requires_recommendation=requires_recommendation,
        confidence=round(confidence, 2),
    )
