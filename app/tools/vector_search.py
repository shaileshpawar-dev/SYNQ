"""
VectorSearchTool / DocumentationSearchTool — SYNQ Phase 1.

Wrap the existing (already real) hybrid+multi-hop retrieval pipeline
(app/core/hybrid_search.py, multihop.py, reranker.py) as tools, so
agents call `registry.execute("vector_search", ...)` instead of
importing HybridRetriever/multi_hop_search directly — the retrieval
logic itself is unchanged, only how agents reach it.

vector_search covers the whole corpus; documentation_search is the
same underlying retriever restricted to internal_doc/benchmark source
types — a real, purpose-differentiated tool (matches what KnowledgeAgent
filtered for before this refactor), not a relabeled duplicate.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.core.hybrid_search import HybridRetriever
from app.core.multihop import multi_hop_search
from app.core.reranker import rerank
from app.tools.base import Tool, ToolSafety


class _Hit(BaseModel):
    id: str
    title: str
    source_type: str
    text: str
    score: float


class VectorSearchTool(Tool):
    name = "vector_search"
    description = "Hybrid (BM25 + vector) search with reranking and multi-hop expansion over the local research corpus."
    safety = ToolSafety.SAFE
    timeout_s = 5.0

    class Input(BaseModel):
        query: str
        k: int = Field(default=8, ge=1, le=50)
        max_hops: int = Field(default=2, ge=1, le=3)
        source_types: list[str] | None = Field(default=None, description="Restrict to these source_type values, if given.")

    class Output(BaseModel):
        hits: list[_Hit]
        hop_queries: list[str]

    def __init__(self, retriever: HybridRetriever):
        self.retriever = retriever

    async def _run(self, tool_input: "VectorSearchTool.Input") -> "VectorSearchTool.Output":
        hits, hop_queries = multi_hop_search(self.retriever, tool_input.query,
                                              k=tool_input.k, max_hops=tool_input.max_hops)
        if tool_input.source_types:
            hits = [h for h in hits if h.hit.metadata.get("source_type") in tool_input.source_types]
        return VectorSearchTool.Output(
            hits=[_Hit(id=h.hit.id, title=h.hit.metadata.get("title", h.hit.id),
                       source_type=h.hit.metadata.get("source_type", "unknown"),
                       text=h.hit.text, score=h.final_score) for h in hits],
            hop_queries=hop_queries,
        )


class DocumentationSearchTool(Tool):
    name = "documentation_search"
    description = "Hybrid search restricted to internal documentation and benchmark-note source types (not papers)."
    safety = ToolSafety.SAFE
    timeout_s = 5.0

    class Input(BaseModel):
        query: str
        k: int = Field(default=8, ge=1, le=50)

    class Output(BaseModel):
        hits: list[_Hit]

    def __init__(self, retriever: HybridRetriever):
        self.retriever = retriever

    async def _run(self, tool_input: "DocumentationSearchTool.Input") -> "DocumentationSearchTool.Output":
        hits = self.retriever.search(tool_input.query, k=tool_input.k)
        reranked = rerank(tool_input.query, hits)
        reranked = [r for r in reranked if r.hit.metadata.get("source_type") in ("internal_doc", "benchmark")]
        return DocumentationSearchTool.Output(
            hits=[_Hit(id=r.hit.id, title=r.hit.metadata.get("title", r.hit.id),
                       source_type=r.hit.metadata.get("source_type", "unknown"),
                       text=r.hit.text, score=r.final_score) for r in reranked],
        )
