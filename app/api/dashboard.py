"""
SYNQ research dashboard — SYNQ Phase 4.

A single self-contained HTML page (no external CSS/JS dependencies —
keeps the whole app runnable fully offline, matching every other part
of this project's local-dev-first posture). Pulls exclusively from the
already-real API endpoints (/runs, /research/{run_id}, .../trace) — it
renders exactly the data those return, nothing fabricated. Sections
map directly to the target spec's dashboard requirements: run summary,
pipeline stage flow, task/agent graph, tool calls, evidence (with a
derived supporting/contradicting stance, not a hidden chain-of-thought),
verification, memory, performance, and the final report.
"""

from __future__ import annotations

DASHBOARD_HTML = r"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<title>SYNQ — Research Control Center</title>
<style>
  :root {
    --bg: #0b0d12; --panel: #12151c; --panel2: #171b24; --border: #262b36;
    --text: #e6e6e6; --muted: #8b93a5; --accent: #5b8cff; --accent-dim: #2a3b66;
    --ok: #29c46a; --ok-bg: #123321; --warn: #e6b34c; --warn-bg: #3a2f12;
    --err: #f0555f; --err-bg: #3a1518; --neutral-bg: #1c2230;
  }
  * { box-sizing: border-box; }
  body { font-family: -apple-system, "Segoe UI", sans-serif; margin: 0; background: var(--bg); color: var(--text); }
  header { padding: 1rem 1.5rem; border-bottom: 1px solid var(--border); display: flex; align-items: baseline; gap: .75rem; }
  header h1 { font-size: 1.1rem; margin: 0; font-weight: 600; }
  header .tag { color: var(--muted); font-size: .8rem; }
  .layout { display: grid; grid-template-columns: 340px 1fr; height: calc(100vh - 56px); }
  .runs-panel { border-right: 1px solid var(--border); overflow-y: auto; padding: .5rem; }
  .run-row { padding: .6rem .7rem; border-radius: 8px; cursor: pointer; margin-bottom: .25rem; border: 1px solid transparent; }
  .run-row:hover { background: var(--panel2); }
  .run-row.selected { background: var(--accent-dim); border-color: var(--accent); }
  .run-row .q { font-size: .82rem; margin-bottom: .3rem; line-height: 1.3; }
  .run-row .meta { display: flex; gap: .4rem; align-items: center; font-size: .72rem; color: var(--muted); }
  .detail { overflow-y: auto; padding: 1.25rem 1.5rem; }
  .empty { color: var(--muted); padding: 3rem; text-align: center; }
  .badge { display: inline-block; padding: 1px 8px; border-radius: 999px; font-size: .72rem; font-weight: 600; }
  .badge.ok { background: var(--ok-bg); color: var(--ok); }
  .badge.warn { background: var(--warn-bg); color: var(--warn); }
  .badge.err { background: var(--err-bg); color: var(--err); }
  .badge.neutral { background: var(--neutral-bg); color: var(--muted); }
  .card { background: var(--panel); border: 1px solid var(--border); border-radius: 10px; padding: 1rem 1.1rem; margin-bottom: 1rem; }
  .card h2 { font-size: .8rem; text-transform: uppercase; letter-spacing: .05em; color: var(--muted); margin: 0 0 .75rem; }
  .run-header h1 { font-size: 1.15rem; margin: 0 0 .4rem; }
  .kv-row { display: flex; flex-wrap: wrap; gap: 1.4rem; font-size: .82rem; }
  .kv-row .kv b { display: block; color: var(--muted); font-weight: 500; font-size: .72rem; margin-bottom: 2px; }
  .pipeline { display: flex; flex-wrap: wrap; align-items: center; gap: 0; }
  .stage { padding: .35rem .7rem; border-radius: 6px; font-size: .74rem; background: var(--panel2); border: 1px solid var(--border); white-space: nowrap; }
  .stage.done { border-color: var(--ok); color: var(--ok); }
  .stage.current { border-color: var(--accent); color: var(--accent); background: var(--accent-dim); }
  .stage .t { color: var(--muted); margin-left: .4rem; }
  .arrow { color: var(--border); padding: 0 .35rem; font-size: .8rem; }
  table { width: 100%; border-collapse: collapse; font-size: .78rem; }
  th { text-align: left; color: var(--muted); font-weight: 500; padding: 4px 8px; border-bottom: 1px solid var(--border); font-size: .72rem; }
  td { padding: 5px 8px; border-bottom: 1px solid var(--border); vertical-align: top; }
  tr:last-child td { border-bottom: none; }
  .claim { max-width: 420px; }
  .bar-track { background: var(--panel2); border-radius: 4px; height: 8px; width: 140px; overflow: hidden; }
  .bar-fill { background: var(--accent); height: 100%; }
  .mono { font-family: ui-monospace, Menlo, Consolas, monospace; }
  pre.report { white-space: pre-wrap; font-family: ui-monospace, Menlo, Consolas, monospace; font-size: .78rem; line-height: 1.5; background: var(--panel2); padding: 1rem; border-radius: 8px; max-height: 480px; overflow-y: auto; }
  .muted { color: var(--muted); }
  .grid2 { display: grid; grid-template-columns: 1fr 1fr; gap: 1rem; }
  .small { font-size: .72rem; }
</style>
</head>
<body>
<header>
  <h1>SYNQ</h1>
  <span class="tag">Autonomous Multi-Agent Research Engine — Run Observability</span>
</header>
<div class="layout">
  <div class="runs-panel" id="runs-panel"></div>
  <div class="detail" id="detail"><div class="empty">Select a run to inspect its pipeline.</div></div>
</div>
<script>
let selectedRunId = null;
let pollHandle = null;

function badgeClass(status) {
  if (status === 'completed') return 'ok';
  if (status === 'failed') return 'err';
  if (status === 'running' || status === 'queued') return 'warn';
  return 'neutral';
}

async function loadRuns() {
  const res = await fetch('/runs?limit=30');
  const runs = await res.json();
  const panel = document.getElementById('runs-panel');
  panel.innerHTML = '';
  for (const r of runs) {
    const row = document.createElement('div');
    row.className = 'run-row' + (r.run_id === selectedRunId ? ' selected' : '');
    row.innerHTML = `<div class="q">${esc((r.query || '').slice(0, 70))}</div>` +
      `<div class="meta"><span class="badge ${badgeClass(r.status)}">${r.status}</span>` +
      `<span>${r.run_id}</span>` +
      (r.status === 'running' ? `<span>${Math.round((r.progress||0)*100)}%</span>` : '') + `</div>`;
    row.onclick = () => selectRun(r.run_id);
    panel.appendChild(row);
  }
  if (selectedRunId) renderDetail(selectedRunId);
}

function selectRun(runId) {
  selectedRunId = runId;
  loadRuns();
  renderDetail(runId);
}

function fmtMs(ms) { return ms == null ? '—' : (ms < 1000 ? `${ms}ms` : `${(ms/1000).toFixed(2)}s`); }
function fmtPct(x) { return x == null ? '—' : `${Math.round(x*100)}%`; }
function esc(s) { return (s ?? '').toString().replace(/[&<>]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;'}[c])); }

const STAGE_LABELS = ['intent','plan','run_agents','fuse','reason','verify','bump_loop','reflect','memory','report'];

async function renderDetail(runId) {
  const detail = document.getElementById('detail');
  const jobRes = await fetch(`/research/${runId}`);
  if (!jobRes.ok) { detail.innerHTML = `<div class="empty">Run not found.</div>`; return; }
  const job = await jobRes.json();

  let trace = null;
  if (job.status === 'completed') {
    const traceRes = await fetch(`/research/${runId}/trace`);
    if (traceRes.ok) trace = await traceRes.json();
  }
  const r = job.result || {};

  detail.innerHTML = renderRunHeader(job, r) + renderPipeline(job, r) +
    (r.plan ? renderTaskGraph(r) : '') +
    (r.tool_calls ? renderToolCalls(r) : '') +
    (r.llm_calls ? renderLLMCalls(r) : '') +
    (r.context_stats ? renderContextEfficiency(r.context_stats) : '') +
    (r.evidence ? renderEvidence(r) : '') +
    (r.verification ? renderVerification(r) : '') +
    renderMemory(r) +
    (job.status === 'completed' ? renderPerformance(r) : '') +
    (r.final_report_markdown ? renderReport(r) : '');

  clearTimeout(pollHandle);
  if (job.status === 'queued' || job.status === 'running') {
    pollHandle = setTimeout(() => { if (selectedRunId === runId) renderDetail(runId); }, 1000);
  }
}

function renderRunHeader(job, r) {
  const elapsed = job.completed_at
    ? ((new Date(job.completed_at) - new Date(job.created_at)) / 1000).toFixed(1) + 's'
    : ((Date.now() - new Date(job.created_at)) / 1000).toFixed(0) + 's (running)';
  return `<div class="card run-header">
    <h1>${esc(job.query)}</h1>
    <div class="kv-row">
      <div class="kv"><b>Run ID</b><span class="mono">${job.run_id}</span></div>
      <div class="kv"><b>Status</b><span class="badge ${badgeClass(job.status)}">${job.status}</span></div>
      <div class="kv"><b>Elapsed</b>${elapsed}</div>
      <div class="kv"><b>Current stage</b>${job.current_stage ?? '—'}</div>
      <div class="kv"><b>Confidence</b>${r.confidence != null ? r.confidence : '—'}</div>
      <div class="kv"><b>Reasoning</b>${esc(r.reasoning_model_used || '—')} <span class="muted">(${esc(r.reasoning_strategy || '')})</span></div>
      ${job.error ? `<div class="kv"><b>Error</b><span style="color:var(--err)">${esc(job.error)}</span></div>` : ''}
    </div>
  </div>`;
}

function renderPipeline(job, r) {
  const timings = r.node_timings_ms || {};
  const reachedStages = Object.keys(timings);
  const stagesToShow = STAGE_LABELS.filter(s => s !== 'bump_loop' || reachedStages.includes('bump_loop'));
  const parts = stagesToShow.map(s => {
    const isCurrent = job.status === 'running' && job.current_stage === s;
    const isDone = timings[s] != null;
    const cls = isCurrent ? 'current' : (isDone ? 'done' : '');
    const t = timings[s] != null ? `<span class="t">${fmtMs(timings[s])}</span>` : '';
    return `<span class="stage ${cls}">${s}${t}</span>`;
  });
  return `<div class="card">
    <h2>Research Pipeline</h2>
    <div class="pipeline">${parts.join('<span class="arrow">→</span>')}</div>
  </div>`;
}

function renderTaskGraph(r) {
  const rows = r.plan.subtasks.map(t => {
    const call = (r.agent_calls || []).find(a => a.task_id === t.id);
    const statusBadge = call
      ? `<span class="badge ${call.success ? 'ok' : 'err'}">${call.success ? 'done' : 'failed'}</span>`
      : `<span class="badge neutral">n/a</span>`;
    return `<tr>
      <td class="mono small">${t.id}</td>
      <td>${esc(t.description)}</td>
      <td>${t.assigned_agent}</td>
      <td class="small muted">${t.depends_on.join(', ') || '—'}</td>
      <td>${statusBadge}</td>
      <td>${call ? fmtMs(call.latency_ms) : '—'}</td>
    </tr>`;
  }).join('');
  return `<div class="card">
    <h2>Task Dependency Graph</h2>
    <table><thead><tr><th>Task</th><th>Description</th><th>Agent</th><th>Depends on</th><th>Status</th><th>Latency</th></tr></thead>
    <tbody>${rows}</tbody></table>
  </div>`;
}

function renderToolCalls(r) {
  const rows = r.tool_calls.map(t => `<tr>
      <td class="mono">${t.tool_name}</td>
      <td>${t.agent}</td>
      <td class="mono small">${t.task_id}</td>
      <td>${fmtMs(t.latency_ms)}</td>
      <td><span class="badge ${t.success ? 'ok' : 'err'}">${t.success ? 'success' : (t.error_category || 'failed')}</span></td>
    </tr>`).join('');
  return `<div class="card">
    <h2>Tool Calls (${r.tool_calls.length})</h2>
    <table><thead><tr><th>Tool</th><th>Agent</th><th>Task</th><th>Latency</th><th>Result</th></tr></thead>
    <tbody>${rows || '<tr><td colspan="5" class="muted">No tool calls recorded.</td></tr>'}</tbody></table>
  </div>`;
}

function renderLLMCalls(r) {
  const rows = r.llm_calls.map(c => `<tr>
      <td class="mono">${c.model}</td>
      <td>${c.stage}</td>
      <td>${c.input_tokens}</td>
      <td>${c.output_tokens}</td>
      <td>$${c.cost_usd.toFixed(6)}</td>
    </tr>`).join('');
  return `<div class="card">
    <h2>LLM Calls (${r.llm_calls.length})</h2>
    <table><thead><tr><th>Model</th><th>Stage</th><th>Input tok</th><th>Output tok</th><th>Cost</th></tr></thead>
    <tbody>${rows || '<tr><td colspan="5" class="muted">No LLM calls recorded (stub/template reasoning).</td></tr>'}</tbody></table>
  </div>`;
}

function renderContextEfficiency(cs) {
  const rows = [];
  if (cs.direct) rows.push({ label: 'direct', ...cs.direct });
  (cs.branches || []).forEach((b, i) => rows.push({ label: `branch ${i} (${b.focus_cluster ?? '—'})`, ...b }));
  if (cs.debate && Object.keys(cs.debate).length) rows.push({ label: 'debate', ...cs.debate });

  const body = rows.map(row => `<tr>
      <td>${esc(row.label)}</td>
      <td>${row.full_evidence_count}</td>
      <td>${row.deduplicated_evidence_count}</td>
      <td>${row.selected_evidence_count}</td>
      <td>${Math.round((row.evidence_reduction_ratio ?? 0) * 100)}%</td>
      <td>${row.estimated_context_tokens ?? '—'}</td>
      <td>${row.distinct_sources_selected ?? '—'}</td>
    </tr>`).join('');

  return `<div class="card">
    <h2>Context Efficiency</h2>
    <p class="small muted" title="Evidence-selection stats for each LLM call this run made during reasoning — a deterministic, keyword/confidence-based selector (no embeddings, no extra model calls) picks the most relevant, deduplicated evidence per call instead of serializing the full evidence pool every time. state.fused_knowledge itself is never reduced — verification/reflection/report/evaluation always see the full pool regardless of what a reasoning call was shown.">
      Strategy: ${esc(cs.strategy ?? '—')} — hover for what this measures.
    </p>
    ${rows.length ? `<table><thead><tr><th>Call</th><th>Full</th><th>Deduped</th><th>Selected</th><th>Reduction</th><th>~Tokens</th><th>Sources</th></tr></thead>
    <tbody>${body}</tbody></table>` : '<p class="small muted">No context selection recorded for this run.</p>'}
  </div>`;
}

function stanceBadge(stance) {
  if (stance === 'supporting') return `<span class="badge ok">supporting</span>`;
  if (stance === 'contradicting') return `<span class="badge err">contradicting</span>`;
  return `<span class="badge neutral">neutral</span>`;
}

function renderEvidence(r) {
  const rows = r.evidence.map(e => `<tr>
      <td class="mono small">${esc(e.citation_id)}</td>
      <td>${esc(e.cluster)}</td>
      <td class="claim">${esc(e.claim)}</td>
      <td class="small">${esc(e.source)}<br><span class="muted">${esc((e.source_detail||'').slice(0,40))}</span></td>
      <td>${e.confidence}</td>
      <td>${stanceBadge(e.stance)}</td>
    </tr>`).join('');
  const agreements = (r.agreements || []).map(a => `<li>${esc(a)}</li>`).join('');
  const contradictions = (r.contradictions || []).map(c => `<li>${esc(c)}</li>`).join('');
  return `<div class="card">
    <h2>Evidence (${r.evidence.length})</h2>
    <table><thead><tr><th>#</th><th>Topic</th><th>Claim</th><th>Source</th><th>Conf.</th><th>Stance</th></tr></thead>
    <tbody>${rows}</tbody></table>
    ${agreements ? `<p class="small" style="margin-top:.8rem;"><b>Cross-source agreement:</b></p><ul class="small">${agreements}</ul>` : ''}
    ${contradictions ? `<p class="small"><b>Contradictions flagged:</b></p><ul class="small">${contradictions}</ul>` : ''}
  </div>`;
}

function renderVerification(r) {
  const v = r.verification;
  const unsupported = (v.unsupported_claims || []).map(c => `<li>${esc(c)}</li>`).join('');
  return `<div class="card">
    <h2>Verification</h2>
    <div class="kv-row">
      <div class="kv"><b>Status</b><span class="badge ${v.all_claims_supported ? 'ok' : 'warn'}">${v.all_claims_supported ? 'all claims supported' : 'unsupported claims found'}</span></div>
      <div class="kv"><b>Retry loops</b>${r.verification_loops}</div>
      <div class="kv"><b>Additional research triggered</b>${r.verification_loops > 0 ? 'yes' : 'no'}</div>
    </div>
    <p class="small muted" style="margin-top:.6rem;">${esc(v.notes)}</p>
    ${unsupported ? `<ul class="small">${unsupported}</ul>` : ''}
  </div>`;
}

function renderMemory(r) {
  const mems = r.memories_retrieved || [];
  const rows = mems.map(m => `<tr>
      <td>${esc(m.concept)}</td><td class="claim">${esc(m.statement)}</td>
      <td>${m.confidence}</td><td>${m.support_count}</td>
    </tr>`).join('');
  return `<div class="card">
    <h2>Memory</h2>
    <div class="kv-row" style="margin-bottom:.6rem;">
      <div class="kv"><b>Semantic memories retrieved</b>${mems.length}</div>
      <div class="kv"><b>Semantic memories consolidated this run</b>${r.semantic_memories_consolidated ?? 0}</div>
      <div class="kv"><b>Episodic run saved</b>yes</div>
    </div>
    ${mems.length ? `<table><thead><tr><th>Concept</th><th>Statement</th><th>Conf.</th><th>Support</th></tr></thead><tbody>${rows}</tbody></table>` : '<p class="small muted">No prior semantic memory was relevant to this query.</p>'}
  </div>`;
}

function renderPerformance(r) {
  const timings = r.node_timings_ms || {};
  const total = Object.values(timings).reduce((a,b) => a+b, 0);
  const maxT = Math.max(1, ...Object.values(timings));
  const bars = Object.entries(timings).map(([node, ms]) => `<tr>
      <td class="mono small">${node}</td>
      <td><div class="bar-track"><div class="bar-fill" style="width:${Math.round(100*ms/maxT)}%"></div></div></td>
      <td>${fmtMs(ms)}</td>
    </tr>`).join('');
  const ev = r.eval_scores || {};
  const bd = r.eval_breakdown || {};
  // Cumulative across every LLM call this run made (Tree-of-Thoughts
  // branches + Debate can mean several real calls per run) — ev.cost_usd/
  // input_tokens/output_tokens are pre-summed in eval_scores; r.llm_usage
  // is deliberately NOT used here since it only ever reflects the last call.
  const hasUsage = (ev.llm_call_count ?? 0) > 0;
  return `<div class="grid2">
    <div class="card">
      <h2>Per-Node Latency (total ${fmtMs(total)})</h2>
      <table>${bars}</table>
    </div>
    <div class="card">
      <h2>Performance</h2>
      <div class="kv-row">
        <div class="kv"><b>Tool calls</b>${r.tool_call_count}</div>
        <div class="kv"><b>LLM calls</b>${ev.llm_call_count ?? 0}</div>
        <div class="kv"><b>Verification attempts</b>${r.verification_loops}</div>
        <div class="kv"><b>Estimated cost (cumulative)</b>$${(ev.cost_usd ?? 0).toFixed(4)}</div>
        <div class="kv"><b>Token usage (cumulative)</b>${hasUsage ? `${ev.input_tokens} in / ${ev.output_tokens} out / ${ev.total_tokens} total` : 'n/a (stub LLM)'}</div>
      </div>
    </div>
  </div>
  ${renderEvaluation(ev, bd)}`;
}

function renderEvaluation(ev, bd) {
  const cite = bd.citation_accuracy || {};
  const retr = bd.retrieval_quality || {};
  const plan = bd.planning_efficiency || {};
  const tool = bd.tool_usage_quality || {};
  const cats = cite.category_counts || {};
  const catSummary = Object.keys(cats).length
    ? Object.entries(cats).map(([k, n]) => `${n} ${k}`).join(', ')
    : (cite.note || 'n/a');

  return `<div class="card">
    <h2>Evaluation</h2>
    <p class="small muted">Every score below is computed from this run's own data — real vs. fabricated is
    always disclosed; hover a metric for how it was derived.</p>
    <div class="kv-row">
      <div class="kv" title="Fraction of reasoning claims whose best-matching evidence shares >=25% of the claim's own keywords. Real, deterministic, computed from this run's own claims + evidence.">
        <b>Faithfulness</b>${ev.faithfulness ?? '—'}</div>
      <div class="kv" title="1 - faithfulness.">
        <b>Hallucination rate</b>${ev.hallucination_rate ?? '—'}</div>
      <div class="kv" title="Per-claim grounding against the real evidence pool by keyword overlap (wording-agnostic — a paraphrase still counts) — not exact-string matching against cluster labels. Breakdown: ${esc(catSummary)}.">
        <b>Citation accuracy</b>${ev.citation_accuracy ?? '—'}</div>
      <div class="kv" title="HEURISTIC (no ground-truth relevance judgments exist — this is not precision/recall). 0.35×evidence_relevance + 0.25×retrieval_success_rate + 0.20×source_diversity + 0.20×non_duplication_rate. Evidence: ${retr.total_evidence_count ?? 0}, distinct sources: ${retr.distinct_sources ?? 0}.">
        <b>Retrieval quality</b>${ev.retrieval_quality ?? '—'} <span class="muted small">(heuristic)</span></div>
      <div class="kv" title="Deterministic, from real plan+execution state. 0.40×completion_rate + 0.30×usefulness_rate + 0.20×retry_efficiency + 0.10×dependency_integrity. Completed: ${plan.completed_tasks ?? 0}/${plan.total_planned_tasks ?? 0}, useful: ${plan.useful_tasks ?? 0}, retries: ${plan.retries ?? 0}.">
        <b>Planning efficiency</b>${ev.planning_efficiency ?? '—'}</div>
      <div class="kv" title="Deterministic, from real ToolCallRecord data. 0.40×success_rate + 0.20×timeout_penalty + 0.20×appropriateness + 0.20×non_redundancy. Calls: ${tool.total_tool_calls ?? 0}, failed: ${tool.failed_calls ?? 0}, timeouts: ${tool.timeout_calls ?? 0}.">
        <b>Tool usage quality</b>${ev.tool_usage_quality ?? '—'}</div>
    </div>
  </div>`;
}

function renderReport(r) {
  return `<div class="card">
    <h2>Final Report</h2>
    <pre class="report">${esc(r.final_report_markdown)}</pre>
  </div>`;
}

loadRuns();
setInterval(loadRuns, 5000);
</script>
</body>
</html>"""
