"""
Reranker — Phase 2 item from the spec.

A real neural cross-encoder (e.g. ms-marco-MiniLM) would need to
download pretrained weights from huggingface.co, which isn't a
reachable domain from this build environment — so rather than fake
it, this reranker computes genuine, inspectable signals beyond the
initial hybrid RRF score and re-sorts on a weighted combination of
them. It's a real second-pass rerank, just not a neural one yet.

Swap seam: replace `score()` with a real cross-encoder call
(sentence-transformers CrossEncoder or a Bedrock reranking model) —
same input/output contract (HybridHit in, sorted list out).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.core.hybrid_search import HybridHit

_STOPWORDS = {"the", "a", "an", "is", "are", "of", "for", "and", "to", "in", "on", "by", "with", "this", "that"}


def _keywords(text: str) -> set[str]:
    words = re.findall(r"[a-zA-Z\-]+", text.lower())
    return {w for w in words if w not in _STOPWORDS and len(w) > 2}


@dataclass
class RerankedHit:
    hit: HybridHit
    final_score: float
    signals: dict[str, float]


def rerank(query: str, hits: list[HybridHit], diversity_penalty: float = 0.08) -> list[RerankedHit]:
    """
    Signals combined:
      - rrf_score          : the upstream hybrid retrieval score (kept, not discarded)
      - keyword_overlap    : query/doc keyword Jaccard overlap (catches exact-term relevance RRF can miss)
      - source_type_seen   : diversity penalty so the top-k isn't dominated by one source_type
    """
    q_kw = _keywords(query)
    seen_source_types: dict[str, int] = {}
    reranked: list[RerankedHit] = []

    for hit in hits:
        doc_kw = _keywords(hit.text)
        overlap = len(q_kw & doc_kw) / max(len(q_kw | doc_kw), 1)

        source_type = hit.metadata.get("source_type", "unknown")
        repeat_count = seen_source_types.get(source_type, 0)
        diversity_adjustment = -diversity_penalty * repeat_count
        seen_source_types[source_type] = repeat_count + 1

        final = (0.6 * hit.rrf_score * 100) + (0.35 * overlap) + diversity_adjustment
        reranked.append(RerankedHit(
            hit=hit, final_score=round(final, 4),
            signals={"rrf_score": hit.rrf_score, "keyword_overlap": round(overlap, 3),
                     "diversity_adjustment": diversity_adjustment},
        ))

    reranked.sort(key=lambda r: (-r.final_score, r.hit.id))
    return reranked
