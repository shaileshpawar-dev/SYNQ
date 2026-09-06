"""
SYNQ — premium research command center.

A single self-contained HTML page (no external CSS/JS dependencies, no
build step, no new frontend framework — keeps the whole app runnable
fully offline, matching every other part of this project's local-dev-
first posture, and matching the existing architecture this redesign
deliberately preserved). Pulls exclusively from the already-real API
endpoints (/runs, /research/{run_id}, .../trace, /stats) — it renders
exactly the data those return, nothing fabricated for visual effect.

This is the second visual/IA pass on the dashboard (the first shipped
a functional but visually modest redesign). Every section below maps
to a field the API already returns (see app/api/main.py:_build_result
and the /stats endpoint):

  - The orchestration diagram is built from plan.subtasks[].depends_on
    — real dependency edges, not a hardcoded pipeline shape.
  - Per-agent status during an in-progress run is only ever shown as
    "running" while the coarse `run_agents` node is active (that's the
    real granularity BaseAgent.run()/asyncio.gather expose — agents
    report only on completion, never mid-flight), never a fabricated
    per-agent progress percentage.
  - Claim verification only ever shows two real states: the overall
    all_claims_supported outcome, and the specific claims present in
    verification.unsupported_claims — there is no per-claim status for
    claims that aren't in that list, so none is invented.
  - /stats fields that are null (no completed runs yet) render as
    "Not evaluated", never a fake 0%.
"""

from __future__ import annotations

DASHBOARD_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>SYNQ — Autonomous Multi-Agent Research Engine</title>
<style>
  :root {
    /* ---- Surface hierarchy ---- */
    --bg: #060810;
    --bg-1: #090c17;
    --surface: #0d1120;
    --surface-1: #10142a;
    --surface-2: #141a35;
    --surface-glass: rgba(15, 19, 38, 0.72);
    --border: #212a4a;
    --border-soft: #171d38;
    --border-strong: #2c3866;

    /* ---- Text ---- */
    --text: #eef1fb;
    --text-dim: #a3adcc;
    --text-faint: #626d92;

    /* ---- Accents ---- */
    --accent: #5b7cfa;
    --accent-2: #22d3ee;
    --accent-rgb: 91, 124, 250;
    --accent-2-rgb: 34, 211, 238;
    --accent-soft: rgba(91, 124, 250, 0.14);
    --accent-border: rgba(91, 124, 250, 0.4);
    --accent-2-soft: rgba(34, 211, 238, 0.12);

    /* ---- Status ---- */
    --ok: #34d399;
    --ok-soft: rgba(52, 211, 153, 0.12);
    --ok-border: rgba(52, 211, 153, 0.35);
    --warn: #fbbf5a;
    --warn-soft: rgba(251, 191, 90, 0.12);
    --warn-border: rgba(251, 191, 90, 0.35);
    --err: #fb7185;
    --err-soft: rgba(251, 113, 133, 0.12);
    --err-border: rgba(251, 113, 133, 0.35);

    /* ---- Geometry ---- */
    --radius-sm: 8px;
    --radius: 12px;
    --radius-lg: 18px;
    --radius-xl: 24px;

    /* ---- Spacing scale ---- */
    --sp-1: 4px; --sp-2: 8px; --sp-3: 12px; --sp-4: 16px;
    --sp-5: 20px; --sp-6: 28px; --sp-7: 36px; --sp-8: 48px; --sp-9: 64px;

    /* ---- Elevation ---- */
    --shadow-sm: 0 1px 3px rgba(0,0,0,0.4);
    --shadow: 0 8px 30px rgba(0,0,0,0.45);
    --shadow-lg: 0 20px 60px rgba(0,0,0,0.55);

    --font: "Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    --mono: "JetBrains Mono", ui-monospace, "SF Mono", Menlo, Consolas, monospace;
  }

  * { box-sizing: border-box; }
  html, body { height: 100%; }
  body {
    margin: 0;
    font-family: var(--font);
    background:
      radial-gradient(1200px 700px at 15% -10%, rgba(91,124,250,0.10), transparent 60%),
      radial-gradient(900px 600px at 100% 0%, rgba(34,211,238,0.06), transparent 55%),
      var(--bg);
    color: var(--text);
    font-size: 14.5px;
    line-height: 1.55;
    -webkit-font-smoothing: antialiased;
  }
  button, input, textarea { font-family: inherit; font-size: inherit; color: inherit; }
  a { color: var(--accent-2); text-decoration: none; }
  a:hover { text-decoration: underline; }
  ::selection { background: var(--accent-soft); }
  ::-webkit-scrollbar { width: 10px; height: 10px; }
  ::-webkit-scrollbar-thumb { background: var(--border-strong); border-radius: 8px; border: 2px solid transparent; background-clip: content-box; }
  ::-webkit-scrollbar-track { background: transparent; }

  :focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; border-radius: var(--radius-sm); }

  @media (prefers-reduced-motion: reduce) {
    *, *::before, *::after { animation-duration: 0.001ms !important; animation-iteration-count: 1 !important; transition-duration: 0.001ms !important; }
  }

  /* ---------------------------------------------------------------
     Shell
  --------------------------------------------------------------- */
  .shell { display: flex; height: 100vh; overflow: hidden; }

  aside.sidebar {
    width: 272px; flex-shrink: 0;
    background: linear-gradient(180deg, var(--bg-1), var(--bg));
    border-right: 1px solid var(--border-soft);
    display: flex; flex-direction: column;
    transition: margin-left 0.22s cubic-bezier(.4,0,.2,1);
  }
  @media (max-width: 980px) {
    aside.sidebar { position: fixed; inset: 0 auto 0 0; z-index: 40; margin-left: -272px; box-shadow: var(--shadow-lg); }
    aside.sidebar.open { margin-left: 0; }
  }
  .sidebar-scrim {
    display: none; position: fixed; inset: 0; z-index: 35; background: rgba(2,4,10,0.6); backdrop-filter: blur(2px);
  }
  .sidebar-scrim.show { display: block; }

  .brand-block { padding: var(--sp-5) var(--sp-5) var(--sp-4); }
  .brand-lockup { display: flex; align-items: center; gap: 10px; }
  .brand-glyph {
    width: 34px; height: 34px; border-radius: 10px; flex-shrink: 0;
    background: linear-gradient(135deg, var(--accent), var(--accent-2));
    display: flex; align-items: center; justify-content: center;
    font-weight: 800; font-size: 0.95rem; color: #050813;
    box-shadow: 0 4px 18px rgba(var(--accent-rgb), 0.35);
  }
  .brand-name { font-weight: 800; font-size: 1.15rem; letter-spacing: -0.01em; }
  .brand-sub { color: var(--text-faint); font-size: 0.72rem; letter-spacing: 0.04em; text-transform: uppercase; margin-top: 1px; }

  nav.primary-nav { padding: 0 var(--sp-3); display: flex; flex-direction: column; gap: 2px; }
  .nav-item {
    display: flex; align-items: center; gap: 11px;
    padding: 10px 12px; border-radius: var(--radius-sm);
    color: var(--text-dim); background: transparent; border: 1px solid transparent;
    cursor: pointer; text-align: left; width: 100%; font-size: 0.87rem; font-weight: 500;
    transition: background 0.15s ease, color 0.15s ease;
  }
  .nav-item:hover { background: var(--surface-1); color: var(--text); }
  .nav-item.active {
    background: linear-gradient(90deg, var(--accent-soft), transparent);
    border-left: 2px solid var(--accent); color: var(--text); padding-left: 10px;
  }
  .nav-item .glyph { width: 17px; text-align: center; opacity: 0.9; font-size: 0.95rem; }

  .sidebar-divider { height: 1px; background: var(--border-soft); margin: var(--sp-4) var(--sp-4); }

  .sidebar-block { padding: 0 var(--sp-4); display: flex; flex-direction: column; min-height: 0; flex: 1; }
  .sidebar-heading {
    font-size: 0.66rem; text-transform: uppercase; letter-spacing: 0.09em; color: var(--text-faint);
    padding: 0 var(--sp-2) var(--sp-2);
  }
  .recent-list { overflow-y: auto; min-height: 0; display: flex; flex-direction: column; gap: 3px; padding-bottom: var(--sp-3); }
  .recent-item {
    display: block; width: 100%; text-align: left; padding: 9px 10px; border-radius: var(--radius-sm);
    border: 1px solid transparent; background: transparent; cursor: pointer;
  }
  .recent-item:hover { background: var(--surface-1); }
  .recent-item.selected { background: var(--surface-2); border-color: var(--border); }
  .recent-item .q {
    font-size: 0.79rem; color: var(--text); margin-bottom: 5px; line-height: 1.35;
    display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden;
  }
  .recent-item .meta { display: flex; align-items: center; gap: 7px; font-size: 0.68rem; color: var(--text-faint); }
  .recent-empty { padding: var(--sp-4) var(--sp-2); color: var(--text-faint); font-size: 0.78rem; text-align: center; }

  .sidebar-footer { padding: var(--sp-4); border-top: 1px solid var(--border-soft); }
  .sys-status-row { display: flex; align-items: center; gap: 8px; font-size: 0.78rem; color: var(--text-dim); margin-bottom: var(--sp-2); }
  .about-link { background: none; border: none; color: var(--text-faint); font-size: 0.76rem; cursor: pointer; padding: 0; }
  .about-link:hover { color: var(--text-dim); }

  /* ---------------------------------------------------------------
     Status dot / pill primitives
  --------------------------------------------------------------- */
  .dot { width: 7px; height: 7px; border-radius: 50%; flex-shrink: 0; display: inline-block; }
  .dot.ok { background: var(--ok); box-shadow: 0 0 0 3px var(--ok-soft); }
  .dot.warn { background: var(--warn); box-shadow: 0 0 0 3px var(--warn-soft); }
  .dot.err { background: var(--err); box-shadow: 0 0 0 3px var(--err-soft); }
  .dot.neutral { background: var(--text-faint); }
  .dot.pulse { animation: dotpulse 1.6s ease-in-out infinite; }
  @keyframes dotpulse { 0%,100% { opacity: 1; } 50% { opacity: 0.4; } }

  .pill {
    display: inline-flex; align-items: center; gap: 7px; padding: 6px 13px; border-radius: 999px;
    border: 1px solid var(--border); background: var(--surface-glass); backdrop-filter: blur(8px);
    font-size: 0.78rem; color: var(--text-dim);
  }

  .badge {
    display: inline-flex; align-items: center; gap: 5px; padding: 3px 10px; border-radius: 999px;
    font-size: 0.72rem; font-weight: 650; border: 1px solid transparent; white-space: nowrap;
  }
  .badge.ok { background: var(--ok-soft); color: var(--ok); border-color: var(--ok-border); }
  .badge.warn { background: var(--warn-soft); color: var(--warn); border-color: var(--warn-border); }
  .badge.err { background: var(--err-soft); color: var(--err); border-color: var(--err-border); }
  .badge.neutral { background: var(--surface-2); color: var(--text-dim); border-color: var(--border); }
  .badge.accent { background: var(--accent-soft); color: #b9c6ff; border-color: var(--accent-border); }

  /* ---------------------------------------------------------------
     Topbar
  --------------------------------------------------------------- */
  .main-col { flex: 1; display: flex; flex-direction: column; min-width: 0; }
  header.topbar {
    height: 62px; flex-shrink: 0; display: flex; align-items: center; gap: var(--sp-4);
    padding: 0 var(--sp-6); border-bottom: 1px solid var(--border-soft);
    background: rgba(6,8,16,0.7); backdrop-filter: blur(10px); z-index: 20;
  }
  .menu-toggle { display: none; }
  @media (max-width: 980px) { .menu-toggle { display: inline-flex; } }
  .icon-btn {
    display: inline-flex; align-items: center; justify-content: center; width: 34px; height: 34px;
    border-radius: var(--radius-sm); border: 1px solid var(--border); background: var(--surface-1);
    color: var(--text-dim); cursor: pointer;
  }
  .icon-btn:hover { color: var(--text); border-color: var(--border-strong); }
  .topbar-title { font-weight: 650; font-size: 0.98rem; }
  .topbar-spacer { flex: 1; }
  .btn-cta {
    display: inline-flex; align-items: center; gap: 8px; padding: 9px 16px; border-radius: var(--radius-sm);
    border: 1px solid var(--accent-border); background: linear-gradient(135deg, var(--accent), #4a63d8);
    color: #fff; font-weight: 650; font-size: 0.85rem; cursor: pointer; box-shadow: 0 6px 20px rgba(var(--accent-rgb),0.25);
    transition: transform 0.12s ease, box-shadow 0.12s ease;
  }
  .btn-cta:hover { transform: translateY(-1px); box-shadow: 0 10px 26px rgba(var(--accent-rgb),0.35); }
  .btn-cta:active { transform: translateY(0); }

  /* ---------------------------------------------------------------
     Page scaffolding
  --------------------------------------------------------------- */
  main.content { flex: 1; overflow-y: auto; }
  .page { max-width: 1120px; margin: 0 auto; padding: var(--sp-7) var(--sp-6) 96px; }
  .page-narrow { max-width: 840px; }
  .section { margin-bottom: var(--sp-7); }
  .section-head { display: flex; align-items: baseline; justify-content: space-between; margin-bottom: var(--sp-4); gap: var(--sp-3); flex-wrap: wrap; }
  .eyebrow {
    font-size: 0.7rem; text-transform: uppercase; letter-spacing: 0.12em; color: var(--accent-2);
    font-weight: 700; margin: 0 0 var(--sp-2);
  }
  h1, h2, h3, h4 { margin: 0; font-weight: 700; letter-spacing: -0.015em; color: var(--text); }
  .section-title { font-size: 1.05rem; }
  .muted { color: var(--text-dim); }
  .faint { color: var(--text-faint); }

  .card {
    background: linear-gradient(180deg, var(--surface-1), var(--surface));
    border: 1px solid var(--border-soft); border-radius: var(--radius-lg);
    padding: var(--sp-5); transition: border-color 0.15s ease, transform 0.15s ease;
  }
  .card + .card { margin-top: var(--sp-4); }
  .card.hoverable:hover { border-color: var(--border-strong); }
  .card.glass { background: var(--surface-glass); backdrop-filter: blur(14px); }

  /* ---------------------------------------------------------------
     Command Center — hero + composer
  --------------------------------------------------------------- */
  .hero { padding: var(--sp-8) 0 var(--sp-6); text-align: center; }
  .hero h1 {
    font-size: clamp(1.9rem, 3.4vw, 2.75rem); line-height: 1.15; margin-bottom: var(--sp-4);
    background: linear-gradient(135deg, #ffffff 35%, #c3cdff 75%, var(--accent-2));
    -webkit-background-clip: text; background-clip: text; color: transparent;
  }
  .hero p { color: var(--text-dim); max-width: 620px; margin: 0 auto; font-size: 1rem; line-height: 1.65; }

  .composer {
    position: relative; border-radius: var(--radius-xl); padding: 2px;
    background: linear-gradient(140deg, rgba(var(--accent-rgb),0.5), rgba(var(--accent-2-rgb),0.25), transparent 60%);
    box-shadow: var(--shadow);
  }
  .composer-inner {
    background: linear-gradient(180deg, var(--surface-1), var(--surface));
    border-radius: calc(var(--radius-xl) - 2px); padding: var(--sp-6);
  }
  .composer label { display: block; font-weight: 650; font-size: 0.95rem; margin-bottom: var(--sp-3); }
  .composer textarea {
    width: 100%; min-height: 104px; resize: vertical; background: var(--bg-1);
    border: 1px solid var(--border); border-radius: var(--radius); padding: var(--sp-4);
    color: var(--text); line-height: 1.6; font-size: 0.95rem; transition: border-color 0.15s ease;
  }
  .composer textarea:focus { border-color: var(--accent-border); box-shadow: 0 0 0 3px var(--accent-soft); }
  .composer-foot { display: flex; align-items: center; justify-content: space-between; margin-top: var(--sp-4); gap: var(--sp-3); flex-wrap: wrap; }
  .char-count { font-family: var(--mono); font-size: 0.76rem; color: var(--text-faint); }
  .char-count.near-limit { color: var(--warn); }
  .composer-error { color: var(--err); font-size: 0.8rem; margin-top: var(--sp-3); display: none; }

  .btn-submit {
    display: inline-flex; align-items: center; gap: 9px; padding: 11px 22px; border-radius: var(--radius);
    border: none; background: linear-gradient(135deg, var(--accent-2), var(--accent));
    color: #060810; font-weight: 750; font-size: 0.9rem; cursor: pointer;
    box-shadow: 0 8px 26px rgba(var(--accent-2-rgb), 0.25);
    transition: transform 0.12s ease, box-shadow 0.12s ease;
  }
  .btn-submit:hover { transform: translateY(-1px); }
  .btn-submit:disabled { opacity: 0.5; cursor: not-allowed; transform: none; box-shadow: none; }

  .capability-strip { display: flex; flex-wrap: wrap; gap: var(--sp-3); justify-content: center; margin-top: var(--sp-6); }
  .capability-chip {
    display: flex; align-items: center; gap: 8px; padding: 9px 16px; border-radius: 999px;
    border: 1px solid var(--border); background: var(--surface-1); font-size: 0.8rem; color: var(--text-dim);
  }
  .capability-chip .n { color: var(--accent-2); font-weight: 700; }

  /* ---------------------------------------------------------------
     "How SYNQ works" empty-state steps
  --------------------------------------------------------------- */
  .steps-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: var(--sp-3); }
  .step-card {
    padding: var(--sp-4); border-radius: var(--radius); border: 1px solid var(--border-soft);
    background: var(--surface-1); position: relative; overflow: hidden;
  }
  .step-card .num {
    font-family: var(--mono); font-size: 0.7rem; color: var(--accent-2); font-weight: 700; margin-bottom: 6px;
  }
  .step-card .t { font-weight: 650; font-size: 0.86rem; margin-bottom: 4px; }
  .step-card .d { color: var(--text-faint); font-size: 0.76rem; line-height: 1.5; }

  /* ---------------------------------------------------------------
     KPI cards
  --------------------------------------------------------------- */
  .kpi-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: var(--sp-3); }
  .kpi-card {
    padding: var(--sp-4) var(--sp-4) var(--sp-4); border-radius: var(--radius); border: 1px solid var(--border-soft);
    background: linear-gradient(180deg, var(--surface-1), var(--surface)); position: relative; overflow: hidden;
  }
  .kpi-card .k { font-size: 0.72rem; color: var(--text-faint); margin-bottom: var(--sp-2); font-weight: 550; }
  .kpi-card .v { font-size: 1.65rem; font-weight: 750; font-family: var(--mono); letter-spacing: -0.02em; }
  .kpi-card .v.dim { color: var(--text-faint); font-size: 1.05rem; font-family: var(--font); font-weight: 600; }
  .kpi-card .v small { font-size: 0.9rem; font-weight: 500; color: var(--text-faint); }
  .kpi-ring-wrap { display: flex; align-items: center; gap: var(--sp-3); }
  .kpi-ring-wrap .v { font-size: 1.4rem; }

  /* Radial progress ring — real aggregate percentages only */
  .ring { transform: rotate(-90deg); flex-shrink: 0; }
  .ring circle { fill: none; stroke-width: 5; }
  .ring .track { stroke: var(--border); }
  .ring .fill { stroke: var(--accent-2); stroke-linecap: round; transition: stroke-dashoffset 0.5s ease; }

  /* ---------------------------------------------------------------
     Orchestration diagram (SVG, data-driven)
  --------------------------------------------------------------- */
  .orchestration-wrap { overflow-x: auto; padding-bottom: var(--sp-2); }
  .orchestration-svg { display: block; margin: 0 auto; min-width: 560px; }
  .orch-node rect {
    fill: var(--surface-2); stroke: var(--border); stroke-width: 1.25; rx: 10;
  }
  .orch-node.done rect { stroke: var(--ok-border); fill: rgba(52,211,153,0.06); }
  .orch-node.current rect { stroke: var(--accent); fill: var(--accent-soft); }
  .orch-node.failed rect { stroke: var(--err-border); fill: rgba(251,113,133,0.08); }
  .orch-node .n-name { fill: var(--text); font-size: 12px; font-weight: 650; font-family: var(--font); }
  .orch-node .n-meta { fill: var(--text-faint); font-size: 10px; font-family: var(--mono); }
  .orch-node .n-dot { }
  .orch-edge { stroke: var(--border-strong); stroke-width: 1.5; fill: none; }
  .orch-edge.active { stroke: var(--accent-2); stroke-dasharray: 5 4; animation: dashflow 0.9s linear infinite; }
  @keyframes dashflow { to { stroke-dashoffset: -18; } }
  .orch-label { fill: var(--text-faint); font-size: 10px; font-family: var(--font); letter-spacing: 0.06em; text-transform: uppercase; }

  /* ---------------------------------------------------------------
     Agent constellation
  --------------------------------------------------------------- */
  .constellation-wrap { position: relative; }
  .constellation-svg { display: block; margin: 0 auto; }
  .const-edge { stroke: var(--border); stroke-width: 1.25; }
  .const-hub circle { fill: url(#hubGradient); stroke: var(--accent-border); stroke-width: 1.5; }
  .const-hub text { fill: var(--text); font-size: 11px; font-weight: 700; text-anchor: middle; font-family: var(--font); }
  .const-node circle { fill: var(--surface-2); stroke: var(--border); stroke-width: 1.5; }
  .const-node.completed circle { stroke: var(--ok-border); }
  .const-node.failed circle { stroke: var(--err-border); }
  .const-node.running circle { stroke: var(--accent); }
  .const-node.idle circle { stroke: var(--border); }

  .agent-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(230px, 1fr)); gap: var(--sp-3); margin-top: var(--sp-5); }
  .agent-card {
    padding: var(--sp-4); border-radius: var(--radius); border: 1px solid var(--border-soft);
    background: var(--surface-1); transition: border-color 0.15s ease, transform 0.15s ease;
  }
  .agent-card:hover { border-color: var(--border-strong); transform: translateY(-2px); }
  .agent-card .top { display: flex; align-items: center; justify-content: space-between; margin-bottom: 8px; }
  .agent-card .name { font-weight: 650; font-size: 0.9rem; }
  .agent-card .role { color: var(--text-faint); font-size: 0.76rem; margin-bottom: var(--sp-3); min-height: 32px; }
  .agent-card .stats { display: flex; gap: var(--sp-4); font-size: 0.76rem; color: var(--text-dim); }
  .agent-card .stats b { color: var(--text); font-family: var(--mono); font-weight: 650; }
  .agent-card .err-msg { margin-top: var(--sp-2); font-size: 0.74rem; color: var(--err); }
  .agent-card .tool-tag {
    display: inline-block; margin-top: var(--sp-2); font-family: var(--mono); font-size: 0.68rem;
    color: var(--accent-2); background: var(--accent-2-soft); padding: 2px 8px; border-radius: 6px;
  }

  .status-line { display: inline-flex; align-items: center; gap: 6px; font-size: 0.72rem; font-weight: 650; }
  .status-line.completed { color: var(--ok); } .status-line.failed { color: var(--err); }
  .status-line.running { color: var(--accent); } .status-line.idle { color: var(--text-faint); }

  /* ---------------------------------------------------------------
     Run summary header
  --------------------------------------------------------------- */
  .run-header-card { background: linear-gradient(160deg, rgba(var(--accent-rgb),0.08), var(--surface)); border: 1px solid var(--border); }
  .run-q { font-size: 1.2rem; line-height: 1.45; max-width: 720px; margin-bottom: var(--sp-4); }
  .run-kpis { display: flex; flex-wrap: wrap; gap: var(--sp-6); }
  .run-kpi .k { font-size: 0.68rem; text-transform: uppercase; letter-spacing: 0.07em; color: var(--text-faint); margin-bottom: 3px; }
  .run-kpi .v { font-size: 1.02rem; font-weight: 650; }
  .run-kpi .v.mono { font-family: var(--mono); }

  .inference-strip {
    margin-top: var(--sp-5); padding: var(--sp-4); border-radius: var(--radius);
    display: flex; align-items: center; gap: var(--sp-3); border: 1px solid;
  }
  .inference-strip.real { background: var(--ok-soft); border-color: var(--ok-border); }
  .inference-strip.fallback { background: var(--warn-soft); border-color: var(--warn-border); }
  .inference-icon { font-size: 1.1rem; }
  .inference-strip .label { font-weight: 700; font-size: 0.88rem; }
  .inference-strip .sub { color: var(--text-dim); font-size: 0.78rem; margin-top: 1px; }

  .error-banner { padding: var(--sp-4); border-radius: var(--radius); background: var(--err-soft); border: 1px solid var(--err-border); margin-bottom: var(--sp-4); }
  .error-banner .title { font-weight: 700; color: var(--err); margin-bottom: 4px; }

  /* ---------------------------------------------------------------
     Research report — document styling
  --------------------------------------------------------------- */
  .report-doc { font-size: 0.94rem; }
  .report-doc h1 { font-size: 1.35rem; margin: 0 0 var(--sp-2); letter-spacing: -0.01em; }
  .report-doc h2 {
    font-size: 0.78rem; text-transform: uppercase; letter-spacing: 0.08em; color: var(--accent-2);
    margin: var(--sp-6) 0 var(--sp-3); padding-top: var(--sp-5); border-top: 1px solid var(--border-soft);
  }
  .report-doc h2:first-of-type { border-top: none; padding-top: 0; margin-top: var(--sp-2); }
  .report-doc h3 { font-size: 0.92rem; margin: var(--sp-4) 0 var(--sp-2); color: var(--text); }
  .report-doc p { color: var(--text-dim); line-height: 1.7; margin: 0 0 var(--sp-3); max-width: 68ch; }
  .report-doc ul { margin: 0 0 var(--sp-3); padding-left: 1.3em; color: var(--text-dim); }
  .report-doc li { margin-bottom: 5px; line-height: 1.6; }
  .report-doc table { width: 100%; border-collapse: collapse; margin: var(--sp-3) 0 var(--sp-4); font-size: 0.85rem; }
  .report-doc th {
    text-align: left; color: var(--text-faint); font-weight: 650; padding: 8px 12px; border-bottom: 1px solid var(--border);
    font-size: 0.7rem; text-transform: uppercase; letter-spacing: 0.05em;
  }
  .report-doc td { padding: 10px 12px; border-bottom: 1px solid var(--border-soft); color: var(--text-dim); vertical-align: top; }
  .report-doc tr:hover td { background: rgba(255,255,255,0.015); }
  .report-doc .meta-line { color: var(--text-faint); font-size: 0.78rem; margin-bottom: var(--sp-5); font-family: var(--mono); }
  .report-doc strong { color: var(--text); }

  /* ---------------------------------------------------------------
     Evidence explorer
  --------------------------------------------------------------- */
  .source-badge { font-size: 0.64rem; font-weight: 750; letter-spacing: 0.04em; padding: 3px 8px; border-radius: 5px; text-transform: uppercase; }
  .source-badge.paper { background: rgba(91,124,250,0.15); color: #a9b8ff; }
  .source-badge.doc { background: rgba(34,211,238,0.14); color: #7fe3f5; }
  .source-badge.github { background: rgba(160,160,170,0.16); color: #d4d4dc; }
  .source-badge.graph { background: rgba(52,211,153,0.14); color: #7be8c4; }
  .source-badge.arxiv { background: rgba(251,191,90,0.15); color: #ffd08a; }
  .source-badge.web { background: rgba(251,113,133,0.14); color: #ffb0bb; }
  .source-badge.other { background: var(--surface-2); color: var(--text-dim); }

  .evidence-cluster { margin-bottom: var(--sp-3); }
  .evidence-cluster-head {
    display: flex; align-items: center; justify-content: space-between; width: 100%;
    background: var(--surface-1); border: 1px solid var(--border-soft); border-radius: var(--radius);
    padding: 12px var(--sp-4); cursor: pointer; text-align: left; transition: border-color 0.15s ease;
  }
  .evidence-cluster-head:hover { border-color: var(--border-strong); }
  .evidence-cluster-head .name { font-weight: 650; font-size: 0.86rem; }
  .evidence-cluster-head .count { color: var(--text-faint); font-size: 0.75rem; }
  .evidence-items { padding: var(--sp-2) 0 0; }
  .evidence-card {
    border: 1px solid var(--border-soft); border-radius: var(--radius); background: var(--surface);
    padding: var(--sp-3) var(--sp-4); margin-top: var(--sp-2); cursor: pointer; transition: border-color 0.15s ease;
  }
  .evidence-card:hover { border-color: var(--border-strong); }
  .evidence-card .row1 { display: flex; align-items: center; gap: var(--sp-3); flex-wrap: wrap; }
  .evidence-card .cid { font-family: var(--mono); font-size: 0.7rem; color: var(--text-faint); }
  .evidence-card .claim { flex: 1; min-width: 200px; font-size: 0.85rem; }
  .evidence-card .detail {
    margin-top: var(--sp-3); padding-top: var(--sp-3); border-top: 1px solid var(--border-soft);
    font-size: 0.78rem; color: var(--text-dim); display: none;
  }
  .evidence-card.expanded .detail { display: block; }
  .evidence-card .detail dl { display: grid; grid-template-columns: auto 1fr; gap: 5px 14px; margin: 0; }
  .evidence-card .detail dt { color: var(--text-faint); }
  .evidence-card .detail dd { margin: 0; }

  /* ---------------------------------------------------------------
     Verification
  --------------------------------------------------------------- */
  .verification-hero { display: flex; align-items: center; gap: var(--sp-4); padding: var(--sp-4) 0; }
  .verification-hero .icon { font-size: 1.8rem; }
  .verification-hero .headline { font-size: 1.05rem; font-weight: 700; }
  .verification-hero .sub { color: var(--text-dim); font-size: 0.82rem; margin-top: 2px; }
  .flagged-claim {
    display: flex; align-items: flex-start; gap: var(--sp-3); padding: var(--sp-3) var(--sp-4);
    border-radius: var(--radius); background: var(--warn-soft); border: 1px solid var(--warn-border); margin-top: var(--sp-2);
  }
  .flagged-claim p { margin: 0; color: var(--text-dim); font-size: 0.84rem; }

  /* ---------------------------------------------------------------
     Technical details
  --------------------------------------------------------------- */
  details.tech-details summary {
    cursor: pointer; color: var(--text-dim); font-size: 0.82rem; user-select: none; list-style: none;
    display: flex; align-items: center; gap: 8px; padding: var(--sp-2) 0;
  }
  details.tech-details summary::-webkit-details-marker { display: none; }
  details.tech-details summary::before { content: '▸'; color: var(--text-faint); transition: transform 0.15s ease; }
  details.tech-details[open] summary::before { transform: rotate(90deg); }
  details.tech-details pre {
    margin-top: var(--sp-3); background: var(--bg-1); border: 1px solid var(--border-soft);
    border-radius: var(--radius); padding: var(--sp-3); font-size: 0.72rem; overflow-x: auto;
    white-space: pre-wrap; word-break: break-word; font-family: var(--mono); color: var(--text-dim);
  }
  table.raw-table { width: 100%; border-collapse: collapse; font-size: 0.78rem; margin-top: var(--sp-2); }
  table.raw-table th { text-align: left; color: var(--text-faint); font-weight: 500; padding: 5px 8px; border-bottom: 1px solid var(--border); font-size: 0.7rem; }
  table.raw-table td { padding: 6px 8px; border-bottom: 1px solid var(--border-soft); vertical-align: top; }

  /* ---------------------------------------------------------------
     Runs history grid (Research Runs tab)
  --------------------------------------------------------------- */
  .runs-table-wrap { overflow-x: auto; }
  .runs-grid { display: flex; flex-direction: column; gap: var(--sp-2); }
  .run-list-row {
    display: grid; grid-template-columns: 1fr auto auto auto; gap: var(--sp-4); align-items: center;
    padding: var(--sp-3) var(--sp-4); border-radius: var(--radius); border: 1px solid var(--border-soft);
    background: var(--surface-1); cursor: pointer; transition: border-color 0.15s ease;
  }
  .run-list-row:hover { border-color: var(--border-strong); }
  .run-list-row .q { font-size: 0.85rem; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .run-list-row .rid { font-family: var(--mono); font-size: 0.74rem; color: var(--text-faint); }
  @media (max-width: 720px) {
    .run-list-row { grid-template-columns: 1fr; gap: 6px; }
  }

  /* ---------------------------------------------------------------
     Skeletons / empty / offline
  --------------------------------------------------------------- */
  .skeleton { background: linear-gradient(90deg, var(--surface-1) 25%, var(--surface-2) 37%, var(--surface-1) 63%); background-size: 400% 100%; animation: shimmer 1.5s ease infinite; border-radius: var(--radius); }
  @keyframes shimmer { 0% { background-position: 100% 50%; } 100% { background-position: 0 50%; } }
  .skeleton-block { height: 96px; margin-bottom: var(--sp-4); }

  .api-down-banner {
    display: none; position: sticky; top: 0; z-index: 50; background: var(--err-soft);
    border-bottom: 1px solid var(--err-border); color: var(--err); padding: 8px var(--sp-5); font-size: 0.82rem; text-align: center;
  }
  .api-down-banner.show { display: block; }

  .empty-note { padding: var(--sp-4) var(--sp-2); color: var(--text-faint); font-size: 0.8rem; text-align: center; }

  .visually-hidden { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0,0,0,0); white-space: nowrap; border: 0; }

  /* ---------------------------------------------------------------
     About modal
  --------------------------------------------------------------- */
  .modal-scrim {
    display: none; position: fixed; inset: 0; z-index: 60; background: rgba(2,4,10,0.65); backdrop-filter: blur(3px);
    align-items: center; justify-content: center; padding: var(--sp-5);
  }
  .modal-scrim.show { display: flex; }
  .modal-box {
    max-width: 480px; width: 100%; background: var(--surface-1); border: 1px solid var(--border-strong);
    border-radius: var(--radius-lg); padding: var(--sp-6); box-shadow: var(--shadow-lg);
  }
  .modal-box h3 { margin-bottom: var(--sp-3); }
  .modal-box p { color: var(--text-dim); font-size: 0.86rem; line-height: 1.6; margin: 0 0 var(--sp-3); }
  .modal-close { margin-top: var(--sp-4); padding: 8px 16px; border-radius: var(--radius-sm); border: 1px solid var(--border); background: var(--surface-2); cursor: pointer; }

  @media (max-width: 640px) {
    .page { padding: var(--sp-5) var(--sp-4) 64px; }
    .agent-grid { grid-template-columns: 1fr; }
    .run-kpis { gap: var(--sp-4); }
    .hero { padding: var(--sp-6) 0 var(--sp-4); }

    /* Topbar: the title duplicates the active sidebar item and the health
       pill's label duplicates its own dot color — both drop to icon-only
       so the CTA button never gets pushed off-screen on narrow viewports. */
    header.topbar { padding: 0 var(--sp-3); gap: var(--sp-2); }
    .topbar-title { display: none; }
    #health-text { display: none; }
    .pill { padding: 7px 9px; }
    .btn-cta { padding: 9px 12px; }
    .btn-cta .cta-label { display: none; }
  }
</style>
</head>
<body>
<a href="#main-content" class="visually-hidden">Skip to main content</a>
<div id="api-down" class="api-down-banner" role="alert">Unable to reach the SYNQ API — retrying…</div>
<div class="sidebar-scrim" id="scrim"></div>

<div class="shell">
  <aside class="sidebar" id="sidebar" aria-label="Navigation">
    <div class="brand-block">
      <div class="brand-lockup">
        <div class="brand-glyph">SQ</div>
        <div>
          <div class="brand-name">SYNQ</div>
          <div class="brand-sub">Autonomous Research</div>
        </div>
      </div>
    </div>

    <nav class="primary-nav" aria-label="Sections">
      <button class="nav-item active" data-tab="command"><span class="glyph">◆</span> Command Center</button>
      <button class="nav-item" data-tab="runs"><span class="glyph">▤</span> Research Runs</button>
      <button class="nav-item" data-tab="agents"><span class="glyph">◈</span> Agents</button>
      <button class="nav-item" data-tab="analytics"><span class="glyph">▲</span> Analytics</button>
    </nav>

    <div class="sidebar-divider"></div>

    <div class="sidebar-block">
      <p class="sidebar-heading">Recent Research</p>
      <div class="recent-list" id="recent-list" role="list"></div>
    </div>

    <div class="sidebar-footer">
      <div class="sys-status-row">
        <span class="dot ok" id="sidebar-status-dot"></span>
        <span id="sidebar-status-text">System Operational</span>
      </div>
      <button class="about-link" id="about-btn">About SYNQ</button>
    </div>
  </aside>

  <div class="main-col">
    <header class="topbar">
      <button class="icon-btn menu-toggle" id="menu-toggle" aria-label="Toggle navigation" aria-expanded="false">☰</button>
      <span class="topbar-title" id="topbar-title">Command Center</span>
      <div class="topbar-spacer"></div>
      <span class="pill" id="health-pill" aria-live="polite">
        <span class="dot ok" id="health-dot"></span>
        <span id="health-text">Checking backend…</span>
      </span>
      <button class="btn-cta" id="new-research-btn" aria-label="Start new research"><span aria-hidden="true">+</span><span class="cta-label">&nbsp;New Research</span></button>
    </header>

    <main class="content" id="main-content" tabindex="-1">
      <div class="page" id="page-command"></div>
      <div class="page" id="page-runs" style="display:none;"></div>
      <div class="page" id="page-agents" style="display:none;"></div>
      <div class="page" id="page-analytics" style="display:none;"></div>
    </main>
  </div>
</div>

<div class="modal-scrim" id="about-modal">
  <div class="modal-box">
    <h3>About SYNQ</h3>
    <p>SYNQ is an autonomous multi-agent research engine: a natural-language question is classified, planned, and dispatched to specialized retrieval agents running concurrently. Their findings are fused into content-derived evidence clusters, reasoned over, verified claim-by-claim against that evidence, reflected on for gaps, and assembled into a cited report — every stage timed and traced.</p>
    <p>When no live LLM is configured, reasoning falls back to a deterministic template derived from the same real evidence — always labeled as such in the interface, never presented as model output.</p>
    <button class="modal-close" id="about-close">Close</button>
  </div>
</div>

<script>
'use strict';

/* =====================================================================
   State
===================================================================== */
const state = {
  tab: 'command',
  selectedRunId: null,
  runs: [],
  pollHandle: null,
  apiHealthy: true,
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

async function apiGet(path) {
  try {
    const res = await fetch(path);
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
}

/* =====================================================================
   Domain metadata (real architecture facts, not runtime fabrication)
===================================================================== */
const AGENT_META = {
  research_agent: { name: 'Research Agent', role: 'Curated research corpus — hybrid BM25 + vector search, reranked', tool: 'vector_search' },
  knowledge_agent: { name: 'Knowledge Agent', role: 'Internal documentation & benchmark notes', tool: 'documentation_search' },
  github_agent: { name: 'GitHub Agent', role: 'Live api.github.com repository search', tool: 'github_search' },
  graphrag_agent: { name: 'GraphRAG Agent', role: 'Multi-hop knowledge graph traversal', tool: 'graph_search' },
  arxiv_agent: { name: 'ArXiv Agent', role: 'Live export.arxiv.org paper search', tool: 'arxiv_search' },
  websearch_agent: { name: 'Web Research Agent', role: "Claude's server-side live web search", tool: 'web_search' },
  math_agent: { name: 'Benchmark Math Agent', role: 'Quantitative estimates via the calculator tool', tool: 'calculator' },
};
const SYNTHESIS_META = {
  fusion_engine: { name: 'Evidence Fusion', stage: 'fuse' },
  reasoning_engine: { name: 'Reasoning', stage: 'reason' },
  verification_agent: { name: 'Verification', stage: 'verify' },
  reflection_agent: { name: 'Reflection', stage: 'reflect' },
};
function nodeMeta(assignedAgent) {
  if (AGENT_META[assignedAgent]) return { ...AGENT_META[assignedAgent], kind: 'agent' };
  if (SYNTHESIS_META[assignedAgent]) return { name: SYNTHESIS_META[assignedAgent].name, role: 'Pipeline stage', kind: 'synthesis', stage: SYNTHESIS_META[assignedAgent].stage };
  return { name: assignedAgent, role: 'Task', kind: 'agent' };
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
};
function sourceMeta(source) { return SOURCE_META[source] || { label: source || 'Source', cls: 'other' }; }

function describeInference(modelUsed) {
  const raw = modelUsed || '';
  const isFallback = raw.startsWith('template:deterministic');
  if (isFallback) {
    const failure = raw.match(/\(llm call to ([^)]+) failed\)/);
    return {
      isFallback: true, icon: '◐', label: 'Deterministic Fallback',
      sub: failure ? `A live call to ${failure[1]} was attempted and failed — this run's reasoning used the labeled offline template instead.`
                   : 'No live LLM was configured for this run — reasoning used the labeled offline template.',
    };
  }
  const [provider, ...rest] = raw.split(':');
  const model = rest.join(':');
  const providerNames = { bedrock: 'AWS Bedrock', gemini: 'Google Gemini', claude: 'Anthropic Claude' };
  return { isFallback: false, icon: '●', label: providerNames[provider] || provider || 'Live LLM', sub: model || raw };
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
  if (!ok) {
    dot.className = 'dot err'; text.textContent = 'API unreachable';
    sDot.className = 'dot err'; sText.textContent = 'System Unreachable';
    return;
  }
  dot.className = 'dot ok'; sDot.className = 'dot ok pulse';
  const active = body.active_llm || 'unknown';
  const label = active.startsWith('stub') ? 'Fallback ready' : active.startsWith('bedrock') ? 'Bedrock configured' : 'Backend online';
  text.textContent = `${label} · ${active}`;
  sText.textContent = 'System Operational';
}

/* =====================================================================
   Sidebar recent runs + Research Runs tab
===================================================================== */
function badgeClassFor(status) {
  if (status === 'completed') return 'ok';
  if (status === 'failed') return 'err';
  if (status === 'running' || status === 'queued') return 'warn';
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
  list.innerHTML = '';
  if (!state.runs.length) { list.appendChild(el('div', { class: 'recent-empty' }, 'No research runs yet.')); return; }
  state.runs.slice(0, 8).forEach(r => {
    list.appendChild(el('button', {
      class: 'recent-item' + (r.run_id === state.selectedRunId ? ' selected' : ''),
      role: 'listitem', onclick: () => selectRun(r.run_id),
    }, [
      el('div', { class: 'q' }, r.query || '(empty query)'),
      el('div', { class: 'meta' }, [
        el('span', { class: `dot ${badgeClassFor(r.status)}` }),
        el('span', {}, r.status),
        el('span', {}, '·'),
        el('span', {}, relTime(r.created_at)),
      ]),
    ]));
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
const TAB_TITLES = { command: 'Command Center', runs: 'Research Runs', agents: 'Agents', analytics: 'Analytics' };
function setTab(tab) {
  state.tab = tab;
  document.querySelectorAll('.nav-item').forEach(b => b.classList.toggle('active', b.dataset.tab === tab));
  qs('#topbar-title').textContent = TAB_TITLES[tab];
  ['command', 'runs', 'agents', 'analytics'].forEach(t => { qs(`#page-${t}`).style.display = t === tab ? '' : 'none'; });
  if (tab === 'runs') renderRunsPage();
  if (tab === 'agents') renderAgentsPage();
  if (tab === 'analytics') renderAnalyticsPage();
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
qs('#new-research-btn').addEventListener('click', () => {
  state.selectedRunId = null;
  setTab('command'); renderRecentSidebar(); renderCommand();
  setTimeout(() => qs('#query-input')?.focus(), 60);
});
qs('#about-btn').addEventListener('click', () => qs('#about-modal').classList.add('show'));
qs('#about-close').addEventListener('click', () => qs('#about-modal').classList.remove('show'));
qs('#about-modal').addEventListener('click', (e) => { if (e.target.id === 'about-modal') qs('#about-modal').classList.remove('show'); });
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') qs('#about-modal').classList.remove('show'); });

/* =====================================================================
   Command Center — empty state / composer
===================================================================== */
const QUERY_MAX = 4000;

function renderComposerLanding() {
  const page = qs('#page-command');
  page.innerHTML = '';

  page.appendChild(el('div', { class: 'hero' }, [
    el('h1', {}, ['Research anything.', el('br'), 'SYNQ does the investigation.']),
    el('p', {}, 'An autonomous multi-agent research engine that retrieves evidence, coordinates specialized agents, verifies claims, and produces grounded research reports.'),
  ]));

  const textarea = el('textarea', {
    id: 'query-input', maxlength: String(QUERY_MAX),
    placeholder: 'Compare the latest approaches to reducing hallucinations in RAG systems…',
    'aria-label': 'Research question',
  });
  const counter = el('span', { class: 'char-count' }, `0 / ${QUERY_MAX}`);
  textarea.addEventListener('input', () => {
    const n = textarea.value.length;
    counter.textContent = `${n} / ${QUERY_MAX}`;
    counter.classList.toggle('near-limit', n > QUERY_MAX * 0.9);
  });
  const submitBtn = el('button', { class: 'btn-submit', type: 'button' }, ['Start Research', el('span', {}, '→')]);
  const errorSlot = el('div', { class: 'composer-error' });

  submitBtn.addEventListener('click', async () => {
    const query = textarea.value.trim();
    if (!query) { errorSlot.style.display = 'block'; errorSlot.textContent = 'Enter a research question first.'; return; }
    submitBtn.disabled = true; submitBtn.textContent = 'Starting…'; errorSlot.style.display = 'none';
    const res = await fetch('/research', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ query }) });
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      errorSlot.style.display = 'block';
      errorSlot.textContent = (body.detail && typeof body.detail === 'string' ? body.detail : 'Request rejected — check the length and content of your query.');
      submitBtn.disabled = false; submitBtn.textContent = 'Start Research →';
      return;
    }
    const job = await res.json();
    state.selectedRunId = job.run_id;
    refreshRuns(); renderCommand();
  });

  page.appendChild(el('div', { class: 'composer' }, el('div', { class: 'composer-inner' }, [
    el('label', { for: 'query-input' }, 'What would you like SYNQ to research?'),
    textarea,
    el('div', { class: 'composer-foot' }, [counter, submitBtn]),
    errorSlot,
  ])));

  page.appendChild(el('div', { class: 'capability-strip' }, [
    capChip('7', 'Specialized Agents'),
    capChip('✓', 'Evidence Grounded'),
    capChip('✓', 'Claim Verification'),
    capChip('✓', 'Autonomous Planning'),
  ]));

  page.appendChild(el('div', { class: 'section', style: 'margin-top: 64px;' }, [
    el('p', { class: 'eyebrow', style: 'text-align:center;' }, 'How SYNQ Works'),
    el('div', { class: 'steps-grid' }, [
      step('01', 'Plan', 'Classifies intent and adaptively selects which specialist agents to dispatch.'),
      step('02', 'Investigate', 'Research, Knowledge, GitHub, GraphRAG, ArXiv, and Web agents run concurrently.'),
      step('03', 'Fuse Evidence', 'Findings are clustered by real shared content — not a fixed taxonomy.'),
      step('04', 'Reason', 'Directly, or via Tree-of-Thoughts + Debate when a recommendation is requested.'),
      step('05', 'Verify', 'Every claim is checked against the retrieved evidence pool.'),
      step('06', 'Report', 'A structured, cited markdown report with real evaluation metrics.'),
    ]),
  ]));
}
function capChip(n, label) { return el('div', { class: 'capability-chip' }, [el('span', { class: 'n' }, n), el('span', {}, label)]); }
function step(num, title, desc) {
  return el('div', { class: 'step-card' }, [el('div', { class: 'num' }, num), el('div', { class: 't' }, title), el('div', { class: 'd' }, desc)]);
}

/* =====================================================================
   Command Center — selected run
===================================================================== */
function renderSkeleton(pageSel) {
  const page = qs(pageSel); page.innerHTML = '';
  for (let i = 0; i < 3; i++) page.appendChild(el('div', { class: 'skeleton skeleton-block' }));
}

async function renderCommand() {
  if (!state.selectedRunId) { renderComposerLanding(); await renderFleetSnapshot(); return; }
  renderSkeleton('#page-command');

  const { ok, body: job, status } = await apiGet(`/research/${state.selectedRunId}`);
  if (!ok) {
    const page = qs('#page-command'); page.innerHTML = '';
    page.appendChild(errorBanner(status === 404 ? 'Run not found.' : 'Could not load this research run.'));
    return;
  }

  let trace = null;
  if (job.status === 'completed') { const t = await apiGet(`/research/${state.selectedRunId}/trace`); if (t.ok) trace = t.body; }

  renderRunWorkspace(job, trace);

  clearTimeout(state.pollHandle);
  if (job.status === 'queued' || job.status === 'running') {
    state.pollHandle = setTimeout(() => { if (state.selectedRunId === job.run_id) { renderCommand(); refreshRuns(); } }, 1200);
  }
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
    : `${((Date.now() - new Date(job.created_at)) / 1000).toFixed(0)}s (running)`;
  const card = el('div', { class: 'card run-header-card' });
  card.appendChild(el('div', { class: 'flex-between', style: 'display:flex; align-items:flex-start; justify-content:space-between; gap:16px; flex-wrap:wrap;' }, [
    el('div', { class: 'run-q' }, job.query),
    el('span', { class: `badge ${badgeClassFor(job.status)}` }, job.status),
  ]));
  card.appendChild(el('div', { class: 'run-kpis' }, [
    runKpi('Run ID', shortId(job.run_id), true),
    runKpi('Duration', elapsed),
    runKpi('Confidence', r.confidence != null ? r.confidence.toFixed(2) : '—'),
    runKpi('Evidence', r.evidence ? String(r.evidence.length) : '—'),
  ]));
  if (job.status === 'completed' && r.reasoning_model_used) {
    const inf = describeInference(r.reasoning_model_used);
    card.appendChild(el('div', { class: `inference-strip ${inf.isFallback ? 'fallback' : 'real'}` }, [
      el('span', { class: 'inference-icon' }, inf.icon),
      el('div', {}, [el('div', { class: 'label' }, inf.label), el('div', { class: 'sub' }, inf.sub)]),
    ]));
  }
  return card;
}
function runKpi(label, value, mono) {
  return el('div', { class: 'run-kpi' }, [el('div', { class: 'k' }, label), el('div', { class: 'v' + (mono ? ' mono' : '') }, value)]);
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

function orchestrationDiagram(plan, r, job) {
  const { layers } = computeLayers(plan.subtasks);
  const timings = r.node_timings_ms || {};
  const agentCallByName = Object.fromEntries((r.agent_calls || []).map(a => [a.agent, a]));
  const currentStage = job.status === 'running' ? job.current_stage : null;

  const NODE_W = 148, NODE_H = 58, H_GAP = 20, V_GAP = 46;
  const layerWidths = layers.map(l => l.length * NODE_W + (l.length - 1) * H_GAP);
  const canvasW = Math.max(560, ...layerWidths) + 40;
  const canvasH = layers.length * (NODE_H + V_GAP) + 20;

  const positions = {};
  layers.forEach((layer, li) => {
    const w = layer.length * NODE_W + (layer.length - 1) * H_GAP;
    const startX = (canvasW - w) / 2;
    const y = 20 + li * (NODE_H + V_GAP);
    layer.forEach((t, i) => { positions[t.id] = { x: startX + i * (NODE_W + H_GAP), y, w: NODE_W, h: NODE_H }; });
  });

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

  const svg = svgEl('svg', { class: 'orchestration-svg', viewBox: `0 0 ${canvasW} ${canvasH}`, width: canvasW, height: canvasH, role: 'img', 'aria-label': 'Task orchestration diagram' });

  // Edges first (drawn under nodes)
  plan.subtasks.forEach(t => {
    t.depends_on.forEach(depId => {
      const a = positions[depId], b = positions[t.id];
      if (!a || !b) return;
      const x1 = a.x + a.w / 2, y1 = a.y + a.h;
      const x2 = b.x + b.w / 2, y2 = b.y;
      const midY = (y1 + y2) / 2;
      const path = `M ${x1} ${y1} L ${x1} ${midY} L ${x2} ${midY} L ${x2} ${y2}`;
      const isActive = currentStage && (nodeStatus(t) === 'current');
      svg.appendChild(svgEl('path', { class: 'orch-edge' + (isActive ? ' active' : ''), d: path }));
    });
  });

  // Nodes
  plan.subtasks.forEach(t => {
    const pos = positions[t.id]; if (!pos) return;
    const meta = nodeMeta(t.assigned_agent);
    const stat = nodeStatus(t);
    const call = agentCallByName[t.assigned_agent];
    const g = svgEl('g', { class: `orch-node ${stat === 'done' ? 'done' : stat === 'current' ? 'current' : stat === 'failed' ? 'failed' : ''}`, transform: `translate(${pos.x},${pos.y})` });
    g.appendChild(svgEl('rect', { width: pos.w, height: pos.h, rx: 10 }));
    const dotColor = stat === 'done' ? 'var(--ok)' : stat === 'current' ? 'var(--accent)' : stat === 'failed' ? 'var(--err)' : 'var(--text-faint)';
    const dot = svgEl('circle', { cx: 12, cy: 14, r: 4, fill: dotColor });
    if (stat === 'current') dot.appendChild(svgEl('animate', { attributeName: 'opacity', values: '1;0.35;1', dur: '1.4s', repeatCount: 'indefinite' }));
    g.appendChild(dot);
    g.appendChild(svgEl('text', { class: 'n-name', x: 22, y: 18 }, [document.createTextNode(truncate(meta.name, 16))]));
    const metaText = stat === 'done' && call ? fmtMs(call.latency_ms) : stat === 'done' && timings[meta.stage] != null ? fmtMs(timings[meta.stage]) : stat === 'current' ? 'running…' : stat === 'failed' ? 'failed' : 'pending';
    g.appendChild(svgEl('text', { class: 'n-meta', x: 22, y: 34 }, [document.createTextNode(metaText)]));
    svg.appendChild(g);
  });

  const wrap = el('div', { class: 'orchestration-wrap' }, svg);
  return wrap;
}
function truncate(s, n) { return s.length > n ? s.slice(0, n - 1) + '…' : s; }

function orchestrationCard(job, r) {
  const card = el('div', { class: 'card' });
  card.appendChild(el('div', { class: 'section-head' }, [el('h2', { class: 'section-title' }, 'Execution'), el('span', { class: 'faint', style: 'font-size:0.78rem;' }, job.status === 'running' ? 'Live' : 'Completed')]));
  if (r.plan) card.appendChild(orchestrationDiagram(r.plan, r, job));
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
      el('div', { class: 'top' }, [el('span', { class: 'name' }, meta.name), el('span', { class: `status-line ${statusCls}` }, [el('span', { class: 'dot ' + (a.success ? 'ok' : 'err') }), a.success ? 'Completed' : 'Failed'])]),
      el('div', { class: 'role' }, meta.role),
      el('div', { class: 'stats' }, [el('span', {}, ['Evidence ', el('b', {}, String(a.evidence_count))]), el('span', {}, ['Time ', el('b', {}, fmtMs(a.latency_ms))])]),
    ]);
    if (!a.success && a.error) c.appendChild(el('div', { class: 'err-msg' }, a.error));
    grid.appendChild(c);
  });
  card.appendChild(grid);
  return card;
}

function buildConstellation(agentCalls, size) {
  size = size || 460;
  const cx = size / 2, cy = size / 2, hubR = 46, nodeR = 34, orbitR = size / 2 - nodeR - 14;
  const svg = svgEl('svg', { class: 'constellation-svg', viewBox: `0 0 ${size} ${size}`, width: '100%', height: size, role: 'img', 'aria-label': 'Agent network' });
  const defs = svgEl('defs', {}, svgEl('radialGradient', { id: 'hubGradient' }, [
    svgEl('stop', { offset: '0%', 'stop-color': 'var(--accent)' }),
    svgEl('stop', { offset: '100%', 'stop-color': '#2a3a8f' }),
  ]));
  svg.appendChild(defs);

  const n = agentCalls.length || Object.keys(AGENT_META).length;
  const items = agentCalls.length ? agentCalls.map(a => ({ id: a.agent, status: a.success ? 'completed' : 'failed', latency: a.latency_ms }))
    : Object.keys(AGENT_META).map(id => ({ id, status: 'idle', latency: null }));

  items.forEach((item, i) => {
    const angle = (2 * Math.PI * i) / items.length - Math.PI / 2;
    const x = cx + orbitR * Math.cos(angle), y = cy + orbitR * Math.sin(angle);
    svg.appendChild(svgEl('line', { class: 'const-edge', x1: cx, y1: cy, x2: x, y2: y }));
  });

  svg.appendChild(svgEl('g', { class: 'const-hub' }, [
    svgEl('circle', { cx, cy, r: hubR }),
    svgEl('text', { x: cx, y: cy - 2 }, [document.createTextNode('SYNQ')]),
    svgEl('text', { x: cx, y: cy + 13, style: 'font-size:8px; fill: var(--text-faint); font-weight:500;' }, [document.createTextNode('Orchestrator')]),
  ]));

  items.forEach((item, i) => {
    const angle = (2 * Math.PI * i) / items.length - Math.PI / 2;
    const x = cx + orbitR * Math.cos(angle), y = cy + orbitR * Math.sin(angle);
    const meta = AGENT_META[item.id] || { name: item.id };
    const g = svgEl('g', { class: `const-node ${item.status}` });
    g.appendChild(svgEl('circle', { cx: x, cy: y, r: nodeR }));
    if (item.status === 'running') g.appendChild(svgEl('animate', { attributeName: 'r', values: `${nodeR};${nodeR+3};${nodeR}`, dur: '1.6s', repeatCount: 'indefinite' }));
    const label = meta.name.replace(' Agent', '').replace('Web Research', 'Web');
    const words = label.split(' ');
    words.forEach((w, wi) => {
      g.appendChild(svgEl('text', { x, y: y + (wi - (words.length - 1) / 2) * 11 + 3, style: 'font-size:10px; fill: var(--text); text-anchor:middle; font-weight:600;' }, [document.createTextNode(w)]));
    });
    svg.appendChild(g);
  });
  return svg;
}

/* =====================================================================
   Report / Evidence / Verification
===================================================================== */
function reportCard(r) {
  const card = el('div', { class: 'card' });
  card.appendChild(el('div', { class: 'section-head' }, el('h2', { class: 'section-title' }, 'Research Report')));
  const body = el('div', { class: 'report-doc' });
  body.innerHTML = renderMarkdown(r.final_report_markdown);
  card.appendChild(body);
  return card;
}

function evidenceCard(r) {
  const card = el('div', { class: 'card' });
  card.appendChild(el('div', { class: 'section-head' }, [el('h2', { class: 'section-title' }, 'Evidence Explorer'), el('span', { class: 'faint', style: 'font-size:0.78rem;' }, `${r.evidence.length} items`)]));
  const byCluster = {};
  r.evidence.forEach(e => { (byCluster[e.cluster] = byCluster[e.cluster] || []).push(e); });
  Object.entries(byCluster).forEach(([cluster, items]) => {
    const wrap = el('div', { class: 'evidence-cluster' });
    const itemsEl = el('div', { class: 'evidence-items', style: 'display:none;' });
    wrap.appendChild(el('button', { class: 'evidence-cluster-head', onclick: () => { itemsEl.style.display = itemsEl.style.display === 'none' ? '' : 'none'; } }, [
      el('span', { class: 'name' }, cluster), el('span', { class: 'count' }, `${items.length} item${items.length === 1 ? '' : 's'} ▾`),
    ]));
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
      card2.appendChild(el('div', { class: 'detail' }, el('dl', {}, [
        el('dt', {}, 'Source detail'), el('dd', {}, e.source_detail || '—'),
        el('dt', {}, 'Confidence'), el('dd', {}, String(e.confidence)),
        el('dt', {}, 'Agent'), el('dd', {}, e.agent || '—'),
      ])));
      card2.addEventListener('click', () => card2.classList.toggle('expanded'));
      itemsEl.appendChild(card2);
    });
    wrap.appendChild(itemsEl);
    card.appendChild(wrap);
  });
  return card;
}

function verificationCard(r) {
  const v = r.verification;
  const card = el('div', { class: 'card' });
  card.appendChild(el('div', { class: 'section-head' }, el('h2', { class: 'section-title' }, 'Claim Verification')));
  card.appendChild(el('div', { class: 'verification-hero' }, [
    el('span', { class: 'icon' }, v.all_claims_supported ? '✓' : '⚠'),
    el('div', {}, [
      el('div', { class: 'headline', style: v.all_claims_supported ? 'color: var(--ok);' : 'color: var(--warn);' },
        v.all_claims_supported ? 'All Claims Verified' : `${(v.unsupported_claims || []).length} Claim(s) Flagged`),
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
    ['Faithfulness', ev.faithfulness], ['Hallucination rate', ev.hallucination_rate],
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
  const page = qs('#page-command'); page.innerHTML = '';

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
function renderRunsPage() {
  const page = qs('#page-runs'); page.innerHTML = '';
  page.appendChild(el('div', { class: 'section-head' }, [
    el('h2', { class: 'section-title' }, 'Research Runs'),
    el('span', { class: 'faint', style: 'font-size:0.78rem;' }, `${state.runs.length} shown`),
  ]));
  if (!state.runs.length) {
    page.appendChild(el('div', { class: 'card' }, el('p', { class: 'empty-note' }, 'No research runs yet — start one from Command Center.')));
    return;
  }
  const grid = el('div', { class: 'runs-grid' });
  state.runs.forEach(r => {
    grid.appendChild(el('div', { class: 'run-list-row', onclick: () => selectRun(r.run_id) }, [
      el('span', { class: 'q' }, r.query || '(empty query)'),
      el('span', { class: `badge ${badgeClassFor(r.status)}` }, r.status),
      el('span', { class: 'rid' }, shortId(r.run_id)),
      el('span', { class: 'faint', style: 'font-size:0.76rem;' }, relTime(r.created_at)),
    ]));
  });
  page.appendChild(el('div', { class: 'card' }, grid));
}

/* =====================================================================
   Agents tab
===================================================================== */
function renderAgentsPage() {
  const page = qs('#page-agents'); page.innerHTML = '';
  page.appendChild(el('p', { class: 'eyebrow' }, 'Agent Architecture'));
  page.appendChild(el('h2', { style: 'margin-bottom: 6px;' }, 'Agent Network'));
  page.appendChild(el('p', { class: 'muted', style: 'margin: 0 0 24px; max-width:60ch;' }, 'SYNQ dispatches only the specialist agents relevant to a query’s classified intent — not every agent runs on every request. This view shows the full roster and, when a run is selected, that run’s real execution outcome.'));

  const activeRun = state.selectedRunId ? state.runs.find(r => r.run_id === state.selectedRunId) : null;
  const agentCalls = (activeRun && activeRun.result && activeRun.result.agent_calls) || [];

  page.appendChild(el('div', { class: 'card', style: 'display:flex; justify-content:center; padding: 32px;' }, buildConstellation(agentCalls)));

  const grid = el('div', { class: 'agent-grid' });
  Object.entries(AGENT_META).forEach(([key, meta]) => {
    const call = agentCalls.find(a => a.agent === key);
    const statusCls = call ? (call.success ? 'completed' : 'failed') : 'idle';
    const card = el('div', { class: 'agent-card' }, [
      el('div', { class: 'top' }, [el('span', { class: 'name' }, meta.name), el('span', { class: `status-line ${statusCls}` }, [el('span', { class: `dot ${statusCls === 'completed' ? 'ok' : statusCls === 'failed' ? 'err' : 'neutral'}` }), call ? (call.success ? 'Completed' : 'Failed') : 'Idle'])]),
      el('div', { class: 'role' }, meta.role),
      el('span', { class: 'tool-tag' }, meta.tool),
    ]);
    if (call) card.appendChild(el('div', { class: 'stats', style: 'margin-top:8px;' }, [el('span', {}, ['Evidence ', el('b', {}, String(call.evidence_count))]), el('span', {}, ['Time ', el('b', {}, fmtMs(call.latency_ms))])]));
    grid.appendChild(card);
  });
  page.appendChild(grid);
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
function fleetKpiGrid(body) {
  const grid = el('div', { class: 'kpi-grid' });
  const pct = (x) => x == null ? null : x;
  const ringCard = (label, value) => el('div', { class: 'kpi-card' }, [
    el('div', { class: 'k' }, label),
    el('div', { class: 'kpi-ring-wrap' }, [ring(pct(value)), el('div', { class: value == null ? 'v dim' : 'v' }, value == null ? 'Not evaluated' : `${Math.round(value * 100)}%`)]),
  ]);
  const plainCard = (label, value) => el('div', { class: 'kpi-card' }, [el('div', { class: 'k' }, label), el('div', { class: value == null ? 'v dim' : 'v' }, value == null ? 'Not evaluated' : String(value))]);

  grid.appendChild(plainCard('Research Runs', body.total_runs));
  grid.appendChild(ringCard('Completion Rate', body.completion_rate));
  grid.appendChild(ringCard('Verification Pass Rate', body.verification_pass_rate));
  grid.appendChild(plainCard('Avg. Confidence', body.avg_confidence != null ? body.avg_confidence.toFixed(2) : null));
  grid.appendChild(plainCard('Avg. Latency', body.avg_latency_ms != null ? fmtMs(body.avg_latency_ms) : null));
  grid.appendChild(ringCard('Real Inference Rate', body.real_llm_inference_rate));
  return grid;
}

async function renderAnalyticsPage() {
  const page = qs('#page-analytics'); page.innerHTML = '';
  page.appendChild(el('p', { class: 'eyebrow' }, 'System Metrics'));
  page.appendChild(el('h2', { style: 'margin-bottom: 6px;' }, 'Analytics'));
  page.appendChild(el('p', { class: 'muted', style: 'margin: 0 0 24px;' }, 'Aggregated across recent runs — computed from each run’s own stored result. Nothing here is a fabricated trend; percentages reflect this snapshot only.'));

  const { ok, body } = await apiGet('/stats');
  if (!ok) { page.appendChild(errorBanner('Could not load system metrics.')); return; }
  if (!body.total_runs) { page.appendChild(el('div', { class: 'card' }, el('p', { class: 'empty-note' }, 'No completed research runs yet — metrics will appear here once at least one run finishes.'))); return; }

  page.appendChild(fleetKpiGrid(body));

  const extra = el('div', { class: 'card', style: 'margin-top:20px;' }, [
    el('div', { class: 'run-kpis' }, [
      runKpi('Completed', String(body.completed)),
      runKpi('Failed', String(body.failed)),
      runKpi('In progress', String(body.in_progress)),
      runKpi('Avg. evidence / run', body.avg_evidence_count != null ? body.avg_evidence_count.toFixed(1) : '—'),
      runKpi('Fallback inference rate', body.real_llm_inference_rate != null ? `${Math.round((1 - body.real_llm_inference_rate) * 100)}%` : 'Not evaluated'),
    ]),
  ]);
  page.appendChild(extra);
}

/* =====================================================================
   Boot
===================================================================== */
refreshHealth();
refreshRuns();
renderCommand();
setInterval(refreshHealth, 15000);
setInterval(() => { if (!state.pollHandle) refreshRuns(); }, 8000);
</script>
</body>
</html>"""
