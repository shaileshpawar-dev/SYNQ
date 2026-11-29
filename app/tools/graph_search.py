"""GraphSearchTool — SYNQ Phase 1. Wraps GraphStore.related() (real NetworkX/Neo4j multi-hop traversal, unchanged) as a tool."""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.adapters.graph_store import GraphStore
from app.tools.base import Tool, ToolSafety


class _Related(BaseModel):
    title: str
    summary: str = ""  # the linked document's own first sentence (#24)
    via_keyword: str
    hop_count: int


class GraphSearchTool(Tool):
    name = "graph_search"
    description = "Multi-hop traversal of the corpus knowledge graph, surfacing documents connected via shared themes/keywords."
    safety = ToolSafety.SAFE
    timeout_s = 5.0

    class Input(BaseModel):
        query: str
        depth: int = Field(default=2, ge=1, le=4)
        limit: int = Field(default=5, ge=1, le=50)

    class Output(BaseModel):
        related: list[_Related]

    def __init__(self, graph: GraphStore):
        self.graph = graph

    async def _run(self, tool_input: "GraphSearchTool.Input") -> "GraphSearchTool.Output":
        related = self.graph.related(tool_input.query, depth=tool_input.depth, limit=tool_input.limit)
        return GraphSearchTool.Output(
            related=[_Related(title=r["title"], summary=r.get("summary") or "", via_keyword=r["via_keyword"],
                              hop_count=r["hop_count"]) for r in related]
        )
