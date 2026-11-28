"""
Evidence relevance filtering — review item #7.

Every evidence item is scored against the query before fusion, and items
below RELEVANCE_MIN_SCORE are dropped. Without this, the built-in
agent-memory seed corpus answered every question (a sourdough-baking
question was recommended "Memory / Long Term").

  - Lexical score in [0, 1]: the mean of
      * TF-IDF cosine similarity between the query and the evidence text
        (claim + source detail), fitted on just this query's items, and
      * keyword coverage: the share of the query's content terms that
        appear in the evidence text (prefix match, so "databases" ~
        "database").
  - When a real LLM is active, one batched LLM check then runs over the
    items that passed (JSON verdict + reason per evidence id). On any LLM
    error the lexical result is kept and the error is recorded.

Nothing here falls back to unrelated items: if nothing passes, the run has
no evidence and the report says so.
"""

from __future__ import annotations

import json
import logging
import os
import re

from sklearn.feature_extraction.text import TfidfVectorizer

from app.core.models import AgentResult, Evidence

logger = logging.getLogger(__name__)

# Chosen from a probe of the seed corpus (recorded in the Phase 2 report)
# and pinned by tests/test_relevance.py: every seed item scored 0.0 for
# the sourdough and Kubernetes-vs-Nomad questions; for "How should an AI
# agent manage long-term memory?" the clearly on-topic items scored
# 0.26-0.48 and loosely related ones 0.13-0.14.
DEFAULT_MIN_SCORE = 0.15

_QUERY_STOPWORDS = {
    "the", "a", "an", "is", "are", "of", "for", "and", "to", "in", "on", "by", "with",
    "this", "that", "it", "its", "as", "at", "be", "or", "not", "than", "from", "vs",
    "versus", "what", "which", "who", "how", "why", "when", "where", "should", "would",
    "could", "can", "do", "does", "did", "best", "way", "ways", "use", "using", "used",
    "compare", "comparison", "between", "recommend", "recommendation", "choose", "pick",
    "give", "me", "my", "our", "we", "you", "your", "i", "about", "explain", "tell",
    "good", "better", "make", "get", "into", "most", "more", "some", "any", "there",
}
_PREFIX = 5  # characters compared for coverage matching ("databases" ~ "database")


def min_score() -> float:
    raw = (os.environ.get("RELEVANCE_MIN_SCORE") or "").strip()
    try:
        value = float(raw) if raw else DEFAULT_MIN_SCORE
        return value if 0.0 <= value <= 1.0 else DEFAULT_MIN_SCORE
    except ValueError:
        return DEFAULT_MIN_SCORE


def content_terms(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9][a-z0-9\-]+", (text or "").lower())
    return [w for w in words if w not in _QUERY_STOPWORDS and len(w) > 2]


def _evidence_text(ev: Evidence) -> str:
    return f"{ev.claim} {ev.source_detail or ''}"


def _coverage(q_terms: list[str], text: str) -> float:
    if not q_terms:
        return 0.0
    stems = {w[:_PREFIX] for w in content_terms(text)}
    hits = sum(1 for t in set(q_terms) if t[:_PREFIX] in stems)
    return hits / len(set(q_terms))


def score_many(query: str, evidence: list[Evidence]) -> list[float]:
    if not evidence:
        return []
    q_terms = content_terms(query)
    if not q_terms:
        return [0.0] * len(evidence)
    texts = [_evidence_text(e) for e in evidence]
    try:
        vec = TfidfVectorizer(stop_words=sorted(_QUERY_STOPWORDS), sublinear_tf=True)
        matrix = vec.fit_transform([query] + texts)
        cosines = (matrix[1:] @ matrix[0].T).toarray().ravel().tolist()
    except ValueError:  # empty vocabulary
        cosines = [0.0] * len(texts)
    return [round(min(1.0, max(0.0, 0.5 * c + 0.5 * _coverage(q_terms, t))), 4)
            for c, t in zip(cosines, texts)]


def score(query: str, evidence: Evidence) -> float:
    return score_many(query, [evidence])[0]


def _llm_check(query: str, items: list[tuple[str, Evidence]], llm) -> dict[str, bool]:
    system = ("You judge whether retrieved evidence is relevant to a research question. "
              "Reply with JSON only.")
    lines = "\n".join(f"{eid}: {ev.claim[:400]}" for eid, ev in items)
    prompt = (
        f"Question: {query}\n\nEvidence:\n{lines}\n\n"
        'Return {"<id>": {"relevant": true|false, "reason": "<short>"}} for every id.'
    )
    raw = llm.complete(system, prompt, max_tokens=800)
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    data = json.loads(match.group(0)) if match else {}
    verdicts = {}
    for eid, _ in items:
        entry = data.get(eid)
        if not isinstance(entry, dict) or "relevant" not in entry:
            raise ValueError(f"LLM relevance verdict missing for {eid}")
        verdicts[eid] = bool(entry["relevant"])
    return verdicts


def filter_agent_results(query: str, agent_results: list[AgentResult], llm=None) -> tuple[list[AgentResult], dict]:
    """Returns agent results with irrelevant evidence removed, plus stats:
    {"relevance_method", "min_score", "considered", "kept", "dropped",
     "dropped_lexical", "dropped_llm", "llm_error"}."""
    threshold = min_score()
    flat = [(ri, ei, ev) for ri, r in enumerate(agent_results) if r.success for ei, ev in enumerate(r.evidence)]
    scores = score_many(query, [ev for _, _, ev in flat])
    keep = {(ri, ei) for (ri, ei, _), s in zip(flat, scores) if s >= threshold}
    dropped_lexical = len(flat) - len(keep)

    method, llm_error, dropped_llm = "lexical", None, 0
    if llm is not None and getattr(llm, "name", "") != "stub:deterministic" and keep:
        items = [(f"R{ri}E{ei}", ev) for ri, ei, ev in flat if (ri, ei) in keep]
        try:
            verdicts = _llm_check(query, items, llm)
            method = "llm+lexical"
            for (ri, ei, _), (eid, _) in zip([f for f in flat if (f[0], f[1]) in keep], items):
                if not verdicts.get(eid, True):
                    keep.discard((ri, ei))
                    dropped_llm += 1
        except Exception as e:  # keep the lexical result, and say so
            llm_error = f"{type(e).__name__}: {str(e)[:200]}"
            logger.warning("LLM relevance check failed; keeping lexical result: %s", llm_error)

    filtered = []
    for ri, r in enumerate(agent_results):
        kept_ev = [ev for ei, ev in enumerate(r.evidence) if (ri, ei) in keep] if r.success else r.evidence
        filtered.append(r.model_copy(update={"evidence": kept_ev}))

    stats = {
        "relevance_method": method,
        "min_score": threshold,
        "considered": len(flat),
        "kept": len(keep),
        "dropped": len(flat) - len(keep),
        "dropped_lexical": dropped_lexical,
        "dropped_llm": dropped_llm,
        "llm_error": llm_error,
    }
    return filtered, stats
