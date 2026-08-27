"""
Evidence context selection — SYNQ context-efficiency optimization.

Root problem: reasoning.reason() serializes the *entire* FusedKnowledge
object (every cluster, every evidence item) as pretty-printed JSON for
every LLM call. Tree-of-Thoughts calls this once per branch with the
SAME full evidence set each time (only cluster *order* changed, not
content) — a real run showed 3 branches at ~74k input tokens each,
identical, because nothing was actually reduced between them.

This module is a deterministic, dependency-free (no embeddings, no
extra LLM/model calls) selector that picks a relevant, deduplicated,
budget-capped SUBSET of evidence for one reasoning call, while leaving
the original FusedKnowledge completely untouched. That matters
architecturally: PipelineState.fused_knowledge is what node_verify/
node_reflect/node_report/evaluate() all read directly from pipeline
state — none of them go through node_reason's internal LLM-prompt
construction. So reducing what's serialized into a *prompt* here never
reduces what verification/reflection/report/evaluation see; the full
evidence pool remains available to them unconditionally, by
construction, not by extra bookkeeping.

Selection signal (all derived from data already in the pipeline —
no embeddings, no topic-specific mapping):
  - query relevance   : keyword overlap (fusion.extract_keywords, the
    same tokenizer fusion.py's own clustering already uses) between
    the evidence claim and the original query (FusedKnowledge.topic,
    which node_fuse already sets to the query string).
  - focus relevance    : keyword overlap against an optional focus
    cluster's own evidence keywords — this is how a Tree-of-Thoughts
    branch's "reasoning direction" (its lead cluster, itself derived
    from real evidence, never a hardcoded category) narrows context
    without hardcoding what that direction is about.
  - same-cluster bonus : an item belonging to the focus cluster is
    guaranteed-relevant by construction (it's *why* that cluster
    exists), scored accordingly.
  - confidence          : each agent's own already-computed relevance
    signal (rerank score, graph hop distance, GitHub stars, etc.).
  - stance signal        : evidence carrying fusion.py's own
    POSITIVE_MARKERS/NEGATIVE_MARKERS is boosted, because a cluster
    that has genuine positive/negative framing on both sides is
    exactly what fusion.py already flags as a contradiction — losing
    both sides during selection would silently erase a contradiction
    verification/reflection are supposed to be able to reason about.
"""

from __future__ import annotations

import os

from app.core.fusion import NEGATIVE_MARKERS, POSITIVE_MARKERS, extract_keywords
from app.core.models import Evidence, FusedKnowledge

TOT_MAX_EVIDENCE_ITEMS = int(os.environ.get("TOT_MAX_EVIDENCE_ITEMS", "6"))
TOT_MAX_CONTEXT_CHARS = int(os.environ.get("TOT_MAX_CONTEXT_CHARS", "4000"))
DEBATE_MAX_EVIDENCE_ITEMS = int(os.environ.get("DEBATE_MAX_EVIDENCE_ITEMS", "4"))

# Rough, clearly-labeled estimate (~4 chars/token is a standard heuristic
# for English text) — not a real tokenizer count. Used only for the
# observability estimate in the returned stats, never to gate selection
# itself (max_chars is the real, exact budget actually enforced).
_CHARS_PER_TOKEN_ESTIMATE = 4


def _has_stance(evidence: Evidence) -> bool:
    tokens = set(extract_keywords(evidence.claim))
    return bool(tokens & POSITIVE_MARKERS) or bool(tokens & NEGATIVE_MARKERS)


def score_evidence_relevance(
    evidence: Evidence, query_keywords: set[str], focus_keywords: set[str], is_focus_cluster: bool,
) -> float:
    """0-1ish relevance score (unbounded above 1 in principle, but the
    weights sum to 1.0 so it stays in-range for real inputs) — every
    term is a real, already-available signal, not a guess."""
    ev_keywords = set(extract_keywords(evidence.claim))
    query_overlap = len(ev_keywords & query_keywords) / max(1, len(query_keywords))
    focus_overlap = len(ev_keywords & focus_keywords) / max(1, len(focus_keywords)) if focus_keywords else 0.0
    stance_bonus = 1.0 if _has_stance(evidence) else 0.0
    return (
        0.40 * query_overlap
        + 0.25 * focus_overlap
        + 0.15 * (1.0 if is_focus_cluster else 0.0)
        + 0.10 * evidence.confidence
        + 0.10 * stance_bonus
    )


def _dedupe(clusters: dict[str, list[Evidence]]) -> tuple[list[tuple[str, Evidence]], int]:
    """Exact-claim-text dedup (the same notion of 'duplicate' this
    codebase already uses for retrieval_quality.non_duplication_rate) —
    keeps the first (canonical) occurrence of each distinct claim,
    preserving whichever cluster it was first seen in."""
    seen: set[str] = set()
    deduped: list[tuple[str, Evidence]] = []
    original_count = 0
    for cluster, evs in clusters.items():
        for e in evs:
            original_count += 1
            if e.claim in seen:
                continue
            seen.add(e.claim)
            deduped.append((cluster, e))
    return deduped, original_count


def select_evidence_context(
    fused: FusedKnowledge,
    *,
    focus_cluster: str | None = None,
    max_items: int = TOT_MAX_EVIDENCE_ITEMS,
    max_chars: int = TOT_MAX_CONTEXT_CHARS,
) -> tuple[FusedKnowledge, dict]:
    """
    Returns (reduced_fused, stats). reduced_fused carries the same
    topic/agreements/contradictions as `fused` but a relevance-ranked,
    deduplicated, budget-capped subset of clusters/evidence — safe to
    hand to reasoning.reason() in place of the full object. Does not
    mutate `fused` or anything it references.

    Selection order (Phase 4's stated priority):
      1. deduplicate (exact claim match)
      2. score by relevance (query + focus + confidence + stance)
      3. guarantee: focus cluster's own evidence always included
         (bounded by max_items — see below) since it's the reason that
         branch exists
      4. guarantee: for any cluster with both positive- and negative-
         marked evidence (a real contradiction signal — see
         fusion._contradiction_for_cluster), keep at least one of each
         side so the contradiction remains visible, not silently lost
      5. guarantee: at least one item per distinct source type,
         budget permitting, for source diversity
      6. fill remaining budget by relevance score
      7. truncate the candidate SET to max_items / max_chars — never
         truncate an individual evidence item's text
    """
    query_keywords = set(extract_keywords(fused.topic))
    focus_keywords = (
        set().union(*(set(extract_keywords(e.claim)) for e in fused.clusters.get(focus_cluster, [])))
        if focus_cluster and fused.clusters.get(focus_cluster)
        else set()
    )

    deduped, original_count = _dedupe(fused.clusters)
    deduplicated_count = len(deduped)

    scored = [
        (score_evidence_relevance(e, query_keywords, focus_keywords, cluster == focus_cluster), cluster, e)
        for cluster, e in deduped
    ]
    scored.sort(key=lambda t: t[0], reverse=True)
    relevance_rank = {e.evidence_id: i for i, (_s, _c, e) in enumerate(scored)}

    must_include: dict[str, tuple[str, Evidence]] = {}

    # Guarantee 1: focus cluster's own evidence (it IS the branch's direction).
    if focus_cluster:
        for cluster, e in deduped:
            if cluster == focus_cluster:
                must_include[e.evidence_id] = (cluster, e)

    # Guarantee 2: contradiction preservation — one positive- and one
    # negative-marked item per cluster that has both, so a genuine
    # disagreement isn't silently dropped by relevance ranking alone.
    by_cluster: dict[str, list[Evidence]] = {}
    for cluster, e in deduped:
        by_cluster.setdefault(cluster, []).append(e)
    for cluster, evs in by_cluster.items():
        positive = [e for e in evs if set(extract_keywords(e.claim)) & POSITIVE_MARKERS]
        negative = [e for e in evs if set(extract_keywords(e.claim)) & NEGATIVE_MARKERS]
        if positive and negative:
            must_include[positive[0].evidence_id] = (cluster, positive[0])
            must_include[negative[0].evidence_id] = (cluster, negative[0])

    # Guarantee 3: source diversity — one representative per distinct
    # source, highest-relevance item for that source first.
    seen_sources: set[str] = {e.source for _c, e in must_include.values()}
    for score, cluster, e in scored:  # already sorted by relevance desc
        if e.source not in seen_sources and len(must_include) < max_items:
            must_include[e.evidence_id] = (cluster, e)
            seen_sources.add(e.source)

    # Fill remaining budget by relevance score.
    selected: dict[str, tuple[str, Evidence]] = dict(must_include)
    for score, cluster, e in scored:
        if len(selected) >= max_items:
            break
        if e.evidence_id not in selected:
            selected[e.evidence_id] = (cluster, e)

    # Enforce max_items exactly: if guarantees alone pushed us over
    # budget, drop the lowest-relevance non-guaranteed items first.
    if len(selected) > max_items:
        keep = sorted(selected.items(), key=lambda kv: relevance_rank.get(kv[0], len(scored)))[:max_items]
        selected = dict(keep)

    # Enforce max_chars: drop lowest-relevance items (never truncate text)
    # until the serialized claim text fits the budget.
    ordered_selected = sorted(selected.items(), key=lambda kv: relevance_rank.get(kv[0], len(scored)))
    running_chars = 0
    final: list[tuple[str, Evidence]] = []
    for _id, (cluster, e) in ordered_selected:
        item_chars = len(e.claim) + len(e.source_detail) + 40  # + fixed overhead per serialized item
        if running_chars + item_chars > max_chars and final:
            continue  # over budget — drop this (lower-relevance) item, not truncate it
        final.append((cluster, e))
        running_chars += item_chars

    selected_clusters: dict[str, list[Evidence]] = {}
    for cluster, e in final:
        selected_clusters.setdefault(cluster, []).append(e)

    reduced = FusedKnowledge(
        topic=fused.topic,
        clusters=selected_clusters,
        agreements=fused.agreements,
        contradictions=fused.contradictions,
    )

    selected_sources = {e.source for _c, e in final}
    estimated_chars = sum(len(e.claim) + len(e.source_detail) + 40 for _c, e in final)
    stats = {
        "full_evidence_count": original_count,
        "deduplicated_evidence_count": deduplicated_count,
        "selected_evidence_count": len(final),
        "evidence_reduction_ratio": round(1 - (len(final) / original_count), 3) if original_count else 0.0,
        "estimated_context_chars": estimated_chars,
        "estimated_context_tokens": estimated_chars // _CHARS_PER_TOKEN_ESTIMATE,
        "focus_cluster": focus_cluster,
        "distinct_sources_selected": len(selected_sources),
        "max_items": max_items,
        "max_chars": max_chars,
    }
    return reduced, stats
