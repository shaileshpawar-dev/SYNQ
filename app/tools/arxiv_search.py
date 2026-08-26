"""ArxivSearchTool — SYNQ Phase 1. Real export.arxiv.org Atom-feed call + XML parsing, moved here from ArxivAgent._execute unchanged."""

from __future__ import annotations

import asyncio
import xml.etree.ElementTree as ET

import requests
from pydantic import BaseModel, Field

from app.tools.base import Tool, ToolError, ToolErrorCategory, ToolSafety

_NS = {"atom": "http://www.w3.org/2005/Atom"}


class _Paper(BaseModel):
    title: str
    summary: str
    url: str


class ArxivSearchTool(Tool):
    name = "arxiv_search"
    description = "Searches live arXiv (export.arxiv.org Atom API) for recent papers matching a query."
    safety = ToolSafety.NETWORK
    timeout_s = 10.0

    class Input(BaseModel):
        query: str
        max_results: int = Field(default=4, ge=1, le=20)

    class Output(BaseModel):
        papers: list[_Paper]

    def _search_sync(self, query: str, max_results: int) -> list[dict]:
        url = "https://export.arxiv.org/api/query"
        params = {"search_query": f"all:{query}", "start": 0, "max_results": max_results,
                  "sortBy": "relevance", "sortOrder": "descending"}
        resp = requests.get(url, params=params, timeout=self.timeout_s - 1)
        if resp.status_code != 200:
            return []
        root = ET.fromstring(resp.text)
        papers = []
        for entry in root.findall("atom:entry", _NS):
            title_el = entry.find("atom:title", _NS)
            summary_el = entry.find("atom:summary", _NS)
            link_el = entry.find("atom:id", _NS)
            papers.append({
                "title": (title_el.text or "").strip().replace("\n", " "),
                "summary": (summary_el.text or "").strip().replace("\n", " ")[:300],
                "url": (link_el.text or "").strip() if link_el is not None else "",
            })
        return papers

    async def _run(self, tool_input: "ArxivSearchTool.Input") -> "ArxivSearchTool.Output":
        try:
            papers = await asyncio.to_thread(self._search_sync, tool_input.query, tool_input.max_results)
        except Exception as e:
            raise ToolError(ToolErrorCategory.EXECUTION_ERROR, f"arXiv API call failed: {e}") from e
        return ArxivSearchTool.Output(papers=[_Paper(**p) for p in papers])
