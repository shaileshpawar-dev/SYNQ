"""
SYNQ Phase 2 — asynchronous research API tests.

Covers: creating a run, status polling, a completed run (report/
evidence/metrics/trace all populated), a failed run (structured error
state, not a crashed process), a missing run_id, concurrent runs not
interfering with each other, and each retrieval endpoint individually.
"""

from __future__ import annotations

import os
import sys
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import pytest
from fastapi.testclient import TestClient

from app.api.main import app
from tests.conftest import AUTH_HEADERS, wait_for_completion


@pytest.fixture(autouse=True)
def _isolated_data_dir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    yield


@pytest.fixture
def client():
    return TestClient(app, headers=AUTH_HEADERS)


def test_create_run_returns_202_with_run_id_immediately(client):
    resp = client.post("/research", json={"query": "Compare event sourcing and CRUD"})
    assert resp.status_code == 202
    body = resp.json()
    assert body["run_id"]
    assert body["status"] in ("queued", "running", "completed")
    assert body["result"] is None or body["status"] == "completed"


def test_create_run_rejects_empty_or_whitespace_query(client):
    resp = client.post("/research", json={"query": ""})
    assert resp.status_code == 422  # pydantic min_length=1

    resp = client.post("/research", json={"query": "   "})
    assert resp.status_code == 400  # passes min_length, caught by the explicit strip() check
    assert "empty" in resp.json()["detail"]


def test_create_run_rejects_excessively_large_query(client):
    resp = client.post("/research", json={"query": "x" * 5000})
    assert resp.status_code == 422
    assert any("query" in str(e.get("loc", "")) for e in resp.json()["detail"])


def test_create_run_rejects_excessively_large_user_id(client):
    resp = client.post("/research", json={"query": "Compare A and B", "user_id": "u" * 500})
    assert resp.status_code == 422


def test_status_endpoint_reports_terminal_state(client):
    resp = client.post("/research", json={"query": "Compare event sourcing and CRUD"})
    run_id = resp.json()["run_id"]
    status = wait_for_completion(client, run_id)
    assert status["run_id"] == run_id
    assert status["status"] == "completed"
    assert status["progress"] == 1.0
    assert status["error"] is None


def test_completed_run_full_state_retrievable(client):
    resp = client.post("/research", json={"query": "Compare event sourcing and CRUD"})
    run_id = resp.json()["run_id"]
    wait_for_completion(client, run_id)

    full = client.get(f"/research/{run_id}")
    assert full.status_code == 200
    body = full.json()
    assert body["status"] == "completed"
    assert body["completed_at"] is not None
    assert body["result"]["final_report_markdown"]


def test_report_endpoint(client):
    resp = client.post("/research", json={"query": "Compare event sourcing and CRUD"})
    run_id = resp.json()["run_id"]
    wait_for_completion(client, run_id)

    report = client.get(f"/research/{run_id}/report")
    assert report.status_code == 200
    body = report.json()
    assert body["run_id"] == run_id
    assert "Research Report" in body["final_report_markdown"]
    assert 0 <= body["confidence"] <= 1


def test_evidence_endpoint(client):
    resp = client.post("/research", json={"query": "Compare event sourcing and CRUD"})
    run_id = resp.json()["run_id"]
    wait_for_completion(client, run_id)

    evidence = client.get(f"/research/{run_id}/evidence")
    assert evidence.status_code == 200
    body = evidence.json()
    assert isinstance(body["evidence"], list)
    if body["evidence"]:
        item = body["evidence"][0]
        assert {"cluster", "claim", "source", "confidence", "agent"} <= item.keys()


def test_metrics_endpoint(client):
    resp = client.post("/research", json={"query": "Compare event sourcing and CRUD"})
    run_id = resp.json()["run_id"]
    wait_for_completion(client, run_id)

    metrics = client.get(f"/research/{run_id}/metrics")
    assert metrics.status_code == 200
    body = metrics.json()
    # Phase 3 (N23): this off-topic query yields no claims, so faithfulness
    # is None ("n/a") rather than the old perfect 1.0. The on-topic case,
    # where it must be a real number, is test_metrics_faithfulness_is_a_number_with_claims.
    assert body["eval_scores"]["faithfulness"] is None
    assert "run_agents" in body["node_timings_ms"]
    assert body["tool_call_count"] > 0
    assert body["reasoning_strategy"] in ("direct", "tree_of_thoughts+debate")


def test_trace_endpoint(client):
    resp = client.post("/research", json={"query": "Compare event sourcing and CRUD"})
    run_id = resp.json()["run_id"]
    wait_for_completion(client, run_id)

    trace = client.get(f"/research/{run_id}/trace")
    assert trace.status_code == 200
    assert trace.json()["run_id"] == run_id
    assert trace.json()["tool_call_count"] >= 1


def test_report_evidence_metrics_return_409_before_completion(client, monkeypatch):
    """A run that's still queued/running shouldn't fabricate a report —
    it should say so explicitly (409), not return an empty 200."""
    import app.api.main as main_module

    # Prevent the background task from actually running so the job stays "queued".
    monkeypatch.setattr(main_module, "_execute_research_job", lambda *a, **k: None)

    resp = client.post("/research", json={"query": "Compare event sourcing and CRUD"})
    run_id = resp.json()["run_id"]

    for path in ("report", "evidence", "metrics"):
        r = client.get(f"/research/{run_id}/{path}")
        assert r.status_code == 409, f"{path} should 409 while job is not completed"


def test_missing_run_returns_404_everywhere(client):
    for path in ("", "/status", "/report", "/evidence", "/metrics", "/trace"):
        r = client.get(f"/research/doesnotexist{path}")
        assert r.status_code == 404, f"GET /research/doesnotexist{path} should 404"


def test_failed_run_produces_structured_error_state(client, monkeypatch):
    """A pipeline exception must become status=failed with a real error
    message, never a crashed API process or a silently-empty success."""
    import app.core.graph as graph_module

    def _boom(*args, **kwargs):
        raise RuntimeError("simulated pipeline failure")

    monkeypatch.setattr(graph_module, "run_pipeline", _boom)
    # app.api.main imported run_pipeline by reference at module load time —
    # patch it there too so the background task actually uses the failing version.
    import app.api.main as main_module
    monkeypatch.setattr(main_module, "run_pipeline", _boom)

    resp = client.post("/research", json={"query": "this will fail"})
    run_id = resp.json()["run_id"]
    status = wait_for_completion(client, run_id)

    assert status["status"] == "failed"
    assert "simulated pipeline failure" in status["error"]

    # and the failed run should 409 on result endpoints, not 200 with junk
    assert client.get(f"/research/{run_id}/report").status_code == 409


def test_concurrent_runs_do_not_interfere(client):
    def _create(query: str) -> str:
        resp = client.post("/research", json={"query": query})
        return resp.json()["run_id"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        run_id_a, run_id_b = pool.map(_create, ["Compare event sourcing and CRUD",
                                                 "Compare vector databases and knowledge graphs"])

    assert run_id_a != run_id_b
    wait_for_completion(client, run_id_a)
    wait_for_completion(client, run_id_b)

    job_a = client.get(f"/research/{run_id_a}").json()
    job_b = client.get(f"/research/{run_id_b}").json()
    assert job_a["query"] == "Compare event sourcing and CRUD"
    assert job_b["query"] == "Compare vector databases and knowledge graphs"
    assert job_a["run_id"] != job_b["run_id"]


def test_completed_run_result_includes_dashboard_fields(client):
    """SYNQ Phase 4 — the dashboard reads plan/agent_calls/tool_calls/
    verification/citation_id/stance directly off GET /research/{run_id};
    lock in that these are actually present and correctly shaped."""
    resp = client.post("/research", json={"query": "Compare event sourcing and CRUD, and recommend one"})
    run_id = resp.json()["run_id"]
    wait_for_completion(client, run_id)

    r = client.get(f"/research/{run_id}").json()["result"]
    assert r["plan"]["subtasks"]
    assert all("depends_on" in t for t in r["plan"]["subtasks"])
    assert all(c["latency_ms"] is not None for c in r["agent_calls"])
    assert all("tool_name" in c for c in r["tool_calls"])
    assert r["verification"]["all_claims_supported"] in (True, False)
    if r["evidence"]:
        e = r["evidence"][0]
        assert e["citation_id"].startswith("E")
        assert e["stance"] in ("supporting", "contradicting", "neutral")


def test_completed_run_result_includes_new_evaluation_metrics(client):
    """SYNQ evaluation-quality hardening — the dashboard's Evaluation
    card reads eval_scores.{retrieval_quality,planning_efficiency,
    tool_usage_quality} and eval_breakdown directly off GET
    /research/{run_id} and GET /research/{run_id}/metrics; lock in
    that both endpoints actually serialize them, with real (not
    fabricated/null-only) values for a run that had evidence/tools/a
    plan to score."""
    resp = client.post("/research", json={"query": "Compare event sourcing and CRUD, and recommend one"})
    run_id = resp.json()["run_id"]
    wait_for_completion(client, run_id)

    r = client.get(f"/research/{run_id}").json()["result"]
    ev = r["eval_scores"]
    for key in ("faithfulness", "hallucination_rate", "citation_accuracy",
                "retrieval_quality", "planning_efficiency", "tool_usage_quality",
                "latency_ms", "cost_usd"):
        assert key in ev, f"missing {key} in eval_scores"
    assert ev["retrieval_quality"] > 0.0  # real evidence was retrieved for this query
    assert ev["planning_efficiency"] > 0.0
    assert ev["tool_usage_quality"] is not None

    bd = r["eval_breakdown"]
    assert bd is not None
    for key in ("citation_accuracy", "retrieval_quality", "planning_efficiency", "tool_usage_quality"):
        assert key in bd, f"missing {key} in eval_breakdown"
    assert bd["retrieval_quality"]["is_heuristic"] is True  # never silently presented as ground-truth

    metrics = client.get(f"/research/{run_id}/metrics").json()
    assert metrics["eval_scores"] == ev
    assert metrics["eval_breakdown"] == bd


def test_stats_endpoint_aggregates_real_run_data(client):
    """GET /stats — cross-run aggregate (completion rate, verification
    pass rate, avg confidence/evidence/latency, real-vs-fallback
    inference rate), computed from real completed runs' own stored
    results (see evaluation.compute_fleet_stats), not fabricated."""
    for q in ("Compare event sourcing and CRUD, and recommend one",
              "Compare vector databases and knowledge graphs for RAG"):
        resp = client.post("/research", json={"query": q})
        wait_for_completion(client, resp.json()["run_id"])

    stats = client.get("/stats").json()
    assert stats["total_runs"] >= 2
    assert stats["completed"] >= 2
    assert stats["completion_rate"] == 1.0  # none failed
    assert 0.0 <= stats["verification_pass_rate"] <= 1.0
    assert stats["avg_evidence_count"] > 0
    assert stats["avg_latency_ms"] is not None
    # No LLM key configured in tests -> every run used the labeled fallback.
    assert stats["real_llm_inference_rate"] == 0.0


def test_dashboard_serves_control_center_page(client):
    resp = client.get("/dashboard")
    assert resp.status_code == 200
    assert "SYNQ" in resp.text
    # Phase 4 (#20): the page's code is now /static/app.js, linked from it.
    assert "/static/app.js" in resp.text
    assert "/runs" in client.get("/static/app.js").text  # fetches real data, doesn't hardcode any


def test_root_redirects_to_dashboard(client):
    """A first-time visitor hitting the bare public URL should land on
    the actual product experience, not a 404 or an empty JSON root."""
    resp = client.get("/", follow_redirects=False)
    assert resp.status_code in (302, 307)
    assert resp.headers["location"] == "/dashboard"

    resp = client.get("/", follow_redirects=True)
    assert resp.status_code == 200
    assert "SYNQ" in resp.text


def test_delete_research_removes_run_and_leaves_others(client):
    resp_a = client.post("/research", json={"query": "Compare event sourcing and CRUD"})
    resp_b = client.post("/research", json={"query": "Compare vector databases and knowledge graphs"})
    run_a, run_b = resp_a.json()["run_id"], resp_b.json()["run_id"]
    wait_for_completion(client, run_a)
    wait_for_completion(client, run_b)

    delete_resp = client.delete(f"/research/{run_a}")
    assert delete_resp.status_code == 204

    assert client.get(f"/research/{run_a}").status_code == 404
    assert client.get(f"/research/{run_b}").status_code == 200  # unrelated run untouched

    runs = client.get("/runs").json()
    assert all(r["run_id"] != run_a for r in runs)
    assert any(r["run_id"] == run_b for r in runs)


def test_delete_research_404_for_unknown_run(client):
    resp = client.delete("/research/doesnotexist")
    assert resp.status_code == 404


def test_delete_research_is_safe_to_call_twice(client):
    resp = client.post("/research", json={"query": "Compare event sourcing and CRUD"})
    run_id = resp.json()["run_id"]
    wait_for_completion(client, run_id)

    assert client.delete(f"/research/{run_id}").status_code == 204
    assert client.delete(f"/research/{run_id}").status_code == 404  # already gone, not a crash


def test_runs_listing_includes_new_run(client):
    resp = client.post("/research", json={"query": "Compare event sourcing and CRUD"})
    run_id = resp.json()["run_id"]
    wait_for_completion(client, run_id)

    runs = client.get("/runs")
    assert runs.status_code == 200
    assert any(r["run_id"] == run_id for r in runs.json())
