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

import uuid

from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from app.adapters.job_store import get_job_store
from app.adapters.llm import get_llm
from app.adapters.trace_store import get_trace_store
from app.core.graph import run_pipeline
from app.core.models import JobStatus, PipelineState, ResearchJob

app = FastAPI(
    title="SYNQ",
    description="SYNQ — Autonomous Multi-Agent Research Engine. Coordinates specialized "
                 "agents, retrieval, a knowledge graph, reasoning, verification, and "
                 "reflection: intent -> plan -> parallel agents -> fusion -> reasoning -> "
                 "verification -> reflection -> memory -> report.",
    version="0.4.0",
)


class ResearchRequest(BaseModel):
    query: str
    user_id: str = "anonymous"


class StatusResponse(BaseModel):
    run_id: str
    status: JobStatus
    progress: float
    current_stage: str | None
    error: str | None


def _build_result(state: PipelineState) -> dict:
    fused = state.fused_knowledge
    evidence = [
        {"cluster": cluster, "claim": e.claim, "source": e.source, "source_detail": e.source_detail,
         "confidence": e.confidence, "agent": e.agent}
        for cluster, evs in (fused.clusters.items() if fused else [])
        for e in evs
    ]
    return {
        "final_report_markdown": state.final_report_markdown,
        "verification_loops": state.verification_loops,
        "confidence": state.reflection.final_confidence if state.reflection else 0.0,
        "reasoning_model_used": state.reasoning.model_used if state.reasoning else "",
        "reasoning_strategy": state.reasoning_strategy,
        "eval_scores": state.eval_scores.model_dump() if state.eval_scores else None,
        "node_timings_ms": state.node_timings_ms,
        "tool_call_count": len(state.tool_calls),
        "evidence": evidence,
        "agreements": fused.agreements if fused else [],
        "contradictions": fused.contradictions if fused else [],
        "memories_retrieved": [m.model_dump() for m in state.retrieved_memories],
        "semantic_memories_consolidated": state.semantic_memories_consolidated,
    }


def _execute_research_job(run_id: str, query: str, user_id: str) -> None:
    """Runs in a FastAPI BackgroundTask (a Starlette threadpool worker),
    outside the request/response cycle — the HTTP worker that handled
    POST /research is already free by the time this executes."""
    job_store = get_job_store()
    job_store.mark_running(run_id)
    try:
        state = run_pipeline(query, user_id=user_id, run_id=run_id,
                              on_stage=lambda stage: job_store.update_stage(run_id, stage))
        job_store.mark_completed(run_id, _build_result(state))
    except Exception as e:  # a failed run is a structured error state, not a crashed process
        job_store.mark_failed(run_id, f"{type(e).__name__}: {e}")


def _require_completed(run_id: str) -> ResearchJob:
    job = get_job_store().get(run_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"no run found for run_id={run_id}")
    if job.status != JobStatus.COMPLETED:
        raise HTTPException(status_code=409,
                             detail=f"run_id={run_id} is '{job.status.value}', not completed yet")
    return job


@app.get("/health")
def health() -> dict:
    llm = get_llm()
    return {"status": "ok", "active_llm": llm.name}


@app.post("/research", response_model=ResearchJob, status_code=202)
def create_research(req: ResearchRequest, background_tasks: BackgroundTasks) -> ResearchJob:
    if not req.query.strip():
        raise HTTPException(status_code=400, detail="query must not be empty")

    run_id = uuid.uuid4().hex[:10]
    job = get_job_store().create(run_id, req.query, req.user_id)
    background_tasks.add_task(_execute_research_job, run_id, req.query, req.user_id)
    return job


@app.get("/research/{run_id}", response_model=ResearchJob)
def get_research(run_id: str) -> ResearchJob:
    job = get_job_store().get(run_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"no run found for run_id={run_id}")
    return job


@app.get("/research/{run_id}/status", response_model=StatusResponse)
def get_research_status(run_id: str) -> StatusResponse:
    job = get_job_store().get(run_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"no run found for run_id={run_id}")
    return StatusResponse(run_id=job.run_id, status=job.status, progress=job.progress,
                           current_stage=job.current_stage, error=job.error)


@app.get("/research/{run_id}/report")
def get_research_report(run_id: str) -> dict:
    job = _require_completed(run_id)
    return {"run_id": run_id, "final_report_markdown": job.result["final_report_markdown"],
            "confidence": job.result["confidence"], "reasoning_model_used": job.result["reasoning_model_used"]}


@app.get("/research/{run_id}/evidence")
def get_research_evidence(run_id: str) -> dict:
    job = _require_completed(run_id)
    return {"run_id": run_id, "evidence": job.result["evidence"],
            "agreements": job.result["agreements"], "contradictions": job.result["contradictions"]}


@app.get("/research/{run_id}/metrics")
def get_research_metrics(run_id: str) -> dict:
    job = _require_completed(run_id)
    r = job.result
    return {"run_id": run_id, "eval_scores": r["eval_scores"], "node_timings_ms": r["node_timings_ms"],
            "tool_call_count": r["tool_call_count"], "verification_loops": r["verification_loops"],
            "reasoning_strategy": r["reasoning_strategy"],
            "memories_retrieved_count": len(r["memories_retrieved"]),
            "semantic_memories_consolidated": r["semantic_memories_consolidated"]}


@app.get("/research/{run_id}/trace")
def get_trace(run_id: str) -> dict:
    """Full observability trace: per-node latency, every agent/tool call and
    its outcome, verification loop count, and eval scores — real data
    captured during that run, not reconstructed after the fact."""
    trace = get_trace_store().get(run_id)
    if trace is not None:
        return trace

    job = get_job_store().get(run_id)
    if job is not None and job.status in (JobStatus.QUEUED, JobStatus.RUNNING):
        raise HTTPException(status_code=409,
                             detail=f"run_id={run_id} is '{job.status.value}'; trace isn't available until it completes")
    raise HTTPException(status_code=404, detail=f"No trace found for run_id={run_id}")


@app.get("/runs")
def list_runs(limit: int = 20) -> list[dict]:
    """Recent runs summary (any status) — powers the /dashboard view."""
    return [j.model_dump() for j in get_job_store().list_recent(limit=limit)]


@app.get("/dashboard", response_class=HTMLResponse)
def dashboard() -> str:
    """Minimal observability dashboard: recent runs table + click-through
    to a run's full node-by-node trace. Server is the source of truth
    (via /runs and /research/{run_id}/trace); this is a thin client."""
    return _DASHBOARD_HTML


_DASHBOARD_HTML = """<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<title>SYNQ — Observability</title>
<style>
  body { font-family: -apple-system, sans-serif; margin: 2rem; background: #0f1115; color: #e6e6e6; }
  h1 { font-size: 1.3rem; }
  table { border-collapse: collapse; width: 100%; margin-top: 1rem; }
  th, td { text-align: left; padding: 6px 10px; border-bottom: 1px solid #2a2d34; font-size: 0.85rem; }
  th { color: #9aa0a6; font-weight: 600; }
  tr:hover { background: #1a1d24; cursor: pointer; }
  #detail { margin-top: 1.5rem; padding: 1rem; background: #1a1d24; border-radius: 8px; display: none; white-space: pre-wrap; font-family: monospace; font-size: 0.8rem; }
  .badge { padding: 2px 6px; border-radius: 4px; font-size: 0.75rem; }
  .ok { background: #1f4d2e; color: #7ee6a0; }
  .warn { background: #4d3a1f; color: #e6c07e; }
</style>
</head>
<body>
<h1>SYNQ — Autonomous Multi-Agent Research Engine — Run Observability</h1>
<p style="color:#9aa0a6; font-size:0.85rem;">Real data from /runs and /research/&lt;run_id&gt;/trace — click a row for the full node-by-node trace. A fuller research control center dashboard is a later phase; this is the minimal view.</p>
<table id="runs-table">
  <thead><tr><th>Run ID</th><th>Query</th><th>Status</th><th>Stage</th><th>Progress</th><th>Model</th><th>Confidence</th><th>Cost</th></tr></thead>
  <tbody id="runs-body"></tbody>
</table>
<div id="detail"></div>
<script>
async function loadRuns() {
  const res = await fetch('/runs');
  const runs = await res.json();
  const body = document.getElementById('runs-body');
  body.innerHTML = '';
  for (const r of runs) {
    const result = r.result || {};
    const tr = document.createElement('tr');
    tr.innerHTML = `<td>${r.run_id}</td><td>${(r.query||'').slice(0,50)}</td>` +
      `<td><span class="badge ${r.status === 'completed' ? 'ok' : 'warn'}">${r.status}</span></td>` +
      `<td>${r.current_stage ?? ''}</td><td>${Math.round((r.progress ?? 0) * 100)}%</td>` +
      `<td>${result.reasoning_model_used ?? ''}</td><td>${result.confidence ?? ''}</td>` +
      `<td>$${(result.eval_scores?.cost_usd ?? 0).toFixed(4)}</td>`;
    tr.onclick = () => loadTrace(r.run_id);
    body.appendChild(tr);
  }
}
async function loadTrace(runId) {
  const res = await fetch(`/research/${runId}/trace`);
  const el = document.getElementById('detail');
  el.style.display = 'block';
  if (!res.ok) { el.textContent = `trace not available (HTTP ${res.status}) — run may still be in progress`; return; }
  const trace = await res.json();
  el.textContent = JSON.stringify(trace, null, 2);
}
loadRuns();
setInterval(loadRuns, 4000);
</script>
</body>
</html>"""
