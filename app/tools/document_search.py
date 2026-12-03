"""DocumentSearchTool (Phase 3, item C): parent-child search over the
uploaded documents of ONE user. The user is fixed when the registry is
built for a run, so an agent can't widen the search to other users."""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.tools.base import Tool, ToolSafety


class _DocHit(BaseModel):
    doc_id: str
    filename: str
    chunk_index: int
    matched_sentence: str
    excerpt: str
    score: float


class DocumentSearchTool(Tool):
    name = "document_search"
    description = "Searches the caller's own uploaded documents (parent-child retrieval; the admin sees all)."
    safety = ToolSafety.SAFE
    timeout_s = 10.0

    class Input(BaseModel):
        query: str
        k: int = Field(default=5, ge=1, le=20)

    class Output(BaseModel):
        hits: list[_DocHit]

    def __init__(self, user_id: str, document_store=None):
        self.user_id = user_id
        self._store = document_store

    async def _run(self, tool_input: "DocumentSearchTool.Input") -> "DocumentSearchTool.Output":
        if self._store is None:
            from app.adapters.document_store import get_document_store
            self._store = get_document_store()
        hits = self._store.search(self.user_id, tool_input.query, k=tool_input.k)
        return DocumentSearchTool.Output(hits=[_DocHit(**h) for h in hits])
