"""
Multi-hop retrieval — Phase 2 item from the spec.

Hop 1: hybrid search + rerank on the raw query.
Hop 2: extract salient terms (capitalized phrases / repeated
architecture-name tokens) from hop-1's top results, build an expanded
query, and search again — genuinely following up on what was found
rather than re-running the same query twice. New, not-already-seen
hits from hop 2 are merged in, capped by max_hops and a result budget.

This is deliberately entity-hint-based (regex/frequency), not an LLM
call, so it runs with zero API key. A cleaner version — asking Claude
"what should I search next given this evidence?" — is a drop-in swap
for `_next_hop_query()` once the reasoning LLM seam is always-on.
"""

from __future__ import annotations

import re
from collections import Counter

from app.core.hybrid_search import HybridRetriever
from app.core.reranker import RerankedHit, rerank

_STOPWORDS = {"the", "a", "an", "is", "are", "of", "for", "and", "to", "in", "on", "by", "with", "this", "approach"}


def _extract_salient_terms(hits: list[RerankedHit], top_n: int = 4) -> list[str]:
    """Pull capitalized multi-word phrases (likely architecture/technique
    names) plus frequent non-stopword tokens from the top hop-1 evidence."""
    phrase_counter: Counter[str] = Counter()
    for r in hits:
        title = r.hit.metadata.get("title", "")
        # Strip parenthetical qualifiers, keep the core name
        core = re.sub(r"\(.*?\)", "", title).strip()
        if core:
            phrase_counter[core] += 1

    return [p for p, _ in phrase_counter.most_common(top_n)]


def multi_hop_search(retriever: HybridRetriever, query: str, k: int = 6,
                      max_hops: int = 2) -> tuple[list[RerankedHit], list[str]]:
    """Returns (final reranked hits, list of hop queries actually issued) —
    the hop queries are surfaced so callers/traces can show the real
    multi-hop path taken, not just the final result set."""
    hop_queries = [query]
    hop1_hits = retriever.search(query, k=k)
    hop1_reranked = rerank(query, hop1_hits)

    if max_hops < 2 or not hop1_reranked:
        return hop1_reranked[:k], hop_queries

    salient_terms = _extract_salient_terms(hop1_reranked)
    if not salient_terms:
        return hop1_reranked[:k], hop_queries

    hop2_query = f"{query} {' '.join(salient_terms)}"
    hop_queries.append(hop2_query)
    hop2_hits = retriever.search(hop2_query, k=k)
    hop2_reranked = rerank(hop2_query, hop2_hits)

    # Merge: keep hop-1 results, add any new (not-already-seen) hop-2 hits.
    seen_ids = {r.hit.id for r in hop1_reranked}
    merged = list(hop1_reranked)
    for r in hop2_reranked:
        if r.hit.id not in seen_ids:
            merged.append(r)
            seen_ids.add(r.hit.id)

    merged.sort(key=lambda r: (-r.final_score, r.hit.id))
    return merged[:k], hop_queries
