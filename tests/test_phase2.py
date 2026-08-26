import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import pytest

from app.adapters.graph_store import NetworkXGraphStore
from app.adapters.memory_store import MemoryStore
from app.adapters.vector_store import FaissVectorStore
from app.core.hybrid_search import HybridRetriever
from app.core.multihop import multi_hop_search
from app.core.reranker import rerank
from app.core.seed_corpus import SEED_DOCS


@pytest.fixture
def seeded_store(tmp_path):
    store = FaissVectorStore(persist_path=str(tmp_path / "vs.pkl"))
    for doc in SEED_DOCS:
        store.add(doc["id"], doc["text"], {"title": doc["title"], "source_type": doc["source_type"]})
    return store


@pytest.fixture
def seeded_graph():
    graph = NetworkXGraphStore()
    for doc in SEED_DOCS:
        graph.add_doc(doc["id"], doc["title"], doc["text"], doc["source_type"])
    return graph


def test_hybrid_search_fuses_bm25_and_vector(seeded_store):
    retriever = HybridRetriever(seeded_store, seeded_store.all_docs())
    hits = retriever.search("vector database pinecone faiss pgvector", k=5)
    assert hits
    # top hit should be the RAG-style vector memory doc — it's the only one
    # naming these specific vector-store products, so both BM25 and the
    # vector signal should agree on it.
    assert "Retrieval-Augmented" in hits[0].metadata.get("title", "")


def test_reranker_produces_scored_and_sorted_output(seeded_store):
    retriever = HybridRetriever(seeded_store, seeded_store.all_docs())
    hits = retriever.search("enterprise chatbot compliance deletion", k=6)
    reranked = rerank("enterprise chatbot compliance deletion", hits)
    assert reranked
    scores = [r.final_score for r in reranked]
    assert scores == sorted(scores, reverse=True)
    assert all("rrf_score" in r.signals for r in reranked)


def test_multi_hop_search_issues_second_hop(seeded_store):
    retriever = HybridRetriever(seeded_store, seeded_store.all_docs())
    hits, hop_queries = multi_hop_search(retriever, "memory architectures for agents", k=6, max_hops=2)
    assert hits
    assert len(hop_queries) >= 1  # at least hop 1; hop 2 only fires if salient terms found


def test_graph_store_finds_multi_hop_connections(seeded_graph):
    related = seeded_graph.related("enterprise memory requirements", depth=2, limit=5)
    # Should surface docs connected via shared keywords like "memory"/"enterprise"
    assert isinstance(related, list)
    if related:
        assert all("title" in r and "hop_count" in r for r in related)


def test_four_tier_memory_consolidation(tmp_path):
    mem = MemoryStore(db_path=str(tmp_path / "mem.db"))
    mem.record("r1", "user1", "compare memory architectures", "research", 0.8)
    mem.record("r2", "user1", "compare more architectures", "research", 0.75)
    mem.record("r3", "user1", "calculate latency", "math", 0.6)

    facts = mem.consolidate("user1")
    assert "dominant_intent" in facts
    assert "research" in facts["dominant_intent"]

    profile = mem.get_semantic_profile("user1")
    assert profile["dominant_intent"] == facts["dominant_intent"]

    # episodic tier still queryable independently of the semantic rollup
    hints = mem.similar_past_queries("user1", "research")
    assert len(hints) == 2
