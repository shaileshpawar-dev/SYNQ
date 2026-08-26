"""
Specialist agents. Each implements run(subtask, query_context) -> AgentResult
and is invoked concurrently via asyncio.gather from the LangGraph node in
core/graph.py (real concurrency, not simulated).

Ported from the original prototype's agents.py onto the new VectorStore
adapter so retrieval swaps to pgvector in Phase 4 without touching this file.
"""

from __future__ import annotations

import asyncio
import os
import time

import requests

from app.adapters.graph_store import GraphStore
from app.core.hybrid_search import HybridRetriever
from app.core.models import AgentResult, Evidence, SubTask
from app.core.multihop import multi_hop_search


class BaseAgent:
    name: str = "base"

    async def run(self, subtask: SubTask, query_context: str) -> AgentResult:
        start = time.time()
        try:
            evidence, notes = await self._execute(subtask, query_context)
            return AgentResult(
                agent_name=self.name,
                task_id=subtask.id,
                success=True,
                evidence=evidence,
                raw_notes=notes,
                latency_ms=int((time.time() - start) * 1000),
            )
        except Exception as e:  # defensive — one agent failing shouldn't sink the run
            return AgentResult(
                agent_name=self.name,
                task_id=subtask.id,
                success=False,
                error=str(e),
                latency_ms=int((time.time() - start) * 1000),
            )

    async def _execute(self, subtask: SubTask, query_context: str):
        raise NotImplementedError


class ResearchAgent(BaseAgent):
    """
    Paper-style summaries. Now retrieved via hybrid search (BM25 + vector,
    RRF-fused) -> reranked -> multi-hop expanded, instead of plain vector
    cosine (Phase 2 upgrade). Still a local curated corpus, not live
    arXiv (Phase 3+ scope), labeled honestly via `source`.
    """
    name = "research_agent"

    def __init__(self, retriever: HybridRetriever):
        self.retriever = retriever

    async def _execute(self, subtask: SubTask, query_context: str):
        await asyncio.sleep(0.05)
        hits, hop_queries = multi_hop_search(self.retriever, query_context, k=8, max_hops=2)
        hits = [h for h in hits if h.hit.metadata.get("source_type") == "paper_summary"]
        evidence = [
            Evidence(
                claim=h.hit.text.split(". ")[0] + ".",
                source="curated_paper_corpus",
                source_detail=h.hit.metadata.get("title", h.hit.id),
                confidence=round(min(0.6 + h.final_score, 0.95), 2),
                agent=self.name,
            )
            for h in hits
        ]
        notes = (f"Matched {len(evidence)} paper-style summaries via hybrid+reranked+multi-hop "
                 f"search across {len(hop_queries)} hop(s) (local corpus, no live arXiv access yet).")
        return evidence, notes


class KnowledgeAgent(BaseAgent):
    """Internal-doc + benchmark retrieval, same hybrid+rerank pipeline as ResearchAgent."""
    name = "knowledge_agent"

    def __init__(self, retriever: HybridRetriever):
        self.retriever = retriever

    async def _execute(self, subtask: SubTask, query_context: str):
        await asyncio.sleep(0.03)
        hits = self.retriever.search(query_context, k=8)
        from app.core.reranker import rerank
        reranked = rerank(query_context, hits)
        reranked = [r for r in reranked if r.hit.metadata.get("source_type") in ("internal_doc", "benchmark")]
        evidence = [
            Evidence(
                claim=r.hit.text.split(". ")[0] + ".",
                source=r.hit.metadata.get("source_type", "unknown"),
                source_detail=r.hit.metadata.get("title", r.hit.id),
                confidence=round(min(0.65 + r.final_score, 0.9), 2),
                agent=self.name,
            )
            for r in reranked
        ]
        notes = f"Retrieved {len(evidence)} internal-doc/benchmark items via hybrid search + rerank."
        return evidence, notes


class GitHubAgent(BaseAgent):
    """Genuine unauthenticated GitHub REST API call."""
    name = "github_agent"

    def _search_sync(self, query: str) -> list[dict]:
        url = "https://api.github.com/search/repositories"
        params = {"q": query, "sort": "stars", "order": "desc", "per_page": 4}
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "ai-research-workspace"}
        resp = requests.get(url, params=params, headers=headers, timeout=10)
        if resp.status_code != 200:
            return []
        return resp.json().get("items", [])

    async def _execute(self, subtask: SubTask, query_context: str):
        query = " ".join(query_context.split()[:6]) or "AI agent"
        try:
            items = await asyncio.to_thread(self._search_sync, query)
        except Exception:
            items = []

        evidence = [
            Evidence(
                claim=f"Open-source implementation exists: {item['full_name']} "
                      f"({item.get('stargazers_count', 0)} stars) — "
                      f"{item.get('description') or 'no description'}",
                source="github_api",
                source_detail=item.get("html_url", ""),
                confidence=0.8 if item.get("stargazers_count", 0) > 500 else 0.6,
                agent=self.name,
            )
            for item in items
        ]
        notes = (
            f"Live GitHub search returned {len(items)} repositories for query '{query}'."
            if items else
            "GitHub API returned no results or was rate-limited; continuing with other sources."
        )
        return evidence, notes


class GraphRAGAgent(BaseAgent):
    """
    Multi-hop graph traversal over the corpus's entity graph (Phase 2).
    Surfaces architectures connected to the query through a shared
    keyword/theme node, even when they don't share enough vocabulary
    for BM25/TF-IDF to link them directly — genuinely different signal
    from ResearchAgent/KnowledgeAgent, not a re-labeled duplicate.
    """
    name = "graphrag_agent"

    def __init__(self, graph: GraphStore):
        self.graph = graph

    async def _execute(self, subtask: SubTask, query_context: str):
        await asyncio.sleep(0.02)
        related = self.graph.related(query_context, depth=2, limit=5)
        evidence = [
            Evidence(
                claim=f"Graph traversal connects this query to '{r['title']}' via "
                      f"shared theme '{r['via_keyword']}' ({r['hop_count']}-hop path).",
                source="graph_traversal",
                source_detail=r["title"],
                confidence=round(max(0.9 - 0.15 * r["hop_count"], 0.4), 2),
                agent=self.name,
            )
            for r in related
        ]
        notes = f"Graph traversal found {len(evidence)} connected architecture(s) within 2 hops."
        return evidence, notes


class ArxivAgent(BaseAgent):
    """
    Real arXiv API integration (Phase 3) — export.arxiv.org's Atom feed,
    genuinely parsed with xml.etree. **Not execution-verified in this
    build sandbox**: export.arxiv.org isn't in the sandbox's allowed
    egress list (confirmed: x-deny-reason: host_not_allowed), same
    honesty pattern as the Neo4j adapter. It has a real HTTP call and
    real XML parsing, and degrades gracefully (empty evidence, no
    exception) exactly like GitHubAgent does on failure — verify it
    against the live API once this runs outside the sandbox.
    """
    name = "arxiv_agent"

    def _search_sync(self, query: str) -> list[dict]:
        import xml.etree.ElementTree as ET

        url = "https://export.arxiv.org/api/query"
        params = {"search_query": f"all:{query}", "start": 0, "max_results": 4,
                  "sortBy": "relevance", "sortOrder": "descending"}
        resp = requests.get(url, params=params, timeout=10)
        if resp.status_code != 200:
            return []

        ns = {"atom": "http://www.w3.org/2005/Atom"}
        root = ET.fromstring(resp.text)
        papers = []
        for entry in root.findall("atom:entry", ns):
            title_el = entry.find("atom:title", ns)
            summary_el = entry.find("atom:summary", ns)
            link_el = entry.find("atom:id", ns)
            papers.append({
                "title": (title_el.text or "").strip().replace("\n", " "),
                "summary": (summary_el.text or "").strip().replace("\n", " ")[:300],
                "url": (link_el.text or "").strip() if link_el is not None else "",
            })
        return papers

    async def _execute(self, subtask: SubTask, query_context: str):
        query = " ".join(query_context.split()[:8]) or "AI agents"
        try:
            papers = await asyncio.to_thread(self._search_sync, query)
        except Exception:
            papers = []

        evidence = [
            Evidence(
                claim=f"arXiv paper: {p['title']} — {p['summary']}",
                source="arxiv_api",
                source_detail=p["url"],
                confidence=0.7,
                agent=self.name,
            )
            for p in papers
        ]
        notes = (
            f"Live arXiv search returned {len(papers)} papers for query '{query}'."
            if papers else
            "arXiv API returned no results or was unreachable; continuing with other sources."
        )
        return evidence, notes


class WebSearchAgent(BaseAgent):
    """
    Real web search (Phase 5) — uses Claude's server-side `web_search`
    tool (type `web_search_20250305`, per the request shape documented
    in Anthropic's API for building AI-powered tools) rather than a
    separate search-API key. The search itself runs on Anthropic's
    infrastructure, so it only needs ANTHROPIC_API_KEY, not a Tavily/
    Bing/SerpAPI key — genuinely reachable from any environment that can
    reach api.anthropic.com, including this build sandbox in principle.

    **Not execution-verified here**: no ANTHROPIC_API_KEY is configured
    in this build sandbox, so the call was never actually made — only
    the request shape and a defensive parse of the documented response
    block types (`server_tool_use` / `web_search_tool_result`) are
    tested, with a mocked client (tests/test_phase5.py). Re-verify the
    exact response schema against current Anthropic API docs once run
    with a real key — server tool response shapes can change.
    """
    name = "websearch_agent"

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
            btype = getattr(block, "type", None)
            if btype != "web_search_tool_result":
                continue
            items = getattr(block, "content", None) or []
            for item in items:
                title = getattr(item, "title", None)
                url = getattr(item, "url", None)
                if title and url:
                    results.append({"title": title, "url": url})
        return results

    async def _execute(self, subtask: SubTask, query_context: str):
        if self._client is None:
            return [], ("No ANTHROPIC_API_KEY configured; web search unavailable "
                        "(uses Claude's server-side web_search tool, not a separate search-API key).")
        try:
            results = await asyncio.to_thread(self._search_sync, query_context)
        except Exception as e:
            return [], f"Web search call failed ({e}); continuing with other sources."

        evidence = [
            Evidence(
                claim=f"Web search result: {r['title']}",
                source="web_search_api",
                source_detail=r["url"],
                confidence=0.6,
                agent=self.name,
            )
            for r in results
        ]
        notes = f"Live web search returned {len(evidence)} result(s)."
        return evidence, notes


class BenchmarkMathAgent(BaseAgent):
    """Real arithmetic over benchmark ranges — no LLM guessing at numbers."""
    name = "math_agent"

    async def _execute(self, subtask: SubTask, query_context: str):
        await asyncio.sleep(0.02)
        ranges_ms = {"vector_retrieval": (20, 80), "reflection_pass": (1000, 3000)}
        avg = {k: sum(v) / 2 for k, v in ranges_ms.items()}
        evidence = [
            Evidence(
                claim=f"Computed midpoint latency estimate: vector retrieval "
                      f"\u2248{avg['vector_retrieval']:.0f}ms, reflection/summarization "
                      f"pass \u2248{avg['reflection_pass']:.0f}ms per cycle.",
                source="computed",
                source_detail="math_agent midpoint-of-range calculation over internal benchmark note",
                confidence=0.75,
                agent=self.name,
            )
        ]
        return evidence, "Computed midpoint latency figures from benchmark ranges."
