"""
SYNQ release-readiness audit — direct JobStore unit tests.

JobStore was previously only exercised indirectly through the API layer
(tests/test_api_async.py), which never specifically asserted the
progress-never-decreases clamping in update_stage() — a real correctness
property (a verification retry revisits run_agents/bump_loop, whose
stage index is earlier than verify's) that deserves its own direct test
rather than relying on incidental coverage from full pipeline runs.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from app.adapters.job_store import JobStore
from app.core.models import JobStatus


def test_create_returns_queued_job(tmp_path):
    store = JobStore(db_path=str(tmp_path / "jobs.db"))
    job = store.create("run1", "compare X and Y", "alice")
    assert job.status == JobStatus.QUEUED
    assert job.progress == 0.0
    assert job.started_at is None
    assert job.result is None


def test_mark_running_sets_started_at(tmp_path):
    store = JobStore(db_path=str(tmp_path / "jobs.db"))
    store.create("run1", "q", "u")
    store.mark_running("run1")
    job = store.get("run1")
    assert job.status == JobStatus.RUNNING
    assert job.started_at is not None


def test_update_stage_computes_monotonic_progress(tmp_path):
    store = JobStore(db_path=str(tmp_path / "jobs.db"))
    store.create("run1", "q", "u")
    store.mark_running("run1")

    store.update_stage("run1", "intent")
    assert store.get("run1").progress == 0.1
    store.update_stage("run1", "plan")
    assert store.get("run1").progress == 0.2
    store.update_stage("run1", "verify")
    assert store.get("run1").progress == 0.6


def test_update_stage_progress_never_decreases_on_verification_retry(tmp_path):
    """A verification retry routes verify -> bump_loop -> run_agents again
    — run_agents' stage index (0.3) is earlier than verify's (0.6), so
    naive index-based progress would visibly regress. It must clamp."""
    store = JobStore(db_path=str(tmp_path / "jobs.db"))
    store.create("run1", "q", "u")
    store.mark_running("run1")

    store.update_stage("run1", "verify")
    assert store.get("run1").progress == 0.6

    store.update_stage("run1", "bump_loop")
    assert store.get("run1").progress == 0.7

    store.update_stage("run1", "run_agents")  # retry — earlier stage index
    assert store.get("run1").progress == 0.7, "progress must not decrease on a verification retry"

    store.update_stage("run1", "reflect")  # eventually moves forward again
    assert store.get("run1").progress == 0.8


def test_update_stage_unknown_stage_name_does_not_crash(tmp_path):
    store = JobStore(db_path=str(tmp_path / "jobs.db"))
    store.create("run1", "q", "u")
    store.update_stage("run1", "some_future_stage_not_in_the_canonical_list")
    job = store.get("run1")
    assert job.current_stage == "some_future_stage_not_in_the_canonical_list"
    assert job.progress == 0.0  # unknown stage contributes no progress, but doesn't error


def test_mark_completed_stores_result_and_sets_progress_full(tmp_path):
    store = JobStore(db_path=str(tmp_path / "jobs.db"))
    store.create("run1", "q", "u")
    store.mark_completed("run1", {"final_report_markdown": "# hi", "confidence": 0.8})
    job = store.get("run1")
    assert job.status == JobStatus.COMPLETED
    assert job.progress == 1.0
    assert job.completed_at is not None
    assert job.result == {"final_report_markdown": "# hi", "confidence": 0.8}


def test_mark_failed_stores_error_not_result(tmp_path):
    store = JobStore(db_path=str(tmp_path / "jobs.db"))
    store.create("run1", "q", "u")
    store.mark_failed("run1", "RuntimeError: boom")
    job = store.get("run1")
    assert job.status == JobStatus.FAILED
    assert job.error == "RuntimeError: boom"
    assert job.result is None
    assert job.completed_at is not None


def test_get_returns_none_for_unknown_run(tmp_path):
    store = JobStore(db_path=str(tmp_path / "jobs.db"))
    assert store.get("nonexistent") is None


def test_delete_removes_only_the_target_run(tmp_path):
    store = JobStore(db_path=str(tmp_path / "jobs.db"))
    store.create("run1", "q1", "u")
    store.create("run2", "q2", "u")

    assert store.delete("run1") is True
    assert store.get("run1") is None
    assert store.get("run2") is not None  # unrelated run untouched


def test_delete_returns_false_for_unknown_run(tmp_path):
    store = JobStore(db_path=str(tmp_path / "jobs.db"))
    store.create("run1", "q", "u")
    assert store.delete("nonexistent") is False
    assert store.get("run1") is not None  # a bad id must not touch anything else


def test_delete_is_safe_to_call_twice(tmp_path):
    store = JobStore(db_path=str(tmp_path / "jobs.db"))
    store.create("run1", "q", "u")
    assert store.delete("run1") is True
    assert store.delete("run1") is False  # already gone — not an error, just nothing to delete


def test_list_recent_breaks_created_at_ties_by_insertion_order(tmp_path):
    """N8: Windows' ~15 ms clock gives consecutive creates the same
    created_at; ordering must still be newest-inserted first."""
    import sqlite3
    db = tmp_path / "jobs.db"
    store = JobStore(db_path=str(db))
    for i in range(5):
        store.create(f"run{i}", f"query {i}", "u")
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE jobs SET created_at = '2026-11-28T00:00:00+00:00'")
    assert [j.run_id for j in store.list_recent(limit=5)] == ["run4", "run3", "run2", "run1", "run0"]


def test_list_recent_orders_newest_first_and_respects_limit(tmp_path):
    store = JobStore(db_path=str(tmp_path / "jobs.db"))
    for i in range(5):
        store.create(f"run{i}", f"query {i}", "u")
    recent = store.list_recent(limit=3)
    assert len(recent) == 3
    # Ordering ties on created_at are possible at sub-millisecond timer
    # resolution, so this checks limit+recency semantics without
    # depending on exact tie-breaking: the 2 oldest must be excluded,
    # and the most-recently-created must be first among what's returned.
    returned_ids = {j.run_id for j in recent}
    assert "run0" not in returned_ids
    assert "run1" not in returned_ids
    assert recent[0].run_id == "run4"
