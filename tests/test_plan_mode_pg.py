"""Phase 3, item F on Postgres: plan-mode rows, approval and 24 h expiry."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

pgserver = pytest.importorskip("pgserver", reason="pgserver (embedded Postgres) is a dev-only test dependency")

from app.adapters.job_store import PLAN_EXPIRED_ERROR  # noqa: E402
from app.adapters.pg_stores import PostgresJobStore  # noqa: E402
from app.core.models import JobStatus  # noqa: E402


@pytest.fixture(scope="module")
def dsn(tmp_path_factory):
    server = pgserver.get_server(str(tmp_path_factory.mktemp("pgdata-plan")))
    yield server.get_uri()
    server.cleanup()


def test_approve_once_and_expire_after_24_hours(dsn):
    store = PostgresJobStore(dsn)
    store.create("p1", "q", "tester", status=JobStatus.AWAITING_APPROVAL, result={"plan_review": {"x": 1}})
    store.create("p2", "q", "tester", status=JobStatus.AWAITING_APPROVAL, result={"plan_review": {}})
    assert store.get("p1").result == {"plan_review": {"x": 1}}
    assert store.count_active() == 0                      # waiting plans don't hold slots

    assert store.approve("p1", {"plan_review": {"answers": {}}}) is True
    assert store.approve("p1", {}) is False                # already approved
    assert store.get("p1").status == JobStatus.QUEUED and store.count_active() == 1

    old = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat()
    store._conn.execute("UPDATE jobs SET created_at = %s WHERE run_id = 'p2'", (old,))
    store.recover_stale(30)
    assert store.get("p2").status == JobStatus.FAILED and store.get("p2").error == PLAN_EXPIRED_ERROR
