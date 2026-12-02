import os
import sys
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import pytest
from fastapi.testclient import TestClient

from app.adapters.trace_store import TraceStore
from app.agents.specialists import ArxivAgent
from app.core import evaluation
from app.core.graph import run_pipeline
from app.core.models import Evidence, FusedKnowledge, ReasoningOutput, SubTask
from app.tools.arxiv_search import ArxivSearchTool
from app.tools.registry import ToolRegistry
from tests.conftest import AUTH_HEADERS


@pytest.fixture(autouse=True)
def _isolated_data_dir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    yield


def _fused_with_evidence():
    ev = Evidence(claim="Vector memory scales well and is cheap to run.",
                   source="curated_paper_corpus", source_detail="doc1", agent="research_agent")
    return FusedKnowledge(
        topic="memory architectures",
        clusters={"Retrieval-Augmented (Vector) Memory": [ev]},
        agreements=["corroborated by 2 sources"],
        contradictions=[],
    )


def test_faithfulness_scores_grounded_claims_high():
    fused = _fused_with_evidence()
    reasoning = ReasoningOutput(
        claims=["Vector memory scales well and is cheap to run."],
        comparison_table=[{"topic": "Retrieval-Augmented (Vector) Memory"}],
    )
    faithfulness, hallucination = evaluation.compute_faithfulness(reasoning, fused)
    assert faithfulness == 1.0
    assert hallucination == 0.0


def test_faithfulness_scores_ungrounded_claims_low():
    fused = _fused_with_evidence()
    reasoning = ReasoningOutput(claims=["Quantum teleportation solves agent memory entirely."])
    faithfulness, hallucination = evaluation.compute_faithfulness(reasoning, fused)
    assert faithfulness == 0.0
    assert hallucination == 1.0


def test_citation_accuracy_credits_supported_claim_and_flags_unsupported_one():
    """Redesigned (see tests/test_evaluation_metrics.py for the full new
    suite): citation_accuracy now grades reasoning.claims against the
    real evidence pool via keyword-overlap grounding, not exact-string
    matching between comparison_table topic labels and fusion.py's
    cluster names (which read 0.0 for any real-LLM-paraphrased topic
    wording, including entirely reasonable output)."""
    fused = _fused_with_evidence()
    reasoning = ReasoningOutput(claims=[
        "Vector memory scales well and is cheap to run.",  # directly supported
        "Pineapple pizza toppings divide opinion sharply.",  # shares zero keywords with any evidence
    ])
    acc, breakdown = evaluation.compute_citation_accuracy(reasoning, fused)
    assert acc == 0.5
    assert breakdown["category_counts"]["supported"] == 1
    assert breakdown["category_counts"]["citation_missing"] == 1


def test_cost_zero_for_stub_usage():
    assert evaluation.compute_cost_usd("stub:deterministic", {"input_tokens": 0, "output_tokens": 0}) == 0.0


def test_cost_computed_for_real_usage():
    cost = evaluation.compute_cost_usd("claude:claude-sonnet-5", {"input_tokens": 1_000_000, "output_tokens": 1_000_000})
    # #26: standard Sonnet 5 pricing ($3/$15 per million) since 2026-09-01;
    # this test previously encoded the expired $2/$10 introductory rate.
    assert cost == pytest.approx(3.00 + 15.00, rel=1e-3)


def test_trace_store_records_and_retrieves(tmp_path):
    store = TraceStore(db_path=str(tmp_path / "traces.db"))
    state = run_pipeline("Compare memory architectures for agents")
    store.record(state)

    trace = store.get(state.run_id)
    assert trace is not None
    assert trace["query"] == "Compare memory architectures for agents"
    assert "run_agents" in trace["node_timings_ms"]
    assert len(trace["agent_calls"]) >= 5

    recent = store.list_recent()
    assert any(r["run_id"] == state.run_id for r in recent)


def test_trace_store_migrates_a_pre_existing_table_missing_newer_columns(tmp_path):
    """Regression: tool_calls/tool_call_count/reasoning_strategy were
    added to `traces` after its original release. CREATE TABLE IF NOT
    EXISTS is a no-op on a table that already exists with the older
    shape, so a pre-existing data/traces.db would previously hit 'no
    such column' on the next record() call rather than getting a fresh
    CREATE — reproduced here by hand-building the old-shape table
    first, then constructing a TraceStore against the same file."""
    import sqlite3
    db_path = str(tmp_path / "traces.db")
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE traces (
            run_id TEXT PRIMARY KEY,
            query TEXT NOT NULL,
            started_at TEXT NOT NULL,
            finished_at TEXT,
            node_timings_ms TEXT NOT NULL,
            agent_calls TEXT NOT NULL,
            verification_loops INTEGER NOT NULL,
            reasoning_model_used TEXT,
            faithfulness REAL,
            hallucination_rate REAL,
            citation_accuracy REAL,
            confidence REAL,
            cost_usd REAL,
            total_latency_ms INTEGER
        )
        """
    )
    conn.commit()
    conn.close()

    store = TraceStore(db_path=db_path)  # must not raise
    state = run_pipeline("Compare memory architectures for agents")
    store.record(state)  # must not raise "no such column"

    trace = store.get(state.run_id)
    assert trace["tool_call_count"] >= 1
    assert trace["reasoning_strategy"] in ("direct", "tree_of_thoughts+debate")


def test_arxiv_agent_parses_mocked_response():
    mock_xml = """<?xml version="1.0"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <entry>
        <id>http://arxiv.org/abs/1234.5678</id>
        <title>A Paper About Agent Memory</title>
        <summary>This paper studies memory in autonomous agents.</summary>
      </entry>
    </feed>"""

    class MockResp:
        status_code = 200
        text = mock_xml

    registry = ToolRegistry()
    registry.register(ArxivSearchTool())

    with patch("requests.get", return_value=MockResp()):
        agent = ArxivAgent()
        import asyncio
        result = asyncio.run(agent.run(SubTask(id="t1", description="x", assigned_agent="arxiv_agent"),
                                        "agent memory", registry, "test_run"))

    assert result.success
    assert len(result.evidence) == 1
    assert "A Paper About Agent Memory" in result.evidence[0].claim
    assert result.evidence[0].source == "arxiv_api"
    assert any(c.tool_name == "arxiv_search" and c.success for c in registry.call_log)


def test_arxiv_agent_degrades_gracefully_on_failure():
    registry = ToolRegistry()
    registry.register(ArxivSearchTool())

    with patch("requests.get", side_effect=ConnectionError("network unreachable")):
        agent = ArxivAgent()
        import asyncio
        result = asyncio.run(agent.run(SubTask(id="t1", description="x", assigned_agent="arxiv_agent"),
                                        "agent memory", registry, "test_run"))

    assert result.success  # graceful degrade, not a hard failure
    assert result.evidence == []
    assert any(c.tool_name == "arxiv_search" and not c.success for c in registry.call_log)


def test_full_pipeline_populates_eval_scores_and_timings():
    # Phase 3 (A3): "for AI agents" added. Without an AI-system anchor the
    # built-in corpus no longer answers, so the run had no claims to score.
    state = run_pipeline("Compare memory architectures for AI agents and recommend one")
    assert state.eval_scores is not None
    assert state.eval_scores.faithfulness is not None
    assert state.eval_scores.cost_usd == 0.0  # stub LLM, no key configured
    assert set(state.node_timings_ms.keys()) >= {"intent", "plan", "run_agents", "fuse", "reason", "verify", "reflect", "memory", "report"}


def test_api_trace_endpoints():
    from app.api.main import app
    from tests.conftest import wait_for_completion

    client = TestClient(app, headers=AUTH_HEADERS)

    resp = client.post("/research", json={"query": "Compare memory architectures for agents"})
    run_id = resp.json()["run_id"]
    wait_for_completion(client, run_id)

    trace = client.get(f"/research/{run_id}/trace")
    assert trace.status_code == 200
    assert trace.json()["run_id"] == run_id

    missing = client.get("/research/nonexistent/trace")
    assert missing.status_code == 404

    runs = client.get("/runs")
    assert runs.status_code == 200
    assert isinstance(runs.json(), list)

    dashboard = client.get("/dashboard")
    assert dashboard.status_code == 200
    assert "text/html" in dashboard.headers["content-type"]
