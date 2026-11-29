"""
SYNQ Phase 1 Remediation Tests:
- GraphStore initialization decoupling (ensuring graph is seeded even if vector store is populated)
- Strengthened claim verification (token count & ratio thresholds, empty evidence handling)
- Verification retry routing
- Provider failure error capture & secret sanitization
- Quality gate metadata and API job status transparency
"""

from __future__ import annotations

import os
import sys

from fastapi.testclient import TestClient

from tests.conftest import AUTH_HEADERS

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from app.adapters.graph_store import NetworkXGraphStore
from app.adapters.llm import LLM
from app.adapters.vector_store import FaissVectorStore
from app.core.graph import (
    MAX_VERIFICATION_LOOPS,
    _ensure_corpus_seeded,
    route_after_verify,
)
from app.core.models import (
    Evidence,
    FusedKnowledge,
    PipelineState,
    ReasoningOutput,
    VerificationResult,
)
from app.core.reasoning import _sanitize_error, reason
from app.core.verification import verify


class _FailingLLM(LLM):
    name = "gemini:gemini-3.6-flash"

    def complete(self, system: str, prompt: str, max_tokens: int = 1500) -> str:
        raise RuntimeError("GoogleAPIError: HTTP 503 UNAVAILABLE key=AIzaSySecretKey123456789")


# ---------------------------------------------------------------------------
# 1. GraphStore Initialization Decoupling
# ---------------------------------------------------------------------------

def test_graph_seeded_when_vector_store_already_populated(tmp_path):
    store = FaissVectorStore(persist_path=str(tmp_path / "vs.pkl"))
    # Pre-populate vector store so store.search("memory", k=1) succeeds
    store.add("doc_001", "Retrieval-Augmented Memory episodic store", {"title": "RAG Memory", "source_type": "paper"})
    store.persist()
    assert len(store.search("memory", k=1)) > 0

    # Create fresh empty graph
    graph = NetworkXGraphStore()
    assert graph.is_empty() is True

    # Run _ensure_corpus_seeded — graph must be seeded despite vector store being non-empty
    _ensure_corpus_seeded(store, graph)
    assert graph.is_empty() is False
    assert len(graph.g.nodes) > 0

    # Verify multi-hop search works in the newly seeded graph
    related = graph.related("memory", depth=2, limit=5)
    assert len(related) > 0
    assert any("title" in r for r in related)


def test_graph_store_is_empty_method():
    graph = NetworkXGraphStore()
    assert graph.is_empty() is True
    graph.add_doc("d1", "Test Doc", "salient keywords architecture retrieval", "paper")
    assert graph.is_empty() is False


# ---------------------------------------------------------------------------
# 2. Strengthened Claim Verification
# ---------------------------------------------------------------------------

def test_verification_rejects_unrelated_claims():
    # Evidence pool is about quantum computing qubits
    fused = FusedKnowledge(
        topic="Quantum Computing",
        clusters={
            "Hardware": [
                Evidence(
                    claim="Superconducting qubits exhibit coherence times exceeding 100 microseconds.",
                    source="arxiv", source_detail="quantum_paper_1", confidence=0.8,
                ),
            ],
        },
    )
    # Generic fallback claims about RAG / hallucination / debate
    reasoning = ReasoningOutput(
        claims=[
            "Hybrid retrieval combines dense embeddings with sparse lexical matching.",
            "Verification gates detect hallucination before delivery.",
            "Multi-agent debate surfaces trade-offs not obvious from single-model synthesis.",
            "Tree-of-thoughts exploration prevents local-minima reasoning failures.",
        ],
        model_used="template:deterministic",
    )
    result = verify(reasoning, fused)
    assert result.all_claims_supported is False
    assert len(result.unsupported_claims) > 0
    # Phase 2 (#8): notes now name the method; the keyword check is a heuristic.
    assert "share too few key terms" in result.notes
    assert result.verification_method == "heuristic_keyword"


def test_verification_accepts_well_grounded_claims():
    fused = FusedKnowledge(
        topic="Hybrid Retrieval",
        clusters={
            "Retrieval": [
                Evidence(
                    claim="Hybrid retrieval combines dense vector embeddings with sparse lexical bm25 matching.",
                    source="arxiv", source_detail="retrieval_paper", confidence=0.9,
                ),
                Evidence(
                    claim="Verification gates detect hallucination and ensure grounded claims before report generation.",
                    source="arxiv", source_detail="verification_paper", confidence=0.85,
                ),
            ],
        },
    )
    reasoning = ReasoningOutput(
        claims=[
            "Hybrid retrieval combines dense vector embeddings with sparse lexical matching.",
            "Verification gates detect hallucination before final generation.",
        ],
        model_used="gemini:gemini-3.6-flash",
    )
    result = verify(reasoning, fused)
    assert result.all_claims_supported is True
    assert len(result.unsupported_claims) == 0
    # Phase 2 (#8): the old note ("All claims trace back...") overstated a
    # keyword-overlap check; it now says consistent (heuristic), not verified.
    assert "consistent with the evidence (heuristic)" in result.notes
    assert "not verified" in result.notes
    assert result.verification_method == "heuristic_keyword"


def test_verification_handles_empty_evidence_safely():
    fused = FusedKnowledge(topic="Empty Topic", clusters={})
    reasoning = ReasoningOutput(
        claims=["Some speculative claim without any retrieved evidence."],
        model_used="gemini:gemini-3.6-flash",
    )
    result = verify(reasoning, fused)
    assert result.all_claims_supported is False
    assert len(result.unsupported_claims) == 1
    assert "No retrieved evidence available" in result.notes


def test_verification_handles_empty_claims_safely():
    fused = FusedKnowledge(
        topic="Topic",
        clusters={
            "C1": [Evidence(claim="Some fact here.", source="doc", source_detail="1")],
        },
    )
    reasoning = ReasoningOutput(claims=[], model_used="test")
    result = verify(reasoning, fused)
    # Phase 2b item 4: "nothing to check" used to count as "all supported",
    # which raised confidence on empty runs. It is now its own state.
    assert result.all_claims_supported is False
    assert result.no_claims is True
    assert len(result.unsupported_claims) == 0


# ---------------------------------------------------------------------------
# 3. Verification Retry Routing
# ---------------------------------------------------------------------------

def test_route_after_verify_retries_when_claims_unsupported():
    state = PipelineState(
        query="test query",
        verification=VerificationResult(all_claims_supported=False, unsupported_claims=["unsupported"]),
        verification_loops=0,
    )
    assert route_after_verify(state) == "retry"

    # When loop limit reached, give up gracefully to reflect
    state.verification_loops = MAX_VERIFICATION_LOOPS
    assert route_after_verify(state) == "reflect"


def test_route_after_verify_reflects_immediately_when_supported():
    state = PipelineState(
        query="test query",
        verification=VerificationResult(all_claims_supported=True, unsupported_claims=[]),
        verification_loops=0,
    )
    assert route_after_verify(state) == "reflect"


# ---------------------------------------------------------------------------
# 4. Error Sanitization & Provider Error Propagation
# ---------------------------------------------------------------------------

def test_error_sanitization_removes_secrets():
    raw_error = "Failed to call Gemini API at url?key=AIzaSyD-12345abcde&other=param with Bearer eyJhbGciOiJIUz"
    sanitized = _sanitize_error(raw_error)
    assert "AIzaSyD-12345abcde" not in sanitized
    assert "key=REDACTED" in sanitized
    assert "Bearer REDACTED" in sanitized


def test_reasoning_captures_sanitized_provider_error():
    fused = FusedKnowledge(
        topic="RAG architectures",
        clusters={
            "Vector": [Evidence(claim="Vector stores retrieve similar embeddings.", source="doc", source_detail="1")],
        },
    )
    failing_llm = _FailingLLM()
    out = reason(fused, requires_recommendation=False, llm=failing_llm)

    assert "failed" in out.model_used
    assert out.provider_error is not None
    assert "RuntimeError" in out.provider_error
    assert "503 UNAVAILABLE" in out.provider_error
    assert "AIzaSySecretKey123456789" not in out.provider_error
    assert "key=REDACTED" in out.provider_error


# ---------------------------------------------------------------------------
# 5. Quality Gate & API Job Status Contract
# ---------------------------------------------------------------------------

def test_api_status_reports_quality_passed_on_degraded_run(tmp_path, monkeypatch):
    from app.api.main import app, get_job_store
    from tests.conftest import wait_for_completion

    monkeypatch.chdir(tmp_path)
    client = TestClient(app, headers=AUTH_HEADERS)

    # Patch get_llm to return the failing LLM
    failing_llm = _FailingLLM()
    monkeypatch.setattr("app.adapters.llm.get_llm", lambda: failing_llm)
    monkeypatch.setattr("app.core.graph.get_llm", lambda: failing_llm)
    monkeypatch.setattr("app.api.main.get_llm", lambda: failing_llm)

    resp = client.post("/research", json={"query": "Compare RAG vs GraphRAG"})
    assert resp.status_code == 202
    run_id = resp.json()["run_id"]

    status = wait_for_completion(client, run_id)
    assert status["status"] == "completed"
    # error is recorded transparently
    assert status["error"] is not None
    assert "503 UNAVAILABLE" in status["error"]
    assert "AIzaSySecretKey123456789" not in status["error"]
    # quality_passed is explicitly False
    assert status["quality_passed"] is False

    # Check job details directly
    job = get_job_store().get(run_id)
    assert job is not None
    assert job.error is not None
    assert "quality_gate" in job.result
    qg = job.result["quality_gate"]
    assert qg["passed"] is False
    assert qg["llm_inference_succeeded"] is False
    assert qg["workflow_completed"] is True
    assert "503 UNAVAILABLE" in qg["provider_error"]
