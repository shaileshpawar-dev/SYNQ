"""
Specialist agents. Each implements run(subtask, query_context, registry, run_id)
-> AgentResult and is invoked concurrently via asyncio.gather from the
LangGraph node in core/graph.py (real concurrency, not simulated).

SYNQ Phase 1: agents no longer embed tool logic (HTTP calls, XML
parsing, hybrid-search calls) directly — every agent calls
`registry.execute(tool_name, ...)` (app/tools/registry.py) and shapes
the tool's structured output into Evidence. The actual retrieval/search/
compute implementations live in app/tools/*.py now; this file is only
"which tool(s) does this agent use, and how does it turn the result
into Evidence with a claim + confidence" — the agent-specific judgment,
not the tool mechanics.
"""

from __future__ import annotations

import time

from app.core.models import AgentResult, Evidence, SubTask
from app.tools.base import ToolError
from app.tools.registry import ToolRegistry


class BaseAgent:
    name: str = "base"

    async def run(self, subtask: SubTask, query_context: str, registry: ToolRegistry, run_id: str) -> AgentResult:
        start = time.time()
        try:
            evidence, notes = await self._execute(subtask, query_context, registry, run_id)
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

    async def _execute(self, subtask: SubTask, query_context: str, registry: ToolRegistry, run_id: str):
        raise NotImplementedError


class ResearchAgent(BaseAgent):
    """Paper-style summaries via the vector_search tool (hybrid + reranked + multi-hop),
    filtered to paper_summary — still a local curated corpus, not live arXiv (that's
    ArxivAgent), labeled honestly via each Evidence's `source`."""
    name = "research_agent"

    async def _execute(self, subtask: SubTask, query_context: str, registry: ToolRegistry, run_id: str):
        out = await registry.execute("vector_search", {"query": query_context, "k": 8, "max_hops": 2,
                                                          "source_types": ["paper_summary"]},
                                      run_id=run_id, task_id=subtask.id, agent=self.name)
        hits = out["hits"]
        evidence = [
            Evidence(
                claim=h["text"].split(". ")[0] + ".",
                source="curated_paper_corpus",
                source_detail=h["title"],
                confidence=round(min(0.6 + h["score"], 0.95), 2),
                agent=self.name,
            )
            for h in hits
        ]
        notes = (f"Matched {len(evidence)} paper-style summaries via vector_search "
                 f"(hybrid+reranked+multi-hop, {len(out['hop_queries'])} hop(s), local corpus).")
        return evidence, notes


class KnowledgeAgent(BaseAgent):
    """Internal-doc + benchmark retrieval via the documentation_search tool."""
    name = "knowledge_agent"

    async def _execute(self, subtask: SubTask, query_context: str, registry: ToolRegistry, run_id: str):
        out = await registry.execute("documentation_search", {"query": query_context, "k": 8},
                                      run_id=run_id, task_id=subtask.id, agent=self.name)
        hits = out["hits"]
        evidence = [
            Evidence(
                claim=h["text"].split(". ")[0] + ".",
                source=h["source_type"],
                source_detail=h["title"],
                confidence=round(min(0.65 + h["score"], 0.9), 2),
                agent=self.name,
            )
            for h in hits
        ]
        notes = f"Retrieved {len(evidence)} internal-doc/benchmark items via documentation_search."
        return evidence, notes


class GitHubAgent(BaseAgent):
    """Real GitHub search via the github_search tool."""
    name = "github_agent"

    async def _execute(self, subtask: SubTask, query_context: str, registry: ToolRegistry, run_id: str):
        query = " ".join(query_context.split()[:6]) or "AI agent"
        try:
            out = await registry.execute("github_search", {"query": query, "per_page": 4},
                                          run_id=run_id, task_id=subtask.id, agent=self.name)
        except ToolError as e:
            return [], f"GitHub search tool failed ({e.category.value}: {e.message}); continuing with other sources."

        repos = out["repos"]
        evidence = [
            Evidence(
                # GitHub repo descriptions are untrusted external content
                # with no length guarantee — capped so one pathological
                # description (seen live: a real public repo with a
                # ~55,000-character description) can't dominate a
                # reasoning context budget on its own.
                claim=f"Open-source implementation exists: {r['full_name']} "
                      f"({r['stars']} stars) — {(r['description'] or 'no description')[:300]}",
                source="github_api",
                source_detail=r["url"],
                confidence=0.8 if r["stars"] > 500 else 0.6,
                agent=self.name,
            )
            for r in repos
        ]
        notes = (f"Live GitHub search returned {len(repos)} repositories for query '{query}'."
                 if repos else "GitHub API returned no results or was rate-limited; continuing with other sources.")
        return evidence, notes


class GraphRAGAgent(BaseAgent):
    """Multi-hop graph traversal via the graph_search tool — genuinely different signal
    from ResearchAgent/KnowledgeAgent, surfacing evidence connected by shared theme
    even without shared vocabulary."""
    name = "graphrag_agent"

    async def _execute(self, subtask: SubTask, query_context: str, registry: ToolRegistry, run_id: str):
        out = await registry.execute("graph_search", {"query": query_context, "depth": 2, "limit": 5},
                                      run_id=run_id, task_id=subtask.id, agent=self.name)
        related = out["related"]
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
    """Real arXiv search via the arxiv_search tool."""
    name = "arxiv_agent"

    async def _execute(self, subtask: SubTask, query_context: str, registry: ToolRegistry, run_id: str):
        query = " ".join(query_context.split()[:8]) or "AI agents"
        try:
            out = await registry.execute("arxiv_search", {"query": query, "max_results": 4},
                                          run_id=run_id, task_id=subtask.id, agent=self.name)
        except ToolError as e:
            return [], f"arXiv search tool failed ({e.category.value}: {e.message}); continuing with other sources."

        papers = out["papers"]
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
        notes = (f"Live arXiv search returned {len(papers)} papers for query '{query}'."
                 if papers else "arXiv API returned no results or was unreachable; continuing with other sources.")
        return evidence, notes


class WebSearchAgent(BaseAgent):
    """Real web search via the web_search tool (Claude's server-side web_search)."""
    name = "websearch_agent"

    async def _execute(self, subtask: SubTask, query_context: str, registry: ToolRegistry, run_id: str):
        try:
            out = await registry.execute("web_search", {"query": query_context},
                                          run_id=run_id, task_id=subtask.id, agent=self.name)
        except ToolError as e:
            return [], f"Web search tool failed ({e.category.value}: {e.message}); continuing with other sources."

        if not out["available"]:
            return [], out["reason"]

        results = out["results"]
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
        return evidence, f"Live web search returned {len(evidence)} result(s)."


class BenchmarkMathAgent(BaseAgent):
    """Computes benchmark latency estimates via the real calculator tool. The specific
    expressions here are still illustrative (an internal engineering-note midpoint
    calculation, same content as the original prototype) — Phase 1's scope is a
    genuinely general-purpose CalculatorTool reachable via the registry, not a
    query-parsing math agent; that's a reasonable follow-up, not required for the
    tool-architecture goal this phase targets."""
    name = "math_agent"

    async def _execute(self, subtask: SubTask, query_context: str, registry: ToolRegistry, run_id: str):
        vector_out = await registry.execute("calculator", {"expression": "(20 + 80) / 2"},
                                             run_id=run_id, task_id=subtask.id, agent=self.name)
        reflection_out = await registry.execute("calculator", {"expression": "(1000 + 3000) / 2"},
                                                  run_id=run_id, task_id=subtask.id, agent=self.name)
        evidence = [
            Evidence(
                claim=f"Computed midpoint latency estimate: vector retrieval "
                      f"≈{vector_out['value']:.0f}ms, reflection/summarization "
                      f"pass ≈{reflection_out['value']:.0f}ms per cycle.",
                source="computed",
                source_detail="math_agent via calculator tool, midpoint-of-range over internal benchmark note",
                confidence=0.75,
                agent=self.name,
            )
        ]
        return evidence, "Computed midpoint latency figures from benchmark ranges via the calculator tool."
