"""Review item #6 (and #14/#28 on Postgres): PostgresJobStore and
PostgresTraceStore against a real embedded Postgres (pgserver), the same way
tests/test_phase4.py tests the other Postgres adapters."""

from __future__ import annotations

import pytest

pgserver = pytest.importorskip("pgserver", reason="pgserver (embedded Postgres) is a dev-only test dependency")

from app.adapters.job_store import STALE_JOB_ERROR, get_job_store  # noqa: E402
from app.adapters.memory_store import PostgresMemoryStore  # noqa: E402
from app.adapters.pg_stores import PostgresJobStore, PostgresTraceStore  # noqa: E402
from app.adapters.trace_store import get_trace_store  # noqa: E402
from app.core.models import JobStatus  # noqa: E402


@pytest.fixture(scope="module")
def dsn(tmp_path_factory):
    server = pgserver.get_server(str(tmp_path_factory.mktemp("pgdata-stores")))
    yield server.get_uri()
    server.cleanup()


@pytest.fixture
def jobs(dsn):
    store = PostgresJobStore(dsn)
    store._conn.execute("TRUNCATE jobs")
    return store


def test_job_lifecycle_round_trips(jobs):
    jobs.create("r1", "q1", "alice")
    jobs.mark_running("r1")
    jobs.update_stage("r1", "fuse")
    jobs.update_stage("r1", "plan")  # progress never moves backwards
    job = jobs.get("r1")
    assert job.status == JobStatus.RUNNING and job.current_stage == "plan" and job.progress > 0.3
    jobs.mark_completed("r1", {"answer": 42}, error=None)
    job = jobs.get("r1")
    assert job.status == JobStatus.COMPLETED and job.result == {"answer": 42} and job.progress == 1.0
    assert jobs.delete("r1") is True and jobs.get("r1") is None and jobs.delete("r1") is False


def test_list_recent_scoping_ordering_and_active_count(jobs):
    for i in range(4):
        jobs.create(f"a{i}", "q", "alice")
    jobs.create("b0", "q", "bob")
    jobs._conn.execute("UPDATE jobs SET created_at = '2026-11-28T00:00:00+00:00'")  # force ties
    assert [j.run_id for j in jobs.list_recent(limit=10, user_id="alice")] == ["a3", "a2", "a1", "a0"]
    assert [j.run_id for j in jobs.list_recent(limit=10, user_id="bob")] == ["b0"]
    assert len(jobs.list_recent(limit=2)) == 2
    assert jobs.count_active() == 5
    assert jobs.count_active(max_age_minutes=1) == 0  # all rows are 'old' now


def test_recover_stale_on_postgres(jobs):
    jobs.create("stuck", "q", "u")
    jobs.mark_running("stuck")
    jobs.create("fresh", "q", "u")
    jobs._conn.execute("UPDATE jobs SET created_at = '2000-01-01T00:00:00+00:00' WHERE run_id = 'stuck'")
    assert jobs.recover_stale(30) == 1
    assert jobs.get("stuck").error == STALE_JOB_ERROR
    assert jobs.get("fresh").status == JobStatus.QUEUED


def test_schema_creation_is_idempotent(dsn):
    PostgresJobStore(dsn)
    PostgresJobStore(dsn)
    PostgresTraceStore(dsn)
    PostgresTraceStore(dsn)


def test_trace_store_records_and_reads_a_real_run(dsn, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    from app.core.graph import run_pipeline
    monkeypatch.setenv("TRACE_STORE_BACKEND", "postgres")
    monkeypatch.setenv("POSTGRES_DSN", dsn)
    state = run_pipeline("How should an AI agent manage long-term memory?", user_id="pg")
    trace = get_trace_store().get(state.run_id)
    assert trace["query"] == state.query
    assert trace["relevance"]["relevance_method"] == "lexical"
    assert isinstance(trace["agent_calls"], list) and trace["agent_calls"]
    assert any(r["run_id"] == state.run_id for r in get_trace_store().list_recent(limit=5))
    get_trace_store().delete(state.run_id)
    assert get_trace_store().get(state.run_id) is None


def test_api_uses_postgres_job_store_when_selected(dsn, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app.api.main import app
    from tests.conftest import AUTH_HEADERS, wait_for_completion
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("JOB_STORE_BACKEND", "postgres")
    monkeypatch.setenv("TRACE_STORE_BACKEND", "postgres")
    monkeypatch.setenv("POSTGRES_DSN", dsn)
    client = TestClient(app, headers=AUTH_HEADERS)
    run_id = client.post("/research", json={"query": "Compare Kubernetes vs Nomad"}).json()["run_id"]
    assert wait_for_completion(client, run_id)["status"] == "completed"
    assert isinstance(get_job_store(), PostgresJobStore)
    assert get_job_store().get(run_id).status == JobStatus.COMPLETED


def test_factories_require_a_dsn(monkeypatch):
    monkeypatch.delenv("POSTGRES_DSN", raising=False)
    monkeypatch.setenv("JOB_STORE_BACKEND", "postgres")
    monkeypatch.setenv("TRACE_STORE_BACKEND", "postgres")
    with pytest.raises(RuntimeError, match="POSTGRES_DSN"):
        get_job_store()
    with pytest.raises(RuntimeError, match="POSTGRES_DSN"):
        get_trace_store()


def test_postgres_memory_remove_run(dsn):
    store = PostgresMemoryStore(dsn)
    store._conn.execute("TRUNCATE semantic_memories")
    for concept, run in (("Raft", "run-a"), ("Raft", "run-b"), ("Paxos", "run-a")):
        store.upsert_semantic_memory(user_id="u", concept=concept, statement=f"{concept} statement",
                                     domain="d", source_run_id=run, confidence=0.8,
                                     provenance=["doc"], related_concepts=[])
    assert store.remove_run("run-a") == {"memories_updated": 1, "memories_deleted": 1}
    remaining = store.retrieve_relevant_memories("u", "raft paxos statement", limit=10)
    assert [m.concept for m in remaining] == ["Raft"] and remaining[0].source_run_ids == ["run-b"]
