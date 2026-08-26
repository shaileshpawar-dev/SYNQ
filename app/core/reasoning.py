"""
Step 7 — Reasoning Engine.

This is the seam the original prototype's README flagged as "the
highest-value swap — template reasoning is the main quality ceiling
right now." It's now a real LLM call: the fused evidence is serialized
and handed to Claude, which is asked to return the same ReasoningOutput
shape as strict JSON. If no ANTHROPIC_API_KEY is configured, get_llm()
returns StubLLM and we fall back to the original deterministic template
so the pipeline still runs end-to-end — but reasoning.model_used makes
it obvious which path produced the output, in the trace and the report.
"""

from __future__ import annotations

import json
import re

from app.adapters.llm import LLM
from app.core.models import FusedKnowledge, ReasoningOutput

_ENTERPRISE_FIT_NOTES = {
    "Retrieval-Augmented (Vector) Memory": "High — scales well, cheap to run, easy to add per-tenant isolation via namespaced indexes.",
    "Reflective / Generative Agent Memory": "Medium — great for personality/consistency, but extra LLM calls add latency+cost per user at scale.",
    "Structured / Knowledge-Graph Memory": "Medium — best for precise multi-hop facts (org charts, entitlements), but extraction pipelines need engineering investment.",
    "Hierarchical / Tiered Memory": "High — bounded prompt size and clean separation of session vs. long-term facts fits enterprise SLAs well.",
    "Parametric / Fine-tuned Memory": "Low for most enterprise chat use cases — slow/expensive per-tenant updates and poor support for deletion/audit requirements.",
    "General / Cross-cutting": "N/A",
}

_SYSTEM_PROMPT = (
    "You are the reasoning stage of a multi-agent research pipeline. You "
    "receive fused, already-retrieved evidence (do not invent new facts). "
    "Compare the evidence clusters, note agreements/contradictions the "
    "caller has already flagged, and produce a recommendation only if "
    "asked. Respond with ONLY valid JSON matching this schema, no prose "
    "outside the JSON:\n"
    '{"comparison_table": [{"architecture": str, "evidence_count": str, '
    '"key_point": str, "enterprise_fit": str}], "claims": [str], '
    '"recommendation": str, "recommendation_rationale": str}'
)


def _template_fallback(fused: FusedKnowledge, requires_recommendation: bool) -> ReasoningOutput:
    """Original deterministic synthesis — used when no LLM is configured."""
    table = []
    for cluster, evidences in fused.clusters.items():
        if cluster == "General / Cross-cutting":
            continue
        table.append({
            "architecture": cluster,
            "evidence_count": str(len(evidences)),
            "key_point": (evidences[0].claim if evidences else ""),
            "enterprise_fit": _ENTERPRISE_FIT_NOTES.get(cluster, "Unclear from current evidence."),
        })

    claims = [f"{row['architecture']} is supported by {row['evidence_count']} pieces of evidence." for row in table]

    recommendation = (
        "Hierarchical / Tiered Memory (vector store for episodic recall + "
        "periodic consolidation into a compact semantic/preference store), "
        "optionally with a thin knowledge-graph layer for hard facts that "
        "need multi-hop precision (e.g. entitlements, org structure)."
    ) if requires_recommendation else ""
    rationale = (
        "Favored for an enterprise chatbot because it satisfies per-tenant "
        "isolation, predictable latency, and per-record deletion "
        "requirements better than parametric fine-tuning, while keeping "
        "the expensive consolidation step off the request path."
    ) if requires_recommendation else "No explicit recommendation requested; comparison only."

    return ReasoningOutput(
        comparison_table=table, claims=claims, recommendation=recommendation,
        recommendation_rationale=rationale, model_used="template:deterministic",
    )


def reason(fused: FusedKnowledge, requires_recommendation: bool, llm: LLM) -> ReasoningOutput:
    if llm.name == "stub:deterministic":
        return _template_fallback(fused, requires_recommendation)

    prompt = (
        f"Topic: {fused.topic}\n"
        f"Recommendation requested: {requires_recommendation}\n\n"
        f"Evidence clusters (JSON):\n{json.dumps(fused.model_dump(), indent=2)}\n"
    )
    try:
        raw = llm.complete(_SYSTEM_PROMPT, prompt, max_tokens=2000)
        match = re.search(r"\{.*\}", raw, re.DOTALL)
        data = json.loads(match.group(0) if match else raw)
        return ReasoningOutput(
            comparison_table=data.get("comparison_table", []),
            claims=data.get("claims", []),
            recommendation=data.get("recommendation", "") if requires_recommendation else "",
            recommendation_rationale=data.get("recommendation_rationale", ""),
            model_used=llm.name,
        )
    except Exception:
        # LLM call failed or returned unparseable output — fall back rather
        # than crash the run, but still label it honestly.
        fallback = _template_fallback(fused, requires_recommendation)
        fallback.model_used = f"template:deterministic (llm call to {llm.name} failed)"
        return fallback
