"""Phase 4 A4 (review #20): a real-browser smoke test of the dashboard.

Starts the API in stub mode (tests/browser_server.py: hermetic, test-only
keys) and drives headless Chromium through the main flows:

  1. enter an API key, start a research query, see the live event stream
     (SSE over fetch) end with `event: done`;
  2. open the report and download it through each export button;
  3. upload a .txt document and see it listed;
  4. start a plan-mode run and approve it, and see that run complete.

Marked `browser`: it only runs when selected (`pytest -m browser`) and has
its own CI job. Needs `pip install playwright` + `playwright install chromium`.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

from tests.conftest import TEST_ADMIN_KEY

pytestmark = pytest.mark.browser

# CI sets SYNQ_REQUIRE_BROWSER=1: a missing Playwright or Chromium then
# fails the job instead of quietly skipping every test (like pgserver).
REQUIRED = os.environ.get("SYNQ_REQUIRE_BROWSER") == "1"
try:
    from playwright import sync_api
except ImportError:
    if REQUIRED:
        raise
    pytest.skip("playwright is not installed", allow_module_level=True)

ROOT = Path(__file__).resolve().parent.parent
TIMEOUT_MS = 60_000


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    port = _free_port()
    workdir = tmp_path_factory.mktemp("browser-server")
    env = {k: v for k, v in os.environ.items() if k != "PYTEST_CURRENT_TEST"}
    env["PYTHONPATH"] = str(ROOT)
    log = open(workdir / "server.log", "w", encoding="utf-8")
    proc = subprocess.Popen([sys.executable, str(ROOT / "tests" / "browser_server.py"), str(port)],
                            cwd=workdir, env=env, stdout=log, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    deadline = time.time() + 60
    while True:
        try:
            with urllib.request.urlopen(base + "/health", timeout=2) as resp:
                if resp.status == 200:
                    break
        except OSError:
            pass
        if proc.poll() is not None or time.time() > deadline:
            proc.kill()
            log.close()
            pytest.fail("test server did not start:\n" + (workdir / "server.log").read_text(encoding="utf-8"))
        time.sleep(0.25)
    try:
        yield base
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as pw:
        try:
            b = pw.chromium.launch()
        except Exception as e:  # noqa: BLE001 — report the real reason
            message = (f"Chromium is not installed for Playwright ({type(e).__name__}); "
                       "run `python -m playwright install chromium`")
            if REQUIRED:
                pytest.fail(message)
            pytest.skip(message)
        yield b
        b.close()


@pytest.fixture
def page(browser, server):
    context = browser.new_context(base_url=server, accept_downloads=True)
    pg = context.new_page()
    pg.set_default_timeout(TIMEOUT_MS)
    errors: list[str] = []
    pg.on("pageerror", lambda exc: errors.append(str(exc)))
    pg.goto("/dashboard")
    pg.fill("#api-key-input", TEST_ADMIN_KEY)
    yield pg
    context.close()
    assert errors == [], f"JavaScript errors on the page: {errors}"


def _start_research(page, query: str, plan: bool = False) -> None:
    page.fill("#query-input", query)
    if plan:
        page.check("#plan-toggle")
    page.get_by_role("button", name="Start Research").click()


def test_research_streams_to_done_and_exports(page):
    with page.expect_response(lambda r: r.url.endswith("/events") and r.status == 200) as events:
        _start_research(page, "Compare vector databases and knowledge graphs for retrieval")
    report = page.get_by_role("heading", name="Research Report", exact=True)
    report.wait_for()
    body = events.value.text()  # the stream has ended once the report renders
    assert "event: done" in body, body[-500:]

    exports = page.get_by_role("group", name="Download the report")
    for label, ext in (("Markdown", ".md"), ("Word", ".docx"), ("PDF", ".pdf")):
        with page.expect_download() as dl:
            exports.get_by_role("button", name=label).click()
        assert dl.value.suggested_filename.endswith(ext)
        assert Path(dl.value.path()).stat().st_size > 0


def test_upload_a_text_document_and_list_it(page, tmp_path):
    note = tmp_path / "browser-smoke-notes.txt"
    note.write_text("Sourdough starters need regular feeding with flour and water.\n" * 20, encoding="utf-8")
    page.get_by_role("button", name="Documents").click()
    page.set_input_files("#doc-file-input", str(note))
    page.get_by_role("button", name="Upload", exact=True).click()
    page.get_by_role("cell", name="browser-smoke-notes.txt", exact=True).wait_for()


def test_plan_mode_approval_runs_the_research(page):
    _start_research(page, "What are the trade-offs between FAISS and pgvector?", plan=True)
    approve = page.get_by_role("button", name="Approve and start research")
    approve.wait_for()
    approve.click()
    page.get_by_role("heading", name="Research Report", exact=True).wait_for()
