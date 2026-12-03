"""
SYNQ — Autonomous Multi-Agent Research Engine.

FastAPI layer. Run locally with:

    uvicorn app.api.main:app --reload

Then POST to /research or open /docs for the interactive Swagger UI.

SYNQ Phase 2 — asynchronous research API: POST /research creates a job
and returns run_id immediately (202 Accepted); the actual LangGraph run
executes in a background task, updating a JobStore row in place
(queued -> running -> completed/failed, with a real current_stage/
progress reported via run_pipeline's on_stage callback) so a client
polls GET /research/{run_id}/status rather than blocking the HTTP
worker for the whole research run. /report, /evidence, /metrics,
/trace all return 409 (not a lie dressed as 200) if the run hasn't
completed yet — they don't fabricate partial results.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import time
import uuid
from contextlib import asynccontextmanager
from typing import Literal

from dotenv import load_dotenv
from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    File,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.adapters.document_store import get_document_store
from app.adapters.job_store import (
    PLAN_EXPIRED_ERROR,
    STALE_JOB_ERROR,
    get_job_store,
    plan_expiry_cutoff,
    stale_job_minutes,
)
from app.adapters.llm import describe_configured_llm, get_llm  # noqa: F401  (get_llm: patched by tests)
from app.adapters.memory_store import get_memory_store
from app.adapters.trace_store import get_trace_store
from app.api.dashboard import INDEX_HTML, STATIC_DIR
from app.api.security import (
    ADMIN_NAME,
    Caller,
    enforce_concurrency_cap,
    enforce_rate_limit,
    enforce_run_creation_limits,
    require_admin_key,
    require_api_key,
)
from app.core import clarify, evaluation, planner
from app.core import export as report_export
from app.core.documents import MAX_UPLOAD_BYTES, DocumentError, safe_display_name
from app.core.documents import extract as extract_document
from app.core.fusion import NEGATIVE_MARKERS, POSITIVE_MARKERS, extract_keywords
from app.core.graph import preview_plan, run_pipeline
from app.core.models import JobStatus, PipelineState, ResearchJob
from app.tools.search_providers import describe_providers


def _is_test_environment() -> bool:
    return bool(os.environ.get("PYTEST_CURRENT_TEST")) or os.environ.get("SYNQ_ENV") == "test"


def load_env_for_serving() -> bool:
    """Loads a local `.env` into the process environment, but only when the
    app is actually being served — never at import time and never under
    tests, so importing this module can't pull real provider keys into a
    test process. Returns whether `.env` loading was attempted."""
    if _is_test_environment():
        return False
    load_dotenv()
    return True


def recover_stale_jobs() -> int:
    """#28: runs left queued/running by a restart are marked failed at
    startup instead of staying 'running' forever."""
    count = get_job_store().recover_stale(stale_job_minutes())
    if count:
        logging.getLogger(__name__).warning("marked %d stale job(s) as failed: %s", count, STALE_JOB_ERROR)
    return count


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    load_env_for_serving()
    recover_stale_jobs()
    yield


app = FastAPI(
    title="SYNQ",
    description="SYNQ — Autonomous Multi-Agent Research Engine. Coordinates specialized "
                 "agents, retrieval, a knowledge graph, reasoning, verification, and "
                 "reflection: intent -> plan -> parallel agents -> fusion -> reasoning -> "
                 "verification -> reflection -> memory -> report.",
    version="0.4.0",
    lifespan=_lifespan,
)


class ResearchRequest(BaseModel):
    # max_length bounds are a basic API-hygiene guard (a multi-megabyte
    # query would flow unbounded into tokenization, LLM prompts, and
    # every downstream retrieval/fusion step) — generous enough for any
    # real research question. FastAPI turns a violation into a 422 with
    # no extra code here.
    query: str = Field(..., min_length=1, max_length=4000)
    user_id: str = Field(default="anonymous", max_length=200)
    # Phase 3 (F): "plan" stops after planning (status awaiting_approval)
    # until POST /research/{id}/approve; "auto" runs straight through.
    mode: Literal["auto", "plan"] = "auto"


class ApprovalRequest(BaseModel):
    answers: dict[str, str] = Field(default_factory=dict, max_length=clarify.MAX_QUESTIONS)
    agents: list[str] | None = Field(default=None, max_length=len(planner.AGENT_NAMES))


MAX_ANSWER_CHARS = 500


class StatusResponse(BaseModel):
    run_id: str
    status: JobStatus
    progress: float
    current_stage: str | None
    error: str | None
    quality_passed: bool | None = None


def _evidence_stance(claim: str, cluster: str, contradictions: list[str]) -> str:
    """Derives a supporting/contradicting/neutral badge for one evidence
    item from signals the pipeline already computes (fusion.py's own
    positive/negative-framing markers and its contradiction list) rather
    than inventing a new classification — 'neutral' when neither signal
    fires, not a forced binary."""
    tokens = set(extract_keywords(claim))
    cluster_disputed = any(cluster in c for c in contradictions)
    if tokens & NEGATIVE_MARKERS and cluster_disputed:
        return "contradicting"
    if tokens & POSITIVE_MARKERS:
        return "supporting"
    return "neutral"


def _build_result(state: PipelineState) -> dict:
    fused = state.fused_knowledge
    contradictions = fused.contradictions if fused else []
    evidence = [
        {"citation_id": f"E{i+1}", "cluster": cluster, "claim": e.claim, "source": e.source,
         "source_detail": e.source_detail, "confidence": e.confidence, "agent": e.agent,
         "stance": _evidence_stance(e.claim, cluster, contradictions),
         "document_id": e.document_id or None}  # Phase 3 (C): set for user_document items
        for i, (cluster, e) in enumerate(
            (cluster, e) for cluster, evs in (fused.clusters.items() if fused else []) for e in evs
        )
    ]
    agent_calls = [
        {"agent": r.agent_name, "task_id": r.task_id, "success": r.success,
         "evidence_count": len(r.evidence), "latency_ms": r.latency_ms, "error": r.error}
        for r in state.agent_results
    ]
    tool_calls = [
        {"tool_name": t.tool_name, "agent": t.agent, "task_id": t.task_id,
         "latency_ms": t.latency_ms, "success": t.success, "error_category": t.error_category}
        for t in state.tool_calls
    ]
    llm_calls = [
        {"model": c.model, "stage": c.stage, "input_tokens": c.input_tokens,
         "output_tokens": c.output_tokens, "cost_usd": c.cost_usd}
        for c in state.llm_calls
    ]
    plan = None
    if state.plan:
        plan = {
            "goal": state.plan.goal,
            "subtasks": [
                {"id": t.id, "description": t.description, "assigned_agent": t.assigned_agent,
                 "depends_on": t.depends_on, "status": t.status}
                for t in state.plan.subtasks
            ],
        }
    provider_error = state.reasoning.provider_error if state.reasoning else None
    llm_inference_succeeded = _llm_inference_succeeded(state)

    # #8: only a real LLM entailment check can verify grounding; the keyword
    # heuristic is "consistent with evidence" at best.
    verification_method = state.verification.verification_method if state.verification else None
    grounding_verified = bool(
        state.verification and state.verification.all_claims_supported
        and verification_method == "llm_entailment"
    )
    faithfulness = state.eval_scores.faithfulness if state.eval_scores else None
    citation_accuracy = state.eval_scores.citation_accuracy if state.eval_scores else None

    quality_passed = (
        bool(state.final_report_markdown)
        and llm_inference_succeeded
        and grounding_verified
        and (faithfulness is None or faithfulness >= 0.50)
    )

    quality_gate = {
        "passed": quality_passed,
        "workflow_completed": bool(state.final_report_markdown),
        "llm_inference_succeeded": llm_inference_succeeded,
        "provider_error": provider_error,
        "grounding_verified": grounding_verified,
        "verification_method": verification_method,
        "faithfulness": faithfulness,
        "citation_accuracy": citation_accuracy,
    }

    return {
        "final_report_markdown": state.final_report_markdown,
        "verification_loops": state.verification_loops,
        "confidence": state.reflection.final_confidence if state.reflection else 0.0,
        "reasoning_model_used": state.reasoning.model_used if state.reasoning else "",
        "reasoning_strategy": state.reasoning_strategy,
        "tot_branch_scores": state.tot_branch_scores,
        "eval_scores": state.eval_scores.model_dump() if state.eval_scores else None,
        "eval_breakdown": state.eval_breakdown,  # real intermediate signals behind eval_scores — see evaluation.evaluate()
        "context_stats": state.context_stats,  # evidence-selection stats for the reasoning LLM calls — see context_selection.py
        "llm_usage": state.llm_usage,  # most-recent-call-only; see llm_calls/eval_scores for cumulative totals
        "llm_calls": llm_calls,
        "node_timings_ms": state.node_timings_ms,
        "tool_call_count": len(state.tool_calls),
        "plan": plan,
        "agent_calls": agent_calls,
        "agent_attempts": state.agent_attempts,  # per-attempt query + agent stats (#22)
        "relevance": state.relevance_stats,  # #7: relevance_method, kept/dropped counts
        "tool_calls": tool_calls,
        "evidence": evidence,
        "agreements": fused.agreements if fused else [],
        "contradictions": contradictions,
        "verification": state.verification.model_dump() if state.verification else None,
        "reflection": state.reflection.model_dump() if state.reflection else None,
        "memories_retrieved": [m.model_dump() for m in state.retrieved_memories],
        "semantic_memories_consolidated": state.semantic_memories_consolidated,
        "quality_gate": quality_gate,
    }


_DETERMINISTIC_MODEL_PREFIXES = ("stub:deterministic", "template:deterministic")


def _llm_inference_succeeded(state: PipelineState) -> bool:
    """Whether this run's reasoning really came from an LLM — derived from
    what the run itself recorded, never from a fresh get_llm() call (which
    reflects current config, not the run). The deterministic stub/template
    fallback is honest but is not inference, so it never counts (N3)."""
    if state.reasoning is None:
        return False
    model_used = state.reasoning.model_used or ""
    if not model_used or model_used.startswith(_DETERMINISTIC_MODEL_PREFIXES) or "failed" in model_used:
        return False
    if state.reasoning.provider_error:
        return False
    if state.llm_calls and all(c.model.startswith(_DETERMINISTIC_MODEL_PREFIXES) for c in state.llm_calls):
        return False
    return True


def _execute_research_job(run_id: str, query: str, user_id: str, allowed_agents: list[str] | None = None,
                          plan_review: dict | None = None) -> None:
    """Runs in a FastAPI BackgroundTask (a Starlette threadpool worker),
    outside the request/response cycle — the HTTP worker that handled
    POST /research is already free by the time this executes.
    Plan mode (F): `allowed_agents` is the approved agent set and
    `plan_review` (plan, questions, answers) is kept in the result."""
    job_store = get_job_store()
    job_store.mark_running(run_id)
    try:
        state = run_pipeline(query, user_id=user_id, run_id=run_id,
                              on_stage=lambda stage: job_store.update_stage(run_id, stage),
                              on_event=lambda kind, data: job_store.add_event(run_id, kind, data),
                              allowed_agents=allowed_agents)
        result = _build_result(state)
        if plan_review is not None:
            result["plan_review"] = plan_review
        provider_err = state.reasoning.provider_error if state.reasoning else None
        job_store.mark_completed(run_id, result, error=provider_err)
    except Exception as e:  # a failed run is a structured error state, not a crashed process
        job_store.mark_failed(run_id, f"{type(e).__name__}: {e}")


def _owned_job(run_id: str, caller: Caller) -> ResearchJob:
    """#15: a run the caller doesn't own is reported as not found (404), so
    other users' run ids can't be probed."""
    job_store = get_job_store()
    job = job_store.get(run_id)
    if job is None or not caller.can_see(job.user_id):
        raise HTTPException(status_code=404, detail=f"no run found for run_id={run_id}")
    if job.status == JobStatus.AWAITING_APPROVAL and job.created_at < plan_expiry_cutoff():
        # Phase 3 (F), self-review finding 8: startup recovery is not the only
        # place a plan expires; any read of an over-24 h plan expires it.
        job_store.mark_failed(run_id, PLAN_EXPIRED_ERROR)
        job = job_store.get(run_id)
    return job


def _require_completed(run_id: str, caller: Caller) -> ResearchJob:
    job = _owned_job(run_id, caller)
    if job.status != JobStatus.COMPLETED:
        raise HTTPException(status_code=409,
                             detail=f"run_id={run_id} is '{job.status.value}', not completed yet")
    return job


@app.get("/", include_in_schema=False)
def root() -> RedirectResponse:
    """The public root has no content of its own — the dashboard is the
    actual landing experience, so this is a plain redirect rather than a
    duplicate or a 404 a first-time visitor would hit."""
    return RedirectResponse(url="/dashboard")


@app.get("/health")
def health() -> dict:
    """Liveness plus the configured LLM backend (#5). Built from config only:
    no provider client is created and no network call is made per check.
    Phase 3 (B): also lists the enabled and skipped search providers."""
    return {"status": "ok", **describe_configured_llm(), "search_providers": describe_providers()}


_run_creation_lock = threading.Lock()
# Queued/running rows older than this don't count toward the concurrency
# cap, so a crash or redeploy that strands rows can't lock everyone out.
ACTIVE_JOB_MAX_AGE_MINUTES = 30


@app.post("/research", response_model=ResearchJob, status_code=202)
def create_research(req: ResearchRequest, background_tasks: BackgroundTasks, request: Request,
                    caller: Caller = Depends(require_api_key)) -> ResearchJob:
    if not req.query.strip():
        raise HTTPException(status_code=400, detail="query must not be empty")
    # #15: a user key's name IS the caller's user_id; any user_id in the body
    # is ignored. The admin key (and auth-disabled local dev) may set user_id
    # explicitly; the admin otherwise runs as "admin".
    if not caller.is_admin:
        user_id = caller.user_id
    elif caller.user_id == ADMIN_NAME:
        user_id = req.user_id if "user_id" in req.model_fields_set else ADMIN_NAME
    else:
        user_id = req.user_id

    if req.mode == "plan":
        return _create_plan_run(req, user_id, request)
    job_store = get_job_store()
    # Count-then-create under one lock so concurrent POSTs (FastAPI runs
    # sync routes in a threadpool) can't both pass the concurrency cap.
    # Per process only; several ECS tasks each enforce their own cap.
    with _run_creation_lock:
        active = job_store.count_active(max_age_minutes=ACTIVE_JOB_MAX_AGE_MINUTES)
        enforce_run_creation_limits(request, active_jobs=active)
        run_id = uuid.uuid4().hex[:10]
        job = job_store.create(run_id, req.query, user_id)
    background_tasks.add_task(_execute_research_job, run_id, req.query, user_id)
    return job


def _create_plan_run(req: ResearchRequest, user_id: str, request: Request) -> ResearchJob:
    """Phase 3 (F): plans the run (intent + plan only, no agents) and stores
    it as awaiting_approval with the proposed agents and up to three
    clarifying questions. The per-client rate limit applies now; the
    concurrency cap applies only once the run is approved."""
    enforce_rate_limit(request)
    state = preview_plan(req.query, user_id=user_id)
    agents = [t.assigned_agent for t in state.plan.subtasks if t.assigned_agent in planner.AGENT_NAMES]
    plan = {"goal": state.plan.goal,
            "subtasks": [{"id": t.id, "description": t.description, "assigned_agent": t.assigned_agent,
                          "depends_on": t.depends_on} for t in state.plan.subtasks]}
    summary = "; ".join(t.description for t in state.plan.subtasks)
    questions, source = clarify.clarifying_questions(req.query, summary, llm=get_llm())
    plan_review = {"plan": plan, "proposed_agents": agents, "clarifying_questions": questions,
                   "question_source": source, "intent": state.intent.primary_type.value,
                   "planned_at": state.started_at}
    run_id = uuid.uuid4().hex[:10]
    return get_job_store().create(run_id, req.query, user_id, status=JobStatus.AWAITING_APPROVAL,
                                  result={"plan_review": plan_review})


@app.post("/research/{run_id}/approve", response_model=ResearchJob, status_code=202)
def approve_research_plan(run_id: str, body: ApprovalRequest, background_tasks: BackgroundTasks,
                          caller: Caller = Depends(require_api_key)) -> ResearchJob:
    """Phase 3 (F): starts a plan-mode run. `answers` (keyed by question id)
    are appended to the query context; `agents` must be a non-empty subset
    of the proposed agents (default: all of them)."""
    job = _owned_job(run_id, caller)
    if job.status != JobStatus.AWAITING_APPROVAL:
        if job.error == PLAN_EXPIRED_ERROR:
            raise HTTPException(status_code=409, detail=PLAN_EXPIRED_ERROR)
        raise HTTPException(status_code=409, detail=f"run_id={run_id} is '{job.status.value}', not awaiting approval")
    review = dict((job.result or {}).get("plan_review") or {})
    proposed = review.get("proposed_agents") or []
    questions = review.get("clarifying_questions") or []
    agents = proposed if body.agents is None else list(dict.fromkeys(body.agents))
    if not agents or not set(agents) <= set(proposed):
        raise HTTPException(status_code=422,
                            detail=f"agents must be a non-empty subset of the proposed agents: {proposed}")
    unknown = set(body.answers) - {q["id"] for q in questions}
    if unknown:
        raise HTTPException(status_code=422, detail=f"unknown question id(s): {sorted(unknown)}")
    if any(len(a) > MAX_ANSWER_CHARS for a in body.answers.values()):
        raise HTTPException(status_code=422, detail=f"answers are limited to {MAX_ANSWER_CHARS} characters")

    job_store = get_job_store()
    if job.created_at < plan_expiry_cutoff():
        job_store.mark_failed(run_id, PLAN_EXPIRED_ERROR)
        raise HTTPException(status_code=409, detail=PLAN_EXPIRED_ERROR)
    query = clarify.query_with_answers(job.query, questions, body.answers)
    review.update({"answers": {k: v.strip() for k, v in body.answers.items() if v.strip()},
                   "approved_agents": agents, "researched_query": query})
    # The concurrency cap applies from approval on, like any queued run.
    with _run_creation_lock:
        enforce_concurrency_cap(job_store.count_active(max_age_minutes=ACTIVE_JOB_MAX_AGE_MINUTES))
        if not job_store.approve(run_id, {"plan_review": review}):
            raise HTTPException(status_code=409, detail=f"run_id={run_id} was already approved or removed")
    background_tasks.add_task(_execute_research_job, run_id, query, job.user_id, agents, review)
    return job_store.get(run_id)


@app.get("/research/{run_id}", response_model=ResearchJob)
def get_research(run_id: str, caller: Caller = Depends(require_api_key)) -> ResearchJob:
    return _owned_job(run_id, caller)


@app.get("/research/{run_id}/status", response_model=StatusResponse)
def get_research_status(run_id: str, caller: Caller = Depends(require_api_key)) -> StatusResponse:
    job = _owned_job(run_id, caller)
    quality_passed = None
    if job.result and isinstance(job.result, dict):
        qg = job.result.get("quality_gate")
        if isinstance(qg, dict):
            quality_passed = qg.get("passed")
    return StatusResponse(
        run_id=job.run_id,
        status=job.status,
        progress=job.progress,
        current_stage=job.current_stage,
        error=job.error,
        quality_passed=quality_passed,
    )


@app.get("/research/{run_id}/report")
def get_research_report(run_id: str, caller: Caller = Depends(require_api_key)) -> dict:
    job = _require_completed(run_id, caller)
    return {"run_id": run_id, "final_report_markdown": job.result["final_report_markdown"],
            "confidence": job.result["confidence"], "reasoning_model_used": job.result["reasoning_model_used"]}


@app.get("/research/{run_id}/export")
def export_research_report(run_id: str, format: str = Query("md", pattern="^(md|docx|pdf)$"),
                           caller: Caller = Depends(require_api_key)) -> Response:
    """Phase 3 (E): the completed report as Markdown (the stored report as
    is), Word or PDF. The download filename comes from the run id only."""
    job = _require_completed(run_id, caller)
    media_type, _ = report_export.FORMATS[format]
    body = report_export.export(job, format)
    name = report_export.filename(job.run_id, format)
    return Response(content=body, media_type=media_type,
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/research/{run_id}/evidence")
def get_research_evidence(run_id: str, caller: Caller = Depends(require_api_key)) -> dict:
    job = _require_completed(run_id, caller)
    return {"run_id": run_id, "evidence": job.result["evidence"],
            "agreements": job.result["agreements"], "contradictions": job.result["contradictions"]}


@app.get("/research/{run_id}/metrics")
def get_research_metrics(run_id: str, caller: Caller = Depends(require_api_key)) -> dict:
    job = _require_completed(run_id, caller)
    r = job.result
    return {"run_id": run_id, "eval_scores": r["eval_scores"], "eval_breakdown": r["eval_breakdown"],
            "context_stats": r["context_stats"],
            "llm_usage": r["llm_usage"], "llm_calls": r["llm_calls"], "node_timings_ms": r["node_timings_ms"],
            "tool_call_count": r["tool_call_count"], "verification_loops": r["verification_loops"],
            "reasoning_strategy": r["reasoning_strategy"],
            "memories_retrieved_count": len(r["memories_retrieved"]),
            "semantic_memories_consolidated": r["semantic_memories_consolidated"]}


@app.delete("/research/{run_id}", status_code=204)
def delete_research(run_id: str, _caller: Caller = Depends(require_admin_key)) -> Response:
    """Permanently removes one research run (and its trace, if any) —
    the frontend's history delete feature. Validates the id exists
    first (404, not a silent no-op) and touches only that run's own
    rows; every other run, and the job/trace stores themselves, are
    unaffected."""
    job_store = get_job_store()
    if job_store.get(run_id) is None:
        raise HTTPException(status_code=404, detail=f"no run found for run_id={run_id}")
    # #14: dependent data first, the job row last, so a failure part-way
    # leaves the run visible (and deletable again) instead of orphaning
    # its memories behind an already-deleted job.
    get_memory_store().remove_run(run_id)
    get_trace_store().delete(run_id)
    job_store.delete(run_id)
    return Response(status_code=204)


@app.get("/research/{run_id}/trace")
def get_trace(run_id: str, caller: Caller = Depends(require_api_key)) -> dict:
    """Full observability trace: per-node latency, every agent/tool call and
    its outcome, verification loop count, and eval scores — real data
    captured during that run, not reconstructed after the fact."""
    job = get_job_store().get(run_id)
    if job is not None and not caller.can_see(job.user_id):
        raise HTTPException(status_code=404, detail=f"No trace found for run_id={run_id}")
    if job is None and not caller.is_admin:
        # A trace with no job row has no known owner: admin only.
        raise HTTPException(status_code=404, detail=f"No trace found for run_id={run_id}")
    trace = get_trace_store().get(run_id)
    if trace is not None:
        return trace

    if job is not None and job.status in (JobStatus.QUEUED, JobStatus.RUNNING):
        raise HTTPException(status_code=409,
                             detail=f"run_id={run_id} is '{job.status.value}'; trace isn't available until it completes")
    raise HTTPException(status_code=404, detail=f"No trace found for run_id={run_id}")


# Phase 3 (D): live progress over Server-Sent Events. The events come from
# the job store (written by the pipeline's progress sink), so any API task
# can serve the stream of a run another task is executing.
SSE_POLL_SECONDS = 0.5
SSE_HEARTBEAT_SECONDS = 15.0
# A stream ends after this long even if the run hasn't (e.g. a run stranded
# as "running" by a dead task): a `timeout` event, then the stream closes and
# the dashboard falls back to polling (self-review finding 7).
SSE_MAX_SECONDS = 3600.0


def _sse(event: str, data: dict, event_id: int | None = None) -> str:
    head = f"id: {event_id}\n" if event_id is not None else ""
    return f"{head}event: {event}\ndata: {json.dumps(data)}\n\n"


def _final_event(job: ResearchJob) -> str | None:
    """The closing event for a run that has stopped moving, else None."""
    if job.status == JobStatus.COMPLETED:
        quality = (job.result or {}).get("quality_gate") or {}
        return _sse("done", {"run_id": job.run_id, "status": job.status.value,
                             "quality_passed": quality.get("passed"), "error": job.error})
    if job.status in (JobStatus.FAILED, JobStatus.CANCELLED):
        return _sse("failed", {"run_id": job.run_id, "status": job.status.value, "error": job.error})
    if job.status == JobStatus.AWAITING_APPROVAL:
        # Nothing happens until a person approves the plan (up to 24 h), so
        # the stream closes; the client reconnects after approving.
        return _sse("awaiting_approval", {"run_id": job.run_id, "status": job.status.value})
    return None


@app.get("/research/{run_id}/events")
async def stream_research_events(run_id: str, request: Request,
                                 caller: Caller = Depends(require_api_key)) -> StreamingResponse:
    """text/event-stream: every stage start/finish and agent completion
    recorded so far, then new ones as they happen, a heartbeat every 15 s
    while nothing happens, and a final `done` or `failed` event before the
    stream closes. A reconnecting client may send Last-Event-ID to resume."""
    await run_in_threadpool(_owned_job, run_id, caller)  # 404 for unknown / not yours
    try:
        last_seq = max(int(request.headers.get("last-event-id", "0")), 0)
    except ValueError:
        last_seq = 0

    async def events():
        nonlocal last_seq
        store = get_job_store()
        last_sent = started = time.monotonic()
        while True:
            # Status first, then events: everything a finished run will ever
            # emit is already stored by the time its status is terminal.
            job = await run_in_threadpool(store.get, run_id)
            if job is None:  # deleted mid-stream
                yield _sse("failed", {"run_id": run_id, "status": "deleted", "error": "run was deleted"})
                return
            for ev in await run_in_threadpool(store.list_events, run_id, last_seq):
                last_seq = ev["seq"]
                yield _sse(ev["type"], {**ev["data"], "at": ev["at"]}, ev["seq"])
                last_sent = time.monotonic()
            final = _final_event(job)
            if final:
                yield final
                return
            if time.monotonic() - last_sent >= SSE_HEARTBEAT_SECONDS:
                yield _sse("heartbeat", {"run_id": run_id, "status": job.status.value})
                last_sent = time.monotonic()
            if time.monotonic() - started >= SSE_MAX_SECONDS:
                yield _sse("timeout", {"run_id": run_id, "status": job.status.value,
                                       "detail": "stream lifetime reached; reconnect or poll /status"})
                return
            if await request.is_disconnected():
                return
            await asyncio.sleep(SSE_POLL_SECONDS)

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/runs")
def list_runs(limit: int = Query(20, ge=1, le=100), caller: Caller = Depends(require_api_key)) -> list[dict]:
    """Recent runs summary (any status) — powers the /dashboard view. Only
    the caller's own runs; the admin key sees everyone's (#15)."""
    scope = None if caller.is_admin else caller.user_id
    return [j.model_dump() for j in get_job_store().list_recent(limit=limit, user_id=scope)]


@app.get("/stats")
def fleet_stats(limit: int = Query(50, ge=1, le=100), caller: Caller = Depends(require_api_key)) -> dict:
    """Cross-run aggregate stats over the last `limit` runs — completion
    rate, verification pass rate, average confidence/evidence/latency,
    and what fraction of completed runs used real LLM inference versus
    the labeled deterministic fallback. Pure aggregation over each run's
    own already-computed result (see evaluation.compute_fleet_stats) —
    no new instrumentation, nothing synthetic."""
    scope = None if caller.is_admin else caller.user_id
    jobs = get_job_store().list_recent(limit=limit, user_id=scope)
    return evaluation.compute_fleet_stats(jobs)


# --- Phase 3 (C): uploaded documents, a private knowledge base per user --------------

@app.post("/documents", status_code=201)
async def upload_document(file: UploadFile = File(...), caller: Caller = Depends(require_api_key)) -> dict:
    """Accepts .txt, .md, .pdf or .docx (detected from the bytes, not the
    name), at most 10 MB / 300 PDF pages. Only the extracted text is kept,
    as chunks owned by the caller; the file itself is never written to disk
    under its own name. 413 too large, 415 wrong type, 422 unreadable."""
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    try:
        doc = await run_in_threadpool(extract_document, data)
        return await run_in_threadpool(get_document_store().add, caller.user_id,
                                       safe_display_name(file.filename), len(data), doc)
    except DocumentError as e:
        raise HTTPException(status_code=e.status, detail=e.message) from None


# Multipart overhead allowed on top of the file itself.
UPLOAD_BODY_SLACK_BYTES = 64 * 1024


class _RejectOversizedUploads:
    """FastAPI parses a multipart body (spooling files to disk) before it
    runs the auth dependency or the route, so an upload whose declared
    Content-Length is over the limit is refused here, before any of it is
    read. Plain ASGI (not BaseHTTPMiddleware), so streamed responses such
    as the SSE events route pass through untouched."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["method"] == "POST" and scope["path"] == "/documents":
            headers = dict(scope.get("headers") or [])
            try:
                declared = int(headers.get(b"content-length", b"0"))
            except ValueError:
                declared = 0
            if declared > MAX_UPLOAD_BYTES + UPLOAD_BODY_SLACK_BYTES:
                from fastapi.responses import JSONResponse
                response = JSONResponse(status_code=413, content={"detail": "file too large: the limit is 10 MB"})
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


app.add_middleware(_RejectOversizedUploads)

# Review item #20: the dashboard's CSS/JS are plain files under app/static/.
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/documents")
def list_documents(caller: Caller = Depends(require_api_key)) -> list[dict]:
    """The caller's own documents; the admin key sees everyone's."""
    return get_document_store().list(None if caller.is_admin else caller.user_id)


@app.delete("/documents/{doc_id}", status_code=204)
def delete_document(doc_id: str, caller: Caller = Depends(require_api_key)) -> Response:
    """Owner or admin. Removes every chunk of the document. Another user's
    document is reported as not found (404), like runs (#15)."""
    store = get_document_store()
    doc = store.get(doc_id)
    if doc is None or not caller.can_see(doc["user_id"]):
        raise HTTPException(status_code=404, detail=f"no document found for doc_id={doc_id}")
    store.delete(doc_id)
    return Response(status_code=204)


@app.get("/dashboard", response_class=FileResponse)
def dashboard() -> FileResponse:
    """SYNQ research control center — run summary, pipeline stage flow,
    task/agent graph, tool calls, evidence (with derived support/
    contradiction stance), verification, memory, performance, and the
    final report. Every section renders data the API already returns
    for real (see app/api/dashboard.py); nothing here is fabricated for
    visual effect. Server is the source of truth; this is a thin client.
    The page is app/static/index.html (review item #20)."""
    return FileResponse(INDEX_HTML, media_type="text/html")
