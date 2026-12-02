"""Phase 3, item C: uploading your own documents as a private knowledge base."""

from __future__ import annotations

import io
import os

import pytest
from fastapi.testclient import TestClient

from app.adapters.document_store import DocumentStore
from app.adapters.vector_store import FaissVectorStore
from app.core import documents as d
from app.core import relevance
from app.core.models import AgentResult, Evidence
from tests.conftest import AUTH_HEADERS, TEST_USER_KEY, USER_HEADERS

BOB_HEADERS = {"X-API-Key": "bob-key"}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SYNQ_API_KEYS", f"tester:{TEST_USER_KEY},bob:bob-key")


@pytest.fixture
def client():
    return TestClient(__import__("app.api.main", fromlist=["app"]).app)


# --- sample files ---------------------------------------------------------------------

def _docx(*paragraphs: str, table: list[list[str]] | None = None) -> bytes:
    import docx
    document = docx.Document()
    for p in paragraphs:
        document.add_paragraph(p)
    if table:
        t = document.add_table(rows=len(table), cols=len(table[0]))
        for r, row in enumerate(table):
            for c, value in enumerate(row):
                t.cell(r, c).text = value
    buf = io.BytesIO()
    document.save(buf)
    return buf.getvalue()


def _pdf(*pages: str) -> bytes:
    from fpdf import FPDF
    pdf = FPDF()
    for text in pages:
        pdf.add_page()
        pdf.set_font("helvetica", size=12)
        pdf.multi_cell(0, 10, text)
    return bytes(pdf.output())


def _blank_pdf(pages: int, password: str | None = None) -> bytes:
    from pypdf import PdfWriter
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=200, height=200)
    if password:
        writer.encrypt(password)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


# --- type detection and extraction -----------------------------------------------------

def test_type_comes_from_the_bytes_not_the_name():
    assert d.detect_kind(_pdf("hello")) == "pdf"
    assert d.detect_kind(_docx("hello")) == "docx"
    assert d.detect_kind("# Notes\nplain *markdown* é".encode()) == "text"


@pytest.mark.parametrize("data", [
    b"\x89PNG\r\n\x1a\n" + b"\x00" * 20,   # an image
    b"MZ\x90\x00\x03\x00",                   # an executable
    "caf\xe9".encode("latin-1"),             # not UTF-8
])
def test_unsupported_bytes_are_rejected(data):
    with pytest.raises(d.DocumentError) as e:
        d.detect_kind(data)
    assert e.value.status == 415


def test_a_zip_that_is_not_docx_is_rejected():
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("xl/workbook.xml", "<x/>")
    with pytest.raises(d.DocumentError) as e:
        d.detect_kind(buf.getvalue())
    assert e.value.status == 415


def test_pdf_text_and_page_count():
    doc = d.extract(_pdf("Raft elects a leader.", "Paxos uses ballots."))
    assert doc.kind == "pdf" and doc.pages == 2
    assert "Raft elects a leader." in doc.text and "Paxos uses ballots." in doc.text


def test_docx_paragraphs_and_tables():
    doc = d.extract(_docx("Quarterly memo.", table=[["Region", "Revenue"], ["EU", "12"]]))
    assert doc.kind == "docx"
    assert "Quarterly memo." in doc.text and "Region | Revenue" in doc.text and "EU | 12" in doc.text


def test_text_bom_and_crlf():
    doc = d.extract("\ufeffline one\r\nline two".encode())
    assert doc.text == "line one\nline two" and doc.pages is None


def test_size_limit():
    with pytest.raises(d.DocumentError) as e:
        d.extract(b"a" * (d.MAX_UPLOAD_BYTES + 1))
    assert e.value.status == 413


def test_page_limit():
    with pytest.raises(d.DocumentError, match="301 pages") as e:
        d.extract(_blank_pdf(301))
    assert e.value.status == 422


def test_encrypted_pdf_is_rejected():
    with pytest.raises(d.DocumentError, match="encrypted") as e:
        d.extract(_blank_pdf(1, password="pw"))
    assert e.value.status == 422


def test_no_text_is_rejected():
    with pytest.raises(d.DocumentError, match="no extractable text"):
        d.extract(_blank_pdf(1))


def test_text_is_capped_at_two_million_characters():
    doc = d.extract(b"word " * 400_100)
    assert doc.truncated and len(doc.text) == d.MAX_TEXT_CHARS


def test_chunks_respect_the_size_and_keep_all_text():
    text = "\n\n".join(f"Paragraph {i}. " + "Sentence here. " * 30 for i in range(10))
    chunks = d.chunk_text(text, max_chars=500)
    assert all(len(c) <= 500 for c in chunks)
    assert " ".join(" ".join(c.split()) for c in chunks).count("Sentence here.") == 300
    assert d.chunk_text("x" * 1300, max_chars=500) == ["x" * 500, "x" * 500, "x" * 300]


@pytest.mark.parametrize("raw, shown", [
    ("../../etc/passwd", "passwd"), ("C:\\Users\\me\\plan.pdf", "plan.pdf"),
    ("re\x00port\n.txt", "report.txt"), ("", "untitled"), ("a" * 300, "a" * 120),
])
def test_display_name_is_never_a_path(raw, shown):
    assert d.safe_display_name(raw) == shown


# --- vector store additions --------------------------------------------------------------

def test_faiss_add_many_and_delete_where(tmp_path):
    store = FaissVectorStore(persist_path=str(tmp_path / "v.pkl"))
    store.add_many([("a:0", "raft leader election", {"doc_id": "a"}),
                    ("a:1", "raft log replication", {"doc_id": "a"}),
                    ("b:0", "paxos ballots", {"doc_id": "b"})])
    assert store.search("raft", k=1)[0]["id"].startswith("a:")
    assert store.delete_where("doc_id", "a") == 2
    assert [x["id"] for x in store.all_docs()] == ["b:0"]
    assert store.delete_where("doc_id", "b") == 1 and store.search("paxos") == []


# --- API ----------------------------------------------------------------------------------

def _upload(client, headers, name="notes.txt", data=b"Zanzibar uses relation tuples for consistent authorization checks."):
    return client.post("/documents", headers=headers, files={"file": (name, data, "application/octet-stream")})


def test_upload_requires_a_key(client):
    assert _upload(client, {}).status_code == 401


def test_upload_list_and_isolation(client):
    r = _upload(client, USER_HEADERS, name="../zanzibar.txt")
    assert r.status_code == 201, r.text
    doc = r.json()
    assert doc["filename"] == "zanzibar.txt" and doc["kind"] == "text" and doc["user_id"] == "tester"
    assert doc["chunks"] == 1 and doc["pages"] is None
    _upload(client, BOB_HEADERS, name="bob.md", data=b"# Bob\nBob's private roadmap mentions Zanzibar too.")

    mine = client.get("/documents", headers=USER_HEADERS).json()
    assert [x["filename"] for x in mine] == ["zanzibar.txt"]
    assert [x["filename"] for x in client.get("/documents", headers=BOB_HEADERS).json()] == ["bob.md"]
    assert {x["filename"] for x in client.get("/documents", headers=AUTH_HEADERS).json()} == {"zanzibar.txt", "bob.md"}


def test_delete_is_owner_or_admin_only(client):
    doc_id = _upload(client, USER_HEADERS).json()["doc_id"]
    assert client.delete(f"/documents/{doc_id}", headers=BOB_HEADERS).status_code == 404
    assert client.get("/documents", headers=USER_HEADERS).json()  # still there
    assert client.delete(f"/documents/{doc_id}", headers=USER_HEADERS).status_code == 204
    assert client.get("/documents", headers=USER_HEADERS).json() == []
    assert client.delete(f"/documents/{doc_id}", headers=USER_HEADERS).status_code == 404

    bob_doc = _upload(client, BOB_HEADERS).json()["doc_id"]
    assert client.delete(f"/documents/{bob_doc}", headers=AUTH_HEADERS).status_code == 204
    assert DocumentStore().list(None) == []  # every chunk removed


@pytest.mark.parametrize("data, status", [
    (b"\x89PNG\r\n\x1a\n\x00\x00", 415),
    (b"", 422),
])
def test_upload_errors(client, data, status):
    assert _upload(client, USER_HEADERS, data=data).status_code == status


def test_upload_too_large_is_413(client):
    assert _upload(client, USER_HEADERS, data=b"a" * (d.MAX_UPLOAD_BYTES + 1)).status_code == 413


def test_pdf_and_docx_uploads(client):
    pdf = _upload(client, USER_HEADERS, name="paper.pdf", data=_pdf("Page one text.", "Page two text.")).json()
    assert pdf["kind"] == "pdf" and pdf["pages"] == 2
    # A DOCX named .txt is still a DOCX: the bytes decide.
    docx_doc = _upload(client, USER_HEADERS, name="memo.txt", data=_docx("Memo text.")).json()
    assert docx_doc["kind"] == "docx"


def test_the_original_file_is_never_written_under_its_own_name(client, tmp_path):
    name = "my-unique-upload-name-7731.txt"
    assert _upload(client, USER_HEADERS, name=name).status_code == 201
    written = [f for _, _, files in os.walk(tmp_path) for f in files]
    assert name not in written and not any("7731" in f for f in written)


# --- search isolation and the pipeline ------------------------------------------------------

def _store_with_two_users() -> DocumentStore:
    store = DocumentStore()
    store.add("tester", "zanzibar.txt", 10, d.extract(b"Zanzibar stores relation tuples. It checks permissions quickly."))
    store.add("bob", "bob.txt", 10, d.extract(b"Zanzibar notes that only Bob may read."))
    return store


def test_search_sees_only_the_users_own_documents():
    store = _store_with_two_users()
    assert {h["filename"] for h in store.search("tester", "Zanzibar relation tuples")} == {"zanzibar.txt"}
    assert {h["filename"] for h in store.search("bob", "Zanzibar")} == {"bob.txt"}
    assert {h["filename"] for h in store.search("admin", "Zanzibar")} == {"zanzibar.txt", "bob.txt"}
    assert store.search("carol", "Zanzibar") == []


def test_pipeline_cites_the_uploaded_document_for_its_owner_only():
    from app.api.main import _build_result
    from app.core.graph import run_pipeline
    _store_with_two_users()
    state = run_pipeline("How does Zanzibar store relation tuples?", user_id="tester")
    assert "document_agent" in {t.assigned_agent for t in state.plan.subtasks}
    evidence = _build_result(state)["evidence"]
    mine = [e for e in evidence if e["source"] == "user_document"]
    assert mine and all(e["source_detail"].startswith("zanzibar.txt") and e["document_id"] for e in mine)
    assert not any("Bob" in e["claim"] for e in evidence)

    other = run_pipeline("How does Zanzibar store relation tuples?", user_id="carol")
    assert "document_agent" not in {t.assigned_agent for t in other.plan.subtasks}


def test_user_documents_skip_the_built_in_corpus_rules():
    """Scored lexically, but never with the corpus coverage or anchor rule."""
    def keeps(source):
        result = AgentResult(agent_name="a", task_id="t", success=True, evidence=[
            Evidence(claim="Our agent memory is split into tiers.", source=source, source_detail="x")])
        return bool(relevance.filter_agent_results("How much memory does Postgres need?", [result])[0][0].evidence)
    assert keeps("user_document") and not keeps("internal_doc")


def test_dashboard_has_a_documents_panel():
    from app.api.dashboard import DASHBOARD_HTML
    for needle in ('data-tab="documents"', "renderDocumentsPage", "fetch('/documents'", "user_document",
                   "Uploaded document"):
        assert needle in DASHBOARD_HTML


# --- self-review fixes: concurrent writes, memory, quotas, early size check ------------------

def test_concurrent_uploads_through_separate_instances_keep_both():
    """Two requests in flight each hold a DocumentStore loaded before the
    other wrote. Before the fix the last persist won and one upload vanished."""
    first, second = DocumentStore(), DocumentStore()
    first.add("alice", "a.txt", 1, d.extract(b"Alice notes on Raft."))
    second.add("bob", "b.txt", 1, d.extract(b"Bob notes on Paxos."))
    assert {x["filename"] for x in DocumentStore().list(None)} == {"a.txt", "b.txt"}


def test_a_stale_instance_cannot_resurrect_a_deleted_document():
    doc_id = DocumentStore().add("alice", "a.txt", 1, d.extract(b"Alice notes on Raft."))["doc_id"]
    uploader = DocumentStore()            # loaded while a.txt still exists
    DocumentStore().delete(doc_id)
    uploader.add("alice", "c.txt", 1, d.extract(b"More notes."))
    assert {x["filename"] for x in DocumentStore().list(None)} == {"c.txt"}


def test_the_document_store_never_builds_a_dense_index():
    store = DocumentStore()
    store.add("alice", "a.txt", 1, d.extract(("Raft elects leaders. " * 2000).encode()))
    reloaded = DocumentStore()
    assert reloaded.search("alice", "raft leaders")
    assert reloaded._store._index is None  # parent-child search needs no FAISS matrix


def test_document_count_quota(client, monkeypatch):
    from app.adapters import document_store
    monkeypatch.setattr(document_store, "MAX_DOCUMENTS_PER_USER", 2)
    assert _upload(client, USER_HEADERS).status_code == 201
    assert _upload(client, USER_HEADERS).status_code == 201
    r = _upload(client, USER_HEADERS)
    assert r.status_code == 413 and "quota" in r.json()["detail"]
    assert _upload(client, BOB_HEADERS).status_code == 201  # per user


def test_text_quota(client, monkeypatch):
    from app.adapters import document_store
    monkeypatch.setattr(document_store, "MAX_CHARS_PER_USER", 100)
    assert _upload(client, USER_HEADERS, data=b"a" * 60).status_code == 201
    assert _upload(client, USER_HEADERS, data=b"b" * 60).status_code == 413


def test_an_oversized_declared_body_is_refused_before_auth(client):
    big = b"x" * (d.MAX_UPLOAD_BYTES + 70_000)
    r = client.post("/documents", content=big, headers={"content-type": "multipart/form-data; boundary=zz"})
    assert r.status_code == 413  # not 401: refused before the body is parsed
