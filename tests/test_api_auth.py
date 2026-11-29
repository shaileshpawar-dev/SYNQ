"""Review items #1, #2, #27: API-key auth, rate limit, concurrency cap and
bounded `limit` parameters. Read routes stay public in Phase 1."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.adapters.job_store import JobStore
from app.api import security
from app.api.main import app
from tests.conftest import AUTH_HEADERS, TEST_ADMIN_KEY, TEST_USER_KEY, USER_HEADERS

QUERY = {"query": "Compare Kubernetes vs Nomad"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # isolated data/ for job/trace stores
    return TestClient(app)


# --- auth ------------------------------------------------------------------

def test_post_without_key_is_401(client):
    resp = client.post("/research", json=QUERY)
    assert resp.status_code == 401
    assert resp.headers.get("www-authenticate") == "ApiKey"


def test_post_with_wrong_key_is_403(client):
    resp = client.post("/research", json=QUERY, headers={"X-API-Key": "not-a-real-key"})
    assert resp.status_code == 403


def test_post_with_user_key_is_accepted(client):
    resp = client.post("/research", json=QUERY, headers=USER_HEADERS)
    assert resp.status_code == 202, resp.text


def test_post_with_admin_key_is_accepted(client):
    resp = client.post("/research", json=QUERY, headers=AUTH_HEADERS)
    assert resp.status_code == 202, resp.text


def test_delete_without_key_is_401(client):
    run_id = client.post("/research", json=QUERY, headers=USER_HEADERS).json()["run_id"]
    assert client.delete(f"/research/{run_id}").status_code == 401


def test_delete_with_user_key_is_403_and_run_survives(client):
    run_id = client.post("/research", json=QUERY, headers=USER_HEADERS).json()["run_id"]
    assert client.delete(f"/research/{run_id}", headers=USER_HEADERS).status_code == 403
    assert client.get(f"/research/{run_id}", headers=USER_HEADERS).status_code == 200


def test_delete_with_admin_key_succeeds(client):
    run_id = client.post("/research", json=QUERY, headers=USER_HEADERS).json()["run_id"]
    assert client.delete(f"/research/{run_id}", headers=AUTH_HEADERS).status_code == 204
    assert client.get(f"/research/{run_id}", headers=AUTH_HEADERS).status_code == 404


def test_fail_closed_when_no_keys_configured(client, monkeypatch):
    monkeypatch.delenv("SYNQ_API_KEYS", raising=False)
    monkeypatch.delenv("SYNQ_ADMIN_API_KEY", raising=False)
    post = client.post("/research", json=QUERY, headers=AUTH_HEADERS)
    assert post.status_code == 503
    assert "auth not configured" in post.json()["detail"]
    assert client.delete("/research/whatever", headers=AUTH_HEADERS).status_code == 503


def test_delete_fails_closed_without_admin_key_even_if_user_keys_exist(client, monkeypatch):
    monkeypatch.delenv("SYNQ_ADMIN_API_KEY", raising=False)
    assert client.delete("/research/whatever", headers=USER_HEADERS).status_code == 503


def test_auth_disabled_flag_allows_unauthenticated_writes(client, monkeypatch):
    monkeypatch.delenv("SYNQ_API_KEYS", raising=False)
    monkeypatch.delenv("SYNQ_ADMIN_API_KEY", raising=False)
    monkeypatch.setenv("SYNQ_AUTH_DISABLED", "1")
    assert client.post("/research", json=QUERY).status_code == 202


def test_reads_need_a_key_but_health_and_dashboard_stay_public(client):
    # Phase 2 (#15) breaking change: run reads were public in Phase 1.
    assert client.get("/runs").status_code == 401
    assert client.get("/stats").status_code == 401
    assert client.get("/research/anything").status_code == 401
    assert client.get("/runs", headers=USER_HEADERS).status_code == 200
    assert client.get("/health").status_code == 200
    assert client.get("/dashboard").status_code == 200


def test_multiple_user_keys_are_accepted(client, monkeypatch):
    monkeypatch.setenv("SYNQ_API_KEYS", f"a:first-key, b:{TEST_USER_KEY} ,third-key")
    for key in ("first-key", TEST_USER_KEY, "third-key"):
        assert client.post("/research", json=QUERY, headers={"X-API-Key": key}).status_code == 202


def test_key_values_are_never_logged(client, caplog):
    caplog.set_level("DEBUG")
    client.post("/research", json=QUERY, headers={"X-API-Key": "wrong-secret-value"})
    client.post("/research", json=QUERY, headers=AUTH_HEADERS)
    for secret in ("wrong-secret-value", TEST_ADMIN_KEY, TEST_USER_KEY):
        assert secret not in caplog.text


# --- rate limit --------------------------------------------------------------

def test_rate_limit_returns_429_with_retry_after(client, monkeypatch):
    monkeypatch.setenv("SYNQ_RATE_LIMIT", "2/600")
    for _ in range(2):
        assert client.post("/research", json=QUERY, headers=USER_HEADERS).status_code == 202
    resp = client.post("/research", json=QUERY, headers=USER_HEADERS)
    assert resp.status_code == 429
    assert int(resp.headers["retry-after"]) >= 1
    assert "rate limit" in resp.json()["detail"]


def test_rate_limit_default_is_5_per_10_minutes(client, monkeypatch):
    monkeypatch.delenv("SYNQ_RATE_LIMIT", raising=False)
    assert security.rate_limit_setting() == (5, 600.0)
    for _ in range(5):
        assert client.post("/research", json=QUERY, headers=USER_HEADERS).status_code == 202
    assert client.post("/research", json=QUERY, headers=USER_HEADERS).status_code == 429


def test_rate_limit_uses_rightmost_forwarded_for_entry(client, monkeypatch):
    """The ALB appends the real peer address as the rightmost entry; a
    client can put anything on the left. Rotating the spoofable left-hand
    entry must not bypass the limit."""
    monkeypatch.setenv("SYNQ_RATE_LIMIT", "2/600")
    statuses = []
    for i in range(3):
        headers = {**USER_HEADERS, "X-Forwarded-For": f"10.0.0.{i}, 203.0.113.7"}
        statuses.append(client.post("/research", json=QUERY, headers=headers).status_code)
    assert statuses == [202, 202, 429]


def test_rate_limit_is_per_client_ip(client, monkeypatch):
    monkeypatch.setenv("SYNQ_RATE_LIMIT", "1/600")
    a = {**USER_HEADERS, "X-Forwarded-For": "203.0.113.1"}
    b = {**USER_HEADERS, "X-Forwarded-For": "203.0.113.2"}
    assert client.post("/research", json=QUERY, headers=a).status_code == 202
    assert client.post("/research", json=QUERY, headers=a).status_code == 429
    assert client.post("/research", json=QUERY, headers=b).status_code == 202


def test_unauthenticated_requests_do_not_consume_rate_limit(client, monkeypatch):
    monkeypatch.setenv("SYNQ_RATE_LIMIT", "1/600")
    for _ in range(3):
        assert client.post("/research", json=QUERY).status_code == 401
    assert client.post("/research", json=QUERY, headers=USER_HEADERS).status_code == 202


def test_sliding_window_expires_old_hits():
    limiter = security.SlidingWindowLimiter()
    assert limiter.hit("ip", 1, 10.0, now=100.0) is None
    assert limiter.hit("ip", 1, 10.0, now=105.0) == pytest.approx(5.0)
    assert limiter.hit("ip", 1, 10.0, now=110.5) is None


def test_invalid_rate_limit_setting_falls_back_to_default(monkeypatch):
    monkeypatch.setenv("SYNQ_RATE_LIMIT", "lots")
    assert security.rate_limit_setting() == (5, 600.0)


# --- concurrency cap ---------------------------------------------------------

def test_concurrency_cap_returns_429(client, monkeypatch, tmp_path):
    monkeypatch.setenv("MAX_CONCURRENT_JOBS", "2")
    store = JobStore()  # same data/jobs.db the API uses (cwd is tmp_path)
    store.create("busy1", "q", "u")
    store.create("busy2", "q", "u")
    store.mark_running("busy2")
    resp = client.post("/research", json=QUERY, headers=USER_HEADERS)
    assert resp.status_code == 429
    assert "in progress" in resp.json()["detail"]
    store.mark_failed("busy1", "test")
    assert client.post("/research", json=QUERY, headers=USER_HEADERS).status_code == 202


def test_stale_active_rows_do_not_hold_concurrency_slots(client, monkeypatch):
    """Rows stranded as queued/running by a crash must not lock everyone out."""
    import sqlite3
    monkeypatch.setenv("MAX_CONCURRENT_JOBS", "1")
    store = JobStore()
    store.create("stranded", "q", "u")
    store.mark_running("stranded")
    with sqlite3.connect("data/jobs.db") as conn:
        conn.execute("UPDATE jobs SET created_at = '2000-01-01T00:00:00+00:00' WHERE run_id = 'stranded'")
    assert client.post("/research", json=QUERY, headers=USER_HEADERS).status_code == 202


def test_concurrent_posts_cannot_exceed_the_cap(client, monkeypatch):
    """Count-then-create is atomic: with slow job creation, parallel POSTs
    still admit at most MAX_CONCURRENT_JOBS queued runs."""
    import threading
    import time

    from app.api import main as api_main

    monkeypatch.setenv("MAX_CONCURRENT_JOBS", "2")
    # Keep created jobs 'queued' (background task does nothing) and widen
    # the race window between counting and inserting.
    monkeypatch.setattr(api_main, "_execute_research_job", lambda *a, **k: None)
    real_count = JobStore.count_active

    def slow_count(self, *a, **k):
        n = real_count(self, *a, **k)
        time.sleep(0.05)
        return n
    monkeypatch.setattr(JobStore, "count_active", slow_count)

    statuses = []
    def post():
        statuses.append(client.post("/research", json=QUERY, headers=USER_HEADERS).status_code)
    threads = [threading.Thread(target=post) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert statuses.count(202) == 2
    assert statuses.count(429) == 4


def test_concurrency_cap_default_is_3(monkeypatch):
    monkeypatch.delenv("MAX_CONCURRENT_JOBS", raising=False)
    assert security.max_concurrent_jobs() == 3


# --- #27 bounded limit ---------------------------------------------------------

@pytest.mark.parametrize("path", ["/runs", "/stats"])
@pytest.mark.parametrize("bad", ["0", "-1", "101"])
def test_limit_out_of_range_is_422(client, path, bad):
    assert client.get(f"{path}?limit={bad}", headers=USER_HEADERS).status_code == 422


@pytest.mark.parametrize("path", ["/runs", "/stats"])
@pytest.mark.parametrize("good", ["1", "100"])
def test_limit_in_range_is_accepted(client, path, good):
    assert client.get(f"{path}?limit={good}", headers=USER_HEADERS).status_code == 200


def test_dashboard_html_embeds_no_api_key():
    from app.api.dashboard import DASHBOARD_HTML
    assert TEST_ADMIN_KEY not in DASHBOARD_HTML
    assert TEST_USER_KEY not in DASHBOARD_HTML
    assert "X-API-Key" in DASHBOARD_HTML
    assert "sessionStorage" in DASHBOARD_HTML


# --- #15 named keys and per-caller scoping ----------------------------------------

ALICE = {"X-API-Key": "alice-key"}
BOB = {"X-API-Key": "bob-key"}


@pytest.fixture
def two_users(client, monkeypatch):
    monkeypatch.setenv("SYNQ_API_KEYS", "alice:alice-key,bob:bob-key")
    a = client.post("/research", json={**QUERY, "user_id": "mallory"}, headers=ALICE).json()["run_id"]
    b = client.post("/research", json=QUERY, headers=BOB).json()["run_id"]
    return a, b


def test_key_name_is_the_user_id_and_overrides_the_body(client, two_users):
    a, _ = two_users
    assert client.get(f"/research/{a}", headers=ALICE).json()["user_id"] == "alice"


def test_runs_and_stats_only_show_the_callers_runs(client, two_users):
    a, b = two_users
    assert [r["run_id"] for r in client.get("/runs", headers=ALICE).json()] == [a]
    assert [r["run_id"] for r in client.get("/runs", headers=BOB).json()] == [b]
    assert client.get("/stats", headers=ALICE).json()["total_runs"] == 1


@pytest.mark.parametrize("suffix", ["", "/status", "/report", "/evidence", "/metrics", "/trace"])
def test_another_users_run_is_not_found(client, two_users, suffix):
    a, _ = two_users
    assert client.get(f"/research/{a}{suffix}", headers=BOB).status_code == 404
    assert client.get(f"/research/{a}{suffix}", headers=ALICE).status_code == 200


def test_admin_sees_every_run_and_can_act_for_a_user(client, two_users):
    a, b = two_users
    ids = {r["run_id"] for r in client.get("/runs", headers=AUTH_HEADERS).json()}
    assert {a, b} <= ids
    assert client.get(f"/research/{a}/report", headers=AUTH_HEADERS).status_code == 200
    run = client.post("/research", json={**QUERY, "user_id": "carol"}, headers=AUTH_HEADERS).json()
    assert run["user_id"] == "carol"
    assert client.post("/research", json=QUERY, headers=AUTH_HEADERS).json()["user_id"] == "admin"


def test_delete_stays_admin_only_even_for_the_owner(client, two_users):
    a, _ = two_users
    assert client.delete(f"/research/{a}", headers=ALICE).status_code == 403


def test_unnamed_key_entries_map_to_anonymous(client, monkeypatch):
    monkeypatch.setenv("SYNQ_API_KEYS", "legacy-key")
    run = client.post("/research", json=QUERY, headers={"X-API-Key": "legacy-key"}).json()
    assert run["user_id"] == "anonymous"


def test_named_key_parsing():
    import os
    from unittest.mock import patch
    with patch.dict(os.environ, {"SYNQ_API_KEYS": " alice:k1 , bob : k2 ,k3,:k4, eve:"}):
        assert security.named_user_keys() == [("alice", "k1"), ("bob", "k2"), ("anonymous", "k3"),
                                              ("anonymous", "k4")]


def test_dashboard_sends_the_key_on_reads():
    from app.api.dashboard import DASHBOARD_HTML
    assert "fetch(path, { headers: withApiKey({}) })" in DASHBOARD_HTML


# --- Phase 2b item 5: the limiter forgets idle clients ------------------------------

def test_limiter_evicts_clients_that_never_come_back():
    limiter = security.SlidingWindowLimiter()
    for i in range(500):
        limiter.hit(f"203.0.113.{i}", 5, 10.0, now=100.0)
    assert len(limiter._hits) == 500
    limiter.hit("198.51.100.1", 5, 10.0, now=111.0)  # a different client, one window later
    assert set(limiter._hits) == {"198.51.100.1"}


def test_limiter_eviction_never_frees_a_client_still_inside_its_window():
    limiter = security.SlidingWindowLimiter()
    limiter.hit("idle", 1, 10.0, now=100.0)
    limiter.hit("busy", 1, 10.0, now=108.0)
    limiter.hit("other", 1, 10.0, now=111.0)  # sweeps: "idle" has expired, "busy" has not
    assert set(limiter._hits) == {"busy", "other"}
    assert limiter.hit("busy", 1, 10.0, now=112.0) == pytest.approx(6.0)
