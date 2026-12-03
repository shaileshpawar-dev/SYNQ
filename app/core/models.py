"""
Typed state contracts shared by every node in the LangGraph pipeline
and by the FastAPI response models.

These replace the dataclasses in the original prototype 1:1, but as
Pydantic models so LangGraph can validate/serialize state at every
node transition and FastAPI can reuse the same types for responses.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _id() -> str:
    return uuid.uuid4().hex[:10]


class IntentType(str, Enum):
    RESEARCH = "research"
    COMPARISON = "comparison"
    CODING = "coding"
    MATH = "math"
    LITERATURE_REVIEW = "literature_review"
    GENERAL_QA = "general_qa"


class Intent(BaseModel):
    raw_query: str
    primary_type: IntentType
    secondary_types: list[IntentType] = Field(default_factory=list)
    entities: list[str] = Field(default_factory=list)
    requires_recommendation: bool = False
    confidence: float = 0.0


class SubTask(BaseModel):
    id: str
    description: str
    assigned_agent: str
    depends_on: list[str] = Field(default_factory=list)
    status: str = "pending"  # pending -> running -> done -> failed


class ResearchPlan(BaseModel):
    goal: str
    subtasks: list[SubTask]


class Evidence(BaseModel):
    claim: str
    source: str  # "vector_store" | "github_api" | "knowledge_base" | ...
    source_detail: str  # the provenance identifier — a URL, doc id, etc. ("source_id")
    confidence: float = 0.7
    agent: str = ""
    evidence_id: str = ""  # stable per-run id (assigned once in fusion.fuse), e.g. "EV003" —
                            # lets context selection/citation tracking reference a specific
                            # item reliably instead of only free-text claim matching.
    document_id: str = ""  # Phase 3 (C): the uploaded document a user_document item came from


class AgentResult(BaseModel):
    agent_name: str
    task_id: str
    success: bool
    evidence: list[Evidence] = Field(default_factory=list)
    raw_notes: str = ""
    latency_ms: int = 0
    error: str | None = None


class ToolCallRecord(BaseModel):
    """Observability record for one tool invocation, produced by
    app.tools.registry.ToolRegistry. Defined here (the shared state-
    contracts module) rather than in app.tools so both app.core.graph and
    app.tools can depend on one canonical type instead of two identical
    ones drifting apart."""
    run_id: str
    task_id: str
    agent: str
    tool_name: str
    input_summary: str
    output_summary: str
    started_at: str
    finished_at: str
    latency_ms: int
    success: bool
    error_category: str | None = None
    error_message: str | None = None


class LLMCallRecord(BaseModel):
    """Observability record for one LLM completion call — the LLM-call
    analogue of ToolCallRecord above. A single research run can involve
    several real LLM calls (Tree-of-Thoughts branches + Debate all
    reuse one LLM instance across multiple complete() calls), and each
    one is recorded separately here rather than only the last, so
    per-run token/cost totals can be summed correctly instead of
    reflecting just the final call. `stage` identifies which reasoning
    phase made the call (e.g. "direct", "tree_of_thoughts_branch_0",
    "debate") for diagnosability without needing to change
    tree_of_thoughts.py's own function signatures."""
    model: str
    stage: str
    input_tokens: int
    output_tokens: int
    cost_usd: float


class FusedKnowledge(BaseModel):
    topic: str
    clusters: dict[str, list[Evidence]] = Field(default_factory=dict)
    agreements: list[str] = Field(default_factory=list)
    contradictions: list[str] = Field(default_factory=list)


class ReasoningOutput(BaseModel):
    comparison_table: list[dict[str, str]] = Field(default_factory=list)
    claims: list[str] = Field(default_factory=list)
    recommendation: str = ""
    recommendation_rationale: str = ""
    model_used: str = ""  # which LLM/adapter actually produced this
    provider_error: str | None = None


class VerificationResult(BaseModel):
    all_claims_supported: bool
    unsupported_claims: list[str] = Field(default_factory=list)
    notes: str = ""
    # #8: "llm_entailment" (a real model judged each claim against the
    # evidence) or "heuristic_keyword" (token overlap only — consistent with
    # the evidence at best, never "verified").
    verification_method: str = "heuristic_keyword"
    llm_error: str | None = None
    partial_claims: list[str] = Field(default_factory=list)  # llm_entailment only
    # Phase 2b: there was nothing to check. all_claims_supported is False in
    # that case, so no consumer can mistake an empty run for a passed one.
    no_claims: bool = False


class ReflectionResult(BaseModel):
    improvements_made: list[str] = Field(default_factory=list)
    remaining_gaps: list[str] = Field(default_factory=list)
    final_confidence: float = 0.0


class EvalScores(BaseModel):
    """Phase 3 — real scores computed from this run's own pipeline state.
    cost_usd/input_tokens/output_tokens/total_tokens are cumulative
    across every LLM call this run made (summed from PipelineState.llm_calls),
    not just the last one — see app.core.evaluation.evaluate().

    retrieval_quality is an explicitly-labeled heuristic (no ground-
    truth relevance judgments exist to compute real precision/recall).
    planning_efficiency and tool_usage_quality are deterministic scores
    computed only from this run's own observable plan/execution state.
    See app.core.evaluation's compute_retrieval_quality/
    compute_planning_efficiency/compute_tool_usage_quality docstrings
    for the exact formulas; PipelineState.eval_breakdown carries the
    real intermediate signals behind each score for transparency."""
    faithfulness: float | None = None
    hallucination_rate: float | None = None
    citation_accuracy: float | None = None
    retrieval_quality: float | None = None
    planning_efficiency: float | None = None
    tool_usage_quality: float | None = None
    latency_ms: int | None = None
    cost_usd: float | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    llm_call_count: int | None = None


class SemanticMemory(BaseModel):
    """
    SYNQ Phase 3 — one piece of durable, reusable knowledge distilled
    from a completed run's fused evidence clusters, not a raw session
    transcript or chain-of-thought. `memory_id` is deterministic from
    (user_id, concept) so re-encountering the same concept in a later
    run merges into the existing record (see MemoryStore.upsert_
    semantic_memory) instead of duplicating it.
    """
    memory_id: str
    user_id: str
    concept: str                                      # e.g. a fused-evidence cluster label, "Vector / Index"
    statement: str                                     # the distilled, reusable finding itself
    domain: str = ""                                   # the intent type this was learned under, e.g. "comparison"
    source_run_ids: list[str] = Field(default_factory=list)
    confidence: float = 0.0
    provenance: list[str] = Field(default_factory=list)         # evidence `source` values that support this
    related_concepts: list[str] = Field(default_factory=list)   # other concepts seen alongside this one
    support_count: int = 1                              # how many runs have reinforced this memory
    created_at: str = Field(default_factory=_now)
    updated_at: str = Field(default_factory=_now)


class PipelineState(BaseModel):
    """
    The single object threaded through every LangGraph node.
    LangGraph nodes receive this, return a partial update dict, and the
    graph merges it back in (see graph.py).
    """
    run_id: str = Field(default_factory=_id)
    started_at: str = Field(default_factory=_now)
    query: str = ""
    user_id: str = "anonymous"
    # Phase 3 (F): the agents a user approved in plan mode (None = automatic).
    allowed_agents: list[str] | None = None

    intent: Intent | None = None
    plan: ResearchPlan | None = None
    agent_results: list[AgentResult] = Field(default_factory=list)  # latest attempt only (#22)
    # One entry per agent attempt (first run + each verification retry):
    # {"attempt", "query", "agents": [{agent, success, evidence_count}], "evidence_count"}.
    agent_attempts: list[dict] = Field(default_factory=list)
    agent_query: str = ""  # the search query the latest attempt actually used
    relevance_stats: dict | None = None  # #7: method, threshold, kept/dropped counts — see app/core/relevance.py
    tool_calls: list[ToolCallRecord] = Field(default_factory=list)
    retrieved_memories: list[SemanticMemory] = Field(default_factory=list)
    semantic_memories_consolidated: int = 0
    fused_knowledge: FusedKnowledge | None = None
    reasoning: ReasoningOutput | None = None
    reasoning_strategy: str = "direct"  # "direct" | "tree_of_thoughts+debate" — observability, not hidden chain-of-thought
    tot_branch_scores: list[float] = Field(default_factory=list)
    verification: VerificationResult | None = None
    reflection: ReflectionResult | None = None
    verification_loops: int = 0
    node_timings_ms: dict[str, int] = Field(default_factory=dict)
    llm_usage: dict | None = None  # most-recent-call-only; see llm_calls for cumulative per-run accounting
    llm_calls: list[LLMCallRecord] = Field(default_factory=list)
    eval_scores: EvalScores | None = None
    eval_breakdown: dict | None = None  # real intermediate signals behind eval_scores — see evaluation.evaluate()
    context_stats: dict | None = None  # evidence-selection stats (full/selected/deduped counts, per-call
                                        # context size) for the LLM prompts built during reasoning — see
                                        # app.core.context_selection. Never affects state.fused_knowledge
                                        # itself, which stays the full pool for verify/reflect/report/evaluate.

    final_report_markdown: str = ""
    finished_at: str | None = None
    error: str | None = None

    model_config = ConfigDict(use_enum_values=False)


class JobStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    AWAITING_APPROVAL = "awaiting_approval"  # Phase 3 (F): plan mode, waiting for POST /approve


class ResearchJob(BaseModel):
    """
    SYNQ Phase 2 — the research-run/job abstraction the async API is
    built on. Created (status=queued) the instant POST /research
    returns, updated in place as the background pipeline run
    progresses, so GET /research/{run_id}/status is always answerable
    without blocking on the run itself.

    `result` holds the completed run's outputs (final_report_markdown,
    evidence, eval_scores, ...) as a plain dict rather than a second
    fully-typed model — the FastAPI response models for
    /report,/evidence,/metrics are what give each of those a precise
    typed contract; this is the storage shape underneath all of them.
    """
    run_id: str
    query: str
    user_id: str = "anonymous"
    status: JobStatus = JobStatus.QUEUED
    created_at: str = Field(default_factory=_now)
    started_at: str | None = None
    completed_at: str | None = None
    current_stage: str | None = None
    progress: float = 0.0
    error: str | None = None
    result: dict | None = None
