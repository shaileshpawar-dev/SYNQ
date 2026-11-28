"""Review items #28 (stale jobs recovered at startup) and #14 (deleting a
run removes its contribution to semantic memory)."""

from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.adapters.job_store import STALE_JOB_ERROR, JobStore, stale_job_minutes
from app.adapters.memory_store import MemoryStore
from app.api.main import app, recover_stale_jobs
from app.core.models import JobStatus
from tests.conftest import AUTH_HEADERS


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)


def _age(run_id: str, iso: str) -> None:
    with sqlite3.connect("data/jobs.db") as conn:
        conn.execute("UPDATE jobs SET created_at = ? WHERE run_id = ?", (iso, run_id))


# --- #28 -------------------------------------------------------------------------

def test_recover_stale_marks_only_old_active_jobs_failed(isolated):
    store = JobStore()
    store.create("old-queued", "q", "u")
    store.create("old-running", "q", "u")
    store.mark_running("old-running")
    store.create("fresh-running", "q", "u")
    store.mark_running("fresh-running")
    store.create("old-done", "q", "u")
    store.mark_completed("old-done", {"x": 1})
    for rid in ("old-queued", "old-running", "old-done"):
        _age(rid, "2000-01-01T00:00:00+00:00")

    assert recover_stale_jobs() == 2
    for rid in ("old-queued", "old-running"):
        job = store.get(rid)
        assert job.status == JobStatus.FAILED and job.error == STALE_JOB_ERROR
    assert store.get("fresh-running").status == JobStatus.RUNNING
    assert store.get("old-done").status == JobStatus.COMPLETED


def test_recovery_runs_at_app_startup(isolated):
    store = JobStore()
    store.create("stuck", "q", "u")
    store.mark_running("stuck")
    _age("stuck", "2000-01-01T00:00:00+00:00")
    with TestClient(app):  # runs the lifespan startup hook
        pass
    assert store.get("stuck").error == "interrupted by server restart"


def test_stale_job_minutes_default_and_override(monkeypatch):
    monkeypatch.delenv("STALE_JOB_MINUTES", raising=False)
    assert stale_job_minutes() == 30
    monkeypatch.setenv("STALE_JOB_MINUTES", "5")
    assert stale_job_minutes() == 5
    monkeypatch.setenv("STALE_JOB_MINUTES", "bad")
    assert stale_job_minutes() == 30


# --- #14 -------------------------------------------------------------------------

def _memory(store: MemoryStore, concept: str, run_id: str):
    return store.upsert_semantic_memory(user_id="u", concept=concept, statement=f"{concept} statement",
                                        domain="d", source_run_id=run_id, confidence=0.8,
                                        provenance=["doc"], related_concepts=[])


def test_remove_run_drops_run_id_and_orphaned_memories(isolated):
    store = MemoryStore()
    _memory(store, "Raft", "run-a")
    _memory(store, "Raft", "run-b")       # Raft now sourced from run-a and run-b
    _memory(store, "Paxos", "run-a")      # Paxos only from run-a
    store.record("run-a", "u", "q", "general_qa", 0.5)

    assert store.remove_run("run-a") == {"memories_updated": 1, "memories_deleted": 1}
    remaining = store.retrieve_relevant_memories("u", "raft paxos statement", limit=10)
    assert [m.concept for m in remaining] == ["Raft"]
    assert remaining[0].source_run_ids == ["run-b"]
    with sqlite3.connect("data/memory.db") as conn:
        assert conn.execute("SELECT COUNT(*) FROM episodes WHERE run_id = 'run-a'").fetchone()[0] == 0


def test_delete_route_cascades_to_memories(isolated):
    client = TestClient(app, headers=AUTH_HEADERS)
    run_id = client.post("/research", json={"query": "How should an AI agent manage long-term memory?"}).json()["run_id"]
    store = MemoryStore()
    before = [m for m in store.retrieve_relevant_memories("anonymous", "memory agent long term", limit=50)
              if run_id in m.source_run_ids]
    assert before, "the run should have consolidated at least one memory"
    assert client.delete(f"/research/{run_id}").status_code == 204
    after = [m for m in store.retrieve_relevant_memories("anonymous", "memory agent long term", limit=50)
             if run_id in m.source_run_ids]
    assert after == []
