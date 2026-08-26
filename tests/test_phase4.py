"""
Phase 4 tests.

test_pgvector_store_* / test_postgres_memory_store_* / test_full_pipeline_on_real_postgres
run against a REAL embedded Postgres 16 with the REAL pgvector extension
(via the `pgserver` package) — not mocks. This genuinely execution-
verifies the pgvector/Postgres adapters without needing Docker or root,
upgrading them from "written but unverified" to "written and tested."

test_bedrock_* mock boto3's bedrock-runtime client, since no
bedrock-runtime.*.amazonaws.com endpoint is reachable from this sandbox
— these verify the request/response shape and factory wiring only, not
a live AWS call. That distinction is deliberate, not hidden.
"""

import io
import json
import os
import sys
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import pytest

pgserver = pytest.importorskip("pgserver", reason="pgserver (embedded Postgres) is a dev-only test dependency")

from app.adapters.llm import BedrockLLM, get_llm
from app.adapters.memory_store import PostgresMemoryStore
from app.adapters.vector_store import PgVectorStore
from app.core.seed_corpus import SEED_DOCS


@pytest.fixture(scope="module")
def real_postgres_dsn(tmp_path_factory):
    """Starts one real embedded Postgres instance for all Phase 4 tests
    in this module (module-scoped so we're not paying Postgres startup
    cost per test)."""
    data_dir = tmp_path_factory.mktemp("pgdata")
    server = pgserver.get_server(str(data_dir))
    yield server.get_uri()
    server.cleanup()


def test_pgvector_store_add_and_search_real_postgres(real_postgres_dsn):
    store = PgVectorStore(real_postgres_dsn)
    for doc in SEED_DOCS:
        store.add(doc["id"], doc["text"], {"title": doc["title"], "source_type": doc["source_type"]})

    hits = store.search("vector database pinecone faiss embeddings", k=3)
    assert hits
    assert all("score" in h for h in hits)
    assert len(store.all_docs()) == len(SEED_DOCS)


def test_pgvector_store_upsert_updates_existing_row(real_postgres_dsn):
    store = PgVectorStore(real_postgres_dsn)
    store.add("upsert_test", "original text about caching", {"source_type": "test"})
    store.add("upsert_test", "updated text about caching", {"source_type": "test"})
    docs = [d for d in store.all_docs() if d["id"] == "upsert_test"]
    assert len(docs) == 1
    assert docs[0]["text"] == "updated text about caching"


def test_postgres_memory_store_real_postgres(real_postgres_dsn):
    mem = PostgresMemoryStore(real_postgres_dsn)
    mem.record("run1", "user_pg", "compare architectures", "research", 0.8)
    mem.record("run2", "user_pg", "compare more architectures", "research", 0.75)
    mem.record("run3", "user_pg", "calculate latency", "math", 0.6)

    facts = mem.consolidate("user_pg")
    assert "research" in facts["dominant_intent"]

    profile = mem.get_semantic_profile("user_pg")
    assert profile["dominant_intent"] == facts["dominant_intent"]

    hints = mem.similar_past_queries("user_pg", "research")
    assert len(hints) == 2


def test_postgres_memory_store_semantic_memory_real_postgres(real_postgres_dsn):
    """Release-audit gap fix: SemanticMemory (Phase 3) had thorough
    SQLite coverage (tests/test_semantic_memory.py) but its
    PostgresMemoryStore counterpart — same interface, separate SQL —
    was never exercised at all, even under this module's existing real-
    Postgres test pattern. Mirrors test_semantic_memory.py's dedup/merge
    assertions against the real backend."""
    mem = PostgresMemoryStore(real_postgres_dsn)
    mem.upsert_semantic_memory(
        user_id="user_pg_sem", concept="Vector Search", statement="v1 statement",
        domain="comparison", source_run_id="run1", confidence=0.6,
        provenance=["arxiv_api"], related_concepts=[],
    )
    merged = mem.upsert_semantic_memory(
        user_id="user_pg_sem", concept="Vector Search", statement="v2 statement (newer)",
        domain="comparison", source_run_id="run2", confidence=0.9,
        provenance=["web_search_api"], related_concepts=["Knowledge Graph"],
    )
    assert merged.support_count == 2  # merged, not duplicated
    assert merged.statement == "v2 statement (newer)"
    assert merged.confidence == pytest.approx((0.6 + 0.9) / 2, abs=1e-6)
    assert set(merged.provenance) == {"arxiv_api", "web_search_api"}

    found = mem.retrieve_relevant_memories("user_pg_sem", "vector search performance", limit=5)
    assert len(found) == 1
    assert found[0].concept == "Vector Search"

    unrelated = mem.retrieve_relevant_memories("user_pg_sem", "completely unrelated topic xyz", limit=5)
    assert unrelated == []


def test_full_pipeline_on_real_postgres_backends(real_postgres_dsn, monkeypatch):
    """The strongest integration check: run the entire LangGraph pipeline
    with VECTOR_STORE_BACKEND=pgvector and MEMORY_STORE_BACKEND=postgres
    pointed at the real embedded Postgres, through the actual factory
    functions in graph.py — not calling the adapter classes directly."""
    monkeypatch.setenv("VECTOR_STORE_BACKEND", "pgvector")
    monkeypatch.setenv("MEMORY_STORE_BACKEND", "postgres")
    monkeypatch.setenv("POSTGRES_DSN", real_postgres_dsn)

    from app.core.graph import run_pipeline
    state = run_pipeline("Compare memory architectures for agents and recommend one", user_id="pg_integration_user")

    assert state.final_report_markdown
    assert state.reasoning is not None
    assert len(state.agent_results) >= 5


def test_bedrock_llm_request_shape_and_parsing():
    """Verifies BedrockLLM builds the correct request body and parses the
    documented response shape — mocked, since bedrock-runtime isn't
    reachable from this sandbox."""
    fake_response_body = json.dumps({
        "content": [{"type": "text", "text": "Bedrock-backed reasoning output."}],
        "usage": {"input_tokens": 120, "output_tokens": 45},
    }).encode()

    mock_client = MagicMock()
    mock_client.invoke_model.return_value = {"body": io.BytesIO(fake_response_body)}

    with patch("boto3.client", return_value=mock_client):
        llm = BedrockLLM(model_id="anthropic.claude-sonnet-4-6-v1:0", region="ap-south-1")
        result = llm.complete("system prompt", "user prompt", max_tokens=500)

    assert result == "Bedrock-backed reasoning output."
    assert llm.last_usage == {"input_tokens": 120, "output_tokens": 45}
    assert llm.name == "bedrock:anthropic.claude-sonnet-4-6-v1:0"

    call_kwargs = mock_client.invoke_model.call_args.kwargs
    sent_body = json.loads(call_kwargs["body"])
    assert sent_body["anthropic_version"] == "bedrock-2023-05-31"
    assert sent_body["messages"][0]["content"] == "user prompt"


def test_get_llm_dispatches_to_bedrock_when_configured(monkeypatch):
    monkeypatch.setenv("LLM_BACKEND", "bedrock")
    fake_response_body = json.dumps({"content": [], "usage": {}}).encode()
    mock_client = MagicMock()
    mock_client.invoke_model.return_value = {"body": io.BytesIO(fake_response_body)}

    with patch("boto3.client", return_value=mock_client):
        llm = get_llm()

    assert llm.name.startswith("bedrock:")


def test_get_llm_falls_back_to_stub_when_bedrock_unreachable(monkeypatch):
    monkeypatch.setenv("LLM_BACKEND", "bedrock")
    with patch("boto3.client", side_effect=Exception("no credentials configured")):
        llm = get_llm()
    assert llm.name == "stub:deterministic"
