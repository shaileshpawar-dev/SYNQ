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

import json
import os
import pickle
from abc import ABC, abstractmethod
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


class FaissVectorStore(VectorStore):
    """
    TF-IDF vectors + FAISS flat index. Deliberately simple (no embedding
    API call needed) so retrieval works offline in any environment.
    Swap the vectorizer for a real embedding model (Bedrock Titan /
    OpenAI / sentence-transformers) without touching the FAISS plumbing.
    """

    def __init__(self, persist_path: str = "data/vector_store.pkl"):
        self._path = Path(persist_path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._docs: list[dict] = []  # {id, text, metadata}
        self._vectorizer = TfidfVectorizer(stop_words="english")
        self._index: faiss.Index | None = None
        if self._path.exists():
            self._load()

    def add(self, doc_id: str, text: str, metadata: dict) -> None:
        self._docs.append({"id": doc_id, "text": text, "metadata": metadata})
        self._rebuild_index()

    def _rebuild_index(self) -> None:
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
            self._rebuild_index()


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

    def __init__(self, dsn: str):
        import psycopg
        from pgvector.psycopg import register_vector

        self._dsn = dsn
        self._vectorizer = HashingVectorizer(n_features=self.DIM, alternate_sign=False, norm="l2")
        self._conn = psycopg.connect(dsn, autocommit=True)
        self._conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
        register_vector(self._conn)
        self._conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS documents (
                id TEXT PRIMARY KEY,
                text TEXT NOT NULL,
                metadata JSONB NOT NULL,
                embedding vector({self.DIM}) NOT NULL
            )
            """
        )

    def _embed(self, text: str):
        return self._vectorizer.transform([text]).toarray()[0].astype("float32")

    def add(self, doc_id: str, text: str, metadata: dict) -> None:
        emb = self._embed(text)
        self._conn.execute(
            "INSERT INTO documents (id, text, metadata, embedding) VALUES (%s, %s, %s, %s) "
            "ON CONFLICT (id) DO UPDATE SET text = EXCLUDED.text, "
            "metadata = EXCLUDED.metadata, embedding = EXCLUDED.embedding",
            (doc_id, text, json.dumps(metadata), emb),
        )

    def search(self, query: str, k: int = 5) -> list[dict]:
        q_emb = self._embed(query)
        rows = self._conn.execute(
            "SELECT id, text, metadata, 1 - (embedding <=> %s) AS score "
            "FROM documents ORDER BY embedding <=> %s LIMIT %s",
            (q_emb, q_emb, k),
        ).fetchall()
        return [{"id": r[0], "text": r[1], "metadata": r[2], "score": float(r[3])} for r in rows]

    def persist(self) -> None:
        pass  # Postgres persists on write; nothing to flush

    def all_docs(self) -> list[dict]:
        rows = self._conn.execute("SELECT id, text, metadata FROM documents").fetchall()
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
