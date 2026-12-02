"""Phase 3, item E: report export as Markdown, Word and PDF."""

from __future__ import annotations

import io

import pytest
from fastapi.testclient import TestClient

from app.core import export
from app.core.models import JobStatus, ResearchJob
from tests.conftest import (
    AUTH_HEADERS,
    TEST_USER_KEY,
    USER_HEADERS,
    wait_for_completion,
)

BOB_HEADERS = {"X-API-Key": "bob-key"}
UNICODE = "→ – é 日本 हिन्दी"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SYNQ_API_KEYS", f"tester:{TEST_USER_KEY},bob:bob-key")


@pytest.fixture
def client():
    return TestClient(__import__("app.api.main", fromlist=["app"]).app)


@pytest.fixture
def run_id(client):
    """A real (stub-LLM) run owned by the tester."""
    rid = client.post("/research", json={"query": "Compare memory architectures for AI agents and recommend one"},
                      headers=USER_HEADERS).json()["run_id"]
    with TestClient(client.app, headers=USER_HEADERS) as owner:
        wait_for_completion(owner, rid)
    return rid


def _job(query=f"Unicode check {UNICODE}", md=None, evidence=None) -> ResearchJob:
    md = md if md is not None else (
        f"# Research Report: {query}\n\n*Run ID: r1*\n\n## Executive Summary\n\n"
        f"**Recommendation:** use tiered memory {UNICODE}\n\n"
        "## Comparison Table\n\n| Topic | Evidence Count |\n|---|---|\n| Memory é | 3 |\n\n"
        "## Evidence Detail\n\n### Cluster\n- A claim  \n  *Source: x — y (confidence 0.8)*\n"
        "  - nested item\n\n## References\n\n- [arxiv] paper 日本\n")
    return ResearchJob(run_id="r1", query=query, user_id="tester", status=JobStatus.COMPLETED, result={
        "final_report_markdown": md,
        "evidence": evidence if evidence is not None else [
            {"citation_id": "E1", "claim": f"Claim with {UNICODE}", "source": "arxiv",
             "source_detail": "paper", "confidence": 0.81}],
    })


def _pdf_text(data: bytes) -> tuple[str, dict]:
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    return "\n".join(p.extract_text() for p in reader.pages), reader.metadata


def _docx(data: bytes):
    import docx
    return docx.Document(io.BytesIO(data))


# --- the exporters ---------------------------------------------------------------------------

def test_markdown_is_the_stored_report():
    job = _job()
    assert export.to_markdown(job).decode("utf-8") == job.result["final_report_markdown"]


def test_docx_has_title_headings_tables_and_evidence():
    doc = _docx(export.to_docx(_job()))
    assert doc.core_properties.title == f"Research Report: Unicode check {UNICODE}"
    headings = [p.text for p in doc.paragraphs if p.style.name.startswith(("Heading", "Title"))]
    assert headings[0] == f"Research Report: Unicode check {UNICODE}"
    for h in ("Executive Summary", "Comparison Table", "Evidence Detail", "References", "Evidence"):
        assert h in headings
    comparison, evidence = doc.tables
    assert [c.text for c in comparison.rows[0].cells] == ["Topic", "Evidence Count"]
    assert evidence.rows[1].cells[0].text == "E1" and UNICODE in evidence.rows[1].cells[1].text
    bold = [r.text for p in doc.paragraphs for r in p.runs if r.bold]
    assert "Recommendation:" in bold
    assert all("**" not in p.text for p in doc.paragraphs)
    assert any(p.style.name == "List Bullet 2" for p in doc.paragraphs)  # nesting kept


def test_pdf_handles_any_unicode_and_says_what_it_replaced():
    data = export.to_pdf(_job())
    text, meta = _pdf_text(data)
    for h in ("Research Report: Unicode check", "Executive Summary", "Comparison Table", "Evidence"):
        assert h in text
    assert "→" in text and "–" in text and "é" in text  # in the bundled font
    assert "日本" not in text and "हिन्दी" not in text   # not in it: replaced, never a crash
    assert "were replaced with" in " ".join(text.split())
    assert meta.title.startswith("Research Report: Unicode check →")


def test_pdf_without_unusual_characters_has_no_note():
    text, _ = _pdf_text(export.to_pdf(_job(query="Plain query", md="# Research Report: Plain\n\nHello.\n",
                                           evidence=[])))
    assert "replaced" not in text and "No evidence items" in text


@pytest.mark.parametrize("nasty", [
    "\x00\x07 control", "\ud800 lone surrogate", "emoji 🚀👩‍💻", "rtl עברית العربية", "zalgo z̷̢a̸l̵g̶o",
    "| a | b |\n|---|\n| only one cell", "**unbalanced bold", "#" * 10 + " deep", "",
])
def test_exports_never_crash(nasty):
    job = _job(query=nasty, md=f"# {nasty}\n\n{nasty}\n\n- {nasty}\n", evidence=[{"claim": nasty}])
    assert export.to_pdf(job)[:5] == b"%PDF-"
    _docx(export.to_docx(job))


def test_filename_comes_from_the_run_id_only():
    assert export.filename("abc123", "pdf") == "synq-report-abc123.pdf"
    assert export.filename('x"; evil\r\n../', "md") == "synq-report-xevil.md"


def test_the_font_and_its_licence_are_bundled():
    assert export.FONT_REGULAR.is_file() and export.FONT_BOLD.is_file()
    assert "Bitstream" in (export.FONT_DIR / "LICENSE-DejaVu.txt").read_text(encoding="utf-8")


# --- the route ---------------------------------------------------------------------------------

def test_export_route_formats(client, run_id):
    rid = run_id
    md = client.get(f"/research/{rid}/export?format=md", headers=USER_HEADERS)
    assert md.status_code == 200 and md.headers["content-type"].startswith("text/markdown")
    report = client.get(f"/research/{rid}/report", headers=USER_HEADERS).json()["final_report_markdown"]
    assert md.text == report
    assert md.headers["content-disposition"] == f'attachment; filename="synq-report-{rid}.md"'

    pdf = client.get(f"/research/{rid}/export?format=pdf", headers=USER_HEADERS)
    assert pdf.headers["content-type"] == "application/pdf"
    text, meta = _pdf_text(pdf.content)
    assert meta.title.startswith("Research Report: Compare memory architectures")
    for h in ("Executive Summary", "Evidence Detail", "Verification", "Evidence"):
        assert h in text

    word = client.get(f"/research/{rid}/export?format=docx", headers=USER_HEADERS)
    doc = _docx(word.content)
    assert doc.core_properties.title.startswith("Research Report: Compare memory architectures")
    headings = {p.text for p in doc.paragraphs if p.style.name.startswith("Heading")}
    assert {"Executive Summary", "Evidence Detail", "Evidence"} <= headings
    assert len(doc.tables[-1].rows) > 1  # the evidence appendix lists the run's evidence


def test_export_route_auth_and_validation(client, run_id):
    rid = run_id
    assert client.get(f"/research/{rid}/export?format=md").status_code == 401
    assert client.get(f"/research/{rid}/export?format=md", headers=BOB_HEADERS).status_code == 404
    assert client.get(f"/research/{rid}/export?format=html", headers=USER_HEADERS).status_code == 422
    assert client.get(f"/research/{rid}/export?format=pdf", headers=AUTH_HEADERS).status_code == 200


def test_export_of_an_unfinished_run_is_409(client):
    from app.adapters.job_store import JobStore
    JobStore().create("pending1", "q", "tester")
    assert client.get("/research/pending1/export?format=pdf", headers=USER_HEADERS).status_code == 409


def test_dashboard_has_export_buttons():
    from app.api.dashboard import DASHBOARD_HTML
    for needle in ("/export?format=", "exportReport(", "'md'", "'docx'", "'pdf'"):
        assert needle in DASHBOARD_HTML
