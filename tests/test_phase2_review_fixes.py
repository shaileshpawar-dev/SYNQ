"""Regression tests for the Phase 2 self-review findings."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.agents.specialists import extract_numeric_ranges
from app.api import security
from app.api.main import app
from app.core.graph import route_after_verify
from app.core.models import Evidence, FusedKnowledge, PipelineState, VerificationResult
from app.core.reasoning import _template_fallback
from app.core.retry_query import augment_query
from tests.conftest import AUTH_HEADERS


# must-fix: a user key may not be named "admin"
def test_user_key_named_admin_is_rejected(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SYNQ_API_KEYS", "admin:sneaky-key,alice:alice-key")
    assert security.named_user_keys() == [("alice", "alice-key")]
    client = TestClient(app)
    run_id = client.post("/research", json={"query": "Compare Kubernetes vs Nomad"},
                         headers=AUTH_HEADERS).json()["run_id"]  # owned by "admin"
    assert client.get(f"/research/{run_id}", headers={"X-API-Key": "sneaky-key"}).status_code == 403
    assert client.get("/runs", headers={"X-API-Key": "sneaky-key"}).status_code == 403


# must-fix: versions, model names and years are not numeric ranges
@pytest.mark.parametrize("text", [
    "Compare Python 3.11 and 3.12",
    "GPT-4 and 5 benchmarks",
    "What changed between 2023-2024?",
    "Kubernetes 1.28 to 1.30 upgrade notes",
])
def test_non_quantities_are_not_ranges(text):
    assert extract_numeric_ranges(text) == []


def test_unit_on_either_side_still_parses():
    assert extract_numeric_ranges("a 20ms-80ms window") == [(20.0, 80.0, "ms")]
    assert extract_numeric_ranges("between 5 and 10 seconds") == [(5.0, 10.0, "seconds")]


def test_computed_evidence_does_not_unlock_the_heuristic_recommendation():
    fused = FusedKnowledge(topic="t", clusters={"Latency": [
        Evidence(claim="Latency matters.", source="doc", source_detail="d"),
        Evidence(claim="The midpoint of the 20–80 ms range is 50 ms.", source="computed", source_detail="m"),
    ]})
    assert _template_fallback(fused, requires_recommendation=True).recommendation == ""


# should-fix: a retry never repeats ANY earlier attempt's query
def test_retry_guard_checks_every_previous_attempt():
    state = PipelineState(query="q", run_id="r", agent_query="q extra")
    state.agent_attempts = [{"query": "q"}, {"query": "q extra"}]
    # unsupported claims that add no new terms -> augmented query == "q" (attempt 1)
    state.verification = VerificationResult(all_claims_supported=False, unsupported_claims=["supported evidence"])
    assert augment_query("q", state.verification.unsupported_claims) == "q"
    assert route_after_verify(state) == "reflect"


# should-fix: graph dedupe matches direct hits on single-sentence docs
def test_direct_and_graph_first_sentences_match_for_single_sentence_docs():
    from app.adapters.graph_store import first_sentence
    text = "Raft elects a leader with randomized timeouts."
    assert first_sentence(text) == "Raft elects a leader with randomized timeouts."
    assert not first_sentence(text).endswith("..")


# should-fix: verification_method is in the trace
def test_trace_records_verification_method(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    from app.adapters.trace_store import TraceStore
    from app.core.graph import run_pipeline
    state = run_pipeline("How should an AI agent manage long-term memory?", user_id="t")
    assert TraceStore().get(state.run_id)["verification_method"] == "heuristic_keyword"


# should-fix: delete removes memories before the job row
def test_delete_cleans_memories_before_removing_the_job(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    from app.adapters import memory_store
    client = TestClient(app, headers=AUTH_HEADERS)
    run_id = client.post("/research", json={"query": "Compare Kubernetes vs Nomad"}).json()["run_id"]

    def failing_remove(self, rid):
        raise RuntimeError("memory store down")
    monkeypatch.setattr(memory_store.MemoryStore, "remove_run", failing_remove)
    with pytest.raises(RuntimeError):
        client.delete(f"/research/{run_id}")
    # the run is still there, so the delete can simply be retried
    assert client.get(f"/research/{run_id}").status_code == 200
