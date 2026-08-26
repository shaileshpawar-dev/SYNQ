"""
Hybrid search — Phase 2 item from the spec.

Combines two genuinely different retrieval signals over the same
corpus:
  - BM25 (rank_bm25): lexical/keyword matching, strong on exact terms
    ("pgvector", "LoRA") that TF-IDF cosine can under-weight.
  - The existing VectorStore (TF-IDF+FAISS cosine): semantic-ish
    similarity, better on paraphrased queries.

Fused via Reciprocal Rank Fusion (RRF) — a real, well-known fusion
method (no ML weights to hand-tune, robust to score-scale mismatches
between BM25 and cosine), not a hardcoded blend.

Swap the vector half for a real embedding-model VectorStore (Bedrock
Titan / sentence-transformers) later without touching this module —
it only depends on the VectorStore.search() contract.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from rank_bm25 import BM25Okapi

from app.adapters.vector_store import VectorStore


def _tokenize(text: str) -> list[str]:
    return re.findall(r"[a-z0-9\-]+", text.lower())


@dataclass
class HybridHit:
    id: str
    text: str
    metadata: dict
    bm25_rank: int | None
    vector_rank: int | None
    rrf_score: float


class HybridRetriever:
    """
    Built once per corpus snapshot. For the small local corpus used
    here, BM25 is rebuilt on construction; for a larger corpus this
    would be incremental (Phase 4 concern, noted not solved here).
    """

    def __init__(self, store: VectorStore, docs: list[dict]):
        """docs: [{"id", "text", "metadata"}, ...] — same shape the
        VectorStore was seeded with, so BM25 and vector search cover
        the identical document set."""
        self.store = store
        self.docs = {d["id"]: d for d in docs}
        self._corpus_ids = [d["id"] for d in docs]
        self._bm25 = BM25Okapi([_tokenize(d["text"]) for d in docs]) if docs else None

    def search(self, query: str, k: int = 6, rrf_k: int = 60) -> list[HybridHit]:
        if not self.docs:
            return []

        # Lexical ranking
        bm25_ranks: dict[str, int] = {}
        if self._bm25:
            scores = self._bm25.get_scores(_tokenize(query))
            ranked = sorted(zip(self._corpus_ids, scores), key=lambda x: x[1], reverse=True)
            bm25_ranks = {doc_id: rank for rank, (doc_id, score) in enumerate(ranked) if score > 0}

        # Semantic-ish ranking (existing vector store)
        vector_hits = self.store.search(query, k=len(self.docs))
        vector_ranks = {h["id"]: rank for rank, h in enumerate(vector_hits)}

        all_ids = sorted(set(bm25_ranks) | set(vector_ranks))  # sorted for deterministic tie-breaking
        fused: list[HybridHit] = []
        for doc_id in all_ids:
            b_rank = bm25_ranks.get(doc_id)
            v_rank = vector_ranks.get(doc_id)
            rrf = 0.0
            if b_rank is not None:
                rrf += 1.0 / (rrf_k + b_rank + 1)
            if v_rank is not None:
                rrf += 1.0 / (rrf_k + v_rank + 1)
            doc = self.docs[doc_id]
            fused.append(HybridHit(
                id=doc_id, text=doc["text"], metadata=doc["metadata"],
                bm25_rank=b_rank, vector_rank=v_rank, rrf_score=rrf,
            ))

        fused.sort(key=lambda h: (-h.rrf_score, h.id))
        return fused[:k]
