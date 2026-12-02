"""Phase 3 self-review should-fix items 4, 5, 7, 8, 9, 10 (must-fix 1, 2 and
should-fix 6 are in tests/test_documents.py; 12 in tests/test_api_async.py)."""

from __future__ import annotations

import sqlite3
import time
from datetime import datetime, timedelta, timezone

import pytest
import requests
from fastapi.testclient import TestClient

from app.adapters.job_store import PLAN_EXPIRED_ERROR, JobStore
from app.core import clarify, export, relevance
from app.core.models import Evidence, JobStatus, ResearchJob
from app.tools import search_providers as sp
from tests.conftest import TEST_USER_KEY, USER_HEADERS


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SYNQ_API_KEYS", f"tester:{TEST_USER_KEY}")


@pytest.fixture
def main():
    return __import__("app.api.main", fromlist=["app"])


# --- 4: clarification answers must not widen the relevance filter ---------------------------

def test_question_text_is_not_added_to_the_researched_query():
    questions, _ = clarify.clarifying_questions("best vector database?")
    query = clarify.query_with_answers("best vector database?", questions, {"q1": "pgvector"})
    assert query == "best vector database? (pgvector)"
    off_topic = Evidence(claim="Product research guide: how to focus on your use case and constraints.",
                         source="web_search_api", source_detail="x")
    assert relevance.score(query, off_topic) < relevance.min_score()


# --- 5: provider errors never leak keys -------------------------------------------------------

def test_provider_errors_carry_no_query_string_or_credentials(monkeypatch):
    url = "https://user:pw@eutils.example/esearch.fcgi"
    err = requests.ConnectionError(f"Max retries exceeded with url: {url}?term=x&api_key=SECRETKEY123")
    monkeypatch.setattr(sp.requests, "request", lambda *a, **k: (_ for _ in ()).throw(err))
    monkeypatch.setattr(sp, "RETRY_DELAY_S", 0)
    with pytest.raises(sp.ProviderError) as e:
        sp.http_json("GET", url, params={"api_key": "SECRETKEY123"})
    assert "SECRETKEY123" not in str(e.value) and "pw" not in str(e.value)
    assert str(e.value) == "eutils.example failed after a retry: ConnectionError"


# --- 7: SSE streams have a maximum lifetime ---------------------------------------------------

def test_a_stream_of_a_stuck_run_ends_with_timeout(main, monkeypatch):
    monkeypatch.setattr(main, "SSE_POLL_SECONDS", 0.01)
    monkeypatch.setattr(main, "SSE_MAX_SECONDS", 0.2)
    store = JobStore()
    store.create("stuck", "q", "tester")
    store.mark_running("stuck")
    started = time.monotonic()
    with TestClient(main.app).stream("GET", "/research/stuck/events", headers=USER_HEADERS) as r:
        body = r.read().decode()
    assert "event: timeout" in body and time.monotonic() - started < 10


# --- 8: reads expire over-24 h plans ----------------------------------------------------------

def test_reading_an_expired_plan_expires_it(main):
    store = JobStore()
    store.create("old", "q", "tester", status=JobStatus.AWAITING_APPROVAL, result={"plan_review": {}})
    old = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat()
    with sqlite3.connect("data/jobs.db") as conn:
        conn.execute("UPDATE jobs SET created_at = ? WHERE run_id = 'old'", (old,))
    job = TestClient(main.app).get("/research/old", headers=USER_HEADERS).json()
    assert job["status"] == "failed" and job["error"] == PLAN_EXPIRED_ERROR


# --- 9: PDF export survives fpdf2's layout limits ---------------------------------------------

@pytest.mark.parametrize("claim", ["x" * 5000, "word " * 3000])
def test_pdf_survives_huge_cells(claim):
    job = ResearchJob(run_id="r", query="q", status=JobStatus.COMPLETED, result={
        "final_report_markdown": "# Report\n\n| A | B |\n|---|---|\n| " + claim + " | y |\n",
        "evidence": [{"citation_id": "E1", "claim": claim, "source": "s"}]})
    assert export.to_pdf(job)[:5] == b"%PDF-"


def test_pdf_survives_deeply_nested_bullets():
    md = "# Report\n\n" + "".join(" " * (2 * i) + f"- level {i}\n" for i in range(45))
    job = ResearchJob(run_id="r", query="q", status=JobStatus.COMPLETED, result={"final_report_markdown": md})
    assert export.to_pdf(job)[:5] == b"%PDF-"


# --- 10: the batched LLM relevance check has room for every verdict --------------------------

def test_relevance_llm_reply_budget_scales_with_items():
    seen = {}

    class LLM:
        name = "claude:fake"

        def complete(self, system, prompt, max_tokens=1500):
            seen["max_tokens"] = max_tokens
            return "{}"

    items = [(f"R{i}E0", Evidence(claim=f"claim {i}", source="web_search_api", source_detail="x")) for i in range(30)]
    try:
        relevance._llm_check("q", items, LLM())
    except Exception:  # noqa: BLE001 — the empty reply is rejected; only the budget matters here
        pass
    assert seen["max_tokens"] >= 40 * 30

