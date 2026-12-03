"""
The pipeline as a real LangGraph StateGraph.

This replaces the original prototype's hand-rolled orchestrator.py with
an actual LangGraph graph — the framework named in the target spec.
Each pipeline stage is a graph node operating on PipelineState; agents
still run genuinely concurrently inside the `run_agents` node via
asyncio.gather (LangGraph doesn't force serial fan-out, this keeps
real concurrency); verification failure genuinely routes back to
`run_agents` via a conditional edge, up to `max_verification_loops`.
"""

from __future__ import annotations

import asyncio
import functools
import os
import time
from datetime import datetime, timezone

from langgraph.graph import END, StateGraph

from app.adapters.document_store import get_document_store
from app.adapters.graph_store import get_graph_store
from app.adapters.llm import get_llm
from app.adapters.memory_store import get_memory_store
from app.adapters.trace_store import get_trace_store
from app.adapters.vector_store import get_vector_store
from app.agents.specialists import (
    ArxivAgent,
    BenchmarkMathAgent,
    DocumentAgent,
    GitHubAgent,
    GraphRAGAgent,
    KnowledgeAgent,
    ResearchAgent,
    WebSearchAgent,
)
from app.core import (
    context_selection,
    evaluation,
    fusion,
    intent_analyzer,
    planner,
    progress,
    reasoning,
    reflection,
    relevance,
    report,
    retry_query,
    tree_of_thoughts,
    verification,
)
from app.core.hybrid_search import HybridRetriever
from app.core.models import AgentResult, LLMCallRecord, PipelineState
from app.core.seed_corpus import SEED_DOCS
from app.tools.registry_default import build_default_registry

MAX_VERIFICATION_LOOPS = int(os.environ.get("MAX_VERIFICATION_LOOPS", "2"))
TOT_MAX_BRANCHES = int(os.environ.get("TOT_MAX_BRANCHES", "3"))


def timed_node(name: str):
    """Wraps a node fn to record real wall-clock duration into
    state.node_timings_ms — the per-node latency observability data."""
    def decorator(fn):
        @functools.wraps(fn)
        def wrapper(state: PipelineState) -> dict:
            progress.emit(state.run_id, "stage_started", stage=name)
            start = time.time()
            result = fn(state)
            duration_ms = int((time.time() - start) * 1000)
            progress.emit(state.run_id, "stage_finished", stage=name, duration_ms=duration_ms)
            timings = {**state.node_timings_ms, name: duration_ms}
            return {**result, "node_timings_ms": timings}
        return wrapper
    return decorator


def _ensure_corpus_seeded(store, graph) -> None:
    # Seed vector store if empty
    if not store.search("memory", k=1):
        for doc in SEED_DOCS:
            store.add(doc["id"], doc["text"], {"title": doc["title"], "source_type": doc["source_type"]})
        store.persist()

    # Seed graph store independently if empty (e.g. in-memory graph after server restart)
    if hasattr(graph, "is_empty") and graph.is_empty():
        for doc in SEED_DOCS:
            graph.add_doc(doc["id"], doc["title"], doc["text"], doc["source_type"])


def node_intent(state: PipelineState) -> dict:
    intent = intent_analyzer.analyze(state.query)
    return {"intent": intent}
node_intent = timed_node("intent")(node_intent)


def node_plan(state: PipelineState) -> dict:
    memory = get_memory_store()
    hints = memory.similar_past_queries(state.user_id, state.intent.primary_type.value)
    profile = memory.get_semantic_profile(state.user_id)  # long-term profile tier read
    relevant_memories = memory.retrieve_relevant_memories(state.user_id, state.query, limit=3)

    context_parts = []
    if hints:
        context_parts.append(f"{len(hints)} similar past quer{'y' if len(hints)==1 else 'ies'} found")
    if profile.get("dominant_intent"):
        context_parts.append(f"user's dominant intent historically: {profile['dominant_intent']}")
    if relevant_memories:
        context_parts.append(
            "relevant prior findings: " +
            "; ".join(f"{m.concept} ({m.statement[:100]})" for m in relevant_memories)
        )
    plan = planner.build_plan(state.intent, memory_context="; ".join(context_parts),
                              has_documents=get_document_store().has_documents(state.user_id),
                              agents=state.allowed_agents)
    return {"plan": plan, "retrieved_memories": relevant_memories}
node_plan = timed_node("plan")(node_plan)


def _next_search_query(state: PipelineState) -> str:
    """First attempt: the user's query. A retry: the query augmented with
    key terms from the claims verification could not support (#22)."""
    if not state.agent_attempts or state.verification is None:
        return state.query
    return retry_query.augment_query(state.query, state.verification.unsupported_claims)


def node_run_agents(state: PipelineState) -> dict:
    store = get_vector_store()
    graph_store = get_graph_store()
    memory_store = get_memory_store()
    _ensure_corpus_seeded(store, graph_store)
    retriever = HybridRetriever(store, store.all_docs())
    registry = build_default_registry(retriever, graph_store, memory_store, user_id=state.user_id)

    agents = {
        "document_agent": DocumentAgent(),
        "research_agent": ResearchAgent(),
        "knowledge_agent": KnowledgeAgent(),
        "github_agent": GitHubAgent(),
        "math_agent": BenchmarkMathAgent(),
        "graphrag_agent": GraphRAGAgent(),
        "arxiv_agent": ArxivAgent(),
        "websearch_agent": WebSearchAgent(),
    }
    gather_tasks = [t for t in state.plan.subtasks if t.assigned_agent in agents]
    search_query = _next_search_query(state)

    async def _run_one(task):
        result = await agents[task.assigned_agent].run(task, search_query, registry, state.run_id)
        progress.emit(state.run_id, "agent_finished", agent=result.agent_name, task_id=task.id,
                      success=result.success, evidence_count=len(result.evidence))
        return result

    async def _run_all():
        return await asyncio.gather(*[_run_one(t) for t in gather_tasks])

    results: list[AgentResult] = asyncio.run(_run_all())
    attempt = {
        "attempt": len(state.agent_attempts) + 1,
        "query": search_query,
        "agents": [{"agent": r.agent_name, "success": r.success, "evidence_count": len(r.evidence)}
                   for r in results],
        "evidence_count": sum(len(r.evidence) for r in results if r.success),
    }
    # A retry REPLACES agent_results (#22): appending re-added identical
    # evidence on every loop. Tool calls still accumulate for the trace.
    return {"agent_results": results,
            "agent_attempts": state.agent_attempts + [attempt],
            "agent_query": search_query,
            "tool_calls": state.tool_calls + registry.call_log}
node_run_agents = timed_node("run_agents")(node_run_agents)


def node_fuse(state: PipelineState) -> dict:
    # #7: drop evidence that isn't relevant to the user's question before it
    # can be clustered, corroborated or cited. Scored against the original
    # query (not a retry's augmented one) so retries can't widen the topic.
    llm = get_llm()
    before = _call_log_len(llm)
    relevant, stats = relevance.filter_agent_results(state.query, state.agent_results, llm=llm)
    fused = fusion.fuse(state.query, relevant)
    # The batched relevance check is a real LLM call: account for it.
    llm_calls = _calls_in_range(llm, before, _call_log_len(llm), "relevance")
    return {"fused_knowledge": fused, "relevance_stats": stats,
            "llm_calls": state.llm_calls + llm_calls}
node_fuse = timed_node("fuse")(node_fuse)


def _real_cluster_count(fused) -> int:
    return len([c for c, evs in fused.clusters.items() if c != "General / Cross-cutting" and evs])


def _call_log_len(llm) -> int:
    return len(getattr(llm, "call_log", []))


def _calls_in_range(llm, start: int, end: int, stage: str) -> list[LLMCallRecord]:
    """Turns the LLM instance's call_log entries in [start, end) into
    LLMCallRecords — real per-call cumulative accounting instead of
    only ever seeing the last call's usage (llm.last_usage). `start`/
    `end` are call_log indices taken immediately before/after the
    section of the call being measured, so overlapping ranges (e.g.
    Tree-of-Thoughts branches vs. Debate, which share one LLM instance)
    are never double-counted. Multiple calls within the same stage
    (each ToT branch) get an index suffix so they're individually
    diagnosable rather than merged into one opaque entry."""
    calls = llm.call_log[start:end] if hasattr(llm, "call_log") else []
    records = []
    for i, usage in enumerate(calls):
        stage_label = f"{stage}_{i}" if len(calls) > 1 else stage
        records.append(LLMCallRecord(
            model=llm.name, stage=stage_label,
            input_tokens=usage.get("input_tokens", 0),
            output_tokens=usage.get("output_tokens", 0),
            cost_usd=evaluation.compute_cost_usd(llm.name, usage),
        ))
    return records


def node_reason(state: PipelineState) -> dict:
    llm = get_llm()
    requires_recommendation = state.intent.requires_recommendation
    fused = state.fused_knowledge
    before = _call_log_len(llm)

    # Selective multi-path reasoning: only worth the extra LLM calls when a
    # recommendation is actually being asked for AND there are genuinely
    # multiple candidate topics to weigh against each other — a one-cluster
    # or comparison-only query gets the cheap direct path.
    if requires_recommendation and _real_cluster_count(fused) >= 2:
        best, scores, winning_cluster, branch_stats = tree_of_thoughts.generate_tree_of_thoughts(
            fused, requires_recommendation, llm, reasoning.reason, n_branches=TOT_MAX_BRANCHES,
        )
        after_tot = _call_log_len(llm)
        out, debate_stats = tree_of_thoughts.debate(best, fused, llm, run_id=state.run_id, focus_cluster=winning_cluster)
        after_debate = _call_log_len(llm)

        llm_calls = (_calls_in_range(llm, before, after_tot, "tree_of_thoughts_branch")
                     + _calls_in_range(llm, after_tot, after_debate, "debate"))
        context_stats = {"strategy": "tree_of_thoughts+debate", "direct": None,
                          "branches": branch_stats, "debate": debate_stats}
        return {"reasoning": out, "llm_usage": llm.last_usage, "llm_calls": state.llm_calls + llm_calls,
                "reasoning_strategy": "tree_of_thoughts+debate", "tot_branch_scores": scores,
                "context_stats": context_stats}

    reduced, direct_stats = context_selection.select_evidence_context(
        fused, max_items=context_selection.TOT_MAX_EVIDENCE_ITEMS, max_chars=context_selection.TOT_MAX_CONTEXT_CHARS,
    )
    out = reasoning.reason(reduced, requires_recommendation, llm)
    llm_calls = _calls_in_range(llm, before, _call_log_len(llm), "direct")
    context_stats = {"strategy": "direct", "direct": direct_stats, "branches": [], "debate": {}}
    return {"reasoning": out, "llm_usage": llm.last_usage, "llm_calls": state.llm_calls + llm_calls,
            "reasoning_strategy": "direct", "context_stats": context_stats}
node_reason = timed_node("reason")(node_reason)


def node_verify(state: PipelineState) -> dict:
    llm = get_llm()
    before = _call_log_len(llm)
    result = verification.verify(state.reasoning, state.fused_knowledge, llm=llm)
    llm_calls = _calls_in_range(llm, before, _call_log_len(llm), "verification")
    return {"verification": result, "llm_calls": state.llm_calls + llm_calls}
node_verify = timed_node("verify")(node_verify)


def route_after_verify(state: PipelineState) -> str:
    if state.verification.all_claims_supported or state.verification.no_claims:
        return "reflect"  # no_claims: nothing failed, so there is nothing to retry for
    if state.verification_loops >= MAX_VERIFICATION_LOOPS:
        return "reflect"  # give up gracefully, reflection will flag the gap
    # A retry must change something (#22): if the augmented query is the
    # same as the one the last attempt used, re-running deterministic
    # agents can only reproduce the same evidence.
    next_query = retry_query.augment_query(state.query, state.verification.unsupported_claims)
    if next_query == state.agent_query or next_query in {a["query"] for a in state.agent_attempts}:
        return "reflect"
    return "retry"


def node_bump_loop(state: PipelineState) -> dict:
    return {"verification_loops": state.verification_loops + 1}
node_bump_loop = timed_node("bump_loop")(node_bump_loop)


def node_reflect(state: PipelineState) -> dict:
    result = reflection.reflect(
        state.reasoning, state.fused_knowledge, state.verification.all_claims_supported,
        unverified_claims=len(state.verification.unsupported_claims),
        recommendation_requested=state.intent.requires_recommendation,
        no_claims=state.verification.no_claims,
    )
    return {"reflection": result}
node_reflect = timed_node("reflect")(node_reflect)


def node_memory(state: PipelineState) -> dict:
    store = get_memory_store()
    store.record(state.run_id, state.user_id, state.query,
                 state.intent.primary_type.value, state.intent.confidence)
    store.consolidate(state.user_id)  # episodic -> long-term profile consolidation

    consolidated = 0
    fused = state.fused_knowledge
    if fused:
        cluster_names = [c for c in fused.clusters if c != "General / Cross-cutting"]
        for cluster, evs in fused.clusters.items():
            if cluster == "General / Cross-cutting" or not evs:
                continue
            corroborated = any(cluster in a for a in fused.agreements)
            if len(evs) < 2 and not corroborated:
                continue  # a single, uncorroborated claim isn't durable enough to consolidate
            top_claim = max(evs, key=lambda e: e.confidence)
            statement = (f"{len(evs)} evidence item(s) from {len({e.source for e in evs})} source(s); "
                         f"representative finding: {top_claim.claim}")
            avg_confidence = round(sum(e.confidence for e in evs) / len(evs), 3)
            store.upsert_semantic_memory(
                user_id=state.user_id, concept=cluster, statement=statement,
                domain=state.intent.primary_type.value, source_run_id=state.run_id,
                confidence=avg_confidence, provenance=[e.source for e in evs],
                related_concepts=[c for c in cluster_names if c != cluster],
            )
            consolidated += 1
    return {"semantic_memories_consolidated": consolidated}
node_memory = timed_node("memory")(node_memory)


def node_report(state: PipelineState) -> dict:
    md = report.build_report(
        state.run_id, state.query, state.verification_loops,
        state.fused_knowledge, state.reasoning, state.verification, state.reflection,
        state.reasoning_strategy, relevance_stats=state.relevance_stats,
    )
    total_latency_ms = sum(state.node_timings_ms.values())
    eval_scores, eval_breakdown = evaluation.evaluate(
        state.reasoning, state.fused_knowledge, state.llm_calls, total_latency_ms,
        agent_results=state.agent_results, tool_calls=state.tool_calls, plan=state.plan,
        verification=state.verification, reflection=state.reflection,
        verification_loops=state.verification_loops, max_verification_loops=MAX_VERIFICATION_LOOPS,
    )
    updated = {
        "final_report_markdown": md,
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "eval_scores": eval_scores,
        "eval_breakdown": eval_breakdown,
    }
    return updated
node_report = timed_node("report")(node_report)


def build_graph():
    g = StateGraph(PipelineState)
    g.add_node("intent", node_intent)
    g.add_node("plan", node_plan)
    g.add_node("run_agents", node_run_agents)
    g.add_node("fuse", node_fuse)
    g.add_node("reason", node_reason)
    g.add_node("verify", node_verify)
    g.add_node("bump_loop", node_bump_loop)
    g.add_node("reflect", node_reflect)
    g.add_node("memory", node_memory)
    g.add_node("report", node_report)

    g.set_entry_point("intent")
    g.add_edge("intent", "plan")
    g.add_edge("plan", "run_agents")
    g.add_edge("run_agents", "fuse")
    g.add_edge("fuse", "reason")
    g.add_edge("reason", "verify")
    g.add_conditional_edges("verify", route_after_verify, {"retry": "bump_loop", "reflect": "reflect"})
    g.add_edge("bump_loop", "run_agents")  # real feedback loop back to agents
    g.add_edge("reflect", "memory")
    g.add_edge("memory", "report")
    g.add_edge("report", END)

    return g.compile()


_GRAPH = None


def get_graph():
    global _GRAPH
    if _GRAPH is None:
        _GRAPH = build_graph()
    return _GRAPH


def preview_plan(query: str, user_id: str = "anonymous") -> PipelineState:
    """Phase 3 (F): only the intent and plan steps, for plan mode. No agent
    runs and nothing is stored or traced; the run starts on approval."""
    state = PipelineState(query=query, user_id=user_id)
    state = state.model_copy(update=node_intent(state))
    return state.model_copy(update=node_plan(state))


def run_pipeline(query: str, user_id: str = "anonymous", *,
                  run_id: str | None = None, on_stage=None, on_event=None,
                  allowed_agents: list[str] | None = None) -> PipelineState:
    """
    Runs the full graph. `on_stage(node_name: str)` — optional, called
    after each node completes — is how the async API (Phase 2) reports
    real current_stage/progress to a polling client without the
    pipeline itself knowing anything about jobs/HTTP.

    Uses graph.stream(..., stream_mode="updates") rather than
    graph.invoke() so those per-node callbacks are real (fired as each
    node actually finishes), not simulated after the fact; the final
    merged state is reconstructed from the same per-node partial
    updates LangGraph would otherwise merge internally for .invoke().
    """
    graph = get_graph()
    initial = PipelineState(query=query, user_id=user_id, allowed_agents=allowed_agents,
                            **({"run_id": run_id} if run_id else {}))
    state_dict = initial.model_dump()
    # Phase 3 (D): on_event(type, data) receives the stage/agent events
    # from app/core/progress.py while this run is in flight.
    if on_event:
        progress.register(initial.run_id, on_event)
    try:
        for update in graph.stream(initial, stream_mode="updates"):
            for node_name, partial in update.items():
                state_dict.update(partial)
                if on_stage:
                    on_stage(node_name)
    finally:
        if on_event:
            progress.unregister(initial.run_id)
    final_state = PipelineState.model_validate(state_dict)
    get_trace_store().record(final_state)  # observability persistence
    return final_state
