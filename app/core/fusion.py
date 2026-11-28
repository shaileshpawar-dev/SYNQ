"""
Step 6 — Knowledge Fusion.

Generalized (SYNQ Phase 2): the original version clustered every piece
of evidence into one of five hardcoded "AI agent memory architecture"
buckets by keyword-matching against a fixed dict. That worked well for
the one demo query it was written for, but silently dumped evidence for
any other topic into a single "General / Cross-cutting" bucket with no
real comparison structure.

This version derives clusters from the evidence itself: it extracts
salient keywords per claim, greedily groups evidence around the most
frequent shared keywords (capped at MAX_CLUSTERS so a large evidence
set doesn't fragment into dozens of one-item clusters), and labels each
cluster with the keyword that produced it. This is real, inspectable
clustering — not an LLM guess and not a fixed taxonomy — and it works
for whatever topic the query is actually about.

Contradiction detection is similarly generalized: instead of a single
hardcoded "cheap vs latency" check specific to memory architectures, it
looks for evidence within the same cluster that frames the same topic
positively (efficient/strength/scalable/...) vs. negatively
(expensive/weakness/brittle/...) from independent sources — a real,
if heuristic, generic contradiction signal grounded in the evidence
text itself.
"""

from __future__ import annotations

import re
from collections import Counter

from app.core.models import AgentResult, Evidence, FusedKnowledge

MAX_CLUSTERS = 6
_STOPWORDS = {
    "the", "a", "an", "is", "are", "of", "for", "and", "to", "in", "on", "by", "with",
    "this", "that", "it", "its", "as", "at", "be", "or", "not", "than", "via", "into",
    "over", "per", "can", "was", "were", "from", "which", "such", "these", "those",
    # generic evidence-framing words several source templates open sentences
    # with (e.g. curated-corpus summaries all start "Approach: ...") — real
    # topic keywords, not scaffolding, are what should drive clustering.
    "approach", "note", "notes",
}
# Public (no leading underscore): also imported by reasoning.py and
# api/main.py for the same positive/negative-framing classification —
# release-audit fix for what were previously three independent copies
# of this same set literal (two duplicated here/in reasoning.py, one
# reaching into this module's "private" names from api/main.py). One
# definition now; the other two modules import it.
POSITIVE_MARKERS = {
    "strength", "advantage", "efficient", "scalable", "cheap", "fast", "improves",
    "high", "supports", "robust", "simple", "flexible", "accurate", "precise",
}
NEGATIVE_MARKERS = {
    "weakness", "limitation", "expensive", "slow", "brittle", "risk", "fails",
    "poor", "low", "overhead", "costly", "stale", "irrelevant", "difficult", "complex",
}


def extract_keywords(text: str) -> list[str]:
    words = re.findall(r"[a-zA-Z][a-zA-Z\-]{3,}", text.lower())
    return [w for w in words if w not in _STOPWORDS]


def _cluster_evidence(all_evidence: list[Evidence]) -> dict[str, list[Evidence]]:
    """Greedy real clustering: repeatedly pick the most frequent unclaimed
    keyword across remaining evidence and form a cluster from every
    evidence item that contains it, until MAX_CLUSTERS clusters exist or
    evidence runs out. Leftovers become 'General / Cross-cutting'."""
    remaining = list(all_evidence)
    # Keyword sets, sorted once here: Counter.most_common() breaks ties by
    # insertion order, and feeding it a raw `set` makes that order depend on
    # Python's per-process hash randomization (PYTHONHASHSEED) — the same
    # evidence could then cluster under a different label on every process
    # restart. Confirmed directly: identical input produced "Stored / Graph"
    # under one hash seed and "Stored / Triples" under another. Sorting
    # before Counter.update() makes tie-breaking alphabetical and stable.
    kw_per_evidence = {id(e): sorted(set(extract_keywords(e.claim))) for e in all_evidence}

    clusters: dict[str, list[Evidence]] = {}
    while remaining and len(clusters) < MAX_CLUSTERS:
        counts: Counter[str] = Counter()
        for e in remaining:
            counts.update(kw_per_evidence[id(e)])
        if not counts:
            break
        top_kw, freq = counts.most_common(1)[0]
        if freq < 2:  # no shared theme left worth splitting out as its own cluster
            break
        members = [e for e in remaining if top_kw in kw_per_evidence[id(e)]]

        # Second most frequent keyword *within this cluster's own members*
        # (excluding top_kw) gives a two-word label — still fully derived
        # from the evidence, just more descriptive than one bare keyword.
        co_counts: Counter[str] = Counter()
        for e in members:
            co_counts.update(kw for kw in kw_per_evidence[id(e)] if kw != top_kw)
        label = top_kw.replace("-", " ").title()
        if co_counts and co_counts.most_common(1)[0][1] >= 2:
            second_kw = co_counts.most_common(1)[0][0]
            label = f"{label} / {second_kw.replace('-', ' ').title()}"

        clusters[label] = members
        remaining = [e for e in remaining if e not in members]

    if remaining:
        clusters.setdefault("General / Cross-cutting", []).extend(remaining)

    return clusters


def _contradiction_for_cluster(cluster: str, evs: list[Evidence]) -> str | None:
    positive = [e for e in evs if set(extract_keywords(e.claim)) & POSITIVE_MARKERS]
    negative = [e for e in evs if set(extract_keywords(e.claim)) & NEGATIVE_MARKERS]
    if not (positive and negative):
        return None
    if len({e.source for e in positive} | {e.source for e in negative}) < 2:
        return None  # same single source framing both ways isn't an independent contradiction
    pos_snippet = positive[0].claim[:100]
    neg_snippet = negative[0].claim[:100]
    return (
        f"{cluster}: independent sources frame this differently — one describes it "
        f"favorably (\"{pos_snippet}...\") while another flags a limitation "
        f"(\"{neg_snippet}...\") — reconcile by checking whether these apply to the "
        "same context, scale, or evaluation criteria."
    )


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def dedupe_evidence(evidence: list[Evidence]) -> list[Evidence]:
    """Keeps the first item for each normalized (claim, source) pair (#22),
    so the same finding retrieved twice — by two agents, or on a retry —
    counts once in clustering, corroboration and the evidence count."""
    seen: set[tuple[str, str]] = set()
    unique = []
    for ev in evidence:
        key = (_normalize(ev.claim), _normalize(ev.source))
        if key in seen:
            continue
        seen.add(key)
        unique.append(ev)
    return unique


def drop_graph_duplicates(evidence: list[Evidence]) -> list[Evidence]:
    """#24: GraphRAG now quotes a linked document's own first sentence. When
    the research/knowledge agents already returned that same document, the
    graph hit is the same finding, not independent corroboration."""
    direct_claims = {_normalize(ev.claim) for ev in evidence if ev.source != "graph_traversal"}
    return [ev for ev in evidence
            if not (ev.source == "graph_traversal" and _normalize(ev.claim) in direct_claims)]


def fuse(topic: str, agent_results: list[AgentResult]) -> FusedKnowledge:
    all_evidence: list[Evidence] = drop_graph_duplicates(dedupe_evidence([
        ev for res in agent_results if res.success for ev in res.evidence
    ]))
    # Stable per-run evidence_id, assigned once here (the single place all
    # evidence for a run passes through) so context selection and citation
    # tracking downstream can reference a specific item reliably instead of
    # only free-text claim matching.
    for i, ev in enumerate(all_evidence):
        ev.evidence_id = f"EV{i + 1:03d}"

    clusters = _cluster_evidence(all_evidence)

    agreements = []
    for cluster, evs in clusters.items():
        sources = {e.source for e in evs}
        if len(sources) > 1:
            agreements.append(
                f"{cluster}: corroborated by {len(sources)} independent sources "
                f"({', '.join(sorted(sources))})."
            )

    contradictions = [
        note for cluster, evs in clusters.items()
        if (note := _contradiction_for_cluster(cluster, evs))
    ]

    return FusedKnowledge(
        topic=topic,
        clusters=clusters,
        agreements=agreements,
        contradictions=contradictions,
    )
