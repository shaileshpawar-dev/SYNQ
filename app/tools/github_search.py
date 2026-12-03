"""GitHubSearchTool — SYNQ Phase 1. Real unauthenticated GitHub REST API call, moved here from GitHubAgent._execute unchanged."""

from __future__ import annotations

import asyncio
import os

import requests
from pydantic import BaseModel, Field

from app.tools.base import Tool, ToolError, ToolErrorCategory, ToolSafety


class _Repo(BaseModel):
    full_name: str
    url: str
    stars: int
    description: str


class GitHubSearchTool(Tool):
    name = "github_search"
    description = ("Searches GitHub repositories via the live api.github.com REST API. Authenticated with "
                   "GITHUB_TOKEN when set (higher rate limit), otherwise unauthenticated and rate-limited.")
    safety = ToolSafety.NETWORK
    timeout_s = 10.0

    class Input(BaseModel):
        query: str
        per_page: int = Field(default=4, ge=1, le=20)

    class Output(BaseModel):
        repos: list[_Repo]

    def _search_sync(self, query: str, per_page: int) -> list[dict]:
        url = "https://api.github.com/search/repositories"
        params = {"q": query, "sort": "stars", "order": "desc", "per_page": per_page}
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "synq-research-engine"}
        token = os.environ.get("GITHUB_TOKEN", "").strip()
        if token:  # Phase 3 (B): authenticated search, higher rate limit
            headers["Authorization"] = f"Bearer {token}"
        resp = requests.get(url, params=params, headers=headers, timeout=self.timeout_s - 1)
        if resp.status_code != 200:
            return []
        return resp.json().get("items", [])

    async def _run(self, tool_input: "GitHubSearchTool.Input") -> "GitHubSearchTool.Output":
        try:
            items = await asyncio.to_thread(self._search_sync, tool_input.query, tool_input.per_page)
        except Exception as e:
            # A real network/API failure is a genuine tool failure — recorded
            # as such in the trace (ToolCallRecord.success=False), not
            # silently reported as "0 results found". GitHubAgent (the only
            # caller) catches this and degrades the research run gracefully;
            # the distinction between "no results" and "tool failed" stays
            # visible in observability.
            raise ToolError(ToolErrorCategory.EXECUTION_ERROR, f"GitHub API call failed: {e}") from e
        return GitHubSearchTool.Output(repos=[
            _Repo(full_name=i["full_name"], url=i.get("html_url", ""),
                  stars=i.get("stargazers_count", 0), description=i.get("description") or "")
            for i in items
        ])
