'use strict';

/* =====================================================================
   State
===================================================================== */
const state = {
  tab: 'command',
  selectedRunId: null,
  selectedAgentKey: null,
  runs: [],
  pollHandle: null,
  apiHealthy: true,
  notifiedRunIds: new Set(),
};

/* =====================================================================
   Utilities
===================================================================== */
function esc(s) {
  return (s ?? '').toString().replace(/[&<>"']/g, c => (
    {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]
  ));
}
function fmtMs(ms) { if (ms == null) return '—'; return ms < 1000 ? `${ms}ms` : `${(ms/1000).toFixed(2)}s`; }
function fmtPct(x) { return x == null ? 'Not evaluated' : `${Math.round(x*100)}%`; }
function shortId(id) { return id ? id.slice(0, 8) : '—'; }
function relTime(iso) {
  if (!iso) return '—';
  const diffMs = Date.now() - new Date(iso).getTime();
  const s = Math.floor(diffMs / 1000);
  if (s < 60) return 'just now';
  const m = Math.floor(s / 60); if (m < 60) return `${m}m ago`;
  const h = Math.floor(m / 60); if (h < 24) return `${h}h ago`;
  return `${Math.floor(h / 24)}d ago`;
}
function qs(sel, root) { return (root || document).querySelector(sel); }
function el(tag, attrs, children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (k === 'class') node.className = v;
    else if (k.startsWith('on') && typeof v === 'function') node.addEventListener(k.slice(2), v);
    else if (v !== null && v !== undefined) node.setAttribute(k, v);
  }
  for (const child of [].concat(children || [])) {
    if (child == null) continue;
    node.appendChild(typeof child === 'string' ? document.createTextNode(child) : child);
  }
  return node;
}
function svgEl(tag, attrs, children) {
  const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [k, v] of Object.entries(attrs || {})) node.setAttribute(k, v);
  for (const child of [].concat(children || [])) if (child != null) node.appendChild(child);
  return node;
}

/* =====================================================================
   Icon system — inline SVG built purely via svgEl/appendChild (never
   innerHTML), so the sole vetted innerHTML assignment in this file
   (renderMarkdown's output, see reportCard) remains the only one.
   Feather-style: 24x24 grid, stroke=currentColor, round caps/joins —
   color comes from whatever CSS `color` the icon is placed inside.
===================================================================== */
function icon(name, size) {
  size = size || 16;
  const svg = svgEl('svg', {
    class: 'icon', width: size, height: size, viewBox: '0 0 24 24', fill: 'none',
    stroke: 'currentColor', 'stroke-width': '1.8', 'stroke-linecap': 'round',
    'stroke-linejoin': 'round', 'aria-hidden': 'true', focusable: 'false',
  });
  const L = (x1, y1, x2, y2) => svgEl('line', { x1, y1, x2, y2 });
  const C = (cx, cy, r) => svgEl('circle', { cx, cy, r });
  const R = (x, y, w, h, rx) => svgEl('rect', { x, y, width: w, height: h, rx: rx || 0 });
  const PL = (pts) => svgEl('polyline', { points: pts });
  const PG = (pts) => svgEl('polygon', { points: pts });
  const P = (d) => svgEl('path', { d });
  const SHAPES = {
    cpu: () => [R(4, 4, 16, 16, 2), R(9, 9, 6, 6), L(9, 1, 9, 4), L(15, 1, 15, 4), L(9, 20, 9, 23), L(15, 20, 15, 23), L(20, 9, 23, 9), L(20, 14, 23, 14), L(1, 9, 4, 9), L(1, 14, 4, 14)],
    compass: () => [C(12, 12, 9), PG('16.2,7.8 14.1,14.1 7.8,16.2 9.9,9.9')],
    clock: () => [C(12, 12, 9), PL('12,7 12,12 15.5,14')],
    'bar-chart': () => [L(6, 20, 6, 14), L(12, 20, 12, 4), L(18, 20, 18, 10)],
    'share-2': () => [C(18, 5, 2.6), C(6, 12, 2.6), C(18, 19, 2.6), L(8.6, 13.5, 15.4, 17.5), L(15.4, 6.5, 8.6, 10.5)],
    search: () => [C(11, 11, 7), L(21, 21, 16.2, 16.2)],
    'book-open': () => [P('M2 4h6a4 4 0 0 1 4 4v13a3 3 0 0 0-3-3H2z'), P('M22 4h-6a4 4 0 0 0-4 4v13a3 3 0 0 1 3-3h7z')],
    'git-branch': () => [L(6, 3, 6, 15), C(18, 6, 2.5), C(6, 18, 2.5), P('M18 8.5a8 8 0 0 1-8 8')],
    'file-text': () => [P('M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z'), PL('14,2 14,8 20,8'), L(8, 13, 16, 13), L(8, 17, 13, 17)],
    globe: () => [C(12, 12, 9), L(3, 12, 21, 12), P('M12 3a13.5 13.5 0 0 1 0 18'), P('M12 3a13.5 13.5 0 0 0 0 18')],
    percent: () => [L(19, 5, 5, 19), C(6.5, 6.5, 2.3), C(17.5, 17.5, 2.3)],
    layers: () => [PG('12,3 20,8 12,13 4,8'), PL('4,13 12,18 20,13'), PL('4,17.5 12,22 20,17.5')],
    activity: () => [PL('2,13 7,13 9.5,6 14,20 16.5,13 22,13')],
    shield: () => [P('M12 3l7 3v6c0 5-3.5 8-7 9-3.5-1-7-4-7-9V6z'), PL('8.5,12 11,14.5 15.5,9.5')],
    'refresh-cw': () => [PL('22,4 22,9 17,9'), PL('2,19 2,14 7,14'), P('M4 9a8 8 0 0 1 13.5-4.5L22 9'), P('M20 14a8 8 0 0 1-13.5 4.5L2 14')],
    plus: () => [L(12, 5, 12, 19), L(5, 12, 19, 12)],
    'check-circle': () => [P('M21 11.1V12a9 9 0 1 1-5.3-8.2'), PL('21,4 12,13.5 9,10.5')],
    'alert-triangle': () => [P('M10.3 3.9 1.9 18a2 2 0 0 0 1.7 3h16.9a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z'), L(12, 9, 12, 13), L(12, 17, 12, 17.01)],
    'chevron-down': () => [PL('6,9 12,15 18,9')],
    'arrow-right': () => [L(5, 12, 19, 12), PL('12,5 19,12 12,19')],
    grid: () => [R(3, 3, 7, 7, 1), R(14, 3, 7, 7, 1), R(14, 14, 7, 7, 1), R(3, 14, 7, 7, 1)],
    trash: () => [PL('3,6 5,6 21,6'), P('M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2m3 0-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6'), L(10, 11, 10, 17), L(14, 11, 14, 17)],
    filter: () => [PG('4,4 20,4 14,13 14,19 10,21 10,13')],
    users: () => [P('M17 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2'), C(9, 7, 4), P('M23 21v-2a4 4 0 0 0-3-3.87'), P('M16 3.13a4 4 0 0 1 0 7.75')],
    zap: () => [PG('13,2 4,14 12,14 11,22 20,10 12,10')],
  };
  (SHAPES[name] || SHAPES.grid)().forEach((node) => svg.appendChild(node));
  return svg;
}

async function apiGet(path) {
  try {
    const res = await fetch(path, { headers: withApiKey({}) });
    setApiHealthy(true);
    if (!res.ok) return { ok: false, status: res.status, body: await res.json().catch(() => ({})) };
    return { ok: true, status: res.status, body: await res.json() };
  } catch (e) {
    setApiHealthy(false);
    return { ok: false, status: 0, body: {} };
  }
}
function setApiHealthy(ok) {
  if (state.apiHealthy === ok) return;
  state.apiHealthy = ok;
  qs('#api-down').classList.toggle('show', !ok);
  showToast(ok ? 'Connection restored' : 'Unable to reach SYNQ', ok ? 'ok' : 'err');
}

/* =====================================================================
   Toast system — lightweight, non-spammy event notifications
===================================================================== */
function showToast(message, kind) {
  kind = kind || 'info';
  const stack = qs('#toast-stack');
  const iconName = { ok: 'check-circle', err: 'alert-triangle', warn: 'alert-triangle', info: 'activity' }[kind] || 'activity';
  const toast = el('div', { class: `toast ${kind}`, role: 'status' }, [icon(iconName, 17), el('span', {}, message)]);
  stack.appendChild(toast);
  setTimeout(() => {
    toast.classList.add('leaving');
    setTimeout(() => toast.remove(), 220);
  }, 3400);
}

/* =====================================================================
   Dialog system — confirmDialog(opts) resolves true/false; built and
   torn down on demand, never left as dead markup in the page.
===================================================================== */
function confirmDialog({ title, message, confirmLabel, danger }) {
  return new Promise((resolve) => {
    const root = qs('#dialog-root');
    function close(result) {
      document.removeEventListener('keydown', onKeydown);
      root.replaceChildren();
      resolve(result);
    }
    function onKeydown(e) { if (e.key === 'Escape') close(false); }
    const cancelBtn = el('button', { class: 'btn-secondary', type: 'button' }, 'Cancel');
    cancelBtn.addEventListener('click', () => close(false));
    const confirmBtn = el('button', { class: danger ? 'btn-danger' : 'btn-secondary', type: 'button' }, confirmLabel || 'Confirm');
    confirmBtn.addEventListener('click', () => close(true));
    const scrim = el('div', { class: 'modal-scrim' }, el('div', { class: 'modal-box', role: 'alertdialog', 'aria-modal': 'true', 'aria-label': title }, [
      el('h3', {}, title),
      el('p', {}, message),
      el('div', { class: 'modal-actions' }, [cancelBtn, confirmBtn]),
    ]));
    scrim.addEventListener('click', (e) => { if (e.target === scrim) close(false); });
    root.appendChild(scrim);
    document.addEventListener('keydown', onKeydown);
    cancelBtn.focus();
  });
}

/* =====================================================================
   Delete research — validated server-side (404 on unknown id); on
   success removes it from local state/UI and re-syncs fleet stats.
===================================================================== */
/* API key — write routes (start/delete research) need an X-API-Key.
   The key is typed by the user and kept only in this tab's
   sessionStorage; it is never embedded in this page. */
const API_KEY_STORAGE = 'synq.apiKey';
function getApiKey() {
  try { return sessionStorage.getItem(API_KEY_STORAGE) || ''; } catch (e) { return ''; }
}
function setApiKey(value) {
  try {
    if (value) sessionStorage.setItem(API_KEY_STORAGE, value);
    else sessionStorage.removeItem(API_KEY_STORAGE);
  } catch (e) { /* storage unavailable: the key lives only in the field */ }
}
function withApiKey(headers) {
  const key = getApiKey();
  const out = Object.assign({}, headers || {});
  if (key) out['X-API-Key'] = key;
  return out;
}
function writeErrorMessage(status, detail, action) {
  if (status === 401) return `An API key is required to ${action}. Enter it in the API key field on the Research page.`;
  if (status === 403) return action === 'delete research'
    ? 'This API key cannot delete research. Deleting needs the admin key.'
    : 'That API key was rejected. Check it and try again.';
  if (status === 429) return (typeof detail === 'string' && detail) || 'Too many requests. Please wait and try again.';
  if (status === 503) return (typeof detail === 'string' && detail) || 'The server has no API keys configured, so this action is disabled.';
  return null;
}

/* Verification labels (#8): only an LLM entailment check can say
   "verified"; the keyword heuristic is "consistent with evidence". */
function isVerified(v) {
  return !!(v && v.all_claims_supported && v.verification_method === 'llm_entailment');
}
function verificationLabel(v, kind) {
  const flagged = (v.unsupported_claims || []).length;
  if (v.no_claims) return 'No claims to check';
  if (!v.all_claims_supported) return kind === 'chip' ? `${flagged} flagged` : `${flagged} Claim(s) Flagged`;
  if (isVerified(v)) return kind === 'chip' ? 'Verified' : 'All Claims Verified';
  return 'Consistent with evidence (heuristic)';
}

async function deleteRun(runId, queryText) {
  const ok = await confirmDialog({
    title: 'Delete research?',
    message: 'This will permanently remove this research run and its associated result data.',
    confirmLabel: 'Delete Research',
    danger: true,
  });
  if (!ok) return;

  let res;
  try {
    res = await fetch(`/research/${runId}`, { method: 'DELETE', headers: withApiKey({}) });
  } catch (e) {
    showToast('Unable to delete research. Please try again.', 'err');
    return;
  }
  if ([401, 403, 429, 503].includes(res.status)) {
    const body = await res.json().catch(() => ({}));
    showToast(writeErrorMessage(res.status, body.detail, 'delete research'), 'err');
    return;
  }
  if (!res.ok && res.status !== 404) {
    showToast('Unable to delete research. Please try again.', 'err');
    return;
  }
  state.runs = state.runs.filter(r => r.run_id !== runId);
  if (state.selectedRunId === runId) { state.selectedRunId = null; renderCommand(); }
  renderRecentSidebar();
  if (state.tab === 'runs') renderRunsPage();
  refreshRuns();
  showToast('Research deleted', 'ok');
}
function deleteButton(runId, queryText) {
  const btn = el('button', { class: 'icon-danger-btn item-delete', type: 'button', 'aria-label': 'Delete research', title: 'Delete research' }, icon('trash', 14));
  btn.addEventListener('click', (e) => { e.stopPropagation(); deleteRun(runId, queryText); });
  return btn;
}

/* =====================================================================
   Domain metadata (real architecture facts, not runtime fabrication)
===================================================================== */
const STAGE_LABELS = {
  intent: 'Understanding the question', plan: 'Planning the investigation',
  run_agents: 'Dispatching research agents', fuse: 'Fusing evidence', reason: 'Reasoning',
  verify: 'Verifying claims', bump_loop: 'Re-checking evidence', reflect: 'Reflecting',
  memory: 'Consolidating memory', report: 'Writing the report',
};
const AGENT_META = {
  research_agent: { name: 'Research Agent', role: 'Curated research corpus — hybrid BM25 + vector search, reranked', tool: 'vector_search', icon: 'search' },
  knowledge_agent: { name: 'Knowledge Agent', role: 'Internal documentation & benchmark notes', tool: 'documentation_search', icon: 'book-open' },
  github_agent: { name: 'GitHub Agent', role: 'Live api.github.com repository search', tool: 'github_search', icon: 'git-branch' },
  graphrag_agent: { name: 'GraphRAG Agent', role: 'Multi-hop knowledge graph traversal', tool: 'graph_search', icon: 'share-2' },
  arxiv_agent: { name: 'ArXiv Agent', role: 'Live export.arxiv.org paper search', tool: 'arxiv_search', icon: 'file-text' },
  websearch_agent: { name: 'Web Research Agent', role: "Claude's server-side live web search", tool: 'web_search', icon: 'globe' },
  math_agent: { name: 'Benchmark Math Agent', role: 'Quantitative estimates via the calculator tool', tool: 'calculator', icon: 'percent' },
  document_agent: { name: 'Document Agent', role: 'Your uploaded documents (parent-child search)', tool: 'document_search', icon: 'file-text' },
};
const SYNTHESIS_META = {
  fusion_engine: { name: 'Evidence Fusion', stage: 'fuse', icon: 'layers' },
  reasoning_engine: { name: 'Reasoning', stage: 'reason', icon: 'activity' },
  verification_agent: { name: 'Verification', stage: 'verify', icon: 'shield' },
  reflection_agent: { name: 'Reflection', stage: 'reflect', icon: 'refresh-cw' },
};
function nodeMeta(assignedAgent) {
  if (AGENT_META[assignedAgent]) return { ...AGENT_META[assignedAgent], kind: 'agent' };
  if (SYNTHESIS_META[assignedAgent]) return { name: SYNTHESIS_META[assignedAgent].name, role: 'Pipeline stage', icon: SYNTHESIS_META[assignedAgent].icon, kind: 'synthesis', stage: SYNTHESIS_META[assignedAgent].stage };
  return { name: assignedAgent, role: 'Task', icon: 'grid', kind: 'agent' };
}
const SOURCE_META = {
  curated_paper_corpus: { label: 'Paper', cls: 'paper' },
  internal_doc: { label: 'Doc', cls: 'doc' },
  benchmark: { label: 'Benchmark', cls: 'doc' },
  github_api: { label: 'GitHub', cls: 'github' },
  graph_traversal: { label: 'Graph', cls: 'graph' },
  arxiv_api: { label: 'arXiv', cls: 'arxiv' },
  web_search_api: { label: 'Web', cls: 'web' },
  computed: { label: 'Computed', cls: 'other' },
  user_document: { label: 'Your document', cls: 'doc' },
  searxng: { label: 'SearXNG', cls: 'web' }, semantic_scholar: { label: 'Semantic Scholar', cls: 'paper' },
  pubmed: { label: 'PubMed', cls: 'paper' }, tavily: { label: 'Tavily', cls: 'web' }, brave: { label: 'Brave', cls: 'web' },
};
function sourceMeta(source) { return SOURCE_META[source] || { label: source || 'Source', cls: 'other' }; }

function describeInference(modelUsed) {
  const raw = modelUsed || '';
  const isFallback = raw.startsWith('template:deterministic');
  if (isFallback) {
    const failure = raw.match(/\(llm call to ([^)]+) failed\)/);
    return {
      isFallback: true, label: 'Deterministic Fallback',
      sub: failure ? `A live call to ${failure[1]} was attempted and failed — this run's reasoning used the labeled offline template instead.`
                   : 'No live LLM was configured for this run — reasoning used the labeled offline template.',
    };
  }
  const [provider, ...rest] = raw.split(':');
  const model = rest.join(':');
  const providerNames = { bedrock: 'AWS Bedrock', gemini: 'Google Gemini', claude: 'Anthropic Claude' };
  return { isFallback: false, label: providerNames[provider] || provider || 'Live LLM', sub: model || raw };
}

/* =====================================================================
   Minimal markdown renderer, tailored to app/core/report.py's exact
   output shape. Input is escaped first — this can never inject HTML
   from report content, only ever wrap already-escaped text in a fixed
   set of tags this function itself writes.
===================================================================== */
function renderMarkdown(md) {
  const lines = esc(md || '').split('\n');
  let html = ''; let i = 0; let inList = false;
  const closeList = () => { if (inList) { html += '</ul>'; inList = false; } };
  while (i < lines.length) {
    const line = lines[i];
    if (/^### /.test(line)) { closeList(); html += `<h3>${inlineMd(line.slice(4))}</h3>`; i++; continue; }
    if (/^## /.test(line)) { closeList(); html += `<h2>${inlineMd(line.slice(3))}</h2>`; i++; continue; }
    if (/^# /.test(line)) { closeList(); html += `<h1>${inlineMd(line.slice(2))}</h1>`; i++; continue; }
    if (line.trim().startsWith('*Run ID')) { closeList(); html += `<div class="meta-line">${inlineMd(line.trim().slice(1, -1))}</div>`; i++; continue; }
    if (/^\|.*\|$/.test(line.trim())) {
      const tableLines = [];
      while (i < lines.length && /^\|.*\|$/.test(lines[i].trim())) { tableLines.push(lines[i].trim()); i++; }
      html += renderTable(tableLines); continue;
    }
    if (/^-\s+/.test(line)) {
      if (!inList) { html += '<ul>'; inList = true; }
      html += `<li>${inlineMd(line.replace(/^-\s+/, ''))}</li>`; i++; continue;
    }
    closeList();
    if (line.trim() === '') { i++; continue; }
    if (/^\*\*Recommendation:\*\*/.test(line.trim())) { html += `<div class="report-callout">${inlineMd(line)}</div>`; i++; continue; }
    html += `<p>${inlineMd(line)}</p>`; i++;
  }
  closeList();
  return html;
}
function inlineMd(s) { return s.replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>'); }
function renderTable(tableLines) {
  const rows = tableLines.map(l => l.slice(1, -1).split('|').map(c => c.trim()));
  const header = rows[0]; const body = rows.slice(2);
  let out = '<table><thead><tr>';
  header.forEach(h => out += `<th>${inlineMd(h)}</th>`);
  out += '</tr></thead><tbody>';
  body.forEach(r => { out += '<tr>'; r.forEach(c => out += `<td>${inlineMd(c)}</td>`); out += '</tr>'; });
  out += '</tbody></table>';
  return out;
}

/* =====================================================================
   Health / sidebar status
===================================================================== */
async function refreshHealth() {
  const { ok, body } = await apiGet('/health');
  const dot = qs('#health-dot'), text = qs('#health-text');
  const sDot = qs('#sidebar-status-dot'), sText = qs('#sidebar-status-text');
  const iDot = qs('#sidebar-inference-dot'), iText = qs('#sidebar-inference-text');
  if (!ok) {
    dot.className = 'dot err'; text.textContent = 'API unreachable';
    sDot.className = 'dot err'; sText.textContent = 'System Unreachable';
    iDot.className = 'dot neutral'; iText.textContent = 'Inference status unknown';
    return;
  }
  dot.className = 'dot ok'; sDot.className = 'dot ok pulse';
  sText.textContent = 'System Operational';
  const active = body.active_llm || 'unknown';
  const isFallback = active.startsWith('stub');
  const label = isFallback ? 'Fallback ready' : active.startsWith('bedrock') ? 'Bedrock configured' : 'Backend online';
  text.textContent = `${label} · ${active}`;
  iDot.className = 'dot ' + (isFallback ? 'warn' : 'ok');
  iText.textContent = label;
}

/* =====================================================================
   Sidebar recent runs + Research Runs tab
===================================================================== */
function badgeClassFor(status) {
  if (status === 'completed') return 'ok';
  if (status === 'failed') return 'err';
  if (status === 'running' || status === 'queued' || status === 'awaiting_approval') return 'warn';
  return 'neutral';
}

async function refreshRuns() {
  const { ok, body } = await apiGet('/runs?limit=30');
  if (!ok) return;
  state.runs = body;
  renderRecentSidebar();
  if (state.tab === 'runs') renderRunsPage();
}

function renderRecentSidebar() {
  const list = qs('#recent-list');
  list.replaceChildren();
  if (!state.runs.length) { list.appendChild(el('div', { class: 'recent-empty' }, 'No research runs yet.')); return; }
  state.runs.slice(0, 8).forEach(r => {
    const item = el('div', { class: 'recent-item' + (r.run_id === state.selectedRunId ? ' selected' : ''), role: 'listitem' }, [
      el('button', { class: 'recent-item-main', onclick: () => selectRun(r.run_id) }, [
        el('div', { class: 'q' }, r.query || '(empty query)'),
        el('div', { class: 'meta' }, [
          el('span', { class: `dot ${badgeClassFor(r.status)}` }),
          el('span', {}, r.status),
          el('span', {}, '·'),
          el('span', {}, relTime(r.created_at)),
        ]),
      ]),
      deleteButton(r.run_id, r.query),
    ]);
    list.appendChild(item);
  });
}

function selectRun(runId) {
  state.selectedRunId = runId;
  setTab('command');
  renderRecentSidebar();
  renderCommand();
  closeMobileSidebar();
}

/* =====================================================================
   Tabs
===================================================================== */
const TAB_TITLES = { command: 'Command Center', runs: 'Research', agents: 'Agents', documents: 'Documents', analytics: 'Analytics', about: 'About' };
const ALL_TABS = ['command', 'runs', 'agents', 'documents', 'analytics', 'about'];
function setTab(tab) {
  state.tab = tab;
  document.querySelectorAll('.nav-item').forEach(b => b.classList.toggle('active', b.dataset.tab === tab));
  qs('#about-btn').classList.toggle('active-link', tab === 'about');
  qs('#topbar-title').textContent = TAB_TITLES[tab];
  ALL_TABS.forEach(t => { qs(`#page-${t}`).style.display = t === tab ? '' : 'none'; });
  const activeEl = qs(`#page-${tab}`);
  activeEl.classList.remove('page-enter');
  void activeEl.offsetWidth;
  activeEl.classList.add('page-enter');
  if (tab === 'runs') renderRunsPage();
  if (tab === 'agents') renderAgentsPage();
  if (tab === 'documents') renderDocumentsPage();
  if (tab === 'analytics') renderAnalyticsPage();
  if (tab === 'about') renderAboutPage();
  closeMobileSidebar();
}
function closeMobileSidebar() {
  qs('#sidebar').classList.remove('open'); qs('#scrim').classList.remove('show');
  qs('#menu-toggle').setAttribute('aria-expanded', 'false');
}
document.querySelectorAll('.nav-item').forEach(b => b.addEventListener('click', () => setTab(b.dataset.tab)));
qs('#menu-toggle').addEventListener('click', () => {
  const open = qs('#sidebar').classList.toggle('open');
  qs('#scrim').classList.toggle('show', open);
  qs('#menu-toggle').setAttribute('aria-expanded', open ? 'true' : 'false');
});
qs('#scrim').addEventListener('click', closeMobileSidebar);
function startNewResearch() {
  state.selectedRunId = null;
  setTab('command'); renderRecentSidebar(); renderCommand();
  setTimeout(() => qs('#query-input')?.focus(), 60);
}
qs('#new-research-btn').addEventListener('click', startNewResearch);
qs('#sidebar-new-research-btn').addEventListener('click', () => { startNewResearch(); closeMobileSidebar(); });
qs('#about-btn').addEventListener('click', () => setTab('about'));

/* =====================================================================
   Command Center — empty state / composer
===================================================================== */
const QUERY_MAX = 4000;

/* =====================================================================
   Hero visual — a faint static "intelligence field": a sparse node
   network with a couple of slow signal-flow lines. Pure SVG/CSS, no
   canvas, no particle system — restrained on purpose (prefers-reduced-
   motion already neutralizes the two animated lines globally).
===================================================================== */
function heroField() {
  const W = 900, H = 280;
  const nodes = [
    [70, 60], [180, 140], [90, 210], [260, 40], [320, 170],
    [460, 90], [430, 220], [600, 50], [640, 190], [760, 110],
    [820, 200], [540, 250], [220, 250], [700, 30],
  ];
  const edges = [[0,1],[1,2],[1,3],[3,4],[4,5],[5,6],[5,7],[7,8],[8,9],[9,10],[6,11],[2,12],[7,13],[4,11]];
  const svg = svgEl('svg', { class: 'hero-field-svg', viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: 'xMidYMid slice' });
  edges.forEach(([a, b], i) => {
    const [x1, y1] = nodes[a], [x2, y2] = nodes[b];
    svg.appendChild(svgEl('line', { class: 'hero-field-edge' + (i % 5 === 0 ? ' flow' : ''), x1, y1, x2, y2 }));
  });
  nodes.forEach(([x, y], i) => {
    svg.appendChild(svgEl('circle', { class: 'hero-field-node', cx: x, cy: y, r: i % 3 === 0 ? 3 : 2 }));
  });
  return svg;
}

function renderComposerLanding() {
  const page = qs('#page-command');
  page.replaceChildren();

  page.appendChild(el('div', { class: 'hero' }, [
    el('div', { class: 'hero-field', 'aria-hidden': 'true' }, heroField()),
    el('p', { class: 'eyebrow', style: 'text-align:center;' }, 'Autonomous Research Engine'),
    el('h1', {}, ['Research, reason, verify.']),
    el('p', {}, 'Turn complex questions into evidence-grounded research. SYNQ coordinates specialized agents, fuses evidence, verifies claims, and produces structured reports.'),
  ]));

  const EXAMPLE_QUERY = 'Compare the latest approaches to reducing hallucinations in RAG systems';
  const textarea = el('textarea', {
    id: 'query-input', maxlength: String(QUERY_MAX),
    placeholder: 'What would you like SYNQ to investigate?',
    'aria-label': 'What would you like SYNQ to investigate?',
  });
  const counter = el('span', { class: 'char-count' }, `0 / ${QUERY_MAX}`);
  const updateCounter = () => {
    const n = textarea.value.length;
    counter.textContent = `${n} / ${QUERY_MAX}`;
    counter.classList.toggle('near-limit', n > QUERY_MAX * 0.9);
  };
  textarea.addEventListener('input', updateCounter);
  const submitBtn = el('button', { class: 'btn-submit', type: 'button' }, ['Start Research', el('span', {}, '→')]);
  const errorSlot = el('div', { class: 'composer-error' });

  submitBtn.addEventListener('click', async () => {
    const query = textarea.value.trim();
    if (!query) { errorSlot.style.display = 'block'; errorSlot.textContent = 'Enter a research question first.'; return; }
    submitBtn.disabled = true; submitBtn.textContent = 'Starting…'; errorSlot.style.display = 'none';
    let res;
    try {
      // Phase 3 (F): "Review plan first" stops after planning for approval.
      const payload = planToggle.checked ? { query, mode: 'plan' } : { query };
      res = await fetch('/research', { method: 'POST', headers: withApiKey({ 'content-type': 'application/json' }), body: JSON.stringify(payload) });
    } catch (e) {
      errorSlot.style.display = 'block';
      errorSlot.textContent = 'Could not reach the server. Please try again.';
      submitBtn.disabled = false; submitBtn.textContent = 'Start Research →';
      return;
    }
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      errorSlot.style.display = 'block';
      errorSlot.textContent = writeErrorMessage(res.status, body.detail, 'start research')
        || (body.detail && typeof body.detail === 'string' ? body.detail : 'Request rejected — check the length and content of your query.');
      submitBtn.disabled = false; submitBtn.textContent = 'Start Research →';
      return;
    }
    const job = await res.json();
    state.selectedRunId = job.run_id;
    showToast(job.status === 'awaiting_approval' ? 'Plan ready for your review' : 'Research started', 'info');
    refreshRuns(); renderCommand();
  });

  const planToggle = el('input', { type: 'checkbox', id: 'plan-toggle' });
  const planToggleRow = el('label', { class: 'plan-toggle', for: 'plan-toggle',
    title: 'See the plan and answer clarifying questions before any agent runs' }, [planToggle, el('span', {}, 'Review plan first')]);
  const exampleBtn = el('button', { class: 'btn-example', type: 'button' }, [icon('zap', 14), el('span', {}, 'Example Research')]);
  exampleBtn.addEventListener('click', () => { textarea.value = EXAMPLE_QUERY; updateCounter(); textarea.focus(); });

  const apiKeyInput = el('input', {
    id: 'api-key-input', type: 'password', autocomplete: 'off', spellcheck: 'false',
    placeholder: 'Needed to start or delete research', 'aria-describedby': 'api-key-help',
  });
  apiKeyInput.value = getApiKey();
  apiKeyInput.addEventListener('input', () => setApiKey(apiKeyInput.value.trim()));
  const apiKeyRow = el('div', { class: 'api-key-row' }, [
    el('label', { for: 'api-key-input' }, 'API key'),
    apiKeyInput,
    el('p', { id: 'api-key-help', class: 'api-key-help' }, 'Kept only in this browser tab (sessionStorage) and sent as the X-API-Key header.'),
  ]);

  page.appendChild(el('div', { class: 'composer' }, el('div', { class: 'composer-inner' }, [
    el('label', { for: 'query-input' }, 'What would you like SYNQ to investigate?'),
    el('p', { class: 'composer-sub' }, 'Ask a complex question. SYNQ will plan the investigation and coordinate the appropriate research agents.'),
    textarea,
    apiKeyRow,
    el('div', { class: 'composer-foot' }, [counter, el('div', { style: 'display:flex; gap:10px; align-items:center; flex-wrap:wrap;' }, [planToggleRow, exampleBtn, submitBtn])]),
    errorSlot,
  ])));

  page.appendChild(el('div', { class: 'capability-strip' }, [
    capChip('compass', null, 'Autonomous Planning'),
    capChip('share-2', null, 'Multi-Agent Research'),
    capChip('layers', null, 'Evidence Fusion'),
    capChip('shield', null, 'Claim Verification'),
    capChip('file-text', null, 'Grounded Reports'),
  ]));

  page.appendChild(el('div', { class: 'section', style: 'margin-top: 64px;' }, [
    el('p', { class: 'eyebrow', style: 'text-align:center;' }, 'How SYNQ Works'),
    el('div', { class: 'steps-grid' }, [
      step('compass', '01', 'Plan', 'Classifies intent and adaptively selects which specialist agents to dispatch.'),
      step('share-2', '02', 'Investigate', 'Research, Knowledge, GitHub, GraphRAG, ArXiv, and Web agents run concurrently.'),
      step('layers', '03', 'Fuse Evidence', 'Findings are clustered by real shared content — not a fixed taxonomy.'),
      step('activity', '04', 'Reason', 'Directly, or via Tree-of-Thoughts + Debate when a recommendation is requested.'),
      step('shield', '05', 'Verify', 'Every claim is checked against the retrieved evidence pool.'),
      step('file-text', '06', 'Report', 'A structured, cited markdown report with real evaluation metrics.'),
    ]),
  ]));
}
function capChip(iconName, n, label) {
  return el('div', { class: 'capability-chip' }, [icon(iconName, 15), n ? el('span', { class: 'n' }, n) : null, el('span', {}, label)]);
}
function step(iconName, num, title, desc) {
  return el('div', { class: 'step-card' }, [
    el('div', { class: 'step-icon' }, icon(iconName, 16)),
    el('div', { class: 'num' }, num), el('div', { class: 't' }, title), el('div', { class: 'd' }, desc),
  ]);
}

/* =====================================================================
   Command Center — selected run
===================================================================== */
function renderSkeleton(pageSel) {
  const page = qs(pageSel); page.replaceChildren();
  for (let i = 0; i < 3; i++) page.appendChild(el('div', { class: 'skeleton skeleton-block' }));
}

async function renderCommand() {
  if (!state.selectedRunId) { renderComposerLanding(); await renderFleetSnapshot(); return; }
  renderSkeleton('#page-command');

  const { ok, body: job, status } = await apiGet(`/research/${state.selectedRunId}`);
  if (!ok) {
    const page = qs('#page-command'); page.replaceChildren();
    page.appendChild(errorBanner(status === 404 ? 'Run not found.' : 'Could not load this research run.'));
    return;
  }

  let trace = null;
  if (job.status === 'completed') { const t = await apiGet(`/research/${state.selectedRunId}/trace`); if (t.ok) trace = t.body; }

  renderRunWorkspace(job, trace);

  if ((job.status === 'completed' || job.status === 'failed') && !state.notifiedRunIds.has(job.run_id)) {
    state.notifiedRunIds.add(job.run_id);
    showToast(job.status === 'completed' ? 'Research completed' : 'Research run failed', job.status === 'completed' ? 'ok' : 'err');
  }

  clearTimeout(state.pollHandle);
  state.pollHandle = null;
  stopOtherStreams(job.run_id);
  if (job.status === 'queued' || job.status === 'running') {
    // Live events over SSE first; the 1.2 s poll is the fallback when the
    // stream can't be opened or drops before the run finishes.
    const live = liveStreams[job.run_id];
    const streaming = live ? !live.closed : startEventStream(job.run_id);
    if (!streaming) {
      state.pollHandle = setTimeout(() => { if (state.selectedRunId === job.run_id) { renderCommand(); refreshRuns(); } }, 1200);
    }
  }
}

/* =====================================================================
   Live progress (Phase 3, D): GET /research/{id}/events read with fetch()
   and a streamed body reader, because EventSource can't send X-API-Key.
===================================================================== */
const liveStreams = {};  // run_id -> { controller, events, closed, failed }
function stopOtherStreams(runId) {
  for (const id of Object.keys(liveStreams)) {
    if (id !== runId) { try { liveStreams[id].controller.abort(); } catch (e) { /* already closed */ } delete liveStreams[id]; }
  }
}
function startEventStream(runId) {
  if (!window.fetch || !window.TextDecoder || !window.AbortController) return false;
  const s = { controller: new AbortController(), events: [], closed: false, failed: false, refresh: null };
  liveStreams[runId] = s;
  (async () => {
    try {
      const resp = await fetch(`/research/${runId}/events`, {
        headers: withApiKey({ Accept: 'text/event-stream' }), signal: s.controller.signal, cache: 'no-store',
      });
      if (!resp.ok || !resp.body || !resp.body.getReader) throw new Error(`stream unavailable (${resp.status})`);
      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buf = '';
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true }).replace(/\r\n/g, '\n');
        let cut;
        while ((cut = buf.indexOf('\n\n')) >= 0) {
          handleStreamBlock(runId, s, buf.slice(0, cut));
          buf = buf.slice(cut + 2);
        }
      }
    } catch (e) {
      if (e.name !== 'AbortError') s.failed = true;
    } finally {
      s.closed = true;
      // Done, failed, or dropped: one fresh render; renderCommand falls back
      // to polling if the run is somehow still going.
      if (liveStreams[runId] === s && state.selectedRunId === runId) { renderCommand(); refreshRuns(); }
    }
  })();
  return true;
}
function handleStreamBlock(runId, s, block) {
  let type = 'message', data = {};
  for (const line of block.split('\n')) {
    if (line.startsWith('event: ')) type = line.slice(7).trim();
    else if (line.startsWith('data: ')) { try { data = JSON.parse(line.slice(6)); } catch (e) { data = {}; } }
  }
  if (type === 'heartbeat') return;
  s.events.push({ type, data });
  if (s.events.length > 60) s.events.shift();
  clearTimeout(s.refresh);  // coalesce bursts (agents often finish together) into one render
  s.refresh = setTimeout(() => { if (state.selectedRunId === runId && !s.closed) renderCommand(); }, 250);
}
function describeLiveEvent(ev) {
  const d = ev.data || {};
  if (ev.type === 'stage_started') return `Started: ${STAGE_LABELS[d.stage] || d.stage}`;
  if (ev.type === 'stage_finished') return `Finished: ${STAGE_LABELS[d.stage] || d.stage} (${d.duration_ms} ms)`;
  if (ev.type === 'agent_finished') {
    const name = (AGENT_META[d.agent] || {}).name || d.agent;
    return d.success ? `${name} returned ${d.evidence_count} evidence item(s)` : `${name} failed`;
  }
  if (ev.type === 'done') return 'Run finished';
  if (ev.type === 'failed') return `Run failed${d.error ? ': ' + d.error : ''}`;
  return ev.type;
}
function liveEventList(runId) {
  const s = liveStreams[runId];
  if (!s || !s.events.length) return null;
  return el('ul', { class: 'live-events', 'aria-live': 'polite' },
    s.events.slice(-5).reverse().map(ev => el('li', {}, describeLiveEvent(ev))));
}

async function renderFleetSnapshot() {
  const { ok, body } = await apiGet('/stats');
  if (!ok || !body.total_runs) return;
  const page = qs('#page-command');
  page.appendChild(el('div', { class: 'section' }, [
    el('div', { class: 'section-head' }, [el('h2', { class: 'section-title' }, 'System Snapshot'), el('span', { class: 'faint', style: 'font-size:0.78rem;' }, `${body.total_runs} runs`)]),
    fleetKpiGrid(body),
  ]));
}

function errorBanner(msg) { return el('div', { class: 'error-banner' }, [el('div', { class: 'title' }, 'Something went wrong'), el('div', {}, msg)]); }

function runSummaryCard(job, r) {
  const elapsed = job.completed_at ? `${((new Date(job.completed_at) - new Date(job.created_at)) / 1000).toFixed(1)}s`
    : `${((Date.now() - new Date(job.created_at)) / 1000).toFixed(0)}s elapsed`;
  const card = el('div', { class: 'card run-header-card' });
  card.appendChild(el('div', { class: 'run-header-top' }, [
    el('div', { class: 'run-q' }, job.query),
    el('span', { class: `badge ${badgeClassFor(job.status)}` }, job.status),
  ]));
  const chips = el('div', { class: 'run-stat-row' });
  chips.appendChild(statChip('clock', elapsed));
  chips.appendChild(statChip('grid', `Run ${shortId(job.run_id)}`));
  if (r.confidence != null) chips.appendChild(statChip('activity', `${r.confidence.toFixed(2)} confidence`));
  if (r.evidence) chips.appendChild(statChip('layers', `${r.evidence.length} evidence`));
  if (r.verification) chips.appendChild(statChip(isVerified(r.verification) ? 'check-circle' : 'alert-triangle',
    verificationLabel(r.verification, 'chip')));
  card.appendChild(chips);
  if (job.status === 'completed' && r.reasoning_model_used) {
    const inf = describeInference(r.reasoning_model_used);
    card.appendChild(el('div', { class: `inference-strip ${inf.isFallback ? 'fallback' : 'real'}` }, [
      el('span', { class: 'inference-icon' }, icon(inf.isFallback ? 'refresh-cw' : 'check-circle', 18)),
      el('div', {}, [el('div', { class: 'label' }, inf.label), el('div', { class: 'sub' }, inf.sub)]),
    ]));
  }
  if (job.status === 'queued' || job.status === 'running') {
    const phaseLabel = job.status === 'queued' ? 'Queued — starting shortly' : (STAGE_LABELS[job.current_stage] || 'Working');
    card.appendChild(el('div', { class: 'researching-strip' }, [
      el('span', { class: 'dot ok pulse' }),
      el('div', {}, [el('div', { class: 'label' }, 'Researching'), el('div', { class: 'sub' }, phaseLabel),
        liveEventList(job.run_id)]),
    ]));
  }
  return card;
}
function runKpi(label, value, mono) {
  return el('div', { class: 'run-kpi' }, [el('div', { class: 'k' }, label), el('div', { class: 'v' + (mono ? ' mono' : '') }, value)]);
}
function statChip(iconName, text) {
  return el('span', { class: 'run-stat-chip' }, [icon(iconName, 14), el('span', {}, text)]);
}

/* =====================================================================
   Orchestration diagram — SVG, built from real plan.subtasks depends_on
===================================================================== */
function computeLayers(subtasks) {
  const byId = Object.fromEntries(subtasks.map(t => [t.id, t]));
  const layerOf = {};
  function depth(id, seen) {
    if (layerOf[id] != null) return layerOf[id];
    const t = byId[id];
    if (!t || !t.depends_on.length) return (layerOf[id] = 0);
    if (seen.has(id)) return 0;
    seen.add(id);
    return (layerOf[id] = 1 + Math.max(...t.depends_on.map(dep => depth(dep, seen))));
  }
  subtasks.forEach(t => depth(t.id, new Set()));
  const maxLayer = Math.max(0, ...Object.values(layerOf));
  const layers = [];
  for (let L = 0; L <= maxLayer; L++) layers.push(subtasks.filter(t => layerOf[t.id] === L));
  return { layers, layerOf };
}

function truncate(s, n) { return s.length > n ? s.slice(0, n - 1) + '…' : s; }

/* =====================================================================
   Research Fabric — the signature orchestration visual. A central
   orchestrator hub fans out to the specialist agents actually
   dispatched for this run (layer 0 of the real depends_on graph),
   which flow into the linear synthesis pipeline (fuse -> reason ->
   verify -> reflect, layers 1+) — all positions derived from
   computeLayers' generic topological layering over the plan's real
   depends_on edges, never a hardcoded pipeline shape.
===================================================================== */
function researchFabricDiagram(plan, r, job) {
  const { layers } = computeLayers(plan.subtasks);
  const timings = r.node_timings_ms || {};
  const agentCallByName = Object.fromEntries((r.agent_calls || []).map(a => [a.agent, a]));
  const currentStage = job.status === 'running' ? job.current_stage : null;

  function nodeStatus(t) {
    const meta = nodeMeta(t.assigned_agent);
    if (meta.kind === 'agent') {
      const call = agentCallByName[t.assigned_agent];
      if (call) return call.success ? 'done' : 'failed';
      if (currentStage === 'run_agents') return 'current';
      return 'pending';
    }
    const doneTiming = timings[meta.stage] != null;
    if (doneTiming) return 'done';
    if (currentStage === meta.stage) return 'current';
    return 'pending';
  }

  const gatherLayer = layers[0] || [];
  const spineLayers = layers.slice(1);
  const hubR = 32, agentR = 28, arcR = 168;
  const n = gatherLayer.length;
  const spread = n > 1 ? Math.min(130, 26 * (n - 1)) : 0;

  const SPINE_W = 176, SPINE_H = 56, SPINE_HGAP = 18, SPINE_VGAP = 38;
  const spineRowWidth = Math.max(0, ...spineLayers.map(l => l.length * SPINE_W + (l.length - 1) * SPINE_HGAP));
  const agentRowHalfWidth = n ? arcR * Math.sin((spread / 2) * Math.PI / 180) + agentR + 30 : 0;

  const W = Math.max(620, agentRowHalfWidth * 2, spineRowWidth + 60);
  const cx = W / 2, hubY = 36;
  const agentRowY = hubY + hubR + 92;

  const agentPositions = gatherLayer.map((t, i) => {
    const frac = n > 1 ? (i / (n - 1)) - 0.5 : 0;
    const rad = (frac * spread * Math.PI) / 180;
    return { id: t.id, t, x: cx + arcR * Math.sin(rad), y: agentRowY + 18 * (1 - Math.cos(rad)) };
  });

  const spineStartY = agentRowY + agentR + 56;
  const spinePositions = {};
  spineLayers.forEach((layer, li) => {
    const w = layer.length * SPINE_W + (layer.length - 1) * SPINE_HGAP;
    const startX = cx - w / 2;
    const y = spineStartY + li * (SPINE_H + SPINE_VGAP);
    layer.forEach((t, i) => { spinePositions[t.id] = { x: startX + i * (SPINE_W + SPINE_HGAP), y, w: SPINE_W, h: SPINE_H }; });
  });
  const totalH = (spineLayers.length ? spineStartY + spineLayers.length * (SPINE_H + SPINE_VGAP) - SPINE_VGAP : agentRowY + agentR + 20) + 24;

  const svg = svgEl('svg', { class: 'fabric-svg', viewBox: `0 0 ${W} ${totalH}`, width: W, height: totalH, role: 'img', 'aria-label': 'Research orchestration diagram' });
  svg.appendChild(svgEl('defs', {}, svgEl('radialGradient', { id: 'fabricHub' }, [
    svgEl('stop', { offset: '0%', 'stop-color': 'var(--accent)' }),
    svgEl('stop', { offset: '100%', 'stop-color': '#4c1d95' }),
  ])));

  // Edges: hub -> each dispatched agent
  agentPositions.forEach(p => {
    const isActive = nodeStatus(p.t) === 'current';
    svg.appendChild(svgEl('path', {
      class: 'fabric-edge' + (isActive ? ' active' : ''),
      d: `M ${cx} ${hubY + hubR} C ${cx} ${hubY + hubR + 34}, ${p.x} ${p.y - agentR - 30}, ${p.x} ${p.y - agentR}`,
    }));
  });

  // Edges: agents/prior stage -> each synthesis stage, from real depends_on
  spineLayers.forEach(layer => layer.forEach(t => {
    const to = spinePositions[t.id];
    const isActive = nodeStatus(t) === 'current';
    (t.depends_on.length ? t.depends_on : ['__hub__']).forEach(depId => {
      let fromPos;
      if (depId === '__hub__') fromPos = { x: cx, y: hubY + hubR };
      else if (spinePositions[depId]) fromPos = { x: spinePositions[depId].x + spinePositions[depId].w / 2, y: spinePositions[depId].y + spinePositions[depId].h };
      else { const ap = agentPositions.find(p => p.id === depId); fromPos = ap ? { x: ap.x, y: ap.y + agentR } : null; }
      if (!fromPos || !to) return;
      const x2 = to.x + to.w / 2, y2 = to.y;
      const midY = (fromPos.y + y2) / 2;
      svg.appendChild(svgEl('path', {
        class: 'fabric-edge' + (isActive ? ' active' : ''),
        d: `M ${fromPos.x} ${fromPos.y} C ${fromPos.x} ${midY}, ${x2} ${midY}, ${x2} ${y2}`,
      }));
    });
  }));

  // Hub
  const hub = svgEl('g', { class: 'fabric-hub', transform: `translate(${cx},${hubY})` });
  hub.appendChild(svgEl('circle', { r: hubR, fill: 'url(#fabricHub)' }));
  const hubIcon = icon('cpu', 20); hubIcon.setAttribute('x', -10); hubIcon.setAttribute('y', -16);
  hub.appendChild(hubIcon);
  hub.appendChild(svgEl('text', { class: 'fabric-hub-label', y: 18 }, [document.createTextNode('Orchestrator')]));
  svg.appendChild(hub);

  // Dispatched agents (radial burst)
  agentPositions.forEach(p => {
    const meta = nodeMeta(p.t.assigned_agent);
    const st = nodeStatus(p.t);
    const call = agentCallByName[p.t.assigned_agent];
    const g = svgEl('g', { class: `fabric-agent ${st}`, transform: `translate(${p.x},${p.y})` });
    g.appendChild(svgEl('circle', { r: agentR }));
    const ic = icon(meta.icon || 'search', 15); ic.setAttribute('x', -7.5); ic.setAttribute('y', -7.5);
    g.appendChild(ic);
    if (st === 'current') g.appendChild(svgEl('animate', { attributeName: 'r', values: `${agentR};${agentR + 3};${agentR}`, dur: '1.4s', repeatCount: 'indefinite' }));
    g.appendChild(svgEl('text', { class: 'fabric-agent-name', y: agentR + 15 }, [document.createTextNode(truncate(meta.name.replace(' Agent', ''), 15))]));
    const metaTxt = st === 'done' && call ? fmtMs(call.latency_ms) : st === 'current' ? 'running…' : st === 'failed' ? 'failed' : 'pending';
    g.appendChild(svgEl('text', { class: 'fabric-agent-meta', y: agentR + 28 }, [document.createTextNode(metaTxt)]));
    svg.appendChild(g);
  });

  // Synthesis pipeline (linear spine)
  spineLayers.forEach(layer => layer.forEach(t => {
    const pos = spinePositions[t.id];
    const meta = nodeMeta(t.assigned_agent);
    const st = nodeStatus(t);
    const g = svgEl('g', { class: `orch-node ${st}`, transform: `translate(${pos.x},${pos.y})` });
    g.appendChild(svgEl('rect', { width: pos.w, height: pos.h, rx: 10 }));
    const ic = icon(meta.icon || 'activity', 15); ic.setAttribute('x', 12); ic.setAttribute('y', (pos.h - 15) / 2);
    g.appendChild(ic);
    g.appendChild(svgEl('text', { class: 'n-name', x: 36, y: pos.h / 2 - 3 }, [document.createTextNode(truncate(meta.name, 17))]));
    const metaText = st === 'done' && timings[meta.stage] != null ? fmtMs(timings[meta.stage]) : st === 'current' ? 'running…' : st === 'failed' ? 'failed' : 'pending';
    g.appendChild(svgEl('text', { class: 'n-meta', x: 36, y: pos.h / 2 + 13 }, [document.createTextNode(metaText)]));
    svg.appendChild(g);
  }));

  return el('div', { class: 'orchestration-wrap' }, svg);
}

function orchestrationCard(job, r) {
  const card = el('div', { class: 'card' });
  card.appendChild(el('div', { class: 'section-head' }, [el('h2', { class: 'section-title' }, 'Live Orchestration'), el('span', { class: 'faint', style: 'font-size:0.78rem;' }, job.status === 'running' ? 'In progress' : 'Completed')]));
  if (r.plan) card.appendChild(researchFabricDiagram(r.plan, r, job));
  else card.appendChild(el('p', { class: 'muted' }, 'No plan recorded for this run.'));
  return card;
}

/* =====================================================================
   Agent activity (per-run) + Agent constellation
===================================================================== */
function agentActivityCard(r) {
  const card = el('div', { class: 'card' });
  card.appendChild(el('div', { class: 'section-head' }, [el('h2', { class: 'section-title' }, `Agent Activity`), el('span', { class: 'faint', style: 'font-size:0.78rem;' }, `${r.agent_calls.length} dispatched`)]));
  const grid = el('div', { class: 'agent-grid' });
  r.agent_calls.forEach(a => {
    const meta = nodeMeta(a.agent);
    const statusCls = a.success ? 'completed' : 'failed';
    const c = el('div', { class: 'agent-card' }, [
      el('div', { class: 'top' }, [
        el('span', { class: 'name-with-icon' }, [icon(meta.icon || 'grid', 15), el('span', { class: 'name' }, meta.name)]),
        el('span', { class: `status-line ${statusCls}` }, [el('span', { class: 'dot ' + (a.success ? 'ok' : 'err') }), a.success ? 'Completed' : 'Failed']),
      ]),
      el('div', { class: 'role' }, meta.role),
      el('div', { class: 'stats' }, [el('span', {}, ['Evidence ', el('b', {}, String(a.evidence_count))]), el('span', {}, ['Time ', el('b', {}, fmtMs(a.latency_ms))])]),
    ]);
    if (!a.success && a.error) c.appendChild(el('div', { class: 'err-msg' }, a.error));
    grid.appendChild(c);
  });
  card.appendChild(grid);
  return card;
}

/* =====================================================================
   Agent Network — interactive architecture explorer for the Agents
   tab. Full 7-agent roster arranged radially around the orchestrator;
   clicking (or Enter/Space on) an agent opens the detail panel below.
   Status/latency shown are real, from the selected run's agent_calls
   when one exists — otherwise every agent is honestly "idle".
===================================================================== */
function agentNetworkDiagram(agentCalls) {
  const size = 460;
  const cx = size / 2, cy = size / 2, hubR = 42, nodeR = 36, orbitR = size / 2 - nodeR - 16;
  const svg = svgEl('svg', { class: 'constellation-svg', viewBox: `0 0 ${size} ${size}`, width: '100%', height: size, role: 'img', 'aria-label': 'Agent network — select an agent for details' });
  svg.appendChild(svgEl('defs', {}, svgEl('radialGradient', { id: 'hubGradient' }, [
    svgEl('stop', { offset: '0%', 'stop-color': 'var(--accent)' }),
    svgEl('stop', { offset: '100%', 'stop-color': '#4c1d95' }),
  ])));
  const keys = Object.keys(AGENT_META);
  const callByKey = Object.fromEntries((agentCalls || []).map(a => [a.agent, a]));

  keys.forEach((key, i) => {
    const angle = (2 * Math.PI * i) / keys.length - Math.PI / 2;
    const x = cx + orbitR * Math.cos(angle), y = cy + orbitR * Math.sin(angle);
    svg.appendChild(svgEl('line', { class: 'const-edge', x1: cx, y1: cy, x2: x, y2: y }));
  });

  const hub = svgEl('g', { class: 'const-hub' });
  hub.appendChild(svgEl('circle', { cx, cy, r: hubR }));
  const hi = icon('cpu', 20); hi.setAttribute('x', cx - 10); hi.setAttribute('y', cy - 16);
  hub.appendChild(hi);
  hub.appendChild(svgEl('text', { x: cx, y: cy + 21 }, [document.createTextNode('SYNQ')]));
  svg.appendChild(hub);

  keys.forEach((key, i) => {
    const angle = (2 * Math.PI * i) / keys.length - Math.PI / 2;
    const x = cx + orbitR * Math.cos(angle), y = cy + orbitR * Math.sin(angle);
    const call = callByKey[key];
    const status = call ? (call.success ? 'completed' : 'failed') : 'idle';
    const meta = AGENT_META[key];
    const selected = state.selectedAgentKey === key;
    const g = svgEl('g', {
      class: `const-node ${status}${selected ? ' selected' : ''}`, transform: `translate(${x},${y})`,
      tabindex: '0', role: 'button', 'aria-label': `${meta.name} — ${status}`,
    });
    g.appendChild(svgEl('circle', { r: nodeR }));
    const ic = icon(meta.icon, 17); ic.setAttribute('x', -8.5); ic.setAttribute('y', -14);
    g.appendChild(ic);
    g.appendChild(svgEl('text', { class: 'const-node-label', y: nodeR - 9 }, [document.createTextNode(meta.name.replace(' Agent', ''))]));
    const activate = () => { state.selectedAgentKey = key; renderAgentsPage(); };
    g.addEventListener('click', activate);
    g.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); activate(); } });
    svg.appendChild(g);
  });
  return svg;
}

function agentDetailPanel(key, agentCalls) {
  const panel = el('div', { class: 'agent-detail-panel' });
  if (!key) {
    panel.appendChild(el('div', { class: 'agent-detail-empty' }, [
      icon('share-2', 28),
      el('p', {}, 'Select an agent in the network to see its role and, when available, its real outcome from the selected run.'),
    ]));
    return panel;
  }
  const meta = AGENT_META[key];
  const call = (agentCalls || []).find(a => a.agent === key);
  panel.appendChild(el('div', { class: 'agent-detail-head' }, [
    el('span', { class: 'agent-detail-icon' }, icon(meta.icon, 22)),
    el('div', {}, [el('div', { class: 'agent-detail-name' }, meta.name), el('div', { class: 'agent-detail-role' }, meta.role)]),
  ]));
  const dl = el('dl', { class: 'agent-detail-stats' });
  [
    ['Status', call ? (call.success ? 'Completed' : 'Failed') : 'Idle — not dispatched in the selected run'],
    ['Latency', call ? fmtMs(call.latency_ms) : '—'],
    ['Evidence produced', call ? String(call.evidence_count) : '—'],
    ['Tool used', meta.tool],
  ].forEach(([k, v]) => { dl.appendChild(el('dt', {}, k)); dl.appendChild(el('dd', {}, v)); });
  panel.appendChild(dl);
  if (call && !call.success && call.error) panel.appendChild(el('div', { class: 'err-msg', style: 'margin-top: var(--sp-3);' }, call.error));
  return panel;
}

/* =====================================================================
   Report / Evidence / Verification
===================================================================== */
function reportCard(r) {
  const card = el('div', { class: 'card' });
  const runId = state.selectedRunId;
  const exportBtns = el('div', { class: 'export-buttons', role: 'group', 'aria-label': 'Download the report' },
    [['md', 'Markdown'], ['docx', 'Word'], ['pdf', 'PDF']].map(([fmt, label]) => {
      const b = el('button', { class: 'btn-secondary', type: 'button' }, label);
      b.addEventListener('click', () => exportReport(runId, fmt, b));
      return b;
    }));
  card.appendChild(el('div', { class: 'section-head' }, [el('h2', { class: 'section-title' }, 'Research Report'), exportBtns]));
  const stats = el('div', { class: 'run-stat-row', style: 'margin-bottom: var(--sp-4);' });
  if (r.confidence != null) stats.appendChild(statChip('activity', `${r.confidence.toFixed(2)} confidence`));
  if (r.evidence) stats.appendChild(statChip('layers', `${r.evidence.length} evidence items`));
  if (r.verification) stats.appendChild(statChip(isVerified(r.verification) ? 'check-circle' : 'alert-triangle',
    verificationLabel(r.verification, 'stat')));
  if (stats.children.length) card.appendChild(stats);
  const body = el('div', { class: 'report-doc' });
  body.innerHTML = renderMarkdown(r.final_report_markdown);
  card.appendChild(body);
  return card;
}

/* Phase 3 (E): downloads go through fetch() so the X-API-Key header is sent. */
async function exportReport(runId, fmt, button) {
  if (!runId) return;
  if (button) button.disabled = true;
  try {
    const resp = await fetch(`/research/${runId}/export?format=${fmt}`, { headers: withApiKey({}) });
    if (!resp.ok) {
      let detail = null;
      try { detail = (await resp.json()).detail; } catch (e) { /* not JSON */ }
      showToast(writeErrorMessage(resp.status, detail, 'export reports')
        || (typeof detail === 'string' && detail) || `Export failed (HTTP ${resp.status}).`, 'err');
      return;
    }
    const blob = await resp.blob();
    const match = /filename="([^"]+)"/.exec(resp.headers.get('Content-Disposition') || '');
    const a = el('a', { href: URL.createObjectURL(blob), download: match ? match[1] : `synq-report.${fmt}` });
    document.body.appendChild(a);
    a.click();
    setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
  } catch (e) {
    showToast('Export failed: could not reach the server.', 'err');
  } finally {
    if (button) button.disabled = false;
  }
}

/* Phase 3 (F): plan mode. The run waits (up to 24 h) until the plan is
   approved; answers and the agent selection go to POST /approve. */
function renderPlanReview(job) {
  const review = (job.result || {}).plan_review || {};
  const card = el('div', { class: 'card plan-review' });
  card.appendChild(el('div', { class: 'section-head' }, [
    el('h2', { class: 'section-title' }, 'Review the plan'),
    el('span', { class: 'faint', style: 'font-size:0.78rem;' }, 'Nothing has run yet · expires 24 h after planning'),
  ]));
  if (review.plan) {
    card.appendChild(el('p', { class: 'muted', style: 'font-size:0.85rem;' }, review.plan.goal));
    card.appendChild(el('ol', { class: 'plan-steps' }, review.plan.subtasks.map(t => el('li', {}, t.description))));
  }
  const questions = review.clarifying_questions || [];
  const answerInputs = {};
  if (questions.length) {
    card.appendChild(el('h3', { class: 'plan-sub' }, `Clarifying questions (${review.question_source === 'llm' ? 'from the model' : 'heuristic'})`));
    for (const q of questions) {
      const input = el('input', { type: 'text', id: `answer-${q.id}`, maxlength: '500', placeholder: 'Optional answer' });
      answerInputs[q.id] = input;
      card.appendChild(el('div', { class: 'plan-question' }, [el('label', { for: `answer-${q.id}` }, q.question), input]));
    }
  }
  card.appendChild(el('h3', { class: 'plan-sub' }, 'Agents to run'));
  const agentBoxes = {};
  card.appendChild(el('div', { class: 'agent-checklist' }, (review.proposed_agents || []).map(name => {
    const box = el('input', { type: 'checkbox', id: `agent-${name}` });
    box.checked = true;
    agentBoxes[name] = box;
    return el('label', { for: `agent-${name}`, class: 'agent-check' },
      [box, el('span', {}, (AGENT_META[name] || {}).name || name)]);
  })));
  const err = el('div', { class: 'composer-error' });
  const approveBtn = el('button', { class: 'btn-submit', type: 'button' }, 'Approve and start research');
  approveBtn.addEventListener('click', async () => {
    const agents = Object.keys(agentBoxes).filter(n => agentBoxes[n].checked);
    if (!agents.length) { err.style.display = 'block'; err.textContent = 'Choose at least one agent.'; return; }
    const answers = {};
    for (const [id, input] of Object.entries(answerInputs)) { if (input.value.trim()) answers[id] = input.value.trim(); }
    approveBtn.disabled = true; err.style.display = 'none';
    let res;
    try {
      res = await fetch(`/research/${job.run_id}/approve`, { method: 'POST',
        headers: withApiKey({ 'content-type': 'application/json' }), body: JSON.stringify({ answers, agents }) });
    } catch (e) {
      err.style.display = 'block'; err.textContent = 'Could not reach the server. Please try again.';
      approveBtn.disabled = false; return;
    }
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      err.style.display = 'block';
      err.textContent = writeErrorMessage(res.status, body.detail, 'approve plans')
        || (typeof body.detail === 'string' ? body.detail : `Approval failed (HTTP ${res.status}).`);
      approveBtn.disabled = false; return;
    }
    showToast('Plan approved: research started', 'info');
    refreshRuns(); renderCommand();
  });
  card.appendChild(el('div', { class: 'composer-foot' }, [el('span', {}, ''), approveBtn]));
  card.appendChild(err);
  return card;
}

function evidenceCard(r) {
  const card = el('div', { class: 'card' });
  const rel = r.relevance;
  const countText = rel && typeof rel.dropped === 'number'
    ? `${r.evidence.length} items · ${rel.dropped} dropped as not relevant (${rel.relevance_method})`
    : `${r.evidence.length} items`;
  card.appendChild(el('div', { class: 'section-head' }, [el('h2', { class: 'section-title' }, 'Evidence Explorer'), el('span', { class: 'faint', style: 'font-size:0.78rem;' }, countText)]));
  if (!r.evidence.length) {
    card.appendChild(el('p', { class: 'muted', style: 'font-size:0.85rem;' }, 'No relevant evidence found for this question.'));
  }

  const sourceTypes = [...new Set(r.evidence.map(e => e.source))];
  let activeFilter = 'All';
  const filterRow = el('div', { class: 'evidence-filter-row' });
  const clustersRoot = el('div', {});

  function renderFilters() {
    filterRow.replaceChildren();
    const makeChip = (label, value) => {
      const chip = el('button', { class: 'filter-chip' + (activeFilter === value ? ' active' : ''), type: 'button' }, label);
      chip.addEventListener('click', () => { activeFilter = value; renderFilters(); renderClusters(); });
      return chip;
    };
    filterRow.appendChild(makeChip('All', 'All'));
    sourceTypes.forEach(st => filterRow.appendChild(makeChip(sourceMeta(st).label, st)));
  }

  function renderClusters() {
    clustersRoot.replaceChildren();
    const filtered = activeFilter === 'All' ? r.evidence : r.evidence.filter(e => e.source === activeFilter);
    const byCluster = {};
    filtered.forEach(e => { (byCluster[e.cluster] = byCluster[e.cluster] || []).push(e); });
    if (!Object.keys(byCluster).length) { clustersRoot.appendChild(el('p', { class: 'faint', style: 'padding: var(--sp-3) 0;' }, 'No evidence matches this filter.')); return; }
    Object.entries(byCluster).forEach(([cluster, items]) => {
      const wrap = el('div', { class: 'evidence-cluster' });
      const itemsEl = el('div', { class: 'evidence-items', style: 'display:none;' });
      const head = el('button', { class: 'evidence-cluster-head' }, [
        el('span', { class: 'name' }, cluster),
        el('span', { class: 'cluster-right' }, [el('span', { class: 'count' }, `${items.length} item${items.length === 1 ? '' : 's'}`), icon('chevron-down', 14)]),
      ]);
      head.addEventListener('click', () => {
        const open = itemsEl.style.display === 'none';
        itemsEl.style.display = open ? '' : 'none';
        head.classList.toggle('open', open);
      });
      wrap.appendChild(head);
      items.forEach(e => {
        const stanceBadge = e.stance === 'supporting' ? 'ok' : (e.stance === 'contradicting' ? 'err' : 'neutral');
        const sm = sourceMeta(e.source);
        const card2 = el('div', { class: 'evidence-card' });
        card2.appendChild(el('div', { class: 'row1' }, [
          el('span', { class: `source-badge ${sm.cls}` }, sm.label),
          el('span', { class: 'cid' }, e.citation_id),
          el('span', { class: 'claim' }, e.claim),
          el('span', { class: `badge ${stanceBadge}` }, e.stance),
        ]));
        card2.appendChild(el('div', { class: 'evidence-confidence-bar' }, el('span', { style: `width:${Math.round(e.confidence * 100)}%` })));
        card2.appendChild(el('div', { class: 'detail' }, el('dl', {}, [
          el('dt', {}, e.document_id ? 'Uploaded document' : 'Source detail'),
          el('dd', {}, e.document_id ? `${e.source_detail || ''} (id ${e.document_id})` : (e.source_detail || '—')),
          el('dt', {}, 'Confidence'), el('dd', {}, String(e.confidence)),
          el('dt', {}, 'Agent'), el('dd', {}, e.agent || '—'),
        ])));
        card2.addEventListener('click', () => card2.classList.toggle('expanded'));
        itemsEl.appendChild(card2);
      });
      wrap.appendChild(itemsEl);
      clustersRoot.appendChild(wrap);
    });
  }

  if (sourceTypes.length > 1) { renderFilters(); card.appendChild(filterRow); }
  renderClusters();
  card.appendChild(clustersRoot);
  return card;
}

function verificationCard(r) {
  const v = r.verification;
  const card = el('div', { class: 'card' });
  card.appendChild(el('div', { class: 'section-head' }, el('h2', { class: 'section-title' }, 'Claim Verification')));
  card.appendChild(el('div', { class: 'verification-hero' }, [
    el('span', { class: `verification-hero-icon ${isVerified(v) ? 'ok' : 'warn'}` }, icon(isVerified(v) ? 'check-circle' : 'alert-triangle', 24)),
    el('div', {}, [
      el('div', { class: 'headline', style: isVerified(v) ? 'color: var(--ok);' : 'color: var(--warn);' },
        verificationLabel(v, 'headline')),
      el('div', { class: 'sub' }, v.notes),
    ]),
  ]));
  if (r.verification_loops) card.appendChild(el('p', { class: 'faint', style: 'font-size:0.78rem;' }, `${r.verification_loops} additional research retry loop(s) triggered.`));
  (v.unsupported_claims || []).forEach(c => {
    card.appendChild(el('div', { class: 'flagged-claim' }, [el('span', { class: 'badge warn' }, 'Needs review'), el('p', {}, c)]));
  });
  if (r.reflection) {
    card.appendChild(el('div', { class: 'run-kpis', style: 'margin-top:20px;' }, [
      runKpi('Final confidence', r.reflection.final_confidence.toFixed(2)),
    ]));
    if (r.reflection.remaining_gaps && r.reflection.remaining_gaps.length) {
      card.appendChild(el('p', { class: 'faint', style: 'font-size:0.78rem; margin-top:16px;' }, 'Remaining gaps:'));
      const ul = el('ul', { style: 'font-size: 0.82rem;' });
      r.reflection.remaining_gaps.forEach(g => ul.appendChild(el('li', { class: 'muted' }, g)));
      card.appendChild(ul);
    }
  }
  return card;
}

function technicalDetailsCard(r, trace) {
  const card = el('div', { class: 'card' });
  const details = el('details', { class: 'tech-details' });
  details.appendChild(el('summary', {}, 'Technical details — raw metrics, tool calls, and trace'));
  const ev = r.eval_scores || {};
  const rows = [
    ['Faithfulness', ev.faithfulness == null ? 'n/a' : ev.faithfulness],
    ['Hallucination rate', ev.hallucination_rate == null ? 'n/a' : ev.hallucination_rate],
    ['Citation accuracy', ev.citation_accuracy], ['Retrieval quality (heuristic)', ev.retrieval_quality],
    ['Planning efficiency', ev.planning_efficiency], ['Tool usage quality', ev.tool_usage_quality],
    ['LLM calls', ev.llm_call_count], ['Tokens (in/out)', ev.input_tokens != null ? `${ev.input_tokens} / ${ev.output_tokens}` : '—'],
    ['Cost (USD)', ev.cost_usd != null ? `$${ev.cost_usd.toFixed(6)}` : '—'],
  ];
  const table = el('table', { class: 'raw-table' });
  table.appendChild(el('thead', {}, el('tr', {}, [el('th', {}, 'Metric'), el('th', {}, 'Value')])));
  const tbody = el('tbody');
  rows.forEach(([k, v]) => tbody.appendChild(el('tr', {}, [el('td', {}, k), el('td', {}, v == null ? '—' : String(v))])));
  table.appendChild(tbody); details.appendChild(table);

  if (r.tool_calls && r.tool_calls.length) {
    details.appendChild(el('p', { class: 'faint', style: 'margin-top:12px; font-size: 0.78rem;' }, `Tool calls (${r.tool_calls.length}):`));
    const tt = el('table', { class: 'raw-table' });
    tt.appendChild(el('thead', {}, el('tr', {}, [el('th', {}, 'Tool'), el('th', {}, 'Agent'), el('th', {}, 'Latency'), el('th', {}, 'Result')])));
    const tb = el('tbody');
    r.tool_calls.forEach(t => tb.appendChild(el('tr', {}, [el('td', {}, t.tool_name), el('td', {}, t.agent), el('td', {}, fmtMs(t.latency_ms)), el('td', {}, t.success ? 'success' : (t.error_category || 'failed'))])));
    tt.appendChild(tb); details.appendChild(tt);
  }
  if (r.eval_breakdown) {
    details.appendChild(el('p', { class: 'faint', style: 'margin-top:12px; font-size: 0.78rem;' }, 'Full eval_breakdown (app/core/evaluation.py):'));
    details.appendChild(el('pre', {}, JSON.stringify(r.eval_breakdown, null, 2)));
  }
  if (trace) {
    details.appendChild(el('p', { class: 'faint', style: 'margin-top:12px; font-size: 0.78rem;' }, 'Full persisted trace:'));
    details.appendChild(el('pre', {}, JSON.stringify(trace, null, 2)));
  }
  card.appendChild(details);
  return card;
}

function renderRunWorkspace(job, trace) {
  const r = job.result || {};
  const page = qs('#page-command'); page.replaceChildren();

  if (job.status === 'failed') {
    const banner = el('div', { class: 'error-banner' }, [
      el('div', { class: 'title' }, 'This research run failed'),
      el('div', {}, 'The pipeline could not complete — this is a structured failure, not a crashed process.'),
    ]);
    banner.appendChild(el('details', { class: 'tech-details' }, [el('summary', {}, 'Technical details'), el('pre', {}, job.error || 'No error detail available.')]));
    page.appendChild(banner);
  }

  page.appendChild(runSummaryCard(job, r));
  if (job.status === 'failed') return;
  if (job.status === 'awaiting_approval') { page.appendChild(renderPlanReview(job)); return; }

  page.appendChild(orchestrationCard(job, r));
  if (job.status === 'queued' || job.status === 'running') return;

  if (r.agent_calls && r.agent_calls.length) page.appendChild(agentActivityCard(r));
  if (r.final_report_markdown) page.appendChild(reportCard(r));
  if (r.evidence && r.evidence.length) page.appendChild(evidenceCard(r));
  if (r.verification) page.appendChild(verificationCard(r));
  page.appendChild(technicalDetailsCard(r, trace));
}

/* =====================================================================
   Research Runs tab — full history
===================================================================== */
function emptyState(iconName, title, sub, ctaLabel, onClick) {
  const box = el('div', { class: 'card empty-state' });
  box.appendChild(el('div', { class: 'empty-state-icon' }, icon(iconName, 26)));
  box.appendChild(el('h3', { style: 'margin-bottom:6px;' }, title));
  box.appendChild(el('p', { class: 'muted', style: 'margin:0 0 18px;' }, sub));
  if (ctaLabel) {
    const btn = el('button', { class: 'btn-submit', type: 'button' }, ctaLabel);
    btn.addEventListener('click', onClick);
    box.appendChild(btn);
  }
  return box;
}

function runHistoryCard(r) {
  const res = r.result || {};
  const card = el('div', { class: 'run-card' });
  card.appendChild(el('div', { class: 'run-card-top' }, [
    el('span', { class: `badge ${badgeClassFor(r.status)}` }, r.status),
    el('span', { style: 'display:flex; align-items:center; gap:8px;' }, [
      el('span', { class: 'faint', style: 'font-size:0.72rem;' }, relTime(r.created_at)),
      deleteButton(r.run_id, r.query),
    ]),
  ]));
  card.appendChild(el('div', { class: 'run-card-q' }, r.query || '(empty query)'));
  const stats = el('div', { class: 'run-card-stats' });
  if (r.status === 'completed') {
    const dur = r.completed_at ? `${((new Date(r.completed_at) - new Date(r.created_at)) / 1000).toFixed(1)}s` : '—';
    stats.appendChild(statChip('clock', dur));
    if (res.confidence != null) stats.appendChild(statChip('activity', `${res.confidence.toFixed(2)} confidence`));
    if (res.evidence) stats.appendChild(statChip('layers', `${res.evidence.length} evidence`));
    if (res.agent_calls) stats.appendChild(statChip('share-2', `${res.agent_calls.length} agents`));
  } else if (r.status === 'failed') {
    stats.appendChild(el('span', { class: 'faint', style: 'font-size:0.78rem;' }, 'This run did not complete.'));
  } else {
    stats.appendChild(el('span', { class: 'faint', style: 'font-size:0.78rem;' }, r.current_stage ? `Running — ${STAGE_LABELS[r.current_stage] || r.current_stage}` : 'Queued'));
  }
  card.appendChild(stats);
  const viewBtn = el('button', { class: 'run-card-cta', type: 'button' }, [el('span', {}, 'View Research'), icon('arrow-right', 15)]);
  viewBtn.addEventListener('click', () => selectRun(r.run_id));
  card.appendChild(viewBtn);
  return card;
}

function renderRunsPage() {
  const page = qs('#page-runs'); page.replaceChildren();
  page.appendChild(el('div', { class: 'section-head' }, [
    el('div', {}, [el('p', { class: 'eyebrow' }, 'History'), el('h2', { class: 'section-title', style: 'font-size:1.25rem;' }, 'Research')]),
    el('span', { class: 'faint', style: 'font-size:0.78rem;' }, `${state.runs.length} run${state.runs.length === 1 ? '' : 's'}`),
  ]));
  if (!state.runs.length) {
    page.appendChild(emptyState('clock', 'No research yet', 'Your research workspace is ready.', 'Start your first investigation', () => qs('#new-research-btn').click()));
    return;
  }
  const grid = el('div', { class: 'runs-card-grid' + (state.runs.length === 1 ? ' solo' : '') });
  state.runs.forEach(r => grid.appendChild(runHistoryCard(r)));
  page.appendChild(grid);
}

/* =====================================================================
   Documents tab (Phase 3, item C) — upload, list and delete the files in
   your private knowledge base. Uses the same API key as research.
===================================================================== */
function fmtBytes(n) { return n == null ? '—' : n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(1)} KB` : `${(n / 1048576).toFixed(1)} MB`; }

async function renderDocumentsPage() {
  const page = qs('#page-documents'); page.replaceChildren();
  page.appendChild(el('div', {}, [el('p', { class: 'eyebrow' }, 'Private knowledge base'), el('h2', { class: 'section-title', style: 'font-size:1.25rem;' }, 'Documents')]));
  page.appendChild(el('p', { class: 'muted', style: 'margin: 0 0 18px; max-width:64ch;' },
    'Upload .txt, .md, .pdf or .docx files (10 MB, 300 pages at most). Only you (and the admin) can search them; your research runs then cite them as "Your document".'));

  const fileInput = el('input', { id: 'doc-file-input', type: 'file', accept: '.txt,.md,.pdf,.docx', 'aria-label': 'Choose a document to upload' });
  const uploadBtn = el('button', { class: 'btn-submit', type: 'button' }, 'Upload');
  const status = el('div', { class: 'composer-error', role: 'status' });
  uploadBtn.addEventListener('click', async () => {
    const file = fileInput.files && fileInput.files[0];
    if (!file) { status.style.display = 'block'; status.textContent = 'Choose a file first.'; return; }
    const form = new FormData(); form.append('file', file);
    uploadBtn.disabled = true; uploadBtn.textContent = 'Uploading…'; status.style.display = 'none';
    let res;
    try { res = await fetch('/documents', { method: 'POST', headers: withApiKey({}), body: form }); }
    catch (e) { res = null; }
    uploadBtn.disabled = false; uploadBtn.textContent = 'Upload';
    if (!res || !res.ok) {
      const body = res ? await res.json().catch(() => ({})) : {};
      status.style.display = 'block';
      status.textContent = !res ? 'Could not reach the server.' : (writeErrorMessage(res.status, body.detail, 'upload documents')
        || (typeof body.detail === 'string' ? body.detail : `Upload failed (${res.status}).`));
      return;
    }
    const doc = await res.json();
    showToast(`Uploaded ${doc.filename} (${doc.chunks} part${doc.chunks === 1 ? '' : 's'})`, 'ok');
    renderDocumentsPage();
  });
  page.appendChild(el('div', { class: 'card' }, [el('div', { style: 'display:flex; gap:10px; align-items:center; flex-wrap:wrap;' }, [fileInput, uploadBtn]), status]));

  const { ok, status: code, body } = await apiGet('/documents');
  if (!ok) {
    page.appendChild(errorBanner(writeErrorMessage(code, body.detail, 'list documents') || 'Could not load your documents.'));
    return;
  }
  if (!body.length) {
    page.appendChild(el('p', { class: 'faint', style: 'margin-top:16px;' }, 'No documents uploaded yet.'));
    return;
  }
  const table = el('table', { class: 'raw-table', style: 'margin-top:16px;' });
  table.appendChild(el('thead', {}, el('tr', {}, ['Name', 'Type', 'Size', 'Pages', 'Parts', 'Uploaded', ''].map(h => el('th', {}, h)))));
  const tbody = el('tbody');
  body.forEach(d => {
    const del = el('button', { class: 'btn-secondary', type: 'button', 'aria-label': `Delete ${d.filename}` }, 'Delete');
    del.addEventListener('click', async () => {
      const yes = await confirmDialog({ title: 'Delete document?', message: `"${d.filename}" and all of its indexed text will be removed.`, confirmLabel: 'Delete', danger: true });
      if (!yes) return;
      const res = await fetch(`/documents/${encodeURIComponent(d.doc_id)}`, { method: 'DELETE', headers: withApiKey({}) }).catch(() => null);
      if (res && res.status === 204) { showToast('Document deleted', 'ok'); renderDocumentsPage(); }
      else showToast('Could not delete the document', 'err');
    });
    tbody.appendChild(el('tr', {}, [
      el('td', {}, d.filename + (d.truncated ? ' (text cut at 2M characters)' : '')), el('td', {}, d.kind),
      el('td', {}, fmtBytes(d.size_bytes)), el('td', {}, d.pages == null ? '—' : String(d.pages)),
      el('td', {}, String(d.chunks)), el('td', {}, relTime(d.uploaded_at)), el('td', {}, del),
    ]));
  });
  table.appendChild(tbody);
  page.appendChild(table);
}

/* =====================================================================
   Agents tab
===================================================================== */
function renderAgentsPage() {
  const page = qs('#page-agents'); page.replaceChildren();
  page.appendChild(el('p', { class: 'eyebrow' }, 'Agent Architecture'));
  page.appendChild(el('h2', { style: 'margin-bottom: 6px;' }, 'Agent Network'));
  page.appendChild(el('p', { class: 'muted', style: 'margin: 0 0 24px; max-width:64ch;' },
    "SYNQ dispatches only the specialist agents relevant to a query's classified intent — not every agent runs on every request. Select an agent below to inspect its role; when a research run is selected, that run's real outcome is shown too."));

  const activeRun = state.selectedRunId ? state.runs.find(r => r.run_id === state.selectedRunId) : null;
  const agentCalls = (activeRun && activeRun.result && activeRun.result.agent_calls) || [];
  if (!state.selectedAgentKey && agentCalls.length) state.selectedAgentKey = agentCalls[0].agent;

  const layout = el('div', { class: 'agent-network-layout' });
  layout.appendChild(el('div', { class: 'card', style: 'display:flex; justify-content:center; padding: 28px;' }, agentNetworkDiagram(agentCalls)));
  layout.appendChild(el('div', { class: 'card' }, agentDetailPanel(state.selectedAgentKey, agentCalls)));
  page.appendChild(layout);
}

/* =====================================================================
   Analytics tab — /stats KPIs, real aggregates only
===================================================================== */
function ring(pct, size) {
  size = size || 56;
  const r = (size - 6) / 2, c = size / 2, circ = 2 * Math.PI * r;
  const offset = pct == null ? circ : circ * (1 - pct);
  const svg = svgEl('svg', { class: 'ring', width: size, height: size, viewBox: `0 0 ${size} ${size}` }, [
    svgEl('circle', { class: 'track', cx: c, cy: c, r }),
    svgEl('circle', { class: 'fill', cx: c, cy: c, r, 'stroke-dasharray': circ, 'stroke-dashoffset': offset }),
  ]);
  return svg;
}
function plainKpi(iconName, label, value) {
  return el('div', { class: 'kpi-card' }, [
    el('div', { class: 'kpi-card-icon' }, icon(iconName, 15)),
    el('div', { class: 'k' }, label),
    el('div', { class: value == null ? 'v dim' : 'v' }, value == null ? 'Not evaluated' : value),
  ]);
}
function fleetKpiGrid(body) {
  const grid = el('div', { class: 'kpi-grid' });
  const ringCard = (iconName, label, value) => el('div', { class: 'kpi-card' }, [
    el('div', { class: 'kpi-card-icon' }, icon(iconName, 15)),
    el('div', { class: 'k' }, label),
    el('div', { class: 'kpi-ring-wrap' }, [ring(value), el('div', { class: value == null ? 'v dim' : 'v' }, value == null ? 'Not evaluated' : `${Math.round(value * 100)}%`)]),
  ]);

  grid.appendChild(plainKpi('bar-chart', 'Research Runs', String(body.total_runs)));
  grid.appendChild(ringCard('check-circle', 'Completion Rate', body.completion_rate));
  grid.appendChild(ringCard('shield', 'Verification Pass Rate', body.verification_pass_rate));
  grid.appendChild(ringCard('activity', 'Real Inference Rate', body.real_llm_inference_rate));
  grid.appendChild(plainKpi('activity', 'Avg. Confidence', body.avg_confidence != null ? body.avg_confidence.toFixed(2) : null));
  return grid;
}

async function renderAnalyticsPage() {
  const page = qs('#page-analytics'); page.replaceChildren();
  page.appendChild(el('p', { class: 'eyebrow' }, 'System Metrics'));
  page.appendChild(el('h2', { style: 'margin-bottom: 6px;' }, 'Analytics'));
  page.appendChild(el('p', { class: 'muted', style: 'margin: 0 0 24px; max-width:64ch;' }, "Aggregated across recent runs, computed directly from each run's own stored result. Nothing here is a fabricated trend — percentages reflect this snapshot only."));

  const { ok, body } = await apiGet('/stats');
  if (!ok) { page.appendChild(errorBanner('Could not load system metrics.')); return; }
  if (!body.total_runs) { page.appendChild(emptyState('bar-chart', 'No data yet', 'Metrics will appear here once at least one research run finishes.')); return; }

  page.appendChild(fleetKpiGrid(body));

  const grid2 = el('div', { class: 'kpi-grid', style: 'margin-top: var(--sp-4);' });
  grid2.appendChild(plainKpi('clock', 'Avg. Latency', body.avg_latency_ms != null ? fmtMs(body.avg_latency_ms) : null));
  grid2.appendChild(plainKpi('layers', 'Avg. Evidence / Run', body.avg_evidence_count != null ? body.avg_evidence_count.toFixed(1) : null));
  grid2.appendChild(plainKpi('check-circle', 'Completed', String(body.completed)));
  grid2.appendChild(plainKpi('alert-triangle', 'Failed', String(body.failed)));
  grid2.appendChild(plainKpi('refresh-cw', 'Fallback Inference Rate', body.real_llm_inference_rate != null ? `${Math.round((1 - body.real_llm_inference_rate) * 100)}%` : null));
  page.appendChild(grid2);
}

/* =====================================================================
   About / System Architecture
===================================================================== */
const ARCHITECTURE_STAGES = [
  { icon: 'users', name: 'User', desc: 'Submits a natural-language research question.' },
  { icon: 'cpu', name: 'SYNQ Orchestrator', desc: 'Coordinates the investigation end-to-end via a LangGraph state machine.' },
  { icon: 'compass', name: 'Planner', desc: "Classifies the query's intent and selects which specialist agents to dispatch." },
  { icon: 'share-2', name: 'Specialized Agents', desc: 'Research, Knowledge, GitHub, GraphRAG, ArXiv, Web, and Math agents run concurrently.' },
  { icon: 'layers', name: 'Evidence Fusion', desc: 'Findings are clustered by real shared content into agreements and contradictions.' },
  { icon: 'activity', name: 'Reasoning', desc: 'Direct synthesis, or Tree-of-Thoughts + Debate when a recommendation is requested.' },
  { icon: 'shield', name: 'Verification', desc: 'Every claim is checked against the retrieved evidence pool before it reaches the report.' },
  { icon: 'refresh-cw', name: 'Reflection', desc: 'Confirmed improvements and remaining gaps are identified before finalizing.' },
  { icon: 'book-open', name: 'Memory', desc: "Durable findings are distilled and consolidated for future runs on the same user's topics." },
  { icon: 'file-text', name: 'Research Report', desc: 'A structured, cited markdown report with real evaluation metrics.' },
];
const TECH_STACK = [
  { name: 'FastAPI', note: 'Async Python API layer' },
  { name: 'Python', note: 'LangGraph pipeline and agents' },
  { name: 'Docker', note: 'Containerized runtime' },
  { name: 'AWS ECS (Fargate)', note: 'Container orchestration' },
  { name: 'AWS ALB', note: 'Public load balancing' },
  { name: 'AWS Bedrock', note: 'Claude inference — with an honestly-labeled deterministic fallback when unavailable' },
  { name: 'AWS RDS (PostgreSQL)', note: 'Provisioned; the running build currently uses local SQLite/FAISS and is ready to switch backends' },
  { name: 'Terraform', note: 'Infrastructure as code' },
  { name: 'FAISS', note: 'Vector search backend (current default)' },
];

function renderAboutPage() {
  const page = qs('#page-about'); page.replaceChildren();
  page.appendChild(el('p', { class: 'eyebrow' }, 'System Architecture'));
  page.appendChild(el('h2', { style: 'margin-bottom: 6px;' }, 'About SYNQ'));
  page.appendChild(el('p', { class: 'muted', style: 'margin: 0 0 28px; max-width:68ch;' },
    'SYNQ is an autonomous multi-agent research engine: a natural-language question is classified, planned, and dispatched to specialized retrieval agents running concurrently. Their findings are fused into content-derived evidence clusters, reasoned over, verified claim-by-claim, reflected on for gaps, and assembled into a cited report — every stage timed and traced. When no live LLM is configured (or a live call fails), reasoning falls back to a deterministic template derived from the same real evidence — always labeled as such, never presented as model output.'));

  const flowCard = el('div', { class: 'card' });
  flowCard.appendChild(el('div', { class: 'section-head' }, el('h2', { class: 'section-title' }, 'Request Lifecycle')));
  const stepper = el('div', { class: 'arch-stepper' });
  ARCHITECTURE_STAGES.forEach((s, i) => {
    stepper.appendChild(el('div', { class: 'arch-step' }, [
      el('div', { class: 'arch-step-icon' }, icon(s.icon, 18)),
      el('div', { class: 'arch-step-body' }, [el('div', { class: 'arch-step-name' }, s.name), el('div', { class: 'arch-step-desc' }, s.desc)]),
    ]));
  });
  flowCard.appendChild(stepper);
  page.appendChild(flowCard);

  const techCard = el('div', { class: 'card', style: 'margin-top: var(--sp-4);' });
  techCard.appendChild(el('div', { class: 'section-head' }, el('h2', { class: 'section-title' }, 'Technology')));
  const chipRow = el('div', { class: 'tech-chip-row' });
  TECH_STACK.forEach(t => chipRow.appendChild(el('div', { class: 'tech-chip' }, [el('div', { class: 'tech-chip-name' }, t.name), el('div', { class: 'tech-chip-note' }, t.note)])));
  techCard.appendChild(chipRow);
  page.appendChild(techCard);

  // Phase 3 (G): the MCP server is a separate local process, so the
  // dashboard can only explain how to connect it, not show its state.
  const mcpCard = el('div', { class: 'card', style: 'margin-top: var(--sp-4);' });
  mcpCard.appendChild(el('div', { class: 'section-head' }, el('h2', { class: 'section-title' }, 'Use SYNQ from an MCP client')));
  mcpCard.appendChild(el('p', { class: 'muted', style: 'font-size:0.85rem; max-width:68ch;' },
    'app/mcp_server.py gives Claude Desktop, Claude Code or any MCP client three tools: research, get_report and list_runs. '
    + 'It runs on your machine over stdio and calls this API with your API key, so the same ownership rules and limits apply.'));
  mcpCard.appendChild(el('pre', { class: 'mcp-config' }, JSON.stringify({ mcpServers: { synq: {
    command: 'python', args: ['-m', 'app.mcp_server'],
    env: { PYTHONPATH: '/path/to/synq', SYNQ_API_URL: window.location.origin, SYNQ_API_KEY: '<your API key>' },
  } } }, null, 2)));
  page.appendChild(mcpCard);
}

/* =====================================================================
   Boot
===================================================================== */
refreshHealth();
refreshRuns();
renderCommand();
setInterval(refreshHealth, 15000);
setInterval(() => { if (!state.pollHandle) refreshRuns(); }, 8000);
