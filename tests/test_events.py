"""Phase 3, item D: live progress over Server-Sent Events."""

from __future__ import annotations

import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from app.adapters.job_store import JobStore
from app.core import progress
from tests.conftest import (
    AUTH_HEADERS,
    TEST_USER_KEY,
    USER_HEADERS,
    wait_for_completion,
)

BOB_HEADERS = {"X-API-Key": "bob-key"}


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


def _parse(body: str) -> list[tuple[str, dict, str | None]]:
    """(event, data, id) for each SSE message in the body."""
    out = []
    for block in body.strip().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        out.append((fields["event"], json.loads(fields["data"]), fields.get("id")))
    return out


def _events(client, run_id, headers=USER_HEADERS, **kw):
    with client.stream("GET", f"/research/{run_id}/events", headers=headers, **kw) as r:
        assert r.status_code == 200, r.read()
        assert r.headers["content-type"].startswith("text/event-stream")
        return _parse(r.read().decode())


def _start(client, query="Compare memory architectures for AI agents and recommend one"):
    run_id = client.post("/research", json={"query": query}, headers=USER_HEADERS).json()["run_id"]
    with TestClient(client.app, headers=USER_HEADERS) as owner:
        wait_for_completion(owner, run_id)
    return run_id


def test_event_order_for_a_completed_run(client):
    events = _events(client, _start(client))
    kinds = [e[0] for e in events]
    assert kinds[-1] == "done" and kinds.count("done") == 1
    assert events[-1][1]["status"] == "completed"

    stages = [(k, d["stage"]) for k, d, _ in events if k.startswith("stage_")]
    # every stage is started then finished, never interleaved with another stage
    for i in range(0, len(stages), 2):
        assert stages[i][0] == "stage_started" and stages[i + 1] == ("stage_finished", stages[i][1])
    names = [s for k, s in stages if k == "stage_started"]
    assert names[:3] == ["intent", "plan", "run_agents"] and names[-1] == "report"

    # agents finish inside run_agents, one event per planned agent
    start = kinds.index("stage_started")
    ra_start = next(i for i, (k, d, _) in enumerate(events) if k == "stage_started" and d["stage"] == "run_agents")
    ra_end = next(i for i, (k, d, _) in enumerate(events) if k == "stage_finished" and d["stage"] == "run_agents")
    agents = [d for k, d, _ in events[ra_start:ra_end] if k == "agent_finished"]
    assert agents and start == 0
    assert all({"agent", "task_id", "success", "evidence_count"} <= set(a) for a in agents)
    assert not any(k == "agent_finished" for k, _, _ in events[:ra_start])

    ids = [int(i) for _, _, i in events if i is not None]
    assert ids == sorted(ids) and len(ids) == len(events) - 1  # the final event carries no id


def test_last_event_id_resumes(client):
    run_id = _start(client)
    full = _events(client, run_id)
    resume_from = full[4][2]
    rest = _events(client, run_id, headers={**USER_HEADERS, "Last-Event-ID": resume_from})
    assert rest == full[5:]


def test_failed_run_ends_with_failed(client, main, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("pipeline exploded")
    monkeypatch.setattr(main, "run_pipeline", boom)
    run_id = client.post("/research", json={"query": "anything at all"}, headers=USER_HEADERS).json()["run_id"]
    events = _events(client, run_id)
    assert events[-1][0] == "failed"
    assert "pipeline exploded" in events[-1][1]["error"]


def test_auth_and_ownership(client):
    run_id = _start(client)
    assert client.get(f"/research/{run_id}/events").status_code == 401
    assert client.get(f"/research/{run_id}/events", headers=BOB_HEADERS).status_code == 404
    assert client.get("/research/nope/events", headers=USER_HEADERS).status_code == 404
    assert _events(client, run_id, headers=AUTH_HEADERS)[-1][0] == "done"  # the admin sees every run


def test_live_stream_heartbeats_then_closes_when_the_run_finishes(client, main, monkeypatch):
    monkeypatch.setattr(main, "SSE_POLL_SECONDS", 0.01)
    monkeypatch.setattr(main, "SSE_HEARTBEAT_SECONDS", 0.05)
    store = JobStore()
    store.create("live1", "q", "tester")
    store.mark_running("live1")
    store.add_event("live1", "stage_started", {"stage": "intent"})

    def finish():
        time.sleep(0.3)
        store.add_event("live1", "stage_finished", {"stage": "intent", "duration_ms": 1})
        store.mark_completed("live1", {"quality_gate": {"passed": True}})
    threading.Thread(target=finish).start()

    events = _events(client, "live1")
    kinds = [k for k, _, _ in events]
    assert kinds[0] == "stage_started" and "heartbeat" in kinds
    assert kinds[-2:] == ["stage_finished", "done"]
    assert events[-1][1]["quality_passed"] is True


def test_stage_and_agent_events_come_from_the_pipeline():
    from app.core.graph import run_pipeline
    seen = []
    run_pipeline("Compare memory architectures for AI agents", run_id="evt1",
                 on_event=lambda kind, data: seen.append((kind, data)))
    assert seen[0] == ("stage_started", {"stage": "intent"})
    assert any(k == "agent_finished" for k, _ in seen)
    progress.emit("evt1", "stage_started", stage="x")  # the sink is gone after the run
    assert seen[-1][0] == "stage_finished"


def test_a_failing_sink_never_fails_the_run():
    from app.core.graph import run_pipeline

    def broken(kind, data):
        raise OSError("disk full")
    state = run_pipeline("Compare memory architectures for AI agents", run_id="evt2", on_event=broken)
    assert state.final_report_markdown


def test_deleting_a_run_removes_its_events():
    store = JobStore()
    store.create("gone", "q", "tester")
    store.add_event("gone", "stage_started", {"stage": "intent"})
    store.delete("gone")
    assert store.list_events("gone") == []


def test_dashboard_streams_with_fetch_and_keeps_polling_fallback():
    from app.api.dashboard import DASHBOARD_HTML
    for needle in ("/events", "getReader()", "text/event-stream", "TextDecoder", "pollHandle"):
        assert needle in DASHBOARD_HTML
    assert "new EventSource" not in DASHBOARD_HTML  # it can't send X-API-Key
