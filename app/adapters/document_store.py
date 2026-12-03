"""
User document store (Phase 3, item C).

Uploaded documents are kept as chunks in the document vector store
(app/adapters/vector_store.get_document_vector_store): one entry per
parent chunk, with source_type "user_document" and the owner's user_id
and the doc_id in its metadata. The document list is derived from those
chunks, so there is no second table to keep in step.

Visibility: a user sees and searches only their own documents. The admin
(user_id "admin", the identity of SYNQ_ADMIN_API_KEY) sees all of them.

Writes (add, delete) reload the store from its backend inside one lock and
persist before releasing it, so two uploads in flight can't overwrite each
other's chunks (the FAISS backend is a single pickle file). Each user has
a quota (MAX_DOCUMENTS_PER_USER documents, MAX_CHARS_PER_USER characters
of text), so one key can't grow the store without bound.

Production should use pgvector (VECTOR_STORE_BACKEND=pgvector): the FAISS
file lives on the container's disk and is lost on every redeploy, and its
process lock does not cover a second ECS task. On pgvector the quota check
and the insert run in one transaction holding a per-user advisory lock
(VectorStore.write_lock), and a document's chunks go in all or nothing.
"""

from __future__ import annotations

import threading
import uuid
from datetime import datetime, timezone

from app.adapters.vector_store import VectorStore, get_document_vector_store
from app.core.documents import DocumentError, ExtractedDocument, chunk_text
from app.core.parent_child import (
    build_child_index,
    compress_evidence_text,
    search_children,
)

SOURCE_TYPE = "user_document"
# Same identity as app.api.security.ADMIN_NAME (core can't import the API layer).
ADMIN_USER_ID = "admin"
_DOC_FIELDS = ("doc_id", "user_id", "filename", "kind", "size_bytes", "pages", "chars", "chunks",
               "truncated", "uploaded_at")
_LOCK = threading.Lock()
MAX_DOCUMENTS_PER_USER = 50
MAX_CHARS_PER_USER = 5_000_000


class DocumentStore:
    def __init__(self, store: VectorStore | None = None):
        # An injected store is used as is; otherwise every write reloads
        # from the backend under the lock (see the module docstring).
        self._factory = None if store is not None else get_document_vector_store
        self._store = store or get_document_vector_store()

    def _reload(self) -> None:
        if self._factory is not None:
            self._store = self._factory()

    def add(self, user_id: str, filename: str, size_bytes: int, doc: ExtractedDocument) -> dict:
        with _LOCK:
            self._reload()
            with self._store.write_lock(f"synq-documents:{user_id}"):
                mine = self.list(user_id)
                if len(mine) >= MAX_DOCUMENTS_PER_USER:
                    raise DocumentError(413, f"document quota reached: at most {MAX_DOCUMENTS_PER_USER} "
                                             "documents per user; delete one first")
                if sum(d["chars"] or 0 for d in mine) + len(doc.text) > MAX_CHARS_PER_USER:
                    raise DocumentError(413, f"storage quota reached: at most {MAX_CHARS_PER_USER:,} characters "
                                             "of text per user; delete a document first")
                return self._add_locked(user_id, filename, size_bytes, doc)

    def _add_locked(self, user_id: str, filename: str, size_bytes: int, doc: ExtractedDocument) -> dict:
        doc_id = uuid.uuid4().hex[:12]
        chunks = chunk_text(doc.text)
        meta = {
            "source_type": SOURCE_TYPE, "doc_id": doc_id, "user_id": user_id, "filename": filename,
            "title": filename, "kind": doc.kind, "size_bytes": size_bytes, "pages": doc.pages,
            "chars": len(doc.text), "chunks": len(chunks), "truncated": doc.truncated,
            "uploaded_at": datetime.now(timezone.utc).isoformat(),
        }
        items = [(f"{doc_id}:{i}", text, {**meta, "chunk_index": i}) for i, text in enumerate(chunks)]
        self._store.add_many(items)
        self._store.persist()
        return {k: meta[k] for k in _DOC_FIELDS}

    def _chunks(self, user_id: str | None) -> list[dict]:
        """user_id None = every user's chunks."""
        docs = self._store.all_docs() if user_id is None else self._store.docs_where("user_id", user_id)
        return [d for d in docs if d["metadata"].get("source_type") == SOURCE_TYPE]

    def list(self, user_id: str | None) -> list[dict]:
        docs: dict[str, dict] = {}
        for chunk in self._chunks(user_id):
            meta = chunk["metadata"]
            docs.setdefault(meta["doc_id"], {k: meta.get(k) for k in _DOC_FIELDS})
        return sorted(docs.values(), key=lambda d: d["uploaded_at"] or "", reverse=True)

    def get(self, doc_id: str) -> dict | None:
        return next((d for d in self.list(None) if d["doc_id"] == doc_id), None)

    def delete(self, doc_id: str) -> int:
        with _LOCK:
            self._reload()
            removed = self._store.delete_where("doc_id", doc_id)
            self._store.persist()
        return removed

    def has_documents(self, user_id: str) -> bool:
        return bool(self._chunks(None if user_id == ADMIN_USER_ID else user_id))

    def search(self, user_id: str, query: str, k: int = 5) -> list[dict]:
        """Parent-child retrieval (app/core/parent_child.py) over this user's
        chunks only (all chunks for the admin): sentence-level children are
        matched, and each hit carries its parent chunk, compressed to the
        two sentences most relevant to the query."""
        parents = self._chunks(None if user_id == ADMIN_USER_ID else user_id)
        if not parents:
            return []
        lookup = {p["id"]: p for p in parents}
        hits, seen_parents = [], set()
        for hit in search_children(query, build_child_index(parents), lookup, k=k * 3):
            if hit["parent_id"] in seen_parents:
                continue
            seen_parents.add(hit["parent_id"])
            excerpt, _ = compress_evidence_text(query, hit["parent_text"], max_sentences=2)
            meta = hit["metadata"]
            hits.append({"doc_id": meta["doc_id"], "filename": meta["filename"], "chunk_index": meta["chunk_index"],
                         "matched_sentence": hit["matched_sentence"], "excerpt": excerpt, "score": hit["score"]})
            if len(hits) == k:
                break
        return hits


def get_document_store() -> DocumentStore:
    return DocumentStore()
