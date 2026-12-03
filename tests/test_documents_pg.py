"""Phase 3, item C on Postgres: uploaded-document chunks in their own
pgvector table, with batch insert and delete by doc_id, against a real
embedded Postgres (pgserver) like tests/test_phase4.py."""

from __future__ import annotations

import pytest

pgserver = pytest.importorskip("pgserver", reason="pgserver (embedded Postgres) is a dev-only test dependency")

from app.adapters.document_store import DocumentStore  # noqa: E402
from app.adapters.vector_store import PgVectorStore, get_document_vector_store  # noqa: E402
from app.core.documents import extract  # noqa: E402


@pytest.fixture(scope="module")
def dsn(tmp_path_factory):
    server = pgserver.get_server(str(tmp_path_factory.mktemp("pgdata-docs")))
    yield server.get_uri()
    server.cleanup()


def test_document_table_is_separate_from_the_corpus(dsn, monkeypatch):
    monkeypatch.setenv("VECTOR_STORE_BACKEND", "pgvector")
    monkeypatch.setenv("POSTGRES_DSN", dsn)
    docs = get_document_vector_store()
    assert isinstance(docs, PgVectorStore) and docs._table == "user_documents"
    corpus = PgVectorStore(dsn)
    corpus._conn.execute("TRUNCATE documents")
    docs._conn.execute("TRUNCATE user_documents")
    corpus.add("seed", "corpus text", {"source_type": "internal_doc"})

    store = DocumentStore(docs)
    meta = store.add("alice", "a.txt", 10, extract(b"Raft elects a leader. Raft replicates a log."))
    store.add("bob", "b.txt", 10, extract(b"Paxos uses ballots."))
    assert [x["filename"] for x in store.list("alice")] == ["a.txt"]
    assert store.search("alice", "raft leader")[0]["doc_id"] == meta["doc_id"]
    assert store.delete(meta["doc_id"]) == 1
    assert [x["filename"] for x in store.list(None)] == ["b.txt"]
    assert [d["id"] for d in corpus.all_docs()] == ["seed"]  # the corpus table is untouched


def test_table_name_must_be_a_plain_identifier(dsn):
    with pytest.raises(ValueError):
        PgVectorStore(dsn, table="documents; DROP TABLE x")
