"""
Step 7 — Reasoning Engine.

This is the seam the original prototype's README flagged as "the
highest-value swap — template reasoning is the main quality ceiling
right now." It's now a real LLM call: the fused evidence is serialized
and handed to Claude, which is asked to return the same ReasoningOutput
shape as strict JSON. If no ANTHROPIC_API_KEY is configured, get_llm()
returns StubLLM and we fall back to a deterministic template so the
pipeline still runs end-to-end — but reasoning.model_used makes it
obvious which path produced the output, in the trace and the report.

Generalized (SYNQ Phase 2): the template fallback used to look up an
"enterprise_fit" note from a fixed dict keyed to five hardcoded memory-
architecture cluster names, so it degraded to "Unclear from current
evidence" for any other topic. It now derives the assessment column
from the cluster's own evidence (source diversity, confidence spread,
and any explicit strength/limitation language already present in the
retrieved claims) so the deterministic path is topic-agnostic too, not
just the real-LLM path.
"""

from __future__ import annotations

import json
import logging
import re

from app.adapters.llm import LLM
from app.core.fusion import NEGATIVE_MARKERS, POSITIVE_MARKERS
from app.core.models import FusedKnowledge, ReasoningOutput

_SYSTEM_PROMPT = (
    "You are the reasoning stage of a multi-agent research pipeline. You "
    "receive fused, already-retrieved evidence (do not invent new facts). "
    "Compare the evidence clusters, note agreements/contradictions the "
    "caller has already flagged, and produce a recommendation only if "
    "asked. Respond with ONLY valid JSON matching this schema, no prose "
    "outside the JSON:\n"
    '{"comparison_table": [{"topic": str, "evidence_count": str, '
    '"key_point": str, "assessment": str}], "claims": [str], '
    '"recommendation": str, "recommendation_rationale": str}'
)

def _tokens(text: str) -> set[str]:
    return set(re.findall(r"[a-zA-Z\-]+", text.lower()))


def _derive_assessment(evidences: list) -> str:
    """Real, generic derivation of a comparison-row assessment from the
    cluster's own evidence — no hardcoded per-topic lookup table."""
    sources = {e.source for e in evidences}
    strengths = [e.claim for e in evidences if _tokens(e.claim) & POSITIVE_MARKERS]
    limitations = [e.claim for e in evidences if _tokens(e.claim) & NEGATIVE_MARKERS]

    parts = [f"Backed by {len(evidences)} evidence item(s) from {len(sources)} source type(s)."]
    if strengths:
        parts.append(f"Noted strength: {strengths[0][:120]}")
    if limitations:
        parts.append(f"Noted limitation: {limitations[0][:120]}")
    if not strengths and not limitations:
        avg_conf = round(sum(e.confidence for e in evidences) / len(evidences), 2) if evidences else 0.0
        parts.append(f"No explicit strength/limitation language retrieved; average evidence confidence {avg_conf}.")
    return " ".join(parts)


def _template_fallback(fused: FusedKnowledge, requires_recommendation: bool) -> ReasoningOutput:
    """Deterministic synthesis used when no LLM is configured — generic
    across topics, derives everything from the fused evidence itself."""
    table = []
    for cluster, evidences in fused.clusters.items():
        if cluster == "General / Cross-cutting" or not evidences:
            continue
        table.append({
            "topic": cluster,
            "evidence_count": str(len(evidences)),
            "key_point": evidences[0].claim,
            "assessment": _derive_assessment(evidences),
        })

    claims = [f"{row['topic']} is supported by {row['evidence_count']} pieces of evidence." for row in table]

    recommendation = ""
    rationale = "No explicit recommendation requested; comparison only."
    if requires_recommendation and table:
        # #9: without a model this is a heuristic (most evidence, then most
        # independent sources), and it is labelled as one. It is only given
        # when the winning topic's (already relevance-filtered, #7) evidence
        # comes from 2+ independent sources; otherwise it is withheld.
        best = max(
            table,
            key=lambda r: (int(r["evidence_count"]), len({e.source for e in fused.clusters[r["topic"]]})),
        )
        # "computed" evidence is arithmetic on the question's own numbers,
        # not an independent source.
        n_sources = len({e.source for e in fused.clusters[best["topic"]] if e.source != "computed"})
        if n_sources >= 2:
            recommendation = best["topic"]
            rationale = (
                f"{HEURISTIC_RECOMMENDATION_LABEL}: favored because it has the most evidence retrieved "
                f"this run ({best['evidence_count']} items from {n_sources} sources). {best['assessment']}"
            )
        else:
            rationale = (
                "No recommendation: no model was available to judge, and the strongest topic's evidence "
                "comes from a single source, which is too thin for even a heuristic pick."
            )

    return ReasoningOutput(
        comparison_table=table, claims=claims, recommendation=recommendation,
        recommendation_rationale=rationale, model_used="template:deterministic",
    )


HEURISTIC_RECOMMENDATION_LABEL = "Heuristic (most evidence), not a model judgement"


def _sanitize_error(msg: str) -> str:
    # Redact query params like key=... or api_key=... or Authorization headers
    msg = re.sub(r"(key|api_key|token|auth)=([a-zA-Z0-9_\-]+)", r"\1=REDACTED", msg, flags=re.IGNORECASE)
    msg = re.sub(r"(Bearer\s+)[a-zA-Z0-9_\-\.]+", r"\1REDACTED", msg, flags=re.IGNORECASE)
    return msg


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
        table = data.get("comparison_table", [])
        # Normalize legacy/alternate key names an LLM might still emit so
        # report.py's column lookups stay stable regardless of phrasing.
        for row in table:
            if "topic" not in row and "architecture" in row:
                row["topic"] = row.pop("architecture")
            if "assessment" not in row and "enterprise_fit" in row:
                row["assessment"] = row.pop("enterprise_fit")
        return ReasoningOutput(
            comparison_table=table,
            claims=data.get("claims", []),
            recommendation=data.get("recommendation", "") if requires_recommendation else "",
            recommendation_rationale=data.get("recommendation_rationale", ""),
            model_used=llm.name,
        )
    except Exception as e:
        # LLM call failed or returned unparseable output — fall back rather
        # than crash the run, but still label it honestly. The fallback
        # message alone doesn't say *why* the call failed, and this run
        # completes successfully either way (report.reasoning_model_used
        # is the only signal something degraded) — so the real exception
        # is logged here. Without this, diagnosing a live provider failure
        # means reproducing it in code from scratch, since nothing about
        # the actual HTTP/SDK error ever reaches the process's own logs
        # (confirmed the hard way: `docker logs` showed only the generic
        # fallback string, zero diagnostic detail, for a real Gemini 404
        # this exact bare except previously swallowed silently).
        err_type = type(e).__name__
        err_detail = _sanitize_error(str(e))
        provider_err = f"{err_type}: {err_detail}"
        logging.getLogger(__name__).warning(
            "reasoning LLM call failed for %s: %s", llm.name, provider_err,
        )
        fallback = _template_fallback(fused, requires_recommendation)
        fallback.model_used = f"template:deterministic (llm call to {llm.name} failed)"
        fallback.provider_error = provider_err
        return fallback
