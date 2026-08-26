"""Step 2/3 — Planner Agent + Task Decomposition. Ported from the original prototype."""

from __future__ import annotations

from app.core.models import Intent, ResearchPlan, SubTask


def build_plan(intent: Intent, memory_context: str = "") -> ResearchPlan:
    goal = f"Answer: {intent.raw_query}"

    subtasks: list[SubTask] = [
        SubTask(id="t1", description="Search curated paper-style summaries for relevant architectures",
                 assigned_agent="research_agent"),
        SubTask(id="t2", description="Search internal docs / benchmark notes for engineering constraints",
                 assigned_agent="knowledge_agent"),
        SubTask(id="t3", description="Search GitHub for real-world open-source implementations",
                 assigned_agent="github_agent"),
        SubTask(id="t4", description="Compute quantitative estimates from benchmark data",
                 assigned_agent="math_agent"),
        SubTask(id="t9", description="Traverse the corpus knowledge graph for multi-hop connected architectures",
                 assigned_agent="graphrag_agent"),
        SubTask(id="t10", description="Search live arXiv for recent relevant papers",
                 assigned_agent="arxiv_agent"),
        SubTask(id="t11", description="Search the live web for recent relevant information",
                 assigned_agent="websearch_agent"),
    ]

    gather_ids = [t.id for t in subtasks]
    subtasks.append(SubTask(id="t5", description="Fuse evidence across all agents into a structured view",
                              assigned_agent="fusion_engine", depends_on=gather_ids))
    subtasks.append(SubTask(id="t6", description="Reason over fused evidence: compare, find contradictions, conclude",
                              assigned_agent="reasoning_engine", depends_on=["t5"]))
    subtasks.append(SubTask(id="t7", description="Verify every claim in the reasoning output has supporting evidence",
                              assigned_agent="verification_agent", depends_on=["t6"]))
    subtasks.append(SubTask(id="t8", description="Reflect on the answer and improve weak/incomplete sections",
                              assigned_agent="reflection_agent", depends_on=["t7"]))

    if memory_context:
        subtasks[0].description += f" (memory hint: {memory_context})"

    return ResearchPlan(goal=goal, subtasks=subtasks)
