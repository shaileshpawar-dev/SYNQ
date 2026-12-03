"""Phase 2b item 2: one ordinary shared word must not let an off-topic
seed-corpus item through the relevance filter. The Phase 2 tests used one
exact phrase per topic, so they passed while paraphrases still leaked."""

from __future__ import annotations

import pytest

from app.core import relevance
from app.core.graph import run_pipeline
from app.core.models import AgentResult, Evidence

# GraphRAG quotes the same built-in corpus, so it counts as seed evidence too.
SEED = {"curated_paper_corpus", "internal_doc", "benchmark", "graph_traversal"}

KUBERNETES = [
    "Compare Kubernetes vs Nomad",
    "Compare Kubernetes vs Nomad and recommend one",
    "Which should I choose, Kubernetes or Nomad?",
    "Kubernetes or Nomad for a small team?",
    "Which should I choose, Kubernetes or Nomad? Recommend one.",
    "Is Nomad simpler to operate than Kubernetes?",
    "What are the pros and cons of Kubernetes and Nomad?",
    "Should we use Nomad or Kubernetes for our startup?",
    "Kubernetes vs Nomad: which option is the better one for two regions?",
]
DATABASES = [
    "What is the latency of Postgres?",
    "Is MongoDB faster than Postgres?",
    "Should we use Postgres or MongoDB for our startup?",
    "Which is cheaper to run, MySQL or Postgres?",
    "What is the performance and cost of MongoDB?",
    "How fast is Redis compared to Memcached?",
    "Compare the speed, latency and cost of MySQL and MariaDB",
    "What is the typical query latency of Cassandra?",
    "Which database system has the best write performance: Cassandra or MongoDB?",
]
SOURDOUGH = [
    "What is the best way to bake sourdough bread?",
    "How do I bake sourdough at home?",
    "Recommend one sourdough recipe for beginners",
    "Why is my sourdough bread so dense?",
    "How long should sourdough dough ferment?",
    "What flour do I need for sourdough?",
    "Sourdough or yeast bread: which should I choose?",
    "I really want a crispy sourdough crust, what are my options?",
    "How do I store a sourdough starter?",
]
# Words the agent-memory corpus uses with another meaning. Matching one of
# them is not enough when the corpus covers nothing else in the question.
AMBIGUOUS = [
    "How much memory does Postgres need?",
    "How do I find a good real estate agent?",
    "What is a memory leak in C++?",
    "How much memory does Redis use per key?",
    "Which travel agent should I use for Japan?",
    "Best memory foam mattress for back pain",
    "How do I plot a graph in Excel?",
    "Is DDR5 memory worth it for gaming?",
]
AGENT_MEMORY = [
    "How should an AI agent manage long-term memory?",
    "Compare memory architectures for AI agents",
    "Which memory architecture should an AI agent use? Recommend one.",
    "What are the trade-offs of episodic vs semantic memory for agents?",
    "How do LLM agents store and retrieve memories?",
    "Should I use a vector store or a knowledge graph for agent memory?",
    "What is the latency cost of agent memory retrieval?",
    "Best way to give a chatbot long-term memory",
]


def _seed_evidence(state) -> list[Evidence]:
    return [e for evs in state.fused_knowledge.clusters.values() for e in evs if e.source in SEED]


@pytest.mark.parametrize("query", KUBERNETES + DATABASES + SOURDOUGH + AMBIGUOUS)
def test_off_topic_paraphrases_keep_no_seed_evidence(query, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    state = run_pipeline(query, user_id="paraphrase")
    assert [(e.source, e.source_detail) for e in _seed_evidence(state)] == []
    assert "memory" not in (state.reasoning.recommendation or "").lower()


@pytest.mark.parametrize("query", AGENT_MEMORY)
def test_on_topic_paraphrases_still_keep_seed_evidence(query, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert len(_seed_evidence(run_pipeline(query, user_id="paraphrase"))) >= 3


def _keeps(query: str, claim: str, source: str = "internal_doc", detail: str = "d") -> bool:
    result = AgentResult(agent_name="a", task_id="t", success=True,
                         evidence=[Evidence(claim=claim, source=source, source_detail=detail)])
    filtered, _ = relevance.filter_agent_results(query, [result])
    return bool(filtered[0].evidence)


def test_generic_matches_never_stand_in_for_a_specific_term():
    # Two generic matches, but the question is about MongoDB.
    claim = "Latency and cost of the system."
    assert not _keeps("What are the latency and cost of MongoDB?", claim)
    assert not _keeps("What are the latency and cost of MongoDB?", claim, source="web_search_api")
    assert _keeps("What are the latency and cost of MongoDB?", "MongoDB latency is low.", source="web_search_api")


def test_all_generic_question_gets_nothing_from_the_seed_corpus():
    # Phase 3 (A3): was "...needs two matches from the seed corpus". An
    # all-generic question has no AI-system anchor term, so built-in corpus
    # items are now never eligible for it; live sources still need one match.
    query = "How do I reduce latency and cost?"
    assert not _keeps(query, "Latency matters.")
    assert not _keeps(query, "Latency and cost matter.")
    assert _keeps(query, "Latency matters.", source="web_search_api")


def test_corpus_coverage_rule_applies_to_the_built_in_corpus_only():
    query = "How much memory does Postgres need?"
    assert not _keeps(query, "Agent memory is split into tiers.")
    assert _keeps(query, "Postgres memory is set by shared_buffers.", source="web_search_api")


def test_graph_provenance_text_cannot_make_an_item_relevant():
    """'graph path via <query word>' quotes the question back at itself."""
    claim = "Approach: memory is split into tiers."
    detail = "Tiered Memory (graph path via 'sourdough', 1 hop)"
    assert not _keeps("How do I bake sourdough?", claim, source="graph_traversal", detail=detail)


@pytest.mark.parametrize("query, claim", [
    ("international tariffs", "Internal benchmark notes."),
    ("long-distance running", "Long-term memory tiers."),
])
def test_words_sharing_only_a_prefix_do_not_match(query, claim):
    assert not _keeps(query, claim)


@pytest.mark.parametrize("query, claim", [
    ("agent memories", "Agent memory tiers."),
    ("vector databases", "A vector database index."),
    ("knowledge graph", "Knowledge-graph backed facts."),
])
def test_plurals_and_hyphens_still_match(query, claim):
    # Phase 3 (A3): a live source, so the built-in corpus's anchor rule
    # (these queries name no AI system) doesn't mask the stemming check.
    assert _keeps(query, claim, source="web_search_api")
