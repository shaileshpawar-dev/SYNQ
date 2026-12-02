"""
Step 2/3 — Planner Agent + Task Decomposition.

Generalized (SYNQ Phase 2): the original planner always emitted the
same fixed 11-subtask plan with descriptions hardcoded to "relevant
architectures", regardless of what was actually asked. It now (a)
selects which specialist agents are actually relevant to the query's
intent type instead of always running all seven, and (b) writes each
subtask's description from the real query/entities rather than a fixed
string — a genuine, if simple, planning decision rather than cosmetic
text substitution.

Dependency shape is still explicit (fusion depends on every gather
task that was actually scheduled; reasoning depends on fusion;
verification on reasoning; reflection on verification) so independent
evidence-gathering tasks can run concurrently while the synthesis
chain stays correctly blocked on its prerequisites.
"""

from __future__ import annotations

from app.core.models import Intent, IntentType, ResearchPlan, SubTask

# Which specialist agents are worth invoking per primary intent type.
# research_agent/knowledge_agent/graphrag_agent are cheap (local corpus +
# graph, no network) so they stay in every plan; the network-bound/
# narrower-purpose agents are gated by intent so a plain math or coding
# question doesn't pay for an arXiv/web search round-trip it doesn't need.
_AGENTS_BY_INTENT: dict[IntentType, set[str]] = {
    IntentType.COMPARISON: {"research_agent", "knowledge_agent", "github_agent", "graphrag_agent", "arxiv_agent", "websearch_agent"},
    IntentType.LITERATURE_REVIEW: {"research_agent", "knowledge_agent", "graphrag_agent", "arxiv_agent", "websearch_agent"},
    IntentType.RESEARCH: {"research_agent", "knowledge_agent", "github_agent", "graphrag_agent", "arxiv_agent", "websearch_agent"},
    IntentType.CODING: {"research_agent", "knowledge_agent", "github_agent", "graphrag_agent"},
    IntentType.MATH: {"research_agent", "knowledge_agent", "math_agent", "graphrag_agent"},
    IntentType.GENERAL_QA: {"research_agent", "knowledge_agent", "graphrag_agent", "websearch_agent"},
}

_AGENT_TASK_DESC = {
    "research_agent": "Search the curated research corpus for material relevant to: {q}",
    "knowledge_agent": "Search internal docs / benchmark notes for engineering constraints relevant to: {q}",
    "github_agent": "Search GitHub for real-world open-source implementations relevant to: {q}",
    "math_agent": "Compute quantitative estimates relevant to: {q}",
    "graphrag_agent": "Traverse the corpus knowledge graph for multi-hop connections relevant to: {q}",
    "arxiv_agent": "Search live arXiv for recent papers relevant to: {q}",
    "websearch_agent": "Search the live web for recent information relevant to: {q}",
    "document_agent": "Search your uploaded documents for passages relevant to: {q}",
}
AGENT_NAMES = tuple(_AGENT_TASK_DESC)


def _select_agents(intent: Intent) -> set[str]:
    agents = set(_AGENTS_BY_INTENT.get(intent.primary_type, _AGENTS_BY_INTENT[IntentType.RESEARCH]))
    for secondary in intent.secondary_types:
        agents |= _AGENTS_BY_INTENT.get(secondary, set())
    if intent.requires_recommendation:
        # A recommendation should be backed by more than a narrow slice of evidence.
        agents |= {"research_agent", "knowledge_agent"}
    return agents


def build_plan(intent: Intent, memory_context: str = "", has_documents: bool = False,
               agents: list[str] | None = None) -> ResearchPlan:
    """`agents` (Phase 3, F): the agent set a user approved in plan mode;
    it replaces the automatic selection."""
    goal = f"Answer: {intent.raw_query}"
    q = intent.raw_query
    if intent.entities:
        q = f"{q} (key entities: {', '.join(intent.entities)})"

    if agents is not None:
        selected_agents = set(agents) & set(AGENT_NAMES)
    else:
        selected_agents = _select_agents(intent)
        if has_documents:  # Phase 3 (C): the user has uploaded documents to search
            selected_agents.add("document_agent")
    subtasks: list[SubTask] = [
        SubTask(id=f"t_{name}", description=_AGENT_TASK_DESC[name].format(q=q), assigned_agent=name)
        for name in _AGENT_TASK_DESC
        if name in selected_agents
    ]
    if subtasks:
        subtasks[0].description += f" (memory hint: {memory_context})" if memory_context else ""

    gather_ids = [t.id for t in subtasks]
    subtasks.append(SubTask(id="t_fuse", description="Fuse evidence across all agents into a structured view",
                              assigned_agent="fusion_engine", depends_on=gather_ids))
    subtasks.append(SubTask(id="t_reason", description="Reason over fused evidence: compare, find contradictions, conclude",
                              assigned_agent="reasoning_engine", depends_on=["t_fuse"]))
    subtasks.append(SubTask(id="t_verify", description="Verify every claim in the reasoning output has supporting evidence",
                              assigned_agent="verification_agent", depends_on=["t_reason"]))
    subtasks.append(SubTask(id="t_reflect", description="Reflect on the answer and improve weak/incomplete sections",
                              assigned_agent="reflection_agent", depends_on=["t_verify"]))

    return ResearchPlan(goal=goal, subtasks=subtasks)
