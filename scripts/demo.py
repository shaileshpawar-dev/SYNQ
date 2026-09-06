"""
SYNQ local demo — runs the real pipeline end to end with no AWS, no
Bedrock, no Anthropic/Gemini API key, and no network dependency on any
paid service. Every stage below is the actual production code path
(app/core/graph.py:run_pipeline), not a mocked or scripted walkthrough.

This intentionally clears any LLM API key from the environment before
running, so the reasoning stage is GUARANTEED to use the labeled
deterministic template rather than a real LLM — see "WHICH INFERENCE
PATH RAN" in the output. Nothing here is presented as real Claude/
Gemini/Bedrock output; the whole point of this script is to demonstrate
that the pipeline works honestly and end-to-end even when no LLM is
configured, which is the actual state of a fresh clone before anyone
adds an API key.

Run it:

    python scripts/demo.py
    python scripts/demo.py "Compare event sourcing and CRUD for an order management system"

Data is written to this repo's real ./data/ directory (SQLite files +
FAISS index) via the same adapters a running server would use — inspect
data/traces.db, data/memory.db, data/vector_store.pkl afterward if
you want to see what persisted.
"""

from __future__ import annotations

import json
import os
import sys

# Force the deterministic fallback path regardless of what's in the
# calling shell's environment or a stray .env someone sourced — this
# demo's entire point is showing the pipeline works honestly with zero
# LLM configured, so it must not silently succeed for the wrong reason.
for _key in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "AWS_ACCESS_KEY_ID",
             "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "LLM_BACKEND"):
    os.environ.pop(_key, None)

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.graph import run_pipeline  # noqa: E402

DEFAULT_QUERY = "Compare vector databases, knowledge graphs, and relational databases for enterprise RAG, and recommend one."


def _rule(title: str = "") -> None:
    print("\n" + "=" * 78)
    if title:
        print(title)
        print("=" * 78)


def main() -> None:
    query = " ".join(sys.argv[1:]) or DEFAULT_QUERY

    _rule("SYNQ LOCAL DEMO  -  real pipeline, no AWS/Bedrock/API key required")
    print(f"Query: {query}")

    state = run_pipeline(query, user_id="demo")

    _rule("1. RUN IDENTIFICATION")
    print(f"run_id:      {state.run_id}")
    print(f"started_at:  {state.started_at}")
    print(f"finished_at: {state.finished_at}")

    _rule("2. PLANNING")
    if state.plan:
        print(f"Goal: {state.plan.goal}")
        for t in state.plan.subtasks:
            deps = f" (depends on {', '.join(t.depends_on)})" if t.depends_on else ""
            print(f"  - [{t.id}] {t.assigned_agent}: {t.description[:90]}{deps}")

    _rule("3. AGENT EXECUTION")
    for r in state.agent_results:
        status = "OK" if r.success else f"FAILED: {r.error}"
        print(f"  - {r.agent_name:<16} {status:<10} {len(r.evidence)} evidence item(s), {r.latency_ms}ms")

    _rule("4. EVIDENCE & FUSION")
    if state.fused_knowledge:
        total_evidence = sum(len(v) for v in state.fused_knowledge.clusters.values())
        print(f"Total evidence items: {total_evidence}")
        print("Clusters formed (content-derived, not a fixed taxonomy):")
        for cluster, evs in state.fused_knowledge.clusters.items():
            print(f"  - {cluster}: {len(evs)} item(s)")
        if state.fused_knowledge.agreements:
            print("Cross-source agreement:")
            for a in state.fused_knowledge.agreements:
                print(f"  - {a}")
        if state.fused_knowledge.contradictions:
            print("Contradictions flagged:")
            for c in state.fused_knowledge.contradictions:
                print(f"  - {c}")

    _rule("5. VERIFICATION")
    if state.verification:
        print(f"All claims supported by evidence: {state.verification.all_claims_supported}")
        print(f"Verification retry loops: {state.verification_loops}")
        print(state.verification.notes)

    _rule("6. REASONING  -  WHICH INFERENCE PATH RAN")
    model_used = state.reasoning.model_used if state.reasoning else "unknown"
    is_fallback = model_used.startswith("template:deterministic")
    if is_fallback:
        print("*** DEVELOPMENT / FALLBACK INFERENCE  -  NOT a real LLM call. ***")
        print(f"    reasoning_model_used = {model_used!r}")
        print("    (No ANTHROPIC_API_KEY / GEMINI_API_KEY / Bedrock credentials were")
        print("     available to this process  -  this is the honest, labeled fallback")
        print("     path, not a disguised or simulated Claude/Gemini response.)")
    else:
        print(f"*** REAL LLM INFERENCE  -  reasoning_model_used = {model_used!r} ***")
    print(f"Reasoning strategy: {state.reasoning_strategy}")
    if state.reasoning and state.reasoning.recommendation:
        print(f"Recommendation: {state.reasoning.recommendation}")

    _rule("7. REFLECTION")
    if state.reflection:
        print(f"Final confidence: {state.reflection.final_confidence}")
        for i in state.reflection.improvements_made:
            print(f"  + {i}")
        for g in state.reflection.remaining_gaps:
            print(f"  - gap: {g}")

    _rule("8. FINAL REPORT (markdown, first 800 chars)")
    print(state.final_report_markdown[:800] + ("..." if len(state.final_report_markdown) > 800 else ""))

    _rule("9. METRICS (app/core/evaluation.py  -  real, run-derived, never synthetic)")
    if state.eval_scores:
        print(json.dumps(state.eval_scores.model_dump(), indent=2))

    _rule("10. OBSERVABILITY / TRACE")
    print(f"Per-node timings (ms): {state.node_timings_ms}")
    print(f"Tool calls made: {len(state.tool_calls)}")
    print(f"LLM calls made: {len(state.llm_calls)} (0 is correct/expected on the fallback path)")
    print(f"Semantic memories consolidated this run: {state.semantic_memories_consolidated}")
    print(f"Full trace persisted to data/traces.db under run_id={state.run_id}")

    _rule("DONE")
    print("Run this again with a different query as an argument, or start the API server")
    print("(uvicorn app.api.main:app --reload) and fetch this same data via")
    print(f"GET /research/{state.run_id}, /trace, /metrics, or the /dashboard UI.")


if __name__ == "__main__":
    main()
