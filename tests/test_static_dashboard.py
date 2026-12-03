"""Phase 4 A4 (review #20): the dashboard is plain static files
(app/static/index.html, app.css, app.js) served by FastAPI StaticFiles,
instead of a 2,500-line HTML string inside a Python module. Same URL
(/dashboard), same behaviour. The real browser check is
tests/test_browser_smoke.py (marked `browser`)."""

from __future__ import annotations

import re
from pathlib import Path

from fastapi.testclient import TestClient

from app.api.main import app

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"


def _js() -> str:
    return (STATIC / "app.js").read_text(encoding="utf-8")


def test_static_files_exist_and_index_links_them():
    index = (STATIC / "index.html").read_text(encoding="utf-8")
    assert '<link rel="stylesheet" href="/static/app.css">' in index
    assert '<script src="/static/app.js"></script>' in index
    # No inline code left in the page itself.
    assert "<style" not in index
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", index)


def test_dashboard_url_serves_the_static_page():
    client = TestClient(app)
    resp = client.get("/dashboard")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    # Byte-exact: read_text() would translate CRLF, so on a Windows checkout
    # (core.autocrlf) the comparison failed although the page was served intact.
    assert resp.content == (STATIC / "index.html").read_bytes()


def test_static_assets_are_served_with_their_types():
    client = TestClient(app)
    js = client.get("/static/app.js")
    assert js.status_code == 200 and "javascript" in js.headers["content-type"]
    assert js.content == (STATIC / "app.js").read_bytes()
    css = client.get("/static/app.css")
    assert css.status_code == 200 and "text/css" in css.headers["content-type"]
    assert client.get("/static/../api/main.py").status_code == 404


def test_python_module_no_longer_embeds_the_page():
    src = (STATIC.parent / "api" / "dashboard.py").read_text(encoding="utf-8")
    assert "<script>" not in src and "<style>" not in src
    assert len(src.splitlines()) < 150


def test_no_unescaped_innerhtml():
    """Clears use replaceChildren(); the one remaining innerHTML assignment
    is the report renderer, which escapes its input first (see
    tests/test_security.py)."""
    js = _js()
    assignments = re.findall(r"\.innerHTML\s*=\s*(.+?);", js)
    assert assignments == ["renderMarkdown(r.final_report_markdown)"]
    assert "outerHTML" not in js and "insertAdjacentHTML" not in js and "document.write" not in js


def test_browser_smoke_test_has_its_own_ci_job():
    import yaml

    root = STATIC.parent.parent
    wf = yaml.safe_load((root / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    job = wf["jobs"]["browser-smoke"]
    runs = "\n".join(s.get("run", "") for s in job["steps"])
    assert "playwright install --with-deps chromium" in runs
    assert "pytest tests -m browser" in runs
    # Self-review: a half-failed install must fail the job, not skip 3 tests.
    browser_step = next(s for s in job["steps"] if "-m browser" in s.get("run", ""))
    assert browser_step["env"]["SYNQ_REQUIRE_BROWSER"] == "1"
    # The default suite skips it (tests/conftest.py), so the test job doesn't need a browser.
    assert "-m browser" not in "\n".join(s.get("run", "") for s in wf["jobs"]["test"]["steps"])
    dev = (root / "requirements-dev.txt").read_text(encoding="utf-8")
    assert "playwright==" in dev
    assert "playwright" not in (root / "requirements.txt").read_text(encoding="utf-8")  # dev only
