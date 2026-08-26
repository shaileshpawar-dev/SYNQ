"""
MemorySearchTool — SYNQ Phase 1.

Wraps MemoryStore.similar_past_queries()/get_semantic_profile() as an
agent-callable tool. Previously this was reachable only from node_plan
in graph.py (the planner), not from any agent — this exposes the same
real episodic/semantic recall as a first-class tool per the target
architecture's tool list.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.tools.base import Tool, ToolSafety


class _Episode(BaseModel):
    run_id: str
    query: str
    primary_intent: str
    confidence: float
    created_at: str


class MemorySearchTool(Tool):
    name = "memory_search"
    description = "Recalls past research episodes and consolidated semantic facts for a user."
    safety = ToolSafety.SAFE
    timeout_s = 3.0

    class Input(BaseModel):
        user_id: str
        primary_intent: str = Field(..., description="Intent type to match past episodes against.")
        limit: int = Field(default=3, ge=1, le=20)

    class Output(BaseModel):
        episodes: list[_Episode]
        semantic_profile: dict[str, str]

    def __init__(self, memory_store):
        self.memory_store = memory_store

    async def _run(self, tool_input: "MemorySearchTool.Input") -> "MemorySearchTool.Output":
        episodes = self.memory_store.similar_past_queries(
            tool_input.user_id, tool_input.primary_intent, limit=tool_input.limit)
        profile = self.memory_store.get_semantic_profile(tool_input.user_id)
        return MemorySearchTool.Output(
            episodes=[_Episode(run_id=e["run_id"], query=e["query"], primary_intent=e["primary_intent"],
                                confidence=e["confidence"], created_at=str(e["created_at"])) for e in episodes],
            semantic_profile=profile,
        )
