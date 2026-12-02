"""Phase 3, item D on Postgres: run progress events in the job store."""

from __future__ import annotations

import pytest

pgserver = pytest.importorskip("pgserver", reason="pgserver (embedded Postgres) is a dev-only test dependency")

from app.adapters.pg_stores import PostgresJobStore  # noqa: E402


@pytest.fixture(scope="module")
def dsn(tmp_path_factory):
    server = pgserver.get_server(str(tmp_path_factory.mktemp("pgdata-events")))
    yield server.get_uri()
    server.cleanup()


def test_events_are_ordered_resumable_and_deleted_with_the_run(dsn):
    store = PostgresJobStore(dsn)
    store.create("pgev", "q", "tester")
    store.add_event("pgev", "stage_started", {"stage": "intent"})
    store.add_event("pgev", "stage_finished", {"stage": "intent", "duration_ms": 3})
    store.add_event("other", "stage_started", {"stage": "intent"})
    events = store.list_events("pgev")
    assert [(e["type"], e["data"]["stage"]) for e in events] == [("stage_started", "intent"), ("stage_finished", "intent")]
    assert store.list_events("pgev", after_seq=events[0]["seq"]) == events[1:]
    assert store.delete("pgev")
    assert store.list_events("pgev") == [] and len(store.list_events("other")) == 1
