"""
SYNQ — Autonomous Multi-Agent Research Engine.

FastAPI layer — the API surface named in the target spec (Phase 4 will
add Docker/ECS around this same app). Run locally with:

    uvicorn app.api.main:app --reload

Then POST to /research or open /docs for the interactive Swagger UI.
"""

from __future__ import annotations

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from app.adapters.llm import get_llm
from app.adapters.trace_store import get_trace_store
from app.core.graph import run_pipeline
from app.core.models import PipelineState

app = FastAPI(
    title="SYNQ",
    description="SYNQ — Autonomous Multi-Agent Research Engine. Coordinates specialized "
                 "agents, retrieval, a knowledge graph, reasoning, verification, and "
                 "reflection: intent -> plan -> parallel agents -> fusion -> reasoning -> "
                 "verification -> reflection -> memory -> report.",
    version="0.3.0",
)


class ResearchRequest(BaseModel):
    query: str
    user_id: str = "anonymous"


class ResearchResponse(BaseModel):
    run_id: str
    final_report_markdown: str
    verification_loops: int
    confidence: float
    reasoning_model_used: str
    faithfulness: float | None = None
    hallucination_rate: float | None = None
    citation_accuracy: float | None = None
    cost_usd: float | None = None
    total_latency_ms: int | None = None
    error: str | None = None


@app.get("/health")
def health() -> dict:
    llm = get_llm()
    return {"status": "ok", "active_llm": llm.name}


@app.post("/research", response_model=ResearchResponse)
def research(req: ResearchRequest) -> ResearchResponse:
    if not req.query.strip():
        raise HTTPException(status_code=400, detail="query must not be empty")

    state: PipelineState = run_pipeline(req.query, user_id=req.user_id)
    ev = state.eval_scores

    return ResearchResponse(
        run_id=state.run_id,
        final_report_markdown=state.final_report_markdown,
        verification_loops=state.verification_loops,
        confidence=state.reflection.final_confidence if state.reflection else 0.0,
        reasoning_model_used=state.reasoning.model_used if state.reasoning else "",
        faithfulness=ev.faithfulness if ev else None,
        hallucination_rate=ev.hallucination_rate if ev else None,
        citation_accuracy=ev.citation_accuracy if ev else None,
        cost_usd=ev.cost_usd if ev else None,
        total_latency_ms=ev.latency_ms if ev else None,
        error=state.error,
    )


@app.get("/research/{run_id}/trace")
def get_trace(run_id: str) -> dict:
    """Full observability trace: per-node latency, every agent call and
    its outcome, verification loop count, and eval scores — real data
    captured during that run, not reconstructed after the fact."""
    trace = get_trace_store().get(run_id)
    if trace is None:
        raise HTTPException(status_code=404, detail=f"No trace found for run_id={run_id}")
    return trace


@app.get("/runs")
def list_runs(limit: int = 20) -> list[dict]:
    """Recent runs summary — powers the /dashboard view."""
    return get_trace_store().list_recent(limit=limit)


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
<p style="color:#9aa0a6; font-size:0.85rem;">Real data from /runs and /research/&lt;run_id&gt;/trace — click a row for the full node-by-node trace.</p>
<table id="runs-table">
  <thead><tr><th>Run ID</th><th>Query</th><th>Model</th><th>Verify loops</th><th>Faithfulness</th><th>Confidence</th><th>Cost</th><th>Latency</th></tr></thead>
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
    const tr = document.createElement('tr');
    tr.innerHTML = `<td>${r.run_id}</td><td>${(r.query||'').slice(0,60)}</td><td>${r.reasoning_model_used||''}</td>` +
      `<td>${r.verification_loops}</td><td>${r.faithfulness ?? ''}</td><td>${r.confidence ?? ''}</td>` +
      `<td>$${(r.cost_usd ?? 0).toFixed(4)}</td><td>${r.total_latency_ms ?? ''}ms</td>`;
    tr.onclick = () => loadTrace(r.run_id);
    body.appendChild(tr);
  }
}
async function loadTrace(runId) {
  const res = await fetch(`/research/${runId}/trace`);
  const trace = await res.json();
  const el = document.getElementById('detail');
  el.style.display = 'block';
  el.textContent = JSON.stringify(trace, null, 2);
}
loadRuns();
</script>
</body>
</html>"""
