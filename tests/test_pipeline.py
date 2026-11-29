import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import pytest
from fastapi.testclient import TestClient

from app.adapters.vector_store import FaissVectorStore
from app.core.graph import run_pipeline
from app.core.intent_analyzer import analyze
from app.core.models import IntentType
from tests.conftest import AUTH_HEADERS


@pytest.fixture(autouse=True)
def _isolated_data_dir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    yield


def test_intent_analyzer_detects_comparison():
    intent = analyze("Compare vector memory vs graph memory, which is better?")
    assert intent.primary_type == IntentType.COMPARISON
    # Phase 2b item 3: "X vs Y" now counts as asking for a choice (it was
    # False before). "better" on its own is still not a trigger word.
    assert intent.requires_recommendation is True
    assert analyze("Is vector memory getting better?").requires_recommendation is False
    assert 0 < intent.confidence <= 0.95


def test_intent_analyzer_detects_recommendation_request():
    intent = analyze("What's the best architecture for this, can you recommend one?")
    assert intent.requires_recommendation is True


def test_vector_store_add_and_search(tmp_path):
    store = FaissVectorStore(persist_path=str(tmp_path / "vs.pkl"))
    store.add("d1", "Vector databases enable fast similarity search for embeddings.", {"source_type": "paper_summary"})
    store.add("d2", "Cats are common household pets that enjoy sleeping.", {"source_type": "paper_summary"})
    results = store.search("similarity search embeddings", k=2)
    assert results
    assert results[0]["id"] == "d1"


def test_full_pipeline_runs_end_to_end():
    state = run_pipeline("Compare long-term memory techniques for AI agents and recommend one for an enterprise chatbot")
    assert state.final_report_markdown
    assert state.reasoning is not None
    assert state.verification is not None
    assert state.reflection is not None
    assert state.reflection.final_confidence > 0
    assert "Recommendation" in state.final_report_markdown


def test_api_health_and_research():
    from app.api.main import app
    from tests.conftest import wait_for_completion

    client = TestClient(app, headers=AUTH_HEADERS)

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    resp = client.post("/research", json={"query": "Compare memory architectures for agents"})
    assert resp.status_code == 202  # async: job accepted, not the finished report
    run_id = resp.json()["run_id"]
    assert resp.json()["status"] in ("queued", "running", "completed")

    wait_for_completion(client, run_id)
    report = client.get(f"/research/{run_id}/report")
    assert report.status_code == 200
    body = report.json()
    assert body["final_report_markdown"]
    assert 0 <= body["confidence"] <= 1


def test_api_rejects_empty_query():
    from app.api.main import app
    client = TestClient(app, headers=AUTH_HEADERS)
    resp = client.post("/research", json={"query": "   "})
    assert resp.status_code == 400
