"""
SYNQ Phase 1/2 tests — identity rename groundwork, generalized fusion
clustering, adaptive planner, and selective Tree-of-Thoughts wiring.

These specifically guard against the failure mode the original
prototype had: hardcoded behavior that only worked for one demo query
("AI agent memory architectures"). Every test here deliberately uses a
topic the old fixed 5-category dict/keyword table did NOT cover.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import pytest

from app.core import planner, reasoning
from app.core.fusion import fuse
from app.core.models import AgentResult, Evidence, FusedKnowledge, Intent, IntentType


@pytest.fixture(autouse=True)
def _isolated_data_dir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    yield


def _agent_result(agent: str, claims: list[tuple[str, str, float]]) -> AgentResult:
    """claims: [(claim_text, source, confidence), ...]"""
    return AgentResult(
        agent_name=agent, task_id="t1", success=True,
        evidence=[Evidence(claim=c, source=s, source_detail="d", confidence=conf, agent=agent)
                  for c, s, conf in claims],
    )


def test_fusion_clusters_by_evidence_content_not_fixed_taxonomy():
    """Topic has nothing to do with memory architectures — the old fixed
    dict would have dumped everything into 'General / Cross-cutting'."""
    results = [
        _agent_result("research_agent", [
            ("Kubernetes autoscaling reduces cost by scaling pods to demand.", "curated_paper_corpus", 0.8),
            ("Kubernetes autoscaling requires careful resource limit tuning.", "curated_paper_corpus", 0.75),
        ]),
        _agent_result("github_agent", [
            ("Open-source implementation exists: kubernetes/autoscaler (5000 stars)", "github_api", 0.85),
        ]),
    ]
    fused = fuse("Kubernetes autoscaling strategies", results)
    cluster_names = " ".join(fused.clusters.keys()).lower()
    assert "memory" not in cluster_names  # no leakage from the old hardcoded taxonomy
    assert any("kubernetes" in c.lower() or "autoscaling" in c.lower() for c in fused.clusters)


def test_fusion_contradiction_detection_is_generic_not_hardcoded():
    """Old version only ever detected one specific 'cheap vs latency'
    contradiction. This checks the generic positive/negative-framing
    signal works for an unrelated topic from independent sources."""
    results = [
        _agent_result("research_agent", [
            ("Serverless deployment is highly scalable and efficient for bursty load.", "curated_paper_corpus", 0.8),
        ]),
        _agent_result("websearch_agent", [
            ("Serverless deployment has poor cold-start latency, a real weakness for interactive apps.", "web_search_api", 0.7),
        ]),
    ]
    fused = fuse("serverless deployment trade-offs", results)
    assert fused.contradictions, "expected a generic contradiction to be detected across independent sources"


def test_fusion_clustering_is_deterministic_across_process_hash_seeds():
    """Regression test for a real nondeterminism bug: _cluster_evidence()
    used to build its tie-breaking Counter from raw `set` iteration, so
    Counter.most_common()'s tie-break (insertion order) depended on
    Python's per-process hash randomization (PYTHONHASHSEED) — identical
    evidence could cluster under a different label every process restart.
    Confirmed directly: the same fixture produced "Stored / Graph" under
    one hash seed and "Stored / Triples" under another, before the fix
    (sorting keyword sets before Counter.update()). This is also what
    caused test_cross_run_semantic_memory_retrieval_through_real_pipeline
    to fail intermittently — a run's consolidated memory concept name
    depends on this same clustering, so a different cluster label meant
    no keyword overlap with a related follow-up query in some process
    runs. Runs the real clustering code in fresh subprocesses (only way
    to actually vary PYTHONHASHSEED) across several seeds and asserts
    identical output."""
    import json
    import subprocess

    script = (
        "import sys; sys.path.insert(0, %r)\n"
        "from app.core.fusion import _cluster_evidence\n"
        "from app.core.models import Evidence\n"
        "evs = ["
        "  Evidence(claim='Every conversation turn is embedded and stored in a vector index for retrieval.', source='a', source_detail='d', confidence=0.8, agent='x'),"
        "  Evidence(claim='Vector index lookups support fast nearest-neighbor retrieval over embedded turns.', source='b', source_detail='d', confidence=0.7, agent='x'),"
        "  Evidence(claim='Facts extracted from interactions are stored as subject-predicate-object triples in a graph.', source='a', source_detail='d', confidence=0.8, agent='x'),"
        "  Evidence(claim='Graph traversal over stored triples surfaces multi-hop connections between facts.', source='b', source_detail='d', confidence=0.7, agent='x'),"
        "]\n"
        "import json; print(json.dumps(sorted(_cluster_evidence(evs).keys())))\n"
    ) % os.path.dirname(os.path.dirname(__file__))

    results = []
    for seed in ("0", "1", "2", "3", "4"):
        env = {**os.environ, "PYTHONHASHSEED": seed}
        out = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, env=env, check=True)
        results.append(json.loads(out.stdout.strip()))

    assert all(r == results[0] for r in results), (
        f"clustering produced different labels across hash seeds: {results}"
    )


def test_reasoning_template_fallback_is_topic_agnostic():
    """The deterministic (no-API-key) reasoning path used to look up an
    'enterprise_fit' note from a dict keyed to five fixed cluster names
    and fell back to 'Unclear from current evidence' for anything else.
    It should now derive a real assessment from the cluster's own
    evidence regardless of the cluster's name."""
    fused = FusedKnowledge(
        topic="unrelated topic",
        clusters={
            "Quantum Annealing": [
                Evidence(claim="Quantum annealing is efficient for combinatorial optimization.",
                         source="curated_paper_corpus", source_detail="d", confidence=0.8, agent="research_agent"),
                Evidence(claim="Quantum annealing hardware is expensive and has limited qubit connectivity.",
                         source="web_search_api", source_detail="d", confidence=0.7, agent="websearch_agent"),
            ],
        },
        agreements=[], contradictions=[],
    )
    out = reasoning._template_fallback(fused, requires_recommendation=True)
    assert out.recommendation == "Quantum Annealing"
    assert "Unclear from current evidence" not in out.comparison_table[0]["assessment"]
    assert "efficient" in out.comparison_table[0]["assessment"].lower() or "expensive" in out.comparison_table[0]["assessment"].lower()


def test_planner_selects_different_agents_by_intent():
    math_intent = Intent(raw_query="calculate the latency of X", primary_type=IntentType.MATH, confidence=0.8)
    coding_intent = Intent(raw_query="implement a caching layer", primary_type=IntentType.CODING, confidence=0.8)

    math_plan = planner.build_plan(math_intent)
    coding_plan = planner.build_plan(coding_intent)

    math_agents = {t.assigned_agent for t in math_plan.subtasks}
    coding_agents = {t.assigned_agent for t in coding_plan.subtasks}

    assert "math_agent" in math_agents
    assert "github_agent" not in math_agents  # math queries don't need OSS repo search
    assert "github_agent" in coding_agents
    assert "math_agent" not in coding_agents


def test_planner_subtask_descriptions_reflect_actual_query():
    intent = Intent(raw_query="compare event sourcing and CRUD for order management",
                     primary_type=IntentType.COMPARISON, confidence=0.7)
    plan = planner.build_plan(intent)
    research_task = next(t for t in plan.subtasks if t.assigned_agent == "research_agent")
    assert "event sourcing" in research_task.description


def test_full_pipeline_uses_direct_strategy_when_no_recommendation_requested():
    from app.core.graph import run_pipeline
    state = run_pipeline("Compare event sourcing and CRUD architectures for order management")
    assert state.reasoning_strategy == "direct"
    assert state.tot_branch_scores == []


def test_full_pipeline_uses_tree_of_thoughts_when_recommendation_requested_with_multiple_clusters():
    from app.core.graph import run_pipeline
    state = run_pipeline("Compare vector databases, knowledge graphs, and relational stores for RAG, and recommend one")
    if len([c for c, evs in state.fused_knowledge.clusters.items()
            if c != "General / Cross-cutting" and evs]) >= 2:
        assert state.reasoning_strategy == "tree_of_thoughts+debate"
        assert len(state.tot_branch_scores) >= 1
