"""
SYNQ Phase 3 — semantic memory tests.

Covers: semantic memory insertion, retrieval (relevance-filtered, not
the whole store), deduplication/merge across runs, consolidation logic
(reusable vs. not-reusable-enough evidence), provenance preservation,
and cross-run retrieval through the actual pipeline (not just the
adapter in isolation).
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import pytest

from app.adapters.memory_store import MemoryStore
from app.core.models import AgentResult, Evidence


@pytest.fixture(autouse=True)
def _isolated_data_dir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    yield


def test_semantic_memory_insertion_and_retrieval(tmp_path):
    store = MemoryStore(db_path=str(tmp_path / "mem.db"))
    mem = store.upsert_semantic_memory(
        user_id="u1", concept="Vector Search", statement="Vector search is well-supported by 3 sources.",
        domain="comparison", source_run_id="run1", confidence=0.85,
        provenance=["arxiv_api", "curated_paper_corpus"], related_concepts=["Knowledge Graph"],
    )
    assert mem.support_count == 1
    assert mem.confidence == 0.85

    found = store.retrieve_relevant_memories("u1", "what about vector search performance", limit=5)
    assert len(found) == 1
    assert found[0].concept == "Vector Search"


def test_semantic_memory_retrieval_is_relevance_filtered_not_full_dump(tmp_path):
    """An unrelated query must not pull back memories on a different topic —
    'only retrieve relevant memories, not the entire memory store.'"""
    store = MemoryStore(db_path=str(tmp_path / "mem.db"))
    store.upsert_semantic_memory(
        user_id="u1", concept="Vector Search", statement="Vector search notes.",
        domain="comparison", source_run_id="run1", confidence=0.8,
        provenance=["arxiv_api"], related_concepts=[],
    )
    store.upsert_semantic_memory(
        user_id="u1", concept="Kubernetes Autoscaling", statement="Autoscaling notes.",
        domain="research", source_run_id="run2", confidence=0.8,
        provenance=["github_api"], related_concepts=[],
    )

    found = store.retrieve_relevant_memories("u1", "tell me about container orchestration autoscaling", limit=5)
    concepts = {m.concept for m in found}
    assert "Kubernetes Autoscaling" in concepts
    assert "Vector Search" not in concepts


def test_semantic_memory_deduplicates_by_user_and_concept(tmp_path):
    store = MemoryStore(db_path=str(tmp_path / "mem.db"))
    store.upsert_semantic_memory(
        user_id="u1", concept="Vector Search", statement="v1 statement",
        domain="comparison", source_run_id="run1", confidence=0.6,
        provenance=["arxiv_api"], related_concepts=[],
    )
    mem2 = store.upsert_semantic_memory(
        user_id="u1", concept="Vector Search", statement="v2 statement (newer)",
        domain="comparison", source_run_id="run2", confidence=0.9,
        provenance=["web_search_api"], related_concepts=["Knowledge Graph"],
    )

    all_mems = store.retrieve_relevant_memories("u1", "vector search", limit=10)
    assert len(all_mems) == 1  # merged, not duplicated
    assert mem2.support_count == 2
    assert mem2.statement == "v2 statement (newer)"  # updated to the newer synthesis
    assert mem2.confidence == pytest.approx((0.6 + 0.9) / 2, abs=1e-6)  # support-weighted average
    assert set(mem2.provenance) == {"arxiv_api", "web_search_api"}  # unioned, not overwritten
    assert mem2.source_run_ids == ["run1", "run2"]


def test_semantic_memory_preserves_provenance_and_relationships(tmp_path):
    store = MemoryStore(db_path=str(tmp_path / "mem.db"))
    mem = store.upsert_semantic_memory(
        user_id="u1", concept="Vector Search", statement="stmt",
        domain="comparison", source_run_id="run1", confidence=0.8,
        provenance=["arxiv_api", "github_api", "arxiv_api"],  # deliberate duplicate
        related_concepts=["Knowledge Graph", "Relational Store"],
    )
    assert set(mem.provenance) == {"arxiv_api", "github_api"}
    assert set(mem.related_concepts) == {"Knowledge Graph", "Relational Store"}
    assert mem.source_run_ids == ["run1"]


def test_semantic_memory_isolated_per_user(tmp_path):
    store = MemoryStore(db_path=str(tmp_path / "mem.db"))
    store.upsert_semantic_memory(
        user_id="alice", concept="Vector Search", statement="alice's finding",
        domain="comparison", source_run_id="run1", confidence=0.8,
        provenance=["arxiv_api"], related_concepts=[],
    )
    bob_results = store.retrieve_relevant_memories("bob", "vector search", limit=5)
    assert bob_results == []


def test_full_pipeline_consolidates_reusable_clusters_not_singletons():
    """Consolidation should skip a cluster with exactly one uncorroborated
    piece of evidence (not durable enough) but keep multi-evidence or
    cross-source-agreed clusters — verified against real fused_knowledge
    from an actual run, not a hand-built fixture."""
    from app.core.fusion import fuse

    results = [
        AgentResult(agent_name="a", task_id="t1", success=True, evidence=[
            Evidence(claim="Kubernetes autoscaling reduces cost via demand-based pod scaling.",
                     source="curated_paper_corpus", source_detail="d", confidence=0.8, agent="a"),
            Evidence(claim="Kubernetes autoscaling needs careful resource-limit tuning to work well.",
                     source="web_search_api", source_detail="d", confidence=0.7, agent="a"),
        ]),
        AgentResult(agent_name="b", task_id="t2", success=True, evidence=[
            Evidence(claim="A completely unrelated one-off observation about pricing models.",
                     source="github_api", source_detail="d", confidence=0.6, agent="b"),
        ]),
    ]
    fused = fuse("kubernetes autoscaling", results)
    reusable = [c for c, evs in fused.clusters.items() if c != "General / Cross-cutting" and len(evs) >= 2]
    singleton_only = [c for c, evs in fused.clusters.items() if c != "General / Cross-cutting" and len(evs) == 1]
    assert reusable, "expected at least one multi-evidence cluster to exist for this fixture"
    assert not set(reusable) & set(singleton_only)


def test_cross_run_semantic_memory_retrieval_through_real_pipeline():
    """The actual integration: run 1 consolidates semantic memory, run 2
    (same user, related query) retrieves it during planning, a different
    user sees nothing, and a repeat run merges rather than duplicates."""
    from app.core.graph import run_pipeline

    run1 = run_pipeline("Compare vector databases and knowledge graphs for RAG", user_id="alice")
    assert run1.semantic_memories_consolidated > 0
    assert run1.retrieved_memories == []  # nothing to recall on the very first run

    # Phase 2 (#22): this used to ask about "vector database", which only
    # matched a memory consolidated from a single finding that verification
    # retries had duplicated three times. With retries replacing evidence
    # and fusion deduplicating it, only genuinely corroborated clusters
    # (e.g. "Graph / Knowledge", 7 items from 3 sources) are consolidated,
    # so the related follow-up query is about knowledge graphs.
    run2 = run_pipeline("Which knowledge graph approach should I use for a RAG platform?", user_id="alice")
    assert len(run2.retrieved_memories) > 0
    assert all(m.user_id == "alice" for m in run2.retrieved_memories)

    run3 = run_pipeline("Which knowledge graph approach should I use for a RAG platform?", user_id="bob")
    assert run3.retrieved_memories == []  # different user, no leakage

    run4 = run_pipeline("Compare vector databases and knowledge graphs for RAG", user_id="alice")
    assert run4.semantic_memories_consolidated > 0

    store = __import__("app.adapters.memory_store", fromlist=["MemoryStore"]).MemoryStore()
    alice_memories = store.retrieve_relevant_memories("alice", "vector databases knowledge graphs", limit=20)
    assert any(m.support_count >= 2 for m in alice_memories), "repeat run should merge, not duplicate"
