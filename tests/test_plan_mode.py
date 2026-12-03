"""Phase 3, item F: plan mode with clarifying questions and plan approval."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.adapters.job_store import PLAN_EXPIRED_ERROR, JobStore
from app.core import clarify
from app.core.models import JobStatus
from tests.conftest import (
    AUTH_HEADERS,
    TEST_USER_KEY,
    USER_HEADERS,
    wait_for_completion,
)

BOB_HEADERS = {"X-API-Key": "bob-key"}
SPECIFIC = "Compare memory architectures for AI agents and recommend one for a support chatbot in 2026"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SYNQ_API_KEYS", f"tester:{TEST_USER_KEY},bob:bob-key")


@pytest.fixture
def main():
    return __import__("app.api.main", fromlist=["app"])


@pytest.fixture
def client(main):
    return TestClient(main.app)


def _plan(client, query=SPECIFIC, headers=USER_HEADERS):
    r = client.post("/research", json={"query": query, "mode": "plan"}, headers=headers)
    assert r.status_code == 202, r.text
    return r.json()


def _wait(client, run_id):
    with TestClient(client.app, headers=USER_HEADERS) as owner:
        return wait_for_completion(owner, run_id)


# --- heuristic questions ----------------------------------------------------------------------

@pytest.mark.parametrize("query, expect", [
    (SPECIFIC, 0),                                          # specific: no questions
    ("best database?", 3),                                  # short + "best" with no time frame
    ("What are the latest open source vector databases?", 1),  # "latest" with no time frame
    ("What are the latest vector databases in 2026?", 0),   # time frame given
    ("Which is the best vector database for a small team since 2024?", 0),
    ("Which is the best open source vector database right now?", 2),  # no scope, no time frame
])
def test_heuristic_questions(query, expect):
    questions, source = clarify.clarifying_questions(query)
    assert source == "heuristic" and len(questions) == expect
    assert [q["id"] for q in questions] == [f"q{i + 1}" for i in range(expect)]


def test_never_more_than_three_questions():
    assert len(clarify.heuristic_questions("best latest top?")) <= 3


class _FakeLLM:
    name = "claude:fake"

    def __init__(self, reply):
        self.reply = reply

    def complete(self, system, prompt, max_tokens=1500):
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def test_questions_come_from_a_real_llm_when_there_is_one():
    llm = _FakeLLM('Sure: {"questions": ["Which budget?", "Which region?", "Which team size?", "Extra?"]}')
    questions, source = clarify.clarifying_questions("best database?", llm=llm)
    assert source == "llm" and [q["question"] for q in questions] == ["Which budget?", "Which region?", "Which team size?"]


@pytest.mark.parametrize("reply", [RuntimeError("provider down"), "not json at all"])
def test_a_failing_llm_falls_back_to_the_heuristic(reply):
    questions, source = clarify.clarifying_questions("best database?", llm=_FakeLLM(reply))
    assert source == "heuristic" and len(questions) == 3


def test_the_stub_llm_is_not_treated_as_real():
    from app.adapters.llm import StubLLM
    assert clarify.clarifying_questions("best database?", llm=StubLLM())[1] == "heuristic"


def test_answers_are_appended_to_the_query():
    qs = [{"id": "q1", "question": "Which time frame?"}, {"id": "q2", "question": "Which criteria?"}]
    q = clarify.query_with_answers("best db?", qs, {"q1": "last 12 months", "q2": " "})
    assert q == "best db? (last 12 months)"  # answers only: question text would widen relevance
    assert clarify.query_with_answers("best db?", qs, {}) == "best db?"


# --- API ----------------------------------------------------------------------------------------

def test_default_mode_is_still_auto(client):
    job = client.post("/research", json={"query": SPECIFIC}, headers=USER_HEADERS).json()
    assert job["status"] in ("queued", "running", "completed")
    assert _wait(client, job["run_id"])["status"] == "completed"


def test_plan_mode_stops_after_planning(client):
    job = _plan(client, "best database?")
    assert job["status"] == "awaiting_approval"
    review = job["result"]["plan_review"]
    assert review["proposed_agents"] and review["plan"]["subtasks"]
    assert 1 <= len(review["clarifying_questions"]) <= 3 and review["question_source"] == "heuristic"
    # nothing ran: no stages, no events, still awaiting
    status = client.get(f"/research/{job['run_id']}/status", headers=USER_HEADERS).json()
    assert status["status"] == "awaiting_approval" and status["current_stage"] is None
    assert client.get(f"/research/{job['run_id']}/report", headers=USER_HEADERS).status_code == 409


def test_approve_runs_with_the_answers_and_chosen_agents(client):
    job = _plan(client, "best database?")
    review = job["result"]["plan_review"]
    chosen = review["proposed_agents"][:1]
    r = client.post(f"/research/{job['run_id']}/approve", headers=USER_HEADERS,
                    json={"answers": {"q1": "Postgres for analytics"}, "agents": chosen})
    assert r.status_code == 202, r.text
    assert _wait(client, job["run_id"])["status"] == "completed"
    result = client.get(f"/research/{job['run_id']}", headers=USER_HEADERS).json()["result"]
    assert {a["agent"] for a in result["agent_calls"]} == set(chosen)
    assert result["plan_review"]["answers"] == {"q1": "Postgres for analytics"}
    assert "Postgres for analytics" in result["plan_review"]["researched_query"]
    assert result["plan_review"]["approved_agents"] == chosen
    # approving again is a conflict
    assert client.post(f"/research/{job['run_id']}/approve", json={}, headers=USER_HEADERS).status_code == 409


@pytest.mark.parametrize("body", [
    {"agents": []},
    {"agents": ["made_up_agent"]},
    {"answers": {"q9": "x"}},
    {"answers": {"q1": "x" * 501}},
])
def test_approve_validation(client, body):
    job = _plan(client, "best database?")
    assert client.post(f"/research/{job['run_id']}/approve", json=body, headers=USER_HEADERS).status_code == 422
    assert client.get(f"/research/{job['run_id']}", headers=USER_HEADERS).json()["status"] == "awaiting_approval"


def test_approve_is_owner_only(client):
    job = _plan(client)
    assert client.post(f"/research/{job['run_id']}/approve", json={}).status_code == 401
    assert client.post(f"/research/{job['run_id']}/approve", json={}, headers=BOB_HEADERS).status_code == 404
    assert client.post(f"/research/{job['run_id']}/approve", json={}, headers=AUTH_HEADERS).status_code == 202


def test_a_normal_run_cannot_be_approved(client):
    run_id = client.post("/research", json={"query": SPECIFIC}, headers=USER_HEADERS).json()["run_id"]
    _wait(client, run_id)
    assert client.post(f"/research/{run_id}/approve", json={}, headers=USER_HEADERS).status_code == 409


def test_plans_count_against_the_cap_only_once_approved(client, monkeypatch):
    monkeypatch.setenv("MAX_CONCURRENT_JOBS", "1")
    store = JobStore()
    store.create("busy1", "q", "someone")                    # one queued run fills the cap
    plan = _plan(client)                                      # planning is still allowed
    r = client.post(f"/research/{plan['run_id']}/approve", json={}, headers=USER_HEADERS)
    assert r.status_code == 429                               # approving needs a free slot
    assert client.get(f"/research/{plan['run_id']}", headers=USER_HEADERS).json()["status"] == "awaiting_approval"
    store.mark_failed("busy1", "done")
    assert client.post(f"/research/{plan['run_id']}/approve", json={}, headers=USER_HEADERS).status_code == 202


def test_plan_creation_is_rate_limited(client, monkeypatch):
    monkeypatch.setenv("SYNQ_RATE_LIMIT", "1/60")
    codes = [client.post("/research", json={"query": SPECIFIC, "mode": "plan"}, headers=USER_HEADERS).status_code
             for _ in range(3)]
    assert 429 in codes


def _age(store: JobStore, run_id: str, hours: float) -> None:
    import sqlite3
    old = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    with sqlite3.connect("data/jobs.db") as conn:
        conn.execute("UPDATE jobs SET created_at = ? WHERE run_id = ?", (old, run_id))


def test_plans_expire_after_24_hours_through_stale_recovery(main):
    store = JobStore()
    store.create("old-plan", "q", "tester", status=JobStatus.AWAITING_APPROVAL, result={"plan_review": {}})
    store.create("new-plan", "q", "tester", status=JobStatus.AWAITING_APPROVAL, result={"plan_review": {}})
    _age(store, "old-plan", 25)
    _age(store, "new-plan", 23)           # older than the 30-min stale window, but not 24 h
    main.recover_stale_jobs()
    assert store.get("old-plan").status == JobStatus.FAILED and store.get("old-plan").error == PLAN_EXPIRED_ERROR
    assert store.get("new-plan").status == JobStatus.AWAITING_APPROVAL


def test_approving_an_expired_plan_is_refused(client):
    job = _plan(client)
    _age(JobStore(), job["run_id"], 25)
    r = client.post(f"/research/{job['run_id']}/approve", json={}, headers=USER_HEADERS)
    assert r.status_code == 409 and "24 hours" in r.json()["detail"]
    assert client.get(f"/research/{job['run_id']}", headers=USER_HEADERS).json()["status"] == "failed"


def test_approval_starts_the_queue_clock(client):
    """created_at becomes the approval time, so a plan approved hours later
    counts toward the cap and isn't recovered as stale straight away."""
    job = _plan(client)
    _age(JobStore(), job["run_id"], 5)
    client.post(f"/research/{job['run_id']}/approve", json={}, headers=USER_HEADERS)
    created = datetime.fromisoformat(client.get(f"/research/{job['run_id']}", headers=USER_HEADERS).json()["created_at"])
    assert datetime.now(timezone.utc) - created < timedelta(minutes=5)


def test_event_stream_of_a_waiting_plan_says_so_and_closes(client):
    job = _plan(client)
    with client.stream("GET", f"/research/{job['run_id']}/events", headers=USER_HEADERS) as r:
        body = r.read().decode()
    assert "event: awaiting_approval" in body


def test_dashboard_has_plan_review(main):
    from app.api.dashboard import DASHBOARD_HTML
    for needle in ("Review plan first", "awaiting_approval", "/approve", "renderPlanReview", "mode: 'plan'",
                   'type: \'checkbox\''):
        assert needle in DASHBOARD_HTML
