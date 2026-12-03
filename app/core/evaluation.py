"""
Evaluation layer — Phase 3 item from the spec, extended for SYNQ's
evaluation-quality hardening pass.

Every score here is computed from data the pipeline actually produced
in this run (no synthetic/placeholder numbers):
  - faithfulness / hallucination_rate : continuous token-overlap grounding
    score across every reasoning claim against the fused evidence pool.
  - citation_accuracy                 : per-claim keyword-overlap
    grounding against the actual evidence pool (see
    classify_claim_citation below) — NOT exact-string matching against
    fusion.py's cluster labels, which is what this function did before
    this pass and which read 0.0 for entirely reasonable real-LLM
    output that simply phrased a topic differently than the cluster
    label ("Hierarchical / Tiered Memory Architecture with Vector and
    Relational Metadata Stores" vs. the cluster's own label "Memory /
    Connects" — same substance, different wording, previously scored
    as a citation error).
  - retrieval_quality                 : heuristic (explicitly labeled
    as such — no ground-truth relevance judgments exist to compute
    real precision/recall against) run-level retrieval signals.
  - planning_efficiency                : deterministic score from the
    plan's own subtasks cross-referenced against real AgentResults and
    pipeline artifacts (SubTask.status is declared in the model but
    never actually updated anywhere in this codebase, so it can't be
    used as a completion signal — completion is inferred instead).
  - tool_usage_quality                 : deterministic score from this
    run's own ToolCallRecord log.
  - latency_ms                        : real wall-clock node timings,
    captured by the @timed_node wrapper in graph.py.
  - cost_usd / input_tokens / output_tokens / total_tokens : cumulative
    across every LLM call this run made (app.core.models.LLMCallRecord),
    not just the last one — see compute_cumulative_usage.

Every compute_* function below returns (score, breakdown) where
breakdown is a plain dict of the real intermediate signals that
produced the score — surfaced via PipelineState.eval_breakdown to
/metrics and the dashboard so a developer can see *why* a number is
what it is, not just the number itself.

Pricing note: Claude Sonnet 5 had $2/$10 per million input/output tokens
introductory pricing through Aug 31, 2026; standard pricing of $3/$15
applies since Sep 1, 2026 (source: platform.claude.com/docs/en/about-
claude/pricing, checked 2026-08-22; table updated 2026-11-28).
PRICING_PER_MILLION below is a best-effort snapshot — verify current
rates there before trusting cost_usd for real budgeting.
"""

from __future__ import annotations

import re

from app.core.fusion import NEGATIVE_MARKERS, POSITIVE_MARKERS, extract_keywords
from app.core.models import (
    AgentResult,
    EvalScores,
    Evidence,
    FusedKnowledge,
    JobStatus,
    LLMCallRecord,
    ReasoningOutput,
    ReflectionResult,
    ResearchJob,
    ResearchPlan,
    ToolCallRecord,
    VerificationResult,
)

_STOPWORDS = {"the", "a", "an", "is", "are", "of", "for", "and", "to", "in", "on", "by", "with", "this", "that"}

PRICING_PER_MILLION = {
    # {model_name_substring: (input_$/M, output_$/M)}
    "claude-sonnet-5": (3.00, 15.00),   # standard pricing since 2026-09-01; verify at https://platform.claude.com/docs/en/about-claude/pricing
    "claude-opus": (5.00, 25.00),
    "claude-haiku": (1.00, 5.00),
    "claude-fable": (10.00, 50.00),
}
_DEFAULT_PRICING = (3.00, 15.00)  # conservative fallback if model name doesn't match a known tier

# citation_accuracy thresholds — see classify_claim_citation
CITATION_SUPPORTED_THRESHOLD = 0.5
CITATION_PARTIAL_THRESHOLD = 0.2

# Pipeline nodes represented as SubTask entries in the plan (fuse/reason/
# verify/reflect) that aren't dispatched through the agent registry —
# completion for these is inferred from pipeline artifacts, not AgentResult.
_SYNTHESIS_AGENTS = {"fusion_engine", "reasoning_engine", "verification_agent", "reflection_agent"}

# The real, fixed agent -> tool mapping specialists.py implements — used
# only to check whether an agent called its own documented tool, not to
# guess at intent for anything this mapping doesn't cover.
_AGENT_EXPECTED_TOOL = {
    "research_agent": "vector_search",
    "knowledge_agent": "documentation_search",
    "github_agent": "github_search",
    "graphrag_agent": "graph_search",
    "arxiv_agent": "arxiv_search",
    "websearch_agent": "web_search",
    "math_agent": "calculator",
}


def _tokens(text: str) -> set[str]:
    words = re.findall(r"[a-zA-Z\-]+", text.lower())
    return {w for w in words if w not in _STOPWORDS and len(w) > 2}


def compute_faithfulness(reasoning: ReasoningOutput, fused: FusedKnowledge) -> tuple[float | None, float | None]:
    """Returns (faithfulness_score, hallucination_rate), both in [0, 1].
    N23: with no claims there is nothing to ground, so both are None
    ("n/a"), not a perfect 1.0. Consumers skip None."""
    evidence_pool = [ev for evs in fused.clusters.values() for ev in evs]
    evidence_token_sets = [_tokens(ev.claim) for ev in evidence_pool]
    if not reasoning.claims:
        return None, None

    grounded = 0
    for claim in reasoning.claims:
        claim_tokens = _tokens(claim)
        if not claim_tokens:
            continue
        best_overlap_ratio = max(
            (len(claim_tokens & ev) / len(claim_tokens) for ev in evidence_token_sets),
            default=0.0,
        )
        if best_overlap_ratio >= 0.25:  # same threshold-of-grounding used elsewhere, made explicit here
            grounded += 1

    faithfulness = round(grounded / len(reasoning.claims), 3)
    return faithfulness, round(1 - faithfulness, 3)


def _stance(tokens: set[str]) -> str | None:
    """positive/negative framing signal reused from fusion.py's own
    contradiction-detection markers — None when neither or both fire
    (not a useful signal either way, not forced into a binary)."""
    has_pos = bool(tokens & POSITIVE_MARKERS)
    has_neg = bool(tokens & NEGATIVE_MARKERS)
    if has_pos and not has_neg:
        return "positive"
    if has_neg and not has_pos:
        return "negative"
    return None


def classify_claim_citation(claim: str, evidence_pool: list[Evidence]) -> dict:
    """
    Classifies how well one claim is grounded in the run's own evidence
    pool via deterministic keyword-overlap (extract_keywords — the same
    tokenizer fusion.py's clustering already uses), generalized into
    five categories instead of a binary pass/fail:

      - "supported"              : best-matching evidence covers >= 50%
                                    of the claim's own keywords
      - "partially_supported"    : best match covers 20-50%
      - "unsupported"            : best match covers some keywords
                                    (<20%) — a weak/incidental overlap,
                                    not a real citation
      - "citation_missing"       : shares ZERO keywords with anything
                                    in the evidence pool — nothing to
                                    cite at all
      - "cites_unrelated_evidence": the claim's best-matching evidence
                                    passes the overlap threshold, but
                                    the claim frames that same topic
                                    with the OPPOSITE stance (positive/
                                    negative-framing markers) — the
                                    claim doesn't just lack support, it
                                    contradicts its own best-matching
                                    evidence

    Deliberately exact-wording-agnostic: a claim that paraphrases
    evidence in different sentence structure still scores "supported"
    as long as it retains the evidence's substantive keywords — the
    realistic case for real-LLM reasoning over the same retrieved
    evidence, and the specific gap that made the old implementation
    (exact string match against fusion.py's cluster labels) read 0.0
    for perfectly reasonable output.
    """
    claim_tokens = set(extract_keywords(claim))
    if not claim_tokens:
        return {"category": "citation_missing", "best_evidence": None, "overlap_ratio": 0.0}

    best_ratio = 0.0
    best_evidence: Evidence | None = None
    for ev in evidence_pool:
        ev_tokens = set(extract_keywords(ev.claim))
        if not ev_tokens:
            continue
        overlap = len(claim_tokens & ev_tokens) / len(claim_tokens)
        if overlap > best_ratio:
            best_ratio = overlap
            best_evidence = ev

    if best_ratio == 0.0 or best_evidence is None:
        return {"category": "citation_missing", "best_evidence": None, "overlap_ratio": 0.0}

    if best_ratio >= CITATION_SUPPORTED_THRESHOLD:
        category = "supported"
    elif best_ratio >= CITATION_PARTIAL_THRESHOLD:
        category = "partially_supported"
    else:
        category = "unsupported"

    if category in ("supported", "partially_supported"):
        claim_stance = _stance(claim_tokens)
        evidence_stance = _stance(set(extract_keywords(best_evidence.claim)))
        if claim_stance and evidence_stance and claim_stance != evidence_stance:
            category = "cites_unrelated_evidence"

    return {"category": category, "best_evidence": best_evidence.source_detail,
            "overlap_ratio": round(best_ratio, 3)}


_CITATION_CATEGORY_SCORE = {
    "supported": 1.0,
    "partially_supported": 0.5,
    "unsupported": 0.0,
    "citation_missing": 0.0,
    "cites_unrelated_evidence": 0.0,
}


def compute_citation_accuracy(reasoning: ReasoningOutput, fused: FusedKnowledge) -> tuple[float, dict]:
    """
    citation_accuracy = mean(_CITATION_CATEGORY_SCORE[category] for each
    claim in reasoning.claims), each claim classified independently by
    classify_claim_citation against the run's real evidence pool.

    Operates on reasoning.claims (the primary claims list this pipeline
    already grounds elsewhere, e.g. compute_faithfulness/verification.py)
    rather than comparison_table rows, since comparison_table entries
    don't carry a canonical claim-text field of their own to classify.
    """
    evidence_pool = [ev for evs in fused.clusters.values() for ev in evs]
    if not reasoning.claims:
        return 1.0, {"category_counts": {}, "claims": [], "note": "no claims to evaluate"}

    classifications = [classify_claim_citation(c, evidence_pool) for c in reasoning.claims]
    scores = [_CITATION_CATEGORY_SCORE[c["category"]] for c in classifications]
    accuracy = round(sum(scores) / len(scores), 3)

    category_counts: dict[str, int] = {}
    for c in classifications:
        category_counts[c["category"]] = category_counts.get(c["category"], 0) + 1

    breakdown = {
        "category_counts": category_counts,
        "claims": [{"claim": claim[:150], **c} for claim, c in zip(reasoning.claims, classifications)],
    }
    return accuracy, breakdown


def compute_retrieval_quality(agent_results: list[AgentResult]) -> tuple[float, dict]:
    """
    HEURISTIC run-level retrieval-quality signal (explicitly labeled as
    such — no ground-truth relevance judgments exist in this system to
    compute real precision/recall against; this is not that).

    retrieval_quality = 0.35*evidence_relevance + 0.25*retrieval_success_rate
                         + 0.20*source_diversity + 0.20*non_duplication_rate

      - evidence_relevance    : mean Evidence.confidence across all
        retrieved evidence — each agent already computes this per item
        from its own retrieval signal (rerank score, graph hop
        distance, GitHub star count, etc.), so this aggregates real
        per-item scores rather than inventing a relevance judgment.
      - retrieval_success_rate: fraction of dispatched agents that both
        succeeded AND returned >=1 evidence item.
      - source_diversity      : distinct evidence `source` values
        retrieved, normalized against the number of agents dispatched
        (so a narrow-intent query that legitimately used fewer
        retrieval paths isn't penalized for not using paths it never
        needed).
      - non_duplication_rate  : 1 - (exact-duplicate claim strings /
        total evidence) — real and deterministic, catches retrieval
        that fetched the same fact twice.
    """
    total_evidence = [ev for r in agent_results for ev in r.evidence]
    dispatched = len(agent_results)

    if not total_evidence:
        breakdown = {"is_heuristic": True, "note": "no evidence retrieved this run",
                     "evidence_relevance": 0.0, "retrieval_success_rate": 0.0,
                     "source_diversity": 0.0, "non_duplication_rate": 0.0,
                     "total_evidence_count": 0, "distinct_sources": 0}
        return 0.0, breakdown

    evidence_relevance = round(sum(ev.confidence for ev in total_evidence) / len(total_evidence), 3)
    successful_with_evidence = sum(1 for r in agent_results if r.success and r.evidence)
    retrieval_success_rate = round(successful_with_evidence / max(1, dispatched), 3)
    distinct_sources = len({ev.source for ev in total_evidence})
    source_diversity = round(min(1.0, distinct_sources / max(1, dispatched)), 3)
    distinct_claims = len({ev.claim for ev in total_evidence})
    non_duplication_rate = round(distinct_claims / len(total_evidence), 3)

    score = round(
        0.35 * evidence_relevance + 0.25 * retrieval_success_rate
        + 0.20 * source_diversity + 0.20 * non_duplication_rate, 3
    )
    breakdown = {
        "is_heuristic": True,
        "evidence_relevance": evidence_relevance,
        "retrieval_success_rate": retrieval_success_rate,
        "source_diversity": source_diversity,
        "non_duplication_rate": non_duplication_rate,
        "total_evidence_count": len(total_evidence),
        "distinct_sources": distinct_sources,
    }
    return score, breakdown


def compute_planning_efficiency(
    plan: ResearchPlan | None,
    agent_results: list[AgentResult],
    fused: FusedKnowledge | None,
    reasoning: ReasoningOutput | None,
    verification: VerificationResult | None,
    reflection: ReflectionResult | None,
    verification_loops: int,
    max_verification_loops: int,
) -> tuple[float, dict]:
    """
    Deterministic planning-efficiency score from this run's own plan +
    execution state. SubTask.status is declared in the model but never
    actually updated anywhere in this codebase (always "pending") — so
    task completion is inferred by cross-referencing plan.subtasks
    against real AgentResults (for dispatched/"gather" tasks) and
    against whether the corresponding pipeline artifact was actually
    produced (for the fuse/reason/verify/reflect "synthesis" tasks,
    which are plan entries but run as unconditional graph nodes, not
    dispatched agents).

    planning_efficiency = 0.40*completion_rate + 0.30*usefulness_rate
                           + 0.20*retry_efficiency + 0.10*dependency_integrity

      - completion_rate      : completed_tasks / total_planned_tasks
      - usefulness_rate      : useful gather tasks (succeeded AND
        returned >=1 evidence item) / total gather tasks — a task that
        "completed" but contributed nothing doesn't count as useful.
      - retry_efficiency     : 1 - (verification_loops / max_verification_loops)
        — 0 retries needed -> 1.0; hitting the retry cap -> 0.0.
      - dependency_integrity : fraction of declared depends_on
        references that point to a real subtask id in the same plan —
        a referential-integrity check (real, if unlikely to ever fail
        given this codebase's own planner) that guards against a future
        planner bug rather than something expected to vary run to run.

    parallelism_utilization and replanning_events are reported in the
    breakdown for observability but not folded into the score: this
    architecture always runs every independent task concurrently via
    asyncio.gather and never re-plans mid-run, so both are fixed
    structural properties of the current implementation, not a
    measured signal that varies run to run.
    """
    if plan is None or not plan.subtasks:
        return 0.0, {"note": "no plan available", "total_planned_tasks": 0}

    total_tasks = len(plan.subtasks)
    task_ids = {t.id for t in plan.subtasks}
    gather_tasks = [t for t in plan.subtasks if t.assigned_agent not in _SYNTHESIS_AGENTS]
    synthesis_tasks = [t for t in plan.subtasks if t.assigned_agent in _SYNTHESIS_AGENTS]
    results_by_task_id = {r.task_id: r for r in agent_results}

    completed_gather = sum(1 for t in gather_tasks
                            if (r := results_by_task_id.get(t.id)) is not None and r.success)
    failed_gather = sum(1 for t in gather_tasks
                         if (r := results_by_task_id.get(t.id)) is not None and not r.success)
    useful_gather = sum(1 for t in gather_tasks
                         if (r := results_by_task_id.get(t.id)) is not None and r.success and r.evidence)

    synthesis_artifact = {
        "fusion_engine": fused is not None,
        "reasoning_engine": reasoning is not None,
        "verification_agent": verification is not None,
        "reflection_agent": reflection is not None,
    }
    synthesis_done = sum(1 for t in synthesis_tasks if synthesis_artifact.get(t.assigned_agent, False))

    completed_tasks = completed_gather + synthesis_done
    completion_rate = round(completed_tasks / total_tasks, 3) if total_tasks else 0.0
    usefulness_rate = round(useful_gather / len(gather_tasks), 3) if gather_tasks else 1.0
    retry_efficiency = round(max(0.0, 1 - (verification_loops / max(1, max_verification_loops))), 3)

    dependency_refs = [dep for t in plan.subtasks for dep in t.depends_on]
    valid_refs = sum(1 for dep in dependency_refs if dep in task_ids)
    dependency_integrity = round(valid_refs / len(dependency_refs), 3) if dependency_refs else 1.0

    score = round(0.40 * completion_rate + 0.30 * usefulness_rate
                  + 0.20 * retry_efficiency + 0.10 * dependency_integrity, 3)

    independent_tasks = sum(1 for t in plan.subtasks if not t.depends_on)
    parallelism_utilization = round(independent_tasks / total_tasks, 3) if total_tasks else 0.0

    breakdown = {
        "total_planned_tasks": total_tasks,
        "completed_tasks": completed_tasks,
        "failed_tasks": failed_gather,
        "useful_tasks": useful_gather,
        "gather_task_count": len(gather_tasks),
        "completion_rate": completion_rate,
        "usefulness_rate": usefulness_rate,
        "retries": verification_loops,
        "retry_efficiency": retry_efficiency,
        "dependency_integrity": dependency_integrity,
        "parallelism_utilization": parallelism_utilization,
        "replanning_events": 0,  # not implemented in this architecture — reported honestly, not omitted
    }
    return score, breakdown


def compute_tool_usage_quality(tool_calls: list[ToolCallRecord]) -> tuple[float, dict]:
    """
    Deterministic tool-usage-quality score from this run's own
    ToolCallRecord log.

    tool_usage_quality = 0.40*success_rate + 0.20*timeout_penalty
                          + 0.20*appropriateness + 0.20*non_redundancy

      - success_rate    : successful_calls / total_calls
      - timeout_penalty : 1 - (timeout_calls / total_calls)
      - appropriateness : among calls made by an agent in
        _AGENT_EXPECTED_TOOL (the real, fixed agent->tool mapping
        specialists.py implements), the fraction that used that
        agent's documented tool. Calls from agents/tools this mapping
        doesn't cover are excluded from the ratio rather than guessed
        at — conservative by construction.
      - non_redundancy  : 1 - (repeated (tool_name, input_summary)
        pairs beyond the first occurrence / total_calls) — a real,
        deterministic proxy for unnecessary repeated calls with
        materially the same input, not a guess at intent.
    """
    if not tool_calls:
        return 1.0, {"note": "no tool calls made this run", "total_tool_calls": 0}

    total = len(tool_calls)
    successful = sum(1 for c in tool_calls if c.success)
    timeouts = sum(1 for c in tool_calls if c.error_category == "timeout")
    distinct_tools = len({c.tool_name for c in tool_calls})

    success_rate = round(successful / total, 3)
    timeout_penalty = round(1 - (timeouts / total), 3)

    covered_calls = [c for c in tool_calls if c.agent in _AGENT_EXPECTED_TOOL]
    if covered_calls:
        appropriate = sum(1 for c in covered_calls if c.tool_name == _AGENT_EXPECTED_TOOL[c.agent])
        appropriateness = round(appropriate / len(covered_calls), 3)
    else:
        appropriateness = 1.0  # nothing determinable from this mapping -> don't penalize

    seen: set[tuple[str, str]] = set()
    repeated = 0
    for c in tool_calls:
        key = (c.tool_name, c.input_summary)
        if key in seen:
            repeated += 1
        seen.add(key)
    non_redundancy = round(1 - (repeated / total), 3)

    score = round(0.40 * success_rate + 0.20 * timeout_penalty
                  + 0.20 * appropriateness + 0.20 * non_redundancy, 3)

    breakdown = {
        "total_tool_calls": total,
        "successful_calls": successful,
        "failed_calls": total - successful,
        "timeout_calls": timeouts,
        "distinct_tools_used": distinct_tools,
        "success_rate": success_rate,
        "timeout_penalty": timeout_penalty,
        "appropriateness": appropriateness,
        "appropriateness_calls_evaluated": len(covered_calls),
        "non_redundancy": non_redundancy,
        "repeated_calls": repeated,
    }
    return score, breakdown


def compute_cost_usd(model_name: str, usage: dict | None) -> float:
    if not usage or usage.get("input_tokens", 0) == 0 and usage.get("output_tokens", 0) == 0:
        return 0.0
    input_rate, output_rate = _DEFAULT_PRICING
    for key, rates in PRICING_PER_MILLION.items():
        if key in model_name:
            input_rate, output_rate = rates
            break
    cost = (usage.get("input_tokens", 0) / 1_000_000 * input_rate
            + usage.get("output_tokens", 0) / 1_000_000 * output_rate)
    return round(cost, 6)


def compute_cumulative_usage(llm_calls: list[LLMCallRecord]) -> tuple[float, int, int]:
    """Sums cost/tokens across every LLM call this run made (each
    call's own cost_usd was already computed per-call, via
    compute_cost_usd, at the point the LLMCallRecord was created — see
    graph.py:node_reason). A run with zero LLM calls (stub runs — see
    reasoning.py/tree_of_thoughts.py, both short-circuit before calling
    llm.complete() for stub:deterministic) correctly sums to zero
    rather than erroring or fabricating a value."""
    total_cost = round(sum(c.cost_usd for c in llm_calls), 6)
    total_input = sum(c.input_tokens for c in llm_calls)
    total_output = sum(c.output_tokens for c in llm_calls)
    return total_cost, total_input, total_output


def evaluate(
    reasoning: ReasoningOutput,
    fused: FusedKnowledge,
    llm_calls: list[LLMCallRecord],
    latency_ms: int,
    *,
    agent_results: list[AgentResult] | None = None,
    tool_calls: list[ToolCallRecord] | None = None,
    plan: ResearchPlan | None = None,
    verification: VerificationResult | None = None,
    reflection: ReflectionResult | None = None,
    verification_loops: int = 0,
    max_verification_loops: int = 2,
) -> tuple[EvalScores, dict]:
    """
    Returns (EvalScores, breakdown) — breakdown carries the real
    intermediate signals behind retrieval_quality/planning_efficiency/
    tool_usage_quality/citation_accuracy for transparency (surfaced via
    PipelineState.eval_breakdown to /metrics and the dashboard).

    agent_results/tool_calls/plan/verification/reflection/
    verification_loops/max_verification_loops are keyword-only with
    None/0 defaults so existing callers passing only the original 4
    positional args keep working — they just get 0.0-scored, honestly-
    labeled retrieval/planning/tool metrics rather than a crash.
    """
    agent_results = agent_results or []
    tool_calls = tool_calls or []

    faithfulness, hallucination_rate = compute_faithfulness(reasoning, fused)
    citation_accuracy, citation_breakdown = compute_citation_accuracy(reasoning, fused)
    cost, input_tokens, output_tokens = compute_cumulative_usage(llm_calls)
    retrieval_quality, retrieval_breakdown = compute_retrieval_quality(agent_results)
    planning_efficiency, planning_breakdown = compute_planning_efficiency(
        plan, agent_results, fused, reasoning, verification, reflection,
        verification_loops, max_verification_loops,
    )
    tool_usage_quality, tool_breakdown = compute_tool_usage_quality(tool_calls)

    scores = EvalScores(
        faithfulness=faithfulness,
        hallucination_rate=hallucination_rate,
        citation_accuracy=citation_accuracy,
        retrieval_quality=retrieval_quality,
        planning_efficiency=planning_efficiency,
        tool_usage_quality=tool_usage_quality,
        latency_ms=latency_ms,
        cost_usd=cost,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=input_tokens + output_tokens,
        llm_call_count=len(llm_calls),
    )
    breakdown = {
        "citation_accuracy": citation_breakdown,
        "retrieval_quality": retrieval_breakdown,
        "planning_efficiency": planning_breakdown,
        "tool_usage_quality": tool_breakdown,
    }
    return scores, breakdown


_DETERMINISTIC_MODEL_PREFIXES = ("stub:deterministic", "template:deterministic")


def _run_used_real_inference(result: dict) -> bool:
    """Same rule as the per-run quality gate (app/api/main.py, N3). Runs
    recorded before the gate existed fall back to the model label, where an
    empty, stub or template label never counts as real inference."""
    gate = result.get("quality_gate")
    if isinstance(gate, dict) and "llm_inference_succeeded" in gate:
        return bool(gate["llm_inference_succeeded"])
    model_used = result.get("reasoning_model_used") or ""
    return bool(model_used) and not model_used.startswith(_DETERMINISTIC_MODEL_PREFIXES) and "failed" not in model_used


def compute_fleet_stats(jobs: list[ResearchJob]) -> dict:
    """
    Cross-run aggregate stats — every per-run metric above (faithfulness,
    citation_accuracy, ...) describes ONE run; nothing in this codebase
    previously summarized run outcomes ACROSS runs (e.g. "what fraction
    of submitted research requests actually complete"), even though
    JobStore already persists everything needed to compute that for
    real. Pure aggregation over each job's own already-computed,
    already-stored result — no new instrumentation, no synthetic
    numbers, and jobs still queued/running are counted for completion
    rate but excluded from the qualitative averages below (there's
    nothing to average yet).

    Returns real 0/0-safe aggregates:
      - total_runs, completed, failed, in_progress
      - completion_rate      : completed / (completed + failed) — in-
        progress runs excluded since their outcome isn't decided yet
      - avg_confidence       : mean ReflectionResult.final_confidence
        across completed runs
      - verification_pass_rate: fraction of completed runs where every
        reasoning claim was grounded (VerificationResult.all_claims_supported)
      - avg_evidence_count   : mean number of evidence items gathered
      - avg_latency_ms       : mean eval_scores.latency_ms
      - real_llm_inference_rate: fraction of completed runs where
        reasoning actually came from a live LLM rather than the
        labeled deterministic template — the same distinction
        reasoning_model_used already makes per-run, summarized here.
    """
    total = len(jobs)
    completed = [j for j in jobs if j.status == JobStatus.COMPLETED and j.result]
    failed = [j for j in jobs if j.status == JobStatus.FAILED]
    in_progress = [j for j in jobs if j.status in (JobStatus.QUEUED, JobStatus.RUNNING)]

    decided = len(completed) + len(failed)
    completion_rate = round(len(completed) / decided, 3) if decided else None

    if not completed:
        return {
            "total_runs": total, "completed": len(completed), "failed": len(failed),
            "in_progress": len(in_progress), "completion_rate": completion_rate,
            "avg_confidence": None, "verification_pass_rate": None,
            "avg_evidence_count": None, "avg_latency_ms": None,
            "real_llm_inference_rate": None,
        }

    confidences = [j.result.get("confidence") for j in completed if j.result.get("confidence") is not None]
    verified = [j for j in completed if (j.result.get("verification") or {}).get("all_claims_supported")]
    evidence_counts = [len(j.result.get("evidence") or []) for j in completed]
    latencies = [(j.result.get("eval_scores") or {}).get("latency_ms") for j in completed]
    latencies = [lm for lm in latencies if lm is not None]
    real_inference = [j for j in completed if _run_used_real_inference(j.result)]

    return {
        "total_runs": total,
        "completed": len(completed),
        "failed": len(failed),
        "in_progress": len(in_progress),
        "completion_rate": completion_rate,
        "avg_confidence": round(sum(confidences) / len(confidences), 3) if confidences else None,
        "verification_pass_rate": round(len(verified) / len(completed), 3),
        "avg_evidence_count": round(sum(evidence_counts) / len(evidence_counts), 2),
        "avg_latency_ms": round(sum(latencies) / len(latencies)) if latencies else None,
        "real_llm_inference_rate": round(len(real_inference) / len(completed), 3),
    }
