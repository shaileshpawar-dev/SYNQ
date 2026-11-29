"""
Verification-retry query augmentation — review item #22.

Agents are deterministic, so re-running them with the same query can never
change the outcome; the old loop just re-appended identical evidence. A
retry now searches with the original query plus key terms taken from the
claims verification could not support. If that adds nothing new, the
retry is pointless and the graph goes straight to reflection.
"""

from __future__ import annotations

import re
from collections import Counter

MAX_EXTRA_TERMS = 6

# Words that appear in the claim templates themselves ("X is supported by
# N pieces of evidence") or are too generic to steer a search.
_GENERIC = {
    "the", "a", "an", "is", "are", "of", "for", "and", "to", "in", "on", "by", "with",
    "this", "that", "it", "its", "as", "at", "be", "or", "not", "than", "from",
    "supported", "support", "supports", "pieces", "piece", "evidence", "items", "item",
    "claim", "claims", "general", "cross", "cutting", "based", "using", "also",
}


def _terms(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z][a-z\-]{2,}", text.lower()) if w not in _GENERIC]


def augment_query(query: str, unsupported_claims: list[str]) -> str:
    """Original query plus up to MAX_EXTRA_TERMS key terms from the
    unsupported claims that the query doesn't already contain, most
    frequent first (ties alphabetical, so the result is deterministic)."""
    have = set(_terms(query))
    counts: Counter[str] = Counter()
    for claim in unsupported_claims:
        counts.update(t for t in _terms(claim) if t not in have)
    extra = [t for t, _ in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))][:MAX_EXTRA_TERMS]
    return f"{query} {' '.join(extra)}".strip() if extra else query
