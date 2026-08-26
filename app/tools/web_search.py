"""WebSearchTool — SYNQ Phase 1. Uses Claude's server-side web_search tool, moved here from WebSearchAgent._execute unchanged."""

from __future__ import annotations

import asyncio
import os

from pydantic import BaseModel

from app.tools.base import Tool, ToolError, ToolErrorCategory, ToolSafety


class _Result(BaseModel):
    title: str
    url: str


class WebSearchTool(Tool):
    name = "web_search"
    description = ("Searches the live web via Claude's server-side web_search tool "
                    "(requires ANTHROPIC_API_KEY; returns an empty result set with a clear "
                    "reason when unconfigured, rather than failing).")
    safety = ToolSafety.NETWORK
    timeout_s = 15.0

    class Input(BaseModel):
        query: str

    class Output(BaseModel):
        results: list[_Result]
        available: bool
        reason: str = ""

    def __init__(self):
        import anthropic
        api_key = os.environ.get("ANTHROPIC_API_KEY")
        self._client = anthropic.Anthropic(api_key=api_key) if api_key else None
        self._model = os.environ.get("CLAUDE_MODEL", "claude-sonnet-5")

    def _search_sync(self, query: str) -> list[dict]:
        resp = self._client.messages.create(
            model=self._model,
            max_tokens=1024,
            tools=[{"type": "web_search_20250305", "name": "web_search"}],
            messages=[{"role": "user", "content":
                       f"Search the web for: {query}. List the most relevant results."}],
        )
        results: list[dict] = []
        for block in resp.content:
            if getattr(block, "type", None) != "web_search_tool_result":
                continue
            for item in getattr(block, "content", None) or []:
                title, url = getattr(item, "title", None), getattr(item, "url", None)
                if title and url:
                    results.append({"title": title, "url": url})
        return results

    async def _run(self, tool_input: "WebSearchTool.Input") -> "WebSearchTool.Output":
        if self._client is None:
            return WebSearchTool.Output(results=[], available=False,
                                         reason="No ANTHROPIC_API_KEY configured; web search unavailable.")
        try:
            results = await asyncio.to_thread(self._search_sync, tool_input.query)
        except Exception as e:
            raise ToolError(ToolErrorCategory.EXECUTION_ERROR, f"web search call failed: {e}") from e
        return WebSearchTool.Output(results=[_Result(**r) for r in results], available=True)
