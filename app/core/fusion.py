"""Step 6 — Knowledge Fusion. Ported from the original prototype."""

from __future__ import annotations

from collections import defaultdict

from app.core.models import AgentResult, Evidence, FusedKnowledge

_ARCHITECTURE_KEYWORDS = {
    "Retrieval-Augmented (Vector) Memory": ["vector", "rag", "embedding", "faiss", "pinecone", "pgvector"],
    "Reflective / Generative Agent Memory": ["reflection", "reflect", "generative agents", "importance"],
    "Structured / Knowledge-Graph Memory": ["graph", "triple", "subject-predicate"],
    "Hierarchical / Tiered Memory": ["tier", "hierarchical", "working memory", "consolidat"],
    "Parametric / Fine-tuned Memory": ["fine-tun", "parametric", "lora", "weights"],
}


def _cluster_for(text: str) -> str:
    low = text.lower()
    for cluster, kws in _ARCHITECTURE_KEYWORDS.items():
        if any(kw in low for kw in kws):
            return cluster
    return "General / Cross-cutting"


def fuse(topic: str, agent_results: list[AgentResult]) -> FusedKnowledge:
    clusters: dict[str, list[Evidence]] = defaultdict(list)
    all_evidence: list[Evidence] = []

    for res in agent_results:
        if not res.success:
            continue
        for ev in res.evidence:
            clusters[_cluster_for(ev.claim)].append(ev)
            all_evidence.append(ev)

    agreements = []
    for cluster, evs in clusters.items():
        sources = {e.source for e in evs}
        if len(sources) > 1:
            agreements.append(
                f"{cluster}: corroborated by {len(sources)} independent sources "
                f"({', '.join(sorted(sources))})."
            )

    contradictions = []
    cheap_claims = [e for e in all_evidence if "cheap" in e.claim.lower() or "no retrieval latency" in e.claim.lower()]
    latency_claims = [e for e in all_evidence if "latency" in e.claim.lower() and e.source == "computed"]
    if cheap_claims and latency_claims:
        contradictions.append(
            "Some sources describe certain approaches as low-overhead while the "
            "computed latency figures show non-trivial added time for reflection "
            "passes — reconcile by distinguishing 'inference-time cost' from "
            "'update/consolidation-time cost'."
        )

    return FusedKnowledge(
        topic=topic,
        clusters=dict(clusters),
        agreements=agreements,
        contradictions=contradictions,
    )
