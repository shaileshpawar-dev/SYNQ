"""
Vector store adapter interface.

Local dev / this sandbox: FAISS, in-process, zero external services.
Production: PgVectorStore, backed by the Postgres+pgvector container in
docker-compose.yml — **execution-verified in this build sandbox** via
the `pgserver` embedded-Postgres package (real Postgres 16 + real
pgvector extension, no Docker/root needed to test it), see
tests/test_phase4.py. Swapping requires no changes to agents.py or
graph.py — only the factory in get_vector_store() changes.
"""

from __future__ import annotations

import contextlib
import json
import os
import pickle
import re
import threading
from abc import ABC, abstractmethod
from collections.abc import Iterator
from pathlib import Path

import faiss
from sklearn.feature_extraction.text import HashingVectorizer, TfidfVectorizer


class VectorStore(ABC):
    @abstractmethod
    def add(self, doc_id: str, text: str, metadata: dict) -> None: ...

    @abstractmethod
    def search(self, query: str, k: int = 5) -> list[dict]: ...

    @abstractmethod
    def persist(self) -> None: ...

    @abstractmethod
    def all_docs(self) -> list[dict]: ...

    def add_many(self, items: list[tuple[str, str, dict]]) -> None:
        """(doc_id, text, metadata) tuples. Backends override this to index
        once for the whole batch (Phase 3: uploaded documents)."""
        for doc_id, text, metadata in items:
            self.add(doc_id, text, metadata)

    @abstractmethod
    def delete_where(self, field: str, value: str) -> int:
        """Deletes every doc whose metadata[field] == value; returns how many."""

    def docs_where(self, field: str, value: str) -> list[dict]:
        """Every doc whose metadata[field] == value (backends may filter
        in the database instead of loading everything)."""
        return [d for d in self.all_docs() if d["metadata"].get(field) == value]

    @contextlib.contextmanager
    def write_lock(self, key: str) -> Iterator[None]:
        """Serialises a read-check-write sequence for `key` across
        processes. A no-op for single-process backends (callers hold a
        process lock already); Postgres uses an advisory lock."""
        yield


class FaissVectorStore(VectorStore):
    """
    TF-IDF vectors + FAISS flat index. Deliberately simple (no embedding
    API call needed) so retrieval works offline in any environment.
    Swap the vectorizer for a real embedding model (Bedrock Titan /
    OpenAI / sentence-transformers) without touching the FAISS plumbing.
    """

    def __init__(self, persist_path: str = "data/vector_store.pkl", lazy_index: bool = False):
        """lazy_index (Phase 3 review): build the dense TF-IDF/FAISS index
        only when search() is first called. The uploaded-document store
        never calls search() (it uses parent-child matching), so it never
        pays for a dense matrix over every user's chunks."""
        self._path = Path(persist_path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._docs: list[dict] = []  # {id, text, metadata}
        self._vectorizer = TfidfVectorizer(stop_words="english")
        self._index: faiss.Index | None = None
        self._lazy = lazy_index
        self._stale = False
        if self._path.exists():
            self._load()

    def _changed(self) -> None:
        if self._lazy:
            self._index, self._stale = None, True
        else:
            self._rebuild_index()

    def add(self, doc_id: str, text: str, metadata: dict) -> None:
        self._docs.append({"id": doc_id, "text": text, "metadata": metadata})
        self._changed()

    def add_many(self, items: list[tuple[str, str, dict]]) -> None:
        self._docs.extend({"id": doc_id, "text": text, "metadata": metadata} for doc_id, text, metadata in items)
        self._changed()

    def delete_where(self, field: str, value: str) -> int:
        kept = [d for d in self._docs if d["metadata"].get(field) != value]
        removed = len(self._docs) - len(kept)
        if removed:
            self._docs = kept
            self._index = None
            self._changed()
        return removed

    def _rebuild_index(self) -> None:
        self._stale = False
        if not self._docs:
            return
        texts = [d["text"] for d in self._docs]
        matrix = self._vectorizer.fit_transform(texts).toarray().astype("float32")
        faiss.normalize_L2(matrix)
        dim = matrix.shape[1]
        self._index = faiss.IndexFlatIP(dim)
        self._index.add(matrix)
        self._matrix = matrix

    def search(self, query: str, k: int = 5) -> list[dict]:
        if self._stale:
            self._rebuild_index()
        if not self._docs or self._index is None:
            return []
        q_vec = self._vectorizer.transform([query]).toarray().astype("float32")
        faiss.normalize_L2(q_vec)
        k = min(k, len(self._docs))
        scores, idxs = self._index.search(q_vec, k)
        results = []
        for score, idx in zip(scores[0], idxs[0]):
            if idx == -1:
                continue
            doc = self._docs[idx]
            results.append({**doc, "score": float(score)})
        return results

    def persist(self) -> None:
        with open(self._path, "wb") as f:
            pickle.dump({"docs": self._docs}, f)

    def all_docs(self) -> list[dict]:
        return list(self._docs)

    def _load(self) -> None:
        with open(self._path, "rb") as f:
            data = pickle.load(f)
        self._docs = data["docs"]
        if self._docs:
            self._changed()


class PgVectorStore(VectorStore):
    """
    Real Postgres + pgvector backend. Execution-verified in this build
    sandbox against an embedded Postgres 16 with the pgvector extension
    (via the `pgserver` package — real SQL, real cosine-distance ANN
    query, no mocking) — see tests/test_phase4.py.

    Uses a fixed-dimension HashingVectorizer rather than TF-IDF: a
    pgvector column needs a fixed dimension, but TF-IDF's vocabulary
    (and therefore its vector width) grows as documents are added. This
    is a real architectural difference from FaissVectorStore, not a
    shortcut — swap HashingVectorizer for a real embedding model
    (Bedrock Titan, sentence-transformers) later without touching the
    SQL/pgvector plumbing below.
    """

    DIM = 512

    def __init__(self, dsn: str, table: str = "documents"):
        if not re.fullmatch(r"[a-z_]+", table):
            raise ValueError("table must be a plain lower-case identifier")
        self._table = table
        import psycopg
        from pgvector.psycopg import register_vector

        self._dsn = dsn
        # Phase 4 review: one connection is shared by every request thread
        # (get_document_vector_store caches the store). Every use of it holds
        # this lock, and write_lock holds it for its whole transaction, so no
        # other thread's query can run inside (or abort) that transaction.
        self._lock = threading.RLock()
        self._vectorizer = HashingVectorizer(n_features=self.DIM, alternate_sign=False, norm="l2")
        self._conn = psycopg.connect(dsn, autocommit=True)
        self._conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
        register_vector(self._conn)
        self._conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {table} (
                id TEXT PRIMARY KEY,
                text TEXT NOT NULL,
                metadata JSONB NOT NULL,
                embedding vector({self.DIM}) NOT NULL
            )
            """
        )
        # Phase 4 (A5): per-user listing/search and delete-by-document filter
        # on these metadata fields; index them so they don't scan the table.
        for field in ("user_id", "doc_id"):
            self._conn.execute(
                f"CREATE INDEX IF NOT EXISTS {table}_{field}_idx ON {table} ((metadata->>'{field}'))")

    def _embed(self, text: str):
        return self._vectorizer.transform([text]).toarray()[0].astype("float32")

    def add(self, doc_id: str, text: str, metadata: dict) -> None:
        with self._lock:
            emb = self._embed(text)
            self._conn.execute(
                f"INSERT INTO {self._table} (id, text, metadata, embedding) VALUES (%s, %s, %s, %s) "
                "ON CONFLICT (id) DO UPDATE SET text = EXCLUDED.text, "
                "metadata = EXCLUDED.metadata, embedding = EXCLUDED.embedding",
                (doc_id, text, json.dumps(metadata), emb),
            )

    def add_many(self, items: list[tuple[str, str, dict]]) -> None:
        """One transaction: a document is stored completely or not at all."""
        with self._lock:
            rows = [(doc_id, text, json.dumps(metadata), self._embed(text)) for doc_id, text, metadata in items]
            with self._conn.transaction(), self._conn.cursor() as cur:
                cur.executemany(
                    f"INSERT INTO {self._table} (id, text, metadata, embedding) VALUES (%s, %s, %s, %s) "
                    "ON CONFLICT (id) DO UPDATE SET text = EXCLUDED.text, "
                    "metadata = EXCLUDED.metadata, embedding = EXCLUDED.embedding",
                    rows,
                )

    @contextlib.contextmanager
    def write_lock(self, key: str) -> Iterator[None]:
        """A transaction holding pg_advisory_xact_lock(key): a second API
        task (another ECS container) doing the same check waits here.
        Writes inside it (add_many) become savepoints of this transaction."""
        with self._lock, self._conn.transaction():
            self._conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (key,))
            yield

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def search(self, query: str, k: int = 5) -> list[dict]:
        with self._lock:
            q_emb = self._embed(query)
            rows = self._conn.execute(
                "SELECT id, text, metadata, 1 - (embedding <=> %s) AS score "
                f"FROM {self._table} ORDER BY embedding <=> %s LIMIT %s",
                (q_emb, q_emb, k),
            ).fetchall()
            return [{"id": r[0], "text": r[1], "metadata": r[2], "score": float(r[3])} for r in rows]

    def persist(self) -> None:
        pass  # Postgres persists on write; nothing to flush

    def all_docs(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(f"SELECT id, text, metadata FROM {self._table}").fetchall()
            return [{"id": r[0], "text": r[1], "metadata": r[2]} for r in rows]

    def delete_where(self, field: str, value: str) -> int:
        with self._lock:
            cur = self._conn.execute(f"DELETE FROM {self._table} WHERE metadata->>%s = %s", (field, value))
            return cur.rowcount

    def docs_where(self, field: str, value: str) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(f"SELECT id, text, metadata FROM {self._table} WHERE metadata->>%s = %s",
                                      (field, value)).fetchall()
            return [{"id": r[0], "text": r[1], "metadata": r[2]} for r in rows]

def get_vector_store() -> VectorStore:
    backend = os.environ.get("VECTOR_STORE_BACKEND", "faiss")
    if backend == "faiss":
        return FaissVectorStore()
    if backend == "pgvector":
        dsn = os.environ.get("POSTGRES_DSN")
        if not dsn:
            raise RuntimeError("VECTOR_STORE_BACKEND=pgvector requires POSTGRES_DSN to be set")
        return PgVectorStore(dsn)
    raise NotImplementedError(f"VECTOR_STORE_BACKEND={backend} not implemented")


_DOC_STORES: dict[str, PgVectorStore] = {}
_DOC_STORES_LOCK = threading.Lock()


def reset_document_vector_store_cache() -> None:
    """Closes the cached pgvector document stores (tests, DSN changes)."""
    with _DOC_STORES_LOCK:
        for store in _DOC_STORES.values():
            with contextlib.suppress(Exception):
                store.close()
        _DOC_STORES.clear()


def get_document_vector_store() -> VectorStore:
    """Phase 3 (C): uploaded-document chunks live in the same kind of
    vector store as the built-in corpus (same VECTOR_STORE_BACKEND), but in
    their own namespace: a separate FAISS file or pgvector table. So the
    corpus seeding check and the corpus agents never see them.

    Phase 4 (A5): the pgvector store is created once per DSN and reused, so
    each request doesn't open (and leak) its own Postgres connection. The
    FAISS store is re-read from its file each time (that is its reload)."""
    backend = os.environ.get("VECTOR_STORE_BACKEND", "faiss")
    if backend == "faiss":
        return FaissVectorStore(persist_path="data/user_documents.pkl", lazy_index=True)
    if backend == "pgvector":
        dsn = os.environ.get("POSTGRES_DSN")
        if not dsn:
            raise RuntimeError("VECTOR_STORE_BACKEND=pgvector requires POSTGRES_DSN to be set")
        with _DOC_STORES_LOCK:
            store = _DOC_STORES.get(dsn)
            if store is None or store._conn.closed:
                store = _DOC_STORES[dsn] = PgVectorStore(dsn, table="user_documents")
            return store
    raise NotImplementedError(f"VECTOR_STORE_BACKEND={backend} not implemented")
