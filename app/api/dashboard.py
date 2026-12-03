"""
SYNQ — premium research command center.

The page itself lives in app/static/ (index.html, app.css, app.js) and is
served by FastAPI StaticFiles (review item #20, Phase 4): /dashboard
returns index.html, which loads /static/app.css and /static/app.js. No
external CSS/JS dependencies and no build step, so the app still runs
fully offline. The page pulls exclusively from the already-real API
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

from pathlib import Path

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
INDEX_HTML = STATIC_DIR / "index.html"

# The three files concatenated, for the many source-level tests that check
# what the page does (escaping, X-API-Key handling, labels). Not served:
# /dashboard serves INDEX_HTML and /static/ serves the rest.
DASHBOARD_HTML = "\n".join(
    (STATIC_DIR / name).read_text(encoding="utf-8") for name in ("index.html", "app.css", "app.js")
)
