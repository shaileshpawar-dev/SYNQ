"""Phase 4 A5: the uploaded-document store on pgvector, production-ready.

Against a real embedded Postgres 16 + pgvector (pgserver), like
tests/test_documents_pg.py. Covers what the Phase 3 test did not:

  - per-user filtering through the HTTP API (list, search, get, delete);
  - both quotas, enforced inside one transaction with a per-user advisory
    lock (so two API tasks can't both pass the check);
  - a batch insert is all-or-nothing;
  - one connection per process, not one per request;
  - indexes for the user_id / doc_id filters.

Skips (with the reason) if pgserver or the pgvector extension is missing.
"""

from __future__ import annotations

import pytest

pgserver = pytest.importorskip("pgserver", reason="pgserver (embedded Postgres) is a dev-only test dependency")

from fastapi.testclient import TestClient  # noqa: E402

from app.adapters import document_store as ds  # noqa: E402
from app.adapters import vector_store as vs  # noqa: E402
from app.core.documents import DocumentError, extract  # noqa: E402
from tests.conftest import AUTH_HEADERS, USER_HEADERS  # noqa: E402


@pytest.fixture(scope="module")
def dsn(tmp_path_factory):
    server = pgserver.get_server(str(tmp_path_factory.mktemp("pgdata-docs-a5")))
    uri = server.get_uri()
    import psycopg

    try:
        with psycopg.connect(uri, autocommit=True) as conn:
            conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
    except psycopg.Error as e:
        server.cleanup()
        pytest.skip(f"pgvector extension is not available in this Postgres: {type(e).__name__}")
    yield uri
    server.cleanup()


@pytest.fixture
def pg_docs(dsn, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("VECTOR_STORE_BACKEND", "pgvector")
    monkeypatch.setenv("POSTGRES_DSN", dsn)
    getattr(vs, "reset_document_vector_store_cache", lambda: None)()  # absent before A5
    store = vs.get_document_vector_store()
    store._conn.execute("TRUNCATE user_documents")
    yield store
    getattr(vs, "reset_document_vector_store_cache", lambda: None)()  # absent before A5


def _txt(text: str):
    return extract(text.encode("utf-8"))


def test_one_connection_per_process_not_per_request(pg_docs):
    assert vs.get_document_vector_store() is pg_docs
    assert ds.get_document_store()._store is pg_docs
    store = ds.DocumentStore()
    store.add("alice", "a.txt", 5, _txt("Raft elects a leader."))
    assert store._store is pg_docs  # the write path's reload reuses it too


def test_filters_on_user_and_doc_are_indexed(pg_docs):
    rows = pg_docs._conn.execute(
        "SELECT indexdef FROM pg_indexes WHERE tablename = 'user_documents'").fetchall()
    defs = " ".join(r[0] for r in rows)
    assert "'user_id'" in defs and "'doc_id'" in defs


def test_batch_insert_is_all_or_nothing(pg_docs):
    good = ("ok:0", "fine", {"source_type": "user_document", "doc_id": "ok", "user_id": "u"})
    bad = ("ok:1", "\x00 NUL bytes are rejected by Postgres", {"source_type": "user_document",
                                                               "doc_id": "ok", "user_id": "u"})
    with pytest.raises(Exception):  # noqa: B017 — any database error
        pg_docs.add_many([good, bad])
    assert pg_docs.docs_where("doc_id", "ok") == []


def test_quotas_are_enforced_on_postgres(pg_docs, monkeypatch):
    store = ds.DocumentStore()
    monkeypatch.setattr(ds, "MAX_DOCUMENTS_PER_USER", 2)
    store.add("alice", "1.txt", 5, _txt("one"))
    store.add("alice", "2.txt", 5, _txt("two"))
    with pytest.raises(DocumentError) as e:
        store.add("alice", "3.txt", 5, _txt("three"))
    assert e.value.status == 413
    store.add("bob", "1.txt", 5, _txt("bob is not affected by alice's quota"))

    monkeypatch.setattr(ds, "MAX_DOCUMENTS_PER_USER", 50)
    monkeypatch.setattr(ds, "MAX_CHARS_PER_USER", 30)
    with pytest.raises(DocumentError):
        store.add("bob", "big.txt", 99, _txt("x" * 40))


def test_quota_check_holds_a_per_user_advisory_lock(pg_docs):
    """The check and the insert run in one transaction holding
    pg_advisory_xact_lock(user), so a second API task waits instead of
    passing the same check."""
    seen = []
    real = pg_docs.write_lock

    def spy(key):
        seen.append(key)
        return real(key)

    pg_docs.write_lock = spy
    ds.DocumentStore().add("carol", "c.txt", 5, _txt("carol's note"))
    assert seen == ["synq-documents:carol"]
    with pg_docs.write_lock("synq-documents:carol"):
        locks = pg_docs._conn.execute(
            "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND pid = pg_backend_pid()").fetchone()[0]
    assert locks == 1


def test_per_user_visibility_and_delete_through_the_api(pg_docs, monkeypatch):
    from app.api.main import app

    client = TestClient(app)
    up = client.post("/documents", headers=USER_HEADERS,
                     files={"file": ("mine.txt", b"Pgvector stores embeddings in Postgres tables.", "text/plain")})
    assert up.status_code == 201, up.text
    doc_id = up.json()["doc_id"]
    admin_doc = client.post("/documents", headers=AUTH_HEADERS,
                            files={"file": ("admin.txt", b"Admin-only runbook text.", "text/plain")}).json()

    mine = client.get("/documents", headers=USER_HEADERS).json()
    assert [d["filename"] for d in mine] == ["mine.txt"]  # never the admin's document
    assert {d["filename"] for d in client.get("/documents", headers=AUTH_HEADERS).json()} == {"mine.txt", "admin.txt"}
    assert client.delete(f"/documents/{admin_doc['doc_id']}", headers=USER_HEADERS).status_code == 404

    hits = ds.get_document_store().search("tester", "embeddings postgres")
    assert hits and {h["doc_id"] for h in hits} == {doc_id}

    assert client.delete(f"/documents/{doc_id}", headers=USER_HEADERS).status_code == 204
    assert client.get("/documents", headers=USER_HEADERS).json() == []
    assert pg_docs.docs_where("doc_id", doc_id) == []


def test_other_threads_wait_instead_of_joining_an_open_write_transaction(pg_docs):
    """Self-review: the process shares one connection. A read from another
    request thread must not run inside an upload's transaction (it would
    see uncommitted rows, and an error in it would abort the upload); it
    waits until the transaction ends."""
    import threading

    row = ("tx:0", "uncommitted text", {"source_type": "user_document", "doc_id": "tx", "user_id": "dave"})
    seen: list[int] = []
    reader = threading.Thread(target=lambda: seen.append(len(pg_docs.docs_where("doc_id", "tx"))))
    with pg_docs.write_lock("synq-documents:dave"):
        pg_docs.add_many([row])
        reader.start()
        reader.join(timeout=1.0)
        assert reader.is_alive(), "the reader ran inside the open write transaction"
    reader.join(timeout=10)
    assert seen == [1]  # it ran after the commit and saw the committed row
