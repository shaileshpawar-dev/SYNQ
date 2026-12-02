"""
SYNQ — premium research command center.

A single self-contained HTML page (no external CSS/JS dependencies, no
build step, no new frontend framework — keeps the whole app runnable
fully offline, matching every other part of this project's local-dev-
first posture, and matching the existing architecture this redesign
deliberately preserved). Pulls exclusively from the already-real API
endpoints (/runs, /research/{run_id}, .../trace, /stats) — it renders
exactly the data those return, nothing fabricated for visual effect.

This is the third visual/IA pass on the dashboard — a product-level
redesign (the first shipped a functional-but-modest IA restructuring,
the second a premium visual system that was still too table/diagram-
heavy to read as a product). This pass keeps that visual system
(deep navy/indigo/cyan, glass surfaces, the design-token CSS) but adds
an inline SVG icon system (feather-style, built via DOM calls only —
never innerHTML — see icon()), a "Research Fabric" signature visual
(orchestrator hub -> radial agent burst -> linear synthesis spine),
an interactive click-to-inspect Agent Network page, substantial
research-history cards, and editorial report/evidence treatments.
Every section below still maps to a field the API already returns
(see app/api/main.py:_build_result and the /stats endpoint):

  - The orchestration diagram is built from plan.subtasks[].depends_on
    — real dependency edges, not a hardcoded pipeline shape. Layer 0
    of that topological layering is rendered as agents radiating from
    an orchestrator hub; layers 1+ (fusion/reasoning/verification/
    reflection) as a linear pipeline spine — still fully data-driven,
    just laid out to read as one coherent "research fabric" rather
    than uniform stacked boxes.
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
    /* ---- Surface hierarchy — near-black midnight, not navy ---- */
    --bg: #070a12;
    --bg-1: #0b1020;
    --surface: #111827;
    --surface-1: #141c2f;
    --surface-2: #182238;
    --surface-glass: rgba(17, 24, 39, 0.72);
    --border: #262e45;
    --border-soft: #1a2136;
    --border-strong: #343f5f;

    /* ---- Text ---- */
    --text: #f1f3fb;
    --text-dim: #a6afc9;
    --text-faint: #656f92;

    /* ---- Accents — electric indigo/violet primary, cyan secondary,
       lavender for text highlights. This is the intentional hue shift
       away from the previous blue-indigo system: violet reads as
       "intelligence lab," not "corporate SaaS blue." ---- */
    --accent: #7c3aed;
    --accent-indigo: #6366f1;
    --accent-2: #22d3ee;
    --highlight: #c4b5fd;
    --accent-rgb: 124, 58, 237;
    --accent-2-rgb: 34, 211, 238;
    --accent-soft: rgba(124, 58, 237, 0.14);
    --accent-border: rgba(124, 58, 237, 0.4);
    --accent-2-soft: rgba(34, 211, 238, 0.12);

    /* ---- Status ---- */
    --ok: #10b981;
    --ok-soft: rgba(16, 185, 129, 0.12);
    --ok-border: rgba(16, 185, 129, 0.35);
    --warn: #f59e0b;
    --warn-soft: rgba(245, 158, 11, 0.12);
    --warn-border: rgba(245, 158, 11, 0.35);
    --err: #f43f5e;
    --err-soft: rgba(244, 63, 94, 0.12);
    --err-border: rgba(244, 63, 94, 0.35);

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
      radial-gradient(1200px 700px at 15% -10%, rgba(124,58,237,0.11), transparent 60%),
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
    color: #050813;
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
  .nav-item .glyph { width: 17px; display: inline-flex; align-items: center; justify-content: center; opacity: 0.9; }

  .sidebar-divider { height: 1px; background: var(--border-soft); margin: var(--sp-4) var(--sp-4); }

  .sidebar-block { padding: 0 var(--sp-4); display: flex; flex-direction: column; min-height: 0; flex: 1; }
  .sidebar-heading {
    font-size: 0.66rem; text-transform: uppercase; letter-spacing: 0.09em; color: var(--text-faint);
    padding: 0 var(--sp-2) var(--sp-2);
  }
  .recent-list { overflow-y: auto; min-height: 0; display: flex; flex-direction: column; gap: 3px; padding-bottom: var(--sp-3); }
  .recent-item {
    position: relative; border-radius: var(--radius-sm); border: 1px solid transparent;
  }
  .recent-item:hover { background: var(--surface-1); }
  .recent-item.selected { background: var(--surface-2); border-color: var(--border); }
  .recent-item-main {
    display: block; width: 100%; text-align: left; padding: 9px 32px 9px 10px; border-radius: var(--radius-sm);
    border: none; background: transparent; color: inherit; cursor: pointer;
  }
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
     Icon system — inline SVG (feather-style), never raster/webfont
  --------------------------------------------------------------- */
  .icon { display: inline-block; vertical-align: middle; flex-shrink: 0; }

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
  .badge.accent { background: var(--accent-soft); color: var(--highlight); border-color: var(--accent-border); }

  /* ---------------------------------------------------------------
     Topbar
  --------------------------------------------------------------- */
  .main-col { flex: 1; display: flex; flex-direction: column; min-width: 0; }
  header.topbar {
    height: 62px; flex-shrink: 0; display: flex; align-items: center; gap: var(--sp-4);
    padding: 0 var(--sp-6); border-bottom: 1px solid var(--border-soft);
    background: rgba(6,8,16,0.7); backdrop-filter: blur(10px); z-index: 20;
  }
  button.menu-toggle { display: none; }
  @media (max-width: 980px) { button.menu-toggle { display: inline-flex; } }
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
    border: 1px solid var(--accent-border); background: linear-gradient(135deg, var(--accent), #5b21b6);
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
  .hero { padding: var(--sp-8) 0 var(--sp-6); text-align: center; position: relative; }
  .hero::before {
    content: ''; position: absolute; top: -60px; left: 50%; transform: translateX(-50%);
    width: 560px; height: 420px; max-width: 100vw;
    background: radial-gradient(ellipse at center, rgba(var(--accent-rgb),0.14), transparent 65%);
    pointer-events: none; z-index: -1;
  }
  .hero h1 {
    font-size: clamp(1.9rem, 3.4vw, 2.75rem); line-height: 1.15; margin-bottom: var(--sp-4);
    background: linear-gradient(135deg, #ffffff 35%, var(--highlight) 75%, var(--accent-2));
    -webkit-background-clip: text; background-clip: text; color: transparent;
  }
  .hero p { color: var(--text-dim); max-width: 620px; margin: 0 auto; font-size: 1rem; line-height: 1.65; }

  .hero-field { position: absolute; inset: -20px 0 auto 0; height: 300px; z-index: -1; overflow: hidden; opacity: 0.55; mask-image: linear-gradient(180deg, black 55%, transparent 100%); }
  .hero-field-svg { width: 100%; height: 100%; }
  .hero-field-node { fill: var(--accent-2); opacity: 0.5; }
  .hero-field-edge { stroke: var(--border-strong); stroke-width: 1; opacity: 0.5; }
  .hero-field-edge.flow { stroke: var(--accent); stroke-dasharray: 3 7; animation: fieldFlow 5s linear infinite; opacity: 0.7; }
  @keyframes fieldFlow { to { stroke-dashoffset: -40; } }

  .composer-sub { color: var(--text-faint); font-size: 0.82rem; margin: -6px 0 var(--sp-4); }

  .btn-example {
    display: inline-flex; align-items: center; gap: 7px; padding: 10px 16px; border-radius: var(--radius);
    border: 1px solid var(--border); background: transparent; color: var(--text-dim); font-size: 0.85rem;
    font-weight: 600; cursor: pointer; transition: border-color 0.15s ease, color 0.15s ease;
  }
  .btn-example:hover { border-color: var(--border-strong); color: var(--text); }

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
  .api-key-row { margin-top: var(--sp-4); }
  .composer .api-key-row label { font-size: 0.82rem; margin-bottom: var(--sp-2); }
  .api-key-row input {
    width: 100%; box-sizing: border-box; padding: 8px 12px; border-radius: 10px;
    border: 1px solid var(--border); background: var(--surface); color: var(--text);
    font: inherit; font-size: 0.85rem; outline: none;
  }
  .api-key-row input:focus { border-color: var(--accent-border); box-shadow: 0 0 0 3px var(--accent-soft); }
  .api-key-help { color: var(--text-faint); font-size: 0.75rem; margin: var(--sp-2) 0 0; }

  .btn-submit {
    display: inline-flex; align-items: center; gap: 9px; padding: 11px 22px; border-radius: var(--radius);
    border: none; background: linear-gradient(135deg, var(--accent-2), var(--accent));
    color: var(--bg); font-weight: 750; font-size: 0.9rem; cursor: pointer;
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
  .inference-icon { display: inline-flex; }
  .inference-strip.real .inference-icon { color: var(--ok); }
  .inference-strip.fallback .inference-icon { color: var(--warn); }
  .inference-strip .label { font-weight: 700; font-size: 0.88rem; }
  .inference-strip .sub { color: var(--text-dim); font-size: 0.78rem; margin-top: 1px; }

  .researching-strip {
    margin-top: var(--sp-5); padding: var(--sp-4); border-radius: var(--radius);
    display: flex; align-items: center; gap: var(--sp-3); border: 1px solid var(--accent-border);
    background: var(--accent-soft);
  }
  .researching-strip .label { font-weight: 700; font-size: 0.88rem; color: var(--highlight); }
  .researching-strip .sub { color: var(--text-dim); font-size: 0.78rem; margin-top: 1px; }
  .plan-toggle { display: inline-flex; align-items: center; gap: 6px; font-size: 0.8rem; color: var(--text-dim); cursor: pointer; }
  .plan-steps { margin: 8px 0 12px 18px; padding: 0; font-size: 0.84rem; }
  .plan-sub { font-size: 0.86rem; margin: 14px 0 6px; }
  .plan-question { display: flex; flex-direction: column; gap: 4px; margin-bottom: 8px; font-size: 0.84rem; }
  .plan-question input { padding: 6px 8px; border: 1px solid var(--border); border-radius: 6px; background: transparent; color: var(--text); }
  .agent-checklist { display: flex; flex-wrap: wrap; gap: 8px 16px; font-size: 0.84rem; }
  .agent-check { display: inline-flex; align-items: center; gap: 6px; cursor: pointer; }
  .mcp-config { font-size: 0.76rem; overflow-x: auto; padding: 10px; border: 1px solid var(--border); border-radius: 6px; }
  .export-buttons { display: flex; gap: 6px; flex-wrap: wrap; }
  .export-buttons button { padding: 4px 10px; font-size: 0.78rem; }
  .live-events { list-style: none; margin: 6px 0 0; padding: 0; font-size: 0.76rem; color: var(--text-dim); }
  .live-events li { padding: 1px 0; }
  .live-events li:first-child { color: var(--text); }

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
  .source-badge.paper { background: rgba(99,102,241,0.16); color: #b4bbff; }
  .source-badge.doc { background: rgba(34,211,238,0.14); color: #7fe3f5; }
  .source-badge.github { background: rgba(160,160,170,0.16); color: #d4d4dc; }
  .source-badge.graph { background: rgba(52,211,153,0.14); color: #7be8c4; }
  .source-badge.arxiv { background: rgba(251,191,90,0.15); color: #ffd08a; }
  .source-badge.web { background: rgba(251,113,133,0.14); color: #ffb0bb; }
  .source-badge.other { background: var(--surface-2); color: var(--text-dim); }

  .evidence-filter-row { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: var(--sp-4); }
  .filter-chip {
    padding: 6px 13px; border-radius: 999px; border: 1px solid var(--border); background: var(--surface-1);
    color: var(--text-dim); font-size: 0.76rem; font-weight: 600; cursor: pointer; transition: all 0.12s ease;
  }
  .filter-chip:hover { border-color: var(--border-strong); }
  .filter-chip.active { background: var(--accent-soft); border-color: var(--accent-border); color: var(--highlight); }

  .evidence-cluster { margin-bottom: var(--sp-3); }
  .evidence-cluster-head {
    display: flex; align-items: center; justify-content: space-between; width: 100%;
    background: var(--surface-1); border: 1px solid var(--border-soft); border-radius: var(--radius);
    padding: 12px var(--sp-4); cursor: pointer; text-align: left; transition: border-color 0.15s ease;
  }
  .evidence-cluster-head:hover { border-color: var(--border-strong); }
  .evidence-cluster-head .name { font-weight: 650; font-size: 0.86rem; }
  .evidence-cluster-head .count { color: var(--text-faint); font-size: 0.75rem; }
  .evidence-items { padding: var(--sp-2) 0 0; display: grid; grid-template-columns: repeat(auto-fill, minmax(280px, 1fr)); gap: var(--sp-2); }
  .evidence-cluster-head .cluster-right { display: flex; align-items: center; gap: 8px; }
  .evidence-cluster-head .icon { color: var(--text-faint); transition: transform 0.15s ease; }
  .evidence-cluster-head.open .icon { transform: rotate(180deg); }
  .evidence-confidence-bar { height: 3px; background: var(--surface-2); border-radius: 2px; margin-top: var(--sp-2); overflow: hidden; }
  .evidence-confidence-bar > span { display: block; height: 100%; background: linear-gradient(90deg, var(--accent), var(--accent-2)); }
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
  .verification-hero-icon {
    width: 48px; height: 48px; border-radius: 14px; flex-shrink: 0;
    display: flex; align-items: center; justify-content: center;
  }
  .verification-hero-icon.ok { background: var(--ok-soft); color: var(--ok); }
  .verification-hero-icon.warn { background: var(--warn-soft); color: var(--warn); }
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

  .visually-hidden { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0,0,0,0); white-space: nowrap; border: 0; }

  /* ---------------------------------------------------------------
     Dialog system — used for the delete confirmation (built on
     demand via JS/confirmDialog(), never static markup)
  --------------------------------------------------------------- */
  .modal-scrim {
    display: flex; position: fixed; inset: 0; z-index: 60; background: rgba(2,4,10,0.65); backdrop-filter: blur(3px);
    align-items: center; justify-content: center; padding: var(--sp-5);
    animation: scrimIn 0.15s ease both;
  }
  @keyframes scrimIn { from { opacity: 0; } to { opacity: 1; } }
  .modal-box {
    max-width: 440px; width: 100%; background: var(--surface-1); border: 1px solid var(--border-strong);
    border-radius: var(--radius-lg); padding: var(--sp-6); box-shadow: var(--shadow-lg);
    animation: modalIn 0.18s cubic-bezier(.2,.8,.2,1) both;
  }
  @keyframes modalIn { from { opacity: 0; transform: translateY(8px) scale(0.98); } to { opacity: 1; transform: none; } }
  .modal-box h3 { margin-bottom: var(--sp-3); }
  .modal-box p { color: var(--text-dim); font-size: 0.86rem; line-height: 1.6; margin: 0 0 var(--sp-3); }
  .modal-actions { display: flex; justify-content: flex-end; gap: var(--sp-3); margin-top: var(--sp-5); }
  .modal-close, .btn-secondary {
    padding: 9px 16px; border-radius: var(--radius-sm); border: 1px solid var(--border);
    background: var(--surface-2); color: var(--text); cursor: pointer; font-weight: 600; font-size: 0.85rem;
  }
  .btn-secondary:hover { border-color: var(--border-strong); }
  .btn-danger {
    padding: 9px 16px; border-radius: var(--radius-sm); border: 1px solid var(--err-border);
    background: var(--err-soft); color: #ffd7dd; cursor: pointer; font-weight: 650; font-size: 0.85rem;
  }
  .btn-danger:hover { background: rgba(244,63,94,0.22); }

  /* ---------------------------------------------------------------
     Toast system
  --------------------------------------------------------------- */
  .toast-stack {
    position: fixed; right: var(--sp-5); bottom: var(--sp-5); z-index: 80;
    display: flex; flex-direction: column; gap: var(--sp-2); max-width: min(360px, calc(100vw - 2 * var(--sp-5)));
  }
  .toast {
    display: flex; align-items: center; gap: 10px; padding: 12px 16px; border-radius: var(--radius);
    background: var(--surface-1); border: 1px solid var(--border-strong); box-shadow: var(--shadow-lg);
    font-size: 0.84rem; color: var(--text); animation: toastIn 0.22s cubic-bezier(.2,.8,.2,1) both;
  }
  .toast.leaving { animation: toastOut 0.18s ease both; }
  @keyframes toastIn { from { opacity: 0; transform: translateY(10px); } to { opacity: 1; transform: none; } }
  @keyframes toastOut { to { opacity: 0; transform: translateX(12px); } }
  .toast .icon { flex-shrink: 0; }
  .toast.ok .icon { color: var(--ok); }
  .toast.err .icon { color: var(--err); }
  .toast.warn .icon { color: var(--warn); }
  .toast.info .icon { color: var(--accent-2); }

  /* ---------------------------------------------------------------
     Sidebar: primary CTA + About link active state + delete controls
  --------------------------------------------------------------- */
  .sidebar-new-research { padding: 0 var(--sp-4) var(--sp-4); }
  .btn-cta-block { width: 100%; justify-content: center; }
  .about-link.active-link { color: var(--accent-2); }
  .recent-item .item-delete { position: absolute; top: 7px; right: 7px; opacity: 0; }
  .recent-item:hover .item-delete, .recent-item:focus-within .item-delete { opacity: 1; }
  .run-card .item-delete { opacity: 0; }
  .run-card:hover .item-delete, .run-card:focus-within .item-delete { opacity: 1; }
  .icon-danger-btn {
    display: inline-flex; align-items: center; justify-content: center; width: 26px; height: 26px;
    border-radius: 7px; border: 1px solid transparent; background: transparent; color: var(--text-faint);
    cursor: pointer; transition: background 0.12s ease, color 0.12s ease;
  }
  .icon-danger-btn:hover, .icon-danger-btn:focus-visible { background: var(--err-soft); color: var(--err); border-color: var(--err-border); }
  @media (hover: none) {
    .recent-item .item-delete, .run-card .item-delete { opacity: 1; }
  }

  /* ---------------------------------------------------------------
     Research Fabric — signature orchestration visual (hub + radial
     agent burst + linear synthesis spine), driven by real depends_on
  --------------------------------------------------------------- */
  .fabric-svg { display: block; margin: 0 auto; min-width: 620px; }
  .fabric-hub circle { stroke: var(--accent-border); stroke-width: 1.5; }
  .fabric-hub { color: #eef1fb; }
  .fabric-hub-label {
    fill: var(--text-faint); font-size: 8px; font-weight: 650; text-anchor: middle;
    font-family: var(--font); text-transform: uppercase; letter-spacing: 0.06em;
  }
  .fabric-edge { stroke: var(--border-strong); stroke-width: 1.4; fill: none; opacity: 0.55; }
  .fabric-edge.active { stroke: var(--accent-2); stroke-dasharray: 5 4; animation: dashflow 0.9s linear infinite; opacity: 1; }
  .fabric-agent circle { fill: var(--surface-2); stroke: var(--border); stroke-width: 1.5; }
  .fabric-agent.done circle { stroke: var(--ok-border); fill: rgba(52,211,153,0.08); }
  .fabric-agent.current circle { stroke: var(--accent); fill: var(--accent-soft); }
  .fabric-agent.failed circle { stroke: var(--err-border); fill: rgba(251,113,133,0.1); }
  .fabric-agent { color: var(--text-dim); }
  .fabric-agent.done, .fabric-agent.current { color: var(--text); }
  .fabric-agent-name { fill: var(--text); font-size: 10.5px; font-weight: 650; text-anchor: middle; font-family: var(--font); }
  .fabric-agent-meta { fill: var(--text-faint); font-size: 9px; text-anchor: middle; font-family: var(--mono); }
  .orch-node .icon { color: var(--text-faint); }
  .orch-node.done .icon { color: var(--ok); }
  .orch-node.current .icon { color: var(--accent); }
  .orch-node.failed .icon { color: var(--err); }

  /* ---------------------------------------------------------------
     Agent Network page — interactive architecture explorer
  --------------------------------------------------------------- */
  .agent-network-layout { display: grid; grid-template-columns: 1fr 320px; gap: var(--sp-4); align-items: start; }
  .const-node { cursor: pointer; }
  .const-node:focus-visible circle { outline: 2px solid var(--accent); outline-offset: 3px; }
  .const-node.selected circle { stroke-width: 2.5; filter: drop-shadow(0 0 10px rgba(var(--accent-rgb),0.45)); }
  .const-node .icon { color: var(--text-dim); }
  .const-node.completed .icon, .const-node.selected .icon { color: var(--text); }
  .const-node.failed .icon { color: var(--err); }
  .const-node-label { fill: var(--text); font-size: 10px; font-weight: 650; text-anchor: middle; font-family: var(--font); }
  .const-hub .icon { color: #eef1fb; }
  .agent-detail-panel { min-height: 280px; display: flex; flex-direction: column; }
  .agent-detail-empty {
    flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: center;
    text-align: center; gap: 12px; color: var(--text-faint); padding: var(--sp-5);
  }
  .agent-detail-empty .icon { color: var(--text-faint); }
  .agent-detail-head { display: flex; gap: 12px; align-items: flex-start; margin-bottom: var(--sp-4); }
  .agent-detail-icon {
    width: 40px; height: 40px; border-radius: 10px; background: var(--surface-2);
    display: flex; align-items: center; justify-content: center; color: var(--accent-2); flex-shrink: 0;
  }
  .agent-detail-name { font-weight: 700; font-size: 1rem; }
  .agent-detail-role { color: var(--text-dim); font-size: 0.82rem; margin-top: 2px; }
  .agent-detail-stats { display: grid; grid-template-columns: auto 1fr; gap: 9px 14px; font-size: 0.85rem; margin: 0; }
  .agent-detail-stats dt { color: var(--text-faint); }
  .agent-detail-stats dd { margin: 0; color: var(--text); }
  @media (max-width: 860px) { .agent-network-layout { grid-template-columns: 1fr; } }

  /* ---------------------------------------------------------------
     Research Runs — history cards (replaces thin table rows)
  --------------------------------------------------------------- */
  .runs-card-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: var(--sp-4); }
  .runs-card-grid.solo { grid-template-columns: 1fr; max-width: 640px; }
  .run-card {
    background: linear-gradient(180deg, var(--surface-1), var(--surface));
    border: 1px solid var(--border-soft); border-radius: var(--radius-lg); padding: var(--sp-5);
    transition: border-color 0.15s ease, transform 0.15s ease;
    display: flex; flex-direction: column; gap: var(--sp-3);
  }
  .run-card:hover { border-color: var(--border-strong); transform: translateY(-2px); }
  .runs-card-grid.solo .run-card { padding: var(--sp-7); }
  .run-card-top { display: flex; align-items: center; justify-content: space-between; }
  .run-card-q {
    font-size: 0.95rem; font-weight: 650; line-height: 1.4;
    display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden;
  }
  .runs-card-grid.solo .run-card-q { font-size: 1.25rem; -webkit-line-clamp: 3; }
  .run-card-stats { display: flex; flex-wrap: wrap; gap: var(--sp-2); }
  .run-card-cta {
    margin-top: auto; display: inline-flex; align-items: center; gap: 6px; color: var(--accent-2);
    font-size: 0.82rem; font-weight: 650; background: none; border: none; padding: 0; cursor: pointer;
    align-self: flex-start; font-family: inherit;
  }
  .run-card-cta:hover { text-decoration: underline; }

  /* Reusable small stat chip — used in run cards, run header, report */
  .run-stat-chip {
    display: inline-flex; align-items: center; gap: 6px; padding: 5px 11px; border-radius: 999px;
    background: var(--surface-2); border: 1px solid var(--border-soft); font-size: 0.74rem; color: var(--text-dim);
  }
  .run-stat-chip .icon { color: var(--accent-2); }
  .run-stat-row { display: flex; flex-wrap: wrap; gap: var(--sp-2); }
  .run-header-top { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; flex-wrap: wrap; margin-bottom: var(--sp-4); }

  /* ---------------------------------------------------------------
     Empty states — every empty area communicates something
  --------------------------------------------------------------- */
  .empty-state { text-align: center; padding: var(--sp-8) var(--sp-6); }
  .empty-state-icon {
    width: 56px; height: 56px; border-radius: 16px; background: var(--accent-soft); color: var(--accent-2);
    display: flex; align-items: center; justify-content: center; margin: 0 auto var(--sp-4);
  }

  /* ---------------------------------------------------------------
     Report — editorial pull-quote + KPI-icon cards
  --------------------------------------------------------------- */
  .report-callout {
    margin: 0 0 var(--sp-4); padding: var(--sp-4) var(--sp-5); border-radius: var(--radius);
    background: linear-gradient(135deg, var(--accent-soft), transparent);
    border: 1px solid var(--accent-border); border-left: 3px solid var(--accent);
    font-size: 1rem; line-height: 1.6; color: var(--text);
  }
  .report-callout strong { color: var(--accent-2); }
  .kpi-card-icon {
    width: 26px; height: 26px; border-radius: 7px; background: var(--surface-2); color: var(--accent-2);
    display: flex; align-items: center; justify-content: center; margin-bottom: var(--sp-2);
  }
  .step-icon {
    width: 28px; height: 28px; border-radius: 8px; background: var(--accent-soft); color: var(--accent-2);
    display: flex; align-items: center; justify-content: center; margin-bottom: 8px;
  }
  .name-with-icon { display: inline-flex; align-items: center; gap: 7px; }
  .name-with-icon .icon { color: var(--text-dim); }

  /* ---------------------------------------------------------------
     About — architecture stepper + tech stack chips
  --------------------------------------------------------------- */
  .arch-stepper { position: relative; padding-left: 4px; }
  .arch-step { position: relative; display: flex; gap: var(--sp-4); padding: var(--sp-3) 0 var(--sp-3) 0; }
  .arch-step:not(:last-child)::before {
    content: ''; position: absolute; left: 19px; top: 46px; bottom: -4px; width: 1px; background: var(--border-strong);
  }
  .arch-step-icon {
    width: 40px; height: 40px; border-radius: 12px; background: var(--surface-2); border: 1px solid var(--border);
    color: var(--accent-2); display: flex; align-items: center; justify-content: center; flex-shrink: 0; z-index: 1;
  }
  .arch-step-name { font-weight: 700; font-size: 0.92rem; margin-bottom: 2px; }
  .arch-step-desc { color: var(--text-dim); font-size: 0.82rem; line-height: 1.55; max-width: 62ch; }

  .tech-chip-row { display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: var(--sp-3); }
  .tech-chip { padding: var(--sp-3) var(--sp-4); border-radius: var(--radius); border: 1px solid var(--border-soft); background: var(--surface-1); }
  .tech-chip-name { font-weight: 650; font-size: 0.86rem; margin-bottom: 3px; }
  .tech-chip-note { color: var(--text-faint); font-size: 0.76rem; line-height: 1.45; }

  /* ---------------------------------------------------------------
     Page-switch motion — deliberately NOT applied on poll refresh
  --------------------------------------------------------------- */
  .page-enter { animation: pageIn 0.32s ease both; }
  @keyframes pageIn { from { opacity: 0; transform: translateY(8px); } to { opacity: 1; transform: none; } }

  @media (max-width: 640px) {
    .runs-card-grid { grid-template-columns: 1fr; }
    .run-header-top { flex-direction: column; align-items: flex-start; }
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

    .composer-foot { flex-direction: column; align-items: stretch; }
    .composer-foot > div { display: flex; flex-direction: column; }
    .btn-example, .btn-submit { width: 100%; justify-content: center; white-space: nowrap; }
  }
</style>
</head>
<body>
<a href="#main-content" class="visually-hidden">Skip to main content</a>
<div id="api-down" class="api-down-banner" role="alert">Unable to reach the SYNQ API — retrying…</div>
<div class="sidebar-scrim" id="scrim"></div>
<div id="toast-stack" class="toast-stack" aria-live="polite" aria-atomic="false"></div>
<div id="dialog-root"></div>

<div class="shell">
  <aside class="sidebar" id="sidebar" aria-label="Navigation">
    <div class="brand-block">
      <div class="brand-lockup">
        <div class="brand-glyph" role="img" aria-label="SYNQ">
          <svg class="icon" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="4" y="4" width="16" height="16" rx="2"></rect><rect x="9" y="9" width="6" height="6"></rect><line x1="9" y1="1" x2="9" y2="4"></line><line x1="15" y1="1" x2="15" y2="4"></line><line x1="9" y1="20" x2="9" y2="23"></line><line x1="15" y1="20" x2="15" y2="23"></line><line x1="20" y1="9" x2="23" y2="9"></line><line x1="20" y1="14" x2="23" y2="14"></line><line x1="1" y1="9" x2="4" y2="9"></line><line x1="1" y1="14" x2="4" y2="14"></line></svg>
        </div>
        <div>
          <div class="brand-name">SYNQ</div>
          <div class="brand-sub">Autonomous Research</div>
        </div>
      </div>
    </div>

    <div class="sidebar-new-research">
      <button class="btn-cta btn-cta-block" id="sidebar-new-research-btn"><svg class="icon" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" aria-hidden="true"><line x1="12" y1="5" x2="12" y2="19"></line><line x1="5" y1="12" x2="19" y2="12"></line></svg><span>&nbsp;New Research</span></button>
    </div>

    <nav class="primary-nav" aria-label="Sections">
      <button class="nav-item active" data-tab="command"><span class="glyph"><svg class="icon" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"></circle><polygon points="16.2,7.8 14.1,14.1 7.8,16.2 9.9,9.9"></polygon></svg></span> Command Center</button>
      <button class="nav-item" data-tab="runs"><span class="glyph"><svg class="icon" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"></circle><polyline points="12,7 12,12 15.5,14"></polyline></svg></span> Research</button>
      <button class="nav-item" data-tab="agents"><span class="glyph"><svg class="icon" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="18" cy="5" r="2.6"></circle><circle cx="6" cy="12" r="2.6"></circle><circle cx="18" cy="19" r="2.6"></circle><line x1="8.6" y1="13.5" x2="15.4" y2="17.5"></line><line x1="15.4" y1="6.5" x2="8.6" y2="10.5"></line></svg></span> Agents</button>
      <button class="nav-item" data-tab="documents"><span class="glyph"><svg class="icon" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 3H6v18h12V7z"></path><polyline points="14,3 14,7 18,7"></polyline></svg></span> Documents</button>
      <button class="nav-item" data-tab="analytics"><span class="glyph"><svg class="icon" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><line x1="6" y1="20" x2="6" y2="14"></line><line x1="12" y1="20" x2="12" y2="4"></line><line x1="18" y1="20" x2="18" y2="10"></line></svg></span> Analytics</button>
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
      <div class="sys-status-row" id="sidebar-inference-row">
        <span class="dot neutral" id="sidebar-inference-dot"></span>
        <span id="sidebar-inference-text">Checking inference…</span>
      </div>
      <button class="about-link" id="about-btn" data-tab="about">About SYNQ</button>
    </div>
  </aside>

  <div class="main-col">
    <header class="topbar">
      <button class="icon-btn menu-toggle" id="menu-toggle" aria-label="Toggle navigation" aria-expanded="false"><svg class="icon" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><line x1="3" y1="6" x2="21" y2="6"></line><line x1="3" y1="12" x2="21" y2="12"></line><line x1="3" y1="18" x2="21" y2="18"></line></svg></button>
      <span class="topbar-title" id="topbar-title">Command Center</span>
      <div class="topbar-spacer"></div>
      <span class="pill" id="health-pill" aria-live="polite">
        <span class="dot ok" id="health-dot"></span>
        <span id="health-text">Checking backend…</span>
      </span>
      <button class="btn-cta" id="new-research-btn" aria-label="Start new research"><svg class="icon" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" aria-hidden="true"><line x1="12" y1="5" x2="12" y2="19"></line><line x1="5" y1="12" x2="19" y2="12"></line></svg><span class="cta-label">&nbsp;New Research</span></button>
    </header>

    <main class="content" id="main-content" tabindex="-1">
      <div class="page" id="page-command"></div>
      <div class="page" id="page-runs" style="display:none;"></div>
      <div class="page" id="page-agents" style="display:none;"></div>
      <div class="page" id="page-documents" style="display:none;"></div>
      <div class="page" id="page-analytics" style="display:none;"></div>
      <div class="page" id="page-about" style="display:none;"></div>
    </main>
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
      root.innerHTML = '';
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
  list.innerHTML = '';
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
  page.innerHTML = '';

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
    filterRow.innerHTML = '';
    const makeChip = (label, value) => {
      const chip = el('button', { class: 'filter-chip' + (activeFilter === value ? ' active' : ''), type: 'button' }, label);
      chip.addEventListener('click', () => { activeFilter = value; renderFilters(); renderClusters(); });
      return chip;
    };
    filterRow.appendChild(makeChip('All', 'All'));
    sourceTypes.forEach(st => filterRow.appendChild(makeChip(sourceMeta(st).label, st)));
  }

  function renderClusters() {
    clustersRoot.innerHTML = '';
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
  const page = qs('#page-runs'); page.innerHTML = '';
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
  const page = qs('#page-documents'); page.innerHTML = '';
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
  const page = qs('#page-agents'); page.innerHTML = '';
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
  const page = qs('#page-analytics'); page.innerHTML = '';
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
  const page = qs('#page-about'); page.innerHTML = '';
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
</script>
</body>
</html>"""
