"""
Clarifying questions for plan mode (Phase 3, item F).

With a real LLM, the model is asked for at most three questions whose
answers would change the research. Without one (the deterministic stub,
or when the model call fails or returns nothing usable), a heuristic asks
only when the question is visibly under-specified:

  - fewer than 4 content terms ("best database?"): ask what to focus on
    and what the answer is for;
  - "best"/"top"/"latest"/... with no time frame: ask for one;
  - "best"/"top"/... with no scope (no "for ...", "in ...", "under ..."):
    ask by which criteria and for what use.

Each question has a stable id (q1..q3); answers are keyed by that id.
"""

from __future__ import annotations

import json
import logging
import re

from app.core.relevance import content_terms

MAX_QUESTIONS = 3
MAX_QUESTION_CHARS = 300
STUB_LLM_NAME = "stub:deterministic"

_SUPERLATIVE = re.compile(r"\b(best|top|leading|greatest|fastest|cheapest|most popular|recommended)\b", re.I)
_RECENCY = re.compile(r"\b(latest|newest|recent|current|state[- ]of[- ]the[- ]art|sota|today|now|modern)\b", re.I)
_TIME_FRAME = re.compile(
    r"\b(19|20)\d{2}\b|\b(this|last|past|next) (year|month|quarter|decade|week)\b"
    r"|\b(since|before|after|until|as of)\b|\b\d+\s*(years?|months?|weeks?|days?)\b", re.I)
_SCOPE = re.compile(r"\b(for|in|on|under|within|with|without|among|using|at|vs\.?|versus|compared)\b", re.I)


def heuristic_questions(query: str) -> list[str]:
    questions: list[str] = []
    if len(content_terms(query)) < 4:
        questions.append("Which specific aspect should the research focus on (for example a product, "
                         "a use case or a constraint)?")
        questions.append("What will you use the answer for, and how detailed should it be?")
    if (_RECENCY.search(query) or _SUPERLATIVE.search(query)) and not _TIME_FRAME.search(query):
        questions.append("What time frame should the research cover (for example, the last 12 months)?")
    if _SUPERLATIVE.search(query) and not _SCOPE.search(query):
        questions.append("Best by which criteria (cost, performance, maturity, ...), and for what scale or setting?")
    seen, out = set(), []
    for q in questions:
        if q not in seen:
            seen.add(q)
            out.append(q)
    return out[:MAX_QUESTIONS]


_SYSTEM = ("You review research questions before research starts. Reply with JSON only: "
           '{"questions": ["...", ...]} with at most 3 short clarifying questions whose answers would '
           "materially change the research (scope, time frame, criteria, audience). Return an empty list "
           "when the question is already specific enough.")


def _llm_questions(query: str, plan_summary: str, llm) -> list[str]:
    raw = llm.complete(_SYSTEM, f"Research question: {query}\nPlanned work: {plan_summary}", max_tokens=300)
    match = re.search(r"\{.*\}", raw or "", re.S)
    data = json.loads(match.group(0)) if match else {}
    items = data.get("questions") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise ValueError("no questions list in the model reply")
    return [str(q).strip()[:MAX_QUESTION_CHARS] for q in items if str(q).strip()][:MAX_QUESTIONS]


def clarifying_questions(query: str, plan_summary: str = "", llm=None) -> tuple[list[dict], str]:
    """([{"id", "question"}], source) with source "llm" or "heuristic"."""
    source, questions = "heuristic", None
    if llm is not None and getattr(llm, "name", "") != STUB_LLM_NAME:
        try:
            questions, source = _llm_questions(query, plan_summary, llm), "llm"
        except Exception as e:  # noqa: BLE001 — fall back, never fail plan mode on the model
            logging.getLogger(__name__).warning("LLM clarifying questions failed; using heuristic: %s", e)
    if questions is None:
        questions = heuristic_questions(query)
    return [{"id": f"q{i + 1}", "question": q} for i, q in enumerate(questions)], source


def query_with_answers(query: str, questions: list[dict], answers: dict[str, str]) -> str:
    """The query the approved run researches: the original question plus
    the user's answers. Only the answers are added: the question text
    ("Which specific aspect should the research focus on ...") would add
    generic words that the relevance filter would then treat as part of
    the question (self-review finding 4). The questions stay in plan_review."""
    added = [(answers.get(q["id"]) or "").strip() for q in questions]
    added = [a for a in added if a]
    if not added:
        return query
    return f"{query} ({'; '.join(added)})"
