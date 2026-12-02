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

import re
import time

from app.adapters.graph_store import first_sentence
from app.core.models import AgentResult, Evidence, SubTask
from app.tools.base import ToolError
from app.tools.registry import ToolRegistry
from app.tools.search_providers import configured_providers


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
                claim=first_sentence(h["text"]),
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
                claim=first_sentence(h["text"]),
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
        # #24: the evidence is the linked document's own content (its first
        # sentence); the traversal path is provenance, kept in source_detail.
        # Meta-text like "traversal connects this query to X" is not evidence.
        evidence = [
            Evidence(
                claim=r["summary"],
                source="graph_traversal",
                source_detail=(f"{r['title']} (graph path via '{r['via_keyword']}', "
                               f"{r['hop_count']} hop{'s' if r['hop_count'] != 1 else ''})"),
                confidence=round(max(0.9 - 0.15 * r["hop_count"], 0.4), 2),
                agent=self.name,
            )
            for r in related if r.get("summary")
        ]
        notes = f"Graph traversal found {len(evidence)} connected document(s) within 2 hops."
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


class DocumentAgent(BaseAgent):
    """Phase 3 (C): searches the run owner's uploaded documents via the
    document_search tool. Planned only when that user has documents."""
    name = "document_agent"

    async def _execute(self, subtask: SubTask, query_context: str, registry: ToolRegistry, run_id: str):
        out = await registry.execute("document_search", {"query": query_context, "k": 5},
                                      run_id=run_id, task_id=subtask.id, agent=self.name)
        evidence = [
            Evidence(
                claim=h["excerpt"] or h["matched_sentence"],
                source="user_document",
                source_detail=f"{h['filename']} (part {h['chunk_index'] + 1})",
                confidence=round(min(0.6 + h["score"], 0.9), 2),
                agent=self.name,
                document_id=h["doc_id"],
            )
            for h in out["hits"]
        ]
        return evidence, f"Found {len(evidence)} passage(s) in your uploaded documents."


class WebSearchAgent(BaseAgent):
    """Real web search via the web_search tool (Claude's server-side
    web_search, when ANTHROPIC_API_KEY is set) plus every enabled pluggable
    provider (provider_search, Phase 3 item B). Provider results keep the
    provider's name as their evidence `source`."""
    name = "websearch_agent"

    async def _execute(self, subtask: SubTask, query_context: str, registry: ToolRegistry, run_id: str):
        evidence: list[Evidence] = []
        notes: list[str] = []
        try:
            out = await registry.execute("web_search", {"query": query_context},
                                          run_id=run_id, task_id=subtask.id, agent=self.name)
            if out["available"]:
                evidence += [
                    Evidence(claim=f"Web search result: {r['title']}", source="web_search_api",
                             source_detail=r["url"], confidence=0.6, agent=self.name)
                    for r in out["results"]
                ]
                notes.append(f"Live web search returned {len(out['results'])} result(s).")
            else:
                notes.append(out["reason"])
        except ToolError as e:
            notes.append(f"Web search tool failed ({e.category.value}: {e.message}); continuing with other sources.")

        if configured_providers()[0]:  # no tool call (and no trace entry) when none is enabled
            try:
                out = await registry.execute("provider_search", {"query": query_context, "k": 5},
                                              run_id=run_id, task_id=subtask.id, agent=self.name)
                evidence += [
                    Evidence(claim=f"{h['title']}: {h['snippet']}" if h["snippet"] else h["title"],
                             source=h["provider"], source_detail=h["url"], confidence=0.6, agent=self.name)
                    for h in out["hits"]
                ]
                notes.append(f"Search providers {', '.join(out['providers'])} returned {len(out['hits'])} result(s)"
                             + (f"; failed: {', '.join(sorted(out['errors']))}" if out["errors"] else "") + ".")
            except ToolError as e:
                notes.append(f"Search providers failed ({e.category.value}: {e.message}).")
        return evidence, " ".join(notes)


_NUM = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"
# Only measurable quantities: a range counts only when it carries one of
# these units, so versions ("3.11 and 3.12"), model names ("GPT-4 and 5")
# and year spans ("2023-2024") never become "computed" evidence (#23).
_UNITS = ("ms", "milliseconds", "millisecond", "s", "sec", "secs", "seconds", "second", "minutes", "minute",
          "min", "hours", "hour", "h", "days", "day", "%", "percent", "gb", "mb", "kb", "tb", "gib", "mib",
          "qps", "rps", "tps", "ops", "requests", "tokens", "users", "nodes", "usd", "dollars")
_UNIT_RE = "|".join(sorted((re.escape(u) for u in _UNITS), key=len, reverse=True))
_RANGE_RE = re.compile(
    rf"(?<![\w.])(?:between\s+)?(?P<a>{_NUM})\s*(?:{_UNIT_RE})?\s*(?:-|–|—|\bto\b|\band\b)\s*"
    rf"(?P<b>{_NUM})\s*(?P<unit>{_UNIT_RE})(?![\w])",
    re.IGNORECASE,
)


def extract_numeric_ranges(text: str) -> list[tuple[float, float, str]]:
    """Numeric ranges with a unit, such as '20-80 ms', '20–80ms', '1,000 to
    3,000 ms' or 'between 5 and 10 seconds', as (low, high, unit)."""
    ranges = []
    for m in _RANGE_RE.finditer(text or ""):
        a = float(m.group("a").replace(",", ""))
        b = float(m.group("b").replace(",", ""))
        if a == b:
            continue
        ranges.append((min(a, b), max(a, b), m.group("unit").strip()))
    return ranges


def _fmt(x: float) -> str:
    return f"{x:,.0f}" if x == int(x) else f"{x:,.2f}"


class BenchmarkMathAgent(BaseAgent):
    """Computes midpoints of numeric ranges that appear in the question, via
    the real calculator tool (review item #23). It works from the query alone
    (agents run concurrently, so other agents' evidence isn't available yet).
    No numbers in the question -> no evidence. Nothing is hardcoded."""
    name = "math_agent"

    async def _execute(self, subtask: SubTask, query_context: str, registry: ToolRegistry, run_id: str):
        ranges = extract_numeric_ranges(query_context)
        if not ranges:
            return [], "No numeric ranges in the question; nothing to compute."
        evidence = []
        for low, high, unit in ranges[:3]:
            out = await registry.execute("calculator", {"expression": f"({low} + {high}) / 2"},
                                          run_id=run_id, task_id=subtask.id, agent=self.name)
            u = f" {unit}" if unit else ""
            evidence.append(Evidence(
                claim=f"The midpoint of the {_fmt(low)}–{_fmt(high)}{u} range in the question is "
                      f"{_fmt(out['value'])}{u}.",
                source="computed",
                source_detail="math_agent via calculator tool, from numbers stated in the question",
                confidence=0.9,
                agent=self.name,
            ))
        return evidence, f"Computed {len(evidence)} midpoint(s) from numeric ranges in the question."
