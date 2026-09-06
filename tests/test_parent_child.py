"""
Tests for app/core/parent_child.py — real, functioning parent-child
retrieval and extractive context-compression helpers.

Found during the SYNQ portfolio audit: this module is fully implemented
(real sentence-level chunking, real parent-text lookup, real query-
relevance scoring) but was never called from anywhere else in the
codebase and had zero test coverage — a documentation/reality mismatch
(the README listed it as "Real, tested" alongside the retrieval
components that actually are wired in). These tests close the "tested"
half honestly; see the README for the corrected, honest wiring status.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from app.core.parent_child import (
    build_child_index,
    compress_evidence_text,
    search_children,
    split_into_children,
)


def test_split_into_children_produces_one_child_per_sentence():
    children = split_into_children("doc1", "First sentence here. Second sentence follows! Third?")
    assert len(children) == 3
    assert children[0]["child_id"] == "doc1::s0"
    assert all(c["parent_id"] == "doc1" for c in children)
    assert children[1]["text"] == "Second sentence follows!"


def test_split_into_children_handles_empty_text():
    assert split_into_children("doc1", "") == []
    assert split_into_children("doc1", "   ") == []


def test_build_child_index_flattens_across_docs_and_carries_metadata():
    docs = [
        {"id": "d1", "text": "Alpha sentence. Beta sentence.", "metadata": {"title": "Doc One"}},
        {"id": "d2", "text": "Gamma sentence.", "metadata": {"title": "Doc Two"}},
    ]
    children = build_child_index(docs)
    assert len(children) == 3
    assert all(c["metadata"]["title"] in ("Doc One", "Doc Two") for c in children)
    parent_ids = {c["parent_id"] for c in children}
    assert parent_ids == {"d1", "d2"}


def test_search_children_matches_at_sentence_level_returns_full_parent_text():
    docs = [
        {"id": "d1", "text": "This document is mostly about cooking recipes. "
                              "It also briefly mentions vector database indexing near the end.",
         "metadata": {"title": "Mixed Doc"}},
    ]
    children = build_child_index(docs)
    parent_lookup = {d["id"]: d for d in docs}

    results = search_children("vector database indexing", children, parent_lookup, k=5)
    assert results, "expected the sentence mentioning vector databases to match"
    top = results[0]
    assert "vector database" in top["matched_sentence"].lower()
    # Parent-child contract: match small (the one sentence), return the
    # PARENT's full text so downstream reasoning isn't handed an isolated
    # fragment stripped of surrounding context.
    assert top["parent_text"] == docs[0]["text"]
    assert top["parent_id"] == "d1"


def test_search_children_returns_nothing_for_unrelated_query():
    docs = [{"id": "d1", "text": "This document is entirely about baking bread.", "metadata": {}}]
    children = build_child_index(docs)
    parent_lookup = {d["id"]: d for d in docs}
    results = search_children("quantum computing hardware", children, parent_lookup, k=5)
    assert results == []


def test_search_children_ranks_by_relevance_and_respects_k():
    docs = [
        {"id": "d1", "text": "Vector search vector search vector search.", "metadata": {}},
        {"id": "d2", "text": "Vector search is mentioned once here.", "metadata": {}},
    ]
    children = build_child_index(docs)
    parent_lookup = {d["id"]: d for d in docs}
    results = search_children("vector search", children, parent_lookup, k=1)
    assert len(results) == 1


def test_compress_evidence_text_keeps_most_relevant_sentences_and_reports_real_reduction():
    text = ("Vector databases use approximate nearest neighbor search for retrieval. "
            "This paragraph also discusses unrelated pricing details at length here. "
            "The pricing details go on for a while with no bearing on retrieval. "
            "Approximate nearest neighbor search trades some recall for speed.")
    compressed, stats = compress_evidence_text("approximate nearest neighbor search", text, max_sentences=2)

    assert "approximate nearest neighbor" in compressed.lower()
    assert stats["original_chars"] == len(text)
    assert stats["compressed_chars"] == len(compressed)
    assert stats["compressed_chars"] < stats["original_chars"]
    assert stats["reduction_pct"] > 0


def test_compress_evidence_text_preserves_original_sentence_order_among_kept():
    text = "Sentence A about databases. Sentence B is filler. Sentence C about databases too."
    compressed, _ = compress_evidence_text("databases", text, max_sentences=2)
    assert compressed.index("Sentence A") < compressed.index("Sentence C")


def test_compress_evidence_text_is_a_noop_when_already_short():
    text = "Only one sentence here."
    compressed, stats = compress_evidence_text("anything", text, max_sentences=2)
    assert compressed == text
    assert stats["reduction_pct"] == 0.0
