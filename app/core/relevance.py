"""
Evidence relevance filtering — review item #7.

Every evidence item is scored against the query before fusion, and items
below RELEVANCE_MIN_SCORE are dropped. Without this, the built-in
agent-memory seed corpus answered every question (a sourdough-baking
question was recommended "Memory / Long Term").

  - Term gate (phase 2b). Query terms are split into *generic* words
    (GENERIC_TERMS: latency, cost, store, team, ...) and *specific* ones
    (everything else: product names, technical nouns). When the question
    has any specific term, an item must match at least one of them;
    generic matches never stand in for it. When the question is made only
    of generic words, one match is enough (live sources only: see the
    anchor rule below). Short technical terms on the SHORT_TERMS allowlist
    (go, c#, c++, ai, ml, ...) are content terms despite their length (N25).
  - Domain anchor (phase 3): items from the built-in corpus are eligible
    only when the question names an AI system (DOMAIN_ANCHORS: agent, llm,
    ai, chatbot, rag, ...), so "episodic memory in humans" gets nothing.
  - Recall (phase 3): a small SYNONYMS map counts "remember" as covering
    "memory" and so on, for coverage only. With a real LLM, up to
    MAX_RESCUE_CANDIDATES of the best-scoring dropped items join the
    batched LLM check, and any it judges relevant are kept ("rescued").
  - Lexical score in [0, 1] for items that pass the gate (0 otherwise):
    the mean of
      * TF-IDF cosine similarity between the query and the evidence text
        (claim + source detail), fitted on just this query's items, and
      * weighted coverage: the share of the query's terms found in the
        text, where a generic term counts GENERIC_WEIGHT of a specific one.
  - Corpus coverage (phase 2b): items from SEED_SOURCES are eligible only
    when the built-in corpus covers more than half of the question's
    specific terms. "How much memory does Postgres need?" matches
    "memory", but the corpus says nothing about Postgres, so a single
    shared word isn't evidence that the question is about agent memory.

    Terms are compared as light stems (plurals, -ing/-ed), with hyphenated
    words split. GraphRAG's "(graph path via '<word>' ...)" provenance is
    ignored because it only quotes the question back.

    Known limit: this is word matching. A question whose only specific
    words are ones the corpus also uses ("memory") still matches; only the
    LLM check below can tell those meanings apart.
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
from functools import lru_cache

from sklearn.feature_extraction.text import TfidfVectorizer

from app.core.models import AgentResult, Evidence
from app.core.seed_corpus import SEED_DOCS

logger = logging.getLogger(__name__)

# Re-derived in phase 2b from the questions in
# tests/test_relevance_paraphrases.py. The term gate alone scores every
# off-topic item 0.0, so this only trades on-topic recall: at 0.15 each
# agent-memory question keeps at least 8 seed items, at 0.20 as few as 4.
DEFAULT_MIN_SCORE = 0.15
GENERIC_WEIGHT = 0.25

# Sources whose content is the built-in agent-memory corpus. GraphRAG
# traverses that same corpus, so its evidence is seed evidence too.
SEED_SOURCES = {"curated_paper_corpus", "internal_doc", "benchmark", "graph_traversal"}
_GRAPH_PATH = re.compile(r"\s*\(graph path via .*\)\s*$")

_QUERY_STOPWORDS = {
    "the", "a", "an", "is", "are", "of", "for", "and", "to", "in", "on", "by", "with",
    "this", "that", "it", "its", "as", "at", "be", "or", "not", "than", "from", "vs",
    "versus", "what", "which", "who", "how", "why", "when", "where", "should", "would",
    "could", "can", "do", "does", "did", "best", "way", "ways", "use", "using", "used",
    "compare", "comparison", "between", "recommend", "recommendation", "choose", "pick",
    "give", "me", "my", "our", "we", "you", "your", "i", "about", "explain", "tell",
    "good", "better", "make", "get", "into", "most", "more", "some", "any", "there",
    # filler (phase 2b)
    "one", "two", "three", "four", "five", "first", "second", "thing", "things", "option",
    "options", "like", "need", "needs", "want", "wants", "really", "very", "just", "also",
    "much", "many", "few", "such", "each", "other", "another", "these", "those", "them",
    "they", "their", "has", "have", "had", "was", "were", "been", "will", "may", "might",
    "must", "please", "help", "know", "think", "now", "then", "over", "out", "only", "own",
    "compared", "comparing", "without", "within", "while", "pros", "cons", "rather", "instead",
}

# Common words that say little about a question's topic. Matched on stems.
GENERIC_TERMS = {
    "latency", "performance", "performant", "speed", "fast", "faster", "fastest", "slow", "slower",
    "cost", "cheap", "cheaper", "cheapest", "expensive", "price", "system", "data", "database", "db",
    "store", "storage", "query", "read", "write", "run", "operate", "work", "build", "add", "update",
    "time", "long", "short", "term", "small", "large", "big", "simple", "simpler", "easy", "hard",
    "high", "low", "new", "old", "recent", "current", "typical", "typically", "common", "popular",
    "team", "company", "startup", "business", "product", "project", "user", "people", "home",
    "approach", "method", "technique", "strategy", "type", "kind", "example", "case", "support",
    "problem", "issue", "solution", "feature", "benefit", "risk", "tool", "software", "service",
    "app", "application", "technology", "open", "source", "full", "scale", "quality", "model",
    "reduce", "improve", "increase", "decrease", "optimize", "avoid", "handle", "manage",
}


def min_score() -> float:
    raw = (os.environ.get("RELEVANCE_MIN_SCORE") or "").strip()
    try:
        value = float(raw) if raw else DEFAULT_MIN_SCORE
        return value if 0.0 <= value <= 1.0 else DEFAULT_MIN_SCORE
    except ValueError:
        return DEFAULT_MIN_SCORE


# N25 (phase 3): short technical terms that are content words despite their
# length. "c#" and "c++" keep their symbols so they stay distinct from "c".
SHORT_TERMS = frozenset({"go", "c", "c#", "c++", "r", "ai", "ml", "ui", "ux", "db", "os", "k8s", "js", "ts"})
_WORD = re.compile(r"[a-z0-9][a-z0-9\-]*(?:\+\+|#)?")


def content_terms(text: str) -> list[str]:
    terms = []
    for w in _WORD.findall((text or "").lower()):
        if w in SHORT_TERMS:
            terms.append(w)
            continue
        w = w.rstrip("+#")  # a symbol suffix only belongs to an allowlisted term
        if len(w) > 2 and w not in _QUERY_STOPWORDS:
            terms.append(w)
    return terms


def _stem(word: str) -> str:
    """Light suffix stripping, so "memories" ~ "memory" and "stored" ~
    "store". Unlike the old 5-letter prefix match, "internal" does not
    match "international", nor "long-term" "long-distance"."""
    if len(word) > 4 and word.endswith("ies"):
        word = word[:-3] + "y"
    elif len(word) > 4 and word.endswith(("ches", "shes", "sses", "xes")):
        word = word[:-2]
    elif len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        word = word[:-1]
    for suffix in ("ing", "ed"):
        if len(word) > len(suffix) + 3 and word.endswith(suffix):
            word = word[:-len(suffix)]
            break
    return word[:-1] if len(word) > 3 and word.endswith("e") else word


def _match_terms(text: str) -> list[str]:
    """Stemmed content words used for matching, with hyphenated words split."""
    return [_stem(w) for w in content_terms((text or "").replace("-", " ")) if not w.isdigit()]


_GENERIC_STEMS = {_stem(w) for w in GENERIC_TERMS}

# Phase 3 (A4, N21 partial): a small synonym map used only to decide whether
# a query term is covered by an item (and by the built-in corpus). It never
# adds words to the TF-IDF vectors. Keep it short and topic-neutral.
SYNONYMS: dict[str, tuple[str, ...]] = {
    "remember": ("memory",),
    "memorize": ("memory",),
    "forget": ("forgetting", "decay"),
    "forgetting": ("forget", "decay"),
    "recall": ("retrieval",),
    "retrieve": ("retrieval",),
    "sessions": ("session",),
}
_SYNONYM_STEMS = {_stem(k): frozenset(_stem(v) for v in vs) for k, vs in SYNONYMS.items()}


def _covered(term: str, vocabulary) -> bool:
    return term in vocabulary or bool(_SYNONYM_STEMS.get(term, frozenset()) & vocabulary)


def _evidence_text(ev: Evidence) -> str:
    detail = ev.source_detail or ""
    if ev.source == "graph_traversal":
        detail = _GRAPH_PATH.sub("", detail)
    return f"{ev.claim} {detail}"


@lru_cache(maxsize=1)
def _seed_vocabulary() -> frozenset[str]:
    return frozenset(t for doc in SEED_DOCS for t in _match_terms(f"{doc['title']} {doc['text']}"))


# Phase 3 (A3): the built-in corpus is about memory for AI systems, so its
# items are eligible only when the question names an AI system. Without
# this, "What is episodic memory in humans?" kept 8 agent-memory items:
# the corpus covers "episodic" and "memory", and only "humans" was new.
# Compared on stems, so plurals (agents, LLMs, chatbots) count too;
# hyphenated words ("multi-agent", "retrieval-augmented") are checked
# both whole and split.
DOMAIN_ANCHORS = frozenset({
    "agent", "agentic", "ai", "llm", "chatbot", "assistant", "copilot", "gpt", "rag",
    "retrieval-augmented", "langgraph", "langchain", "llamaindex", "memgpt", "letta",
})
_ANCHOR_STEMS = frozenset(_stem(w) for w in DOMAIN_ANCHORS)


def has_domain_anchor(query: str) -> bool:
    words = content_terms(query) + content_terms((query or "").replace("-", " "))
    return any(_stem(w) in _ANCHOR_STEMS or w in DOMAIN_ANCHORS for w in words)


def _passes_gate(q_terms: set[str], matched: set[str], source: str, anchored: bool = True) -> bool:
    if source in SEED_SOURCES and not anchored:
        return False
    specific = q_terms - _GENERIC_STEMS
    if not specific:
        # Only live sources get here: an all-generic question has no anchor.
        return bool(matched)
    covered = {t for t in specific if _covered(t, _seed_vocabulary())}
    if source in SEED_SOURCES and 2 * len(covered) <= len(specific):
        return False
    return bool(matched & specific)


def _weight(terms: set[str]) -> float:
    return sum(GENERIC_WEIGHT if t in _GENERIC_STEMS else 1.0 for t in terms)


def _score_details(query: str, evidence: list[Evidence]) -> list[tuple[float, float]]:
    """(score, tf-idf cosine) per item; see the module docstring."""
    if not evidence:
        return []
    q_terms = set(_match_terms(query))
    if not q_terms:
        return [(0.0, 0.0)] * len(evidence)
    texts = [_evidence_text(e) for e in evidence]
    # q_terms is non-empty, so the fitted vocabulary is never empty.
    matrix = TfidfVectorizer(analyzer=_match_terms, sublinear_tf=True).fit_transform([query] + texts)
    cosines = (matrix[1:] @ matrix[0].T).toarray().ravel().tolist()

    anchored = has_domain_anchor(query)
    # An anchor word the built-in corpus never uses ("ai") only names the
    # domain; it must not count against built-in items' coverage.
    seed_q_terms = (q_terms - (_ANCHOR_STEMS - _seed_vocabulary())) or q_terms
    details = []
    for ev, text, cosine in zip(evidence, texts, cosines):
        terms = seed_q_terms if ev.source in SEED_SOURCES else q_terms
        text_terms = frozenset(_match_terms(text))
        matched = {t for t in terms if _covered(t, text_terms)}
        if not _passes_gate(terms, matched, ev.source, anchored):
            details.append((0.0, cosine))
            continue
        coverage = _weight(matched) / _weight(terms)
        details.append((round(min(1.0, max(0.0, 0.5 * cosine + 0.5 * coverage)), 4), cosine))
    return details


def score_many(query: str, evidence: list[Evidence]) -> list[float]:
    return [s for s, _ in _score_details(query, evidence)]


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
    # ~40 tokens per verdict, so kept + rescued items can't truncate the reply.
    raw = llm.complete(system, prompt, max_tokens=max(800, 40 * len(items) + 100))
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    data = json.loads(match.group(0)) if match else {}
    verdicts = {}
    for eid, _ in items:
        entry = data.get(eid)
        if not isinstance(entry, dict) or "relevant" not in entry:
            raise ValueError(f"LLM relevance verdict missing for {eid}")
        verdicts[eid] = bool(entry["relevant"])
    return verdicts


# Phase 3 (A4): with a real LLM, up to this many of the best-scoring dropped
# items go into the same batched check, so the model can rescue them.
MAX_RESCUE_CANDIDATES = 10


def filter_agent_results(query: str, agent_results: list[AgentResult], llm=None) -> tuple[list[AgentResult], dict]:
    """Returns agent results with irrelevant evidence removed, plus stats:
    {"relevance_method", "min_score", "considered", "kept", "dropped",
     "dropped_lexical", "dropped_llm", "rescued", "llm_error"}."""
    threshold = min_score()
    flat = [(ri, ei, ev) for ri, r in enumerate(agent_results) if r.success for ei, ev in enumerate(r.evidence)]
    details = _score_details(query, [ev for _, _, ev in flat])
    keep = {(ri, ei) for (ri, ei, _), (s, _) in zip(flat, details) if s >= threshold}
    dropped_lexical = len(flat) - len(keep)

    method, llm_error, dropped_llm, rescued = "lexical", None, 0, 0
    if llm is not None and getattr(llm, "name", "") != "stub:deterministic":
        # Rescue candidates share at least one word with the query (cosine
        # > 0). Built-in corpus items are never rescued for a question with
        # no AI-system anchor: that rule is deliberate, not a near miss.
        anchored = has_domain_anchor(query)
        candidates = sorted(
            ((s, cos, ri, ei) for (ri, ei, ev), (s, cos) in zip(flat, details)
             if (ri, ei) not in keep and cos > 0 and (anchored or ev.source not in SEED_SOURCES)),
            key=lambda c: (-c[0], -c[1], c[2], c[3]),
        )[:MAX_RESCUE_CANDIDATES]
        rescue = {(ri, ei) for _, _, ri, ei in candidates}
        items = [(f"R{ri}E{ei}", ev) for ri, ei, ev in flat if (ri, ei) in keep or (ri, ei) in rescue]
        if items:
            try:
                verdicts = _llm_check(query, items, llm)
                method = "llm+lexical"
                for eid, _ in items:
                    ri, ei = (int(x) for x in eid[1:].split("E"))
                    relevant = verdicts.get(eid, True)
                    if (ri, ei) in keep and not relevant:
                        keep.discard((ri, ei))
                        dropped_llm += 1
                    elif (ri, ei) in rescue and relevant:
                        keep.add((ri, ei))
                        rescued += 1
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
        "rescued": rescued,
        "llm_error": llm_error,
    }
    return filtered, stats
