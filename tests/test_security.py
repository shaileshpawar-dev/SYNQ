"""
SYNQ release-readiness audit — security regression tests.

Covers findings from the security audit that aren't naturally exercised
by the functional test suite: XSS in the dashboard (user-controlled
`query` text must never reach `innerHTML` unescaped), and the
python_execute sandbox's defenses against the standard restricted-exec
escape vectors (belt-and-suspenders on top of tests/test_tools.py's
existing sandbox coverage, focused specifically on attack patterns a
real adversarial user might try, not just the two examples already
covered there).
"""

from __future__ import annotations

import asyncio
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import pytest
from fastapi.testclient import TestClient

from app.api.dashboard import DASHBOARD_HTML
from app.api.main import app
from app.tools.base import ToolError, ToolErrorCategory
from app.tools.python_exec import PythonExecuteTool
from tests.conftest import AUTH_HEADERS, wait_for_completion


@pytest.fixture(autouse=True)
def _isolated_data_dir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    yield


def test_dashboard_runs_list_escapes_query_text():
    """Regression for a real XSS: the original dashboard rendered
    user-supplied query text directly into innerHTML with no escaping,
    and the dashboard polls /runs every 5s automatically — a malicious
    query string would execute in any viewer's browser without
    interaction. The portfolio-redesign dashboard rebuilds the DOM with
    an el() helper that appends string children via createTextNode
    (never through innerHTML), which is structurally immune to this
    class of bug rather than reliant on remembering to call esc()
    everywhere. Static-source checks since this project has no
    browser-test infrastructure:
      1. The DOM-building helper actually uses createTextNode for
         string children (the real safety mechanism).
      2. The only place raw content is assigned via .innerHTML with
         non-empty content is the markdown report renderer, and that
         renderer escapes its input before constructing any HTML.
      3. Every other .innerHTML assignment in the file is a clear
         ('') — never content built from a template literal.
    """
    assert "createTextNode" in DASHBOARD_HTML, \
        "the DOM-building helper must use createTextNode for text content, not innerHTML"

    assignments = re.findall(r"\.innerHTML\s*=\s*(.+?);", DASHBOARD_HTML)
    non_empty = [a for a in assignments if a.strip() not in ("''", '""')]
    assert non_empty == ["renderMarkdown(r.final_report_markdown)"], (
        "found an .innerHTML assignment with real content outside the vetted markdown "
        f"renderer — audit it for unescaped interpolation: {non_empty}"
    )

    render_markdown_src = re.search(r"function renderMarkdown\(md\) \{(.*?)\n\}", DASHBOARD_HTML, re.DOTALL)
    assert render_markdown_src, "renderMarkdown function not found"
    body_lines = [ln for ln in render_markdown_src.group(1).split("\n") if ln.strip()]
    assert "esc(" in body_lines[0], \
        "renderMarkdown must escape its input (via esc()) before building any HTML from it, as its very first step"


def test_malicious_query_survives_api_unescaped_but_dashboard_would_escape_it():
    """The API layer is correct to store/return the query verbatim (it's
    not the API's job to sanitize for an HTML-rendering context it
    doesn't know about) — escaping is the dashboard's job at render
    time, verified separately above. This just confirms the API doesn't
    accidentally corrupt or reject a query containing HTML/script
    characters, and that it round-trips exactly."""
    client = TestClient(app, headers=AUTH_HEADERS)
    payload = "<img src=x onerror=alert(1)>Compare vector databases and knowledge graphs"
    resp = client.post("/research", json={"query": payload})
    assert resp.status_code == 202
    run_id = resp.json()["run_id"]
    wait_for_completion(client, run_id)

    runs = client.get("/runs").json()
    matching = next(r for r in runs if r["run_id"] == run_id)
    assert matching["query"] == payload  # stored/returned verbatim — escaping happens at render time


def _run_sandbox(code: str):
    tool = PythonExecuteTool()
    return asyncio.run(tool.run({"code": code}))


@pytest.mark.parametrize("payload", [
    "result = ().__class__.__bases__[0].__subclasses__()",
    "result = [].__class__.__base__.__subclasses__()",
    "result = (1).__class__.__mro__[-1].__subclasses__()",
    "result = ''.__class__.__mro__",
    "import os",
    "import sys",
    "import subprocess",
    "import socket",
    "from os import system",
    "__import__('os').system('echo pwned')",
    "exec('1+1')",
    "eval('1+1')",
    "result = open('/etc/passwd').read()",
    "result = globals()",
    "result = vars()",
    "result = getattr(1, '__class__')",
])
def test_python_sandbox_rejects_known_escape_patterns(payload):
    with pytest.raises(ToolError) as exc_info:
        _run_sandbox(payload)
    assert exc_info.value.category in (ToolErrorCategory.SAFETY_REJECTED, ToolErrorCategory.EXECUTION_ERROR)


def test_python_sandbox_allows_legitimate_computation():
    """Confirms the rejections above are targeted, not an overly broad
    filter that also breaks normal use — same tool, real allowed code."""
    out = _run_sandbox("import statistics\nresult = statistics.median([3, 1, 4, 1, 5, 9, 2, 6])")
    assert out.result == 3.5
