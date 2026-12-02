"""ProviderSearchTool (Phase 3, item B): queries every enabled search
provider (app/tools/search_providers.py) concurrently. One provider failing
is recorded in `errors` and doesn't fail the others."""

from __future__ import annotations

import asyncio

from pydantic import BaseModel, Field

from app.tools.base import Tool, ToolSafety
from app.tools.search_providers import (
    HTTP_TIMEOUT_S,
    RETRY_DELAY_S,
    configured_providers,
)


class _Hit(BaseModel):
    title: str
    url: str
    snippet: str
    provider: str


class ProviderSearchTool(Tool):
    name = "provider_search"
    description = ("Searches every enabled pluggable provider (SEARCH_PROVIDERS: searxng, semantic_scholar, "
                   "pubmed, tavily, brave). Providers with a missing key or URL are skipped.")
    safety = ToolSafety.NETWORK
    # Each provider: up to two 10 s attempts plus the retry delay (PubMed makes two calls).
    timeout_s = 2 * (2 * HTTP_TIMEOUT_S + RETRY_DELAY_S) + 1

    class Input(BaseModel):
        query: str
        k: int = Field(default=5, ge=1, le=10)

    class Output(BaseModel):
        hits: list[_Hit]
        providers: list[str]
        skipped: dict[str, str]
        errors: dict[str, str]

    async def _run(self, tool_input: "ProviderSearchTool.Input") -> "ProviderSearchTool.Output":
        providers, skipped = configured_providers()
        outcomes = await asyncio.gather(
            *[asyncio.to_thread(p.search, tool_input.query, tool_input.k) for p in providers],
            return_exceptions=True,
        )
        hits, errors = [], {}
        for provider, outcome in zip(providers, outcomes):
            if isinstance(outcome, BaseException):
                errors[provider.name] = f"{type(outcome).__name__}: {str(outcome)[:200]}"
            else:
                hits.extend(_Hit(**h.to_dict()) for h in outcome)
        return ProviderSearchTool.Output(hits=hits, providers=[p.name for p in providers],
                                         skipped=skipped, errors=errors)
