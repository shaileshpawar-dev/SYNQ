"""Phase 3, item G: the MCP server is a client of the HTTP API (mocked here)."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys

import httpx
import pytest

from app import mcp_server as m


class FakeAPI:
    """A scripted SYNQ API: records every request, answers from `statuses`."""

    def __init__(self, statuses=("running", "completed"), report_code=200):
        self.statuses = list(statuses)
        self.report_code = report_code
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if request.headers.get("x-api-key") != "k":
            return httpx.Response(401, json={"detail": "missing API key"})
        if request.method == "POST" and path == "/research":
            return httpx.Response(202, json={"run_id": "r1", "status": "queued"})
        if path == "/research/r1/status":
            status = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
            return httpx.Response(200, json={"run_id": "r1", "status": status, "progress": 0.5,
                                             "current_stage": "fuse", "error": "boom" if status == "failed" else None})
        if path == "/research/r1/report":
            if self.report_code != 200:
                return httpx.Response(self.report_code, json={"detail": "not completed"})
            return httpx.Response(200, json={"run_id": "r1", "final_report_markdown": "# Research Report: q\n\nBody",
                                             "confidence": 0.72, "reasoning_model_used": "stub:deterministic"})
        if path == "/runs":
            n = int(request.url.params["limit"])
            return httpx.Response(200, json=[{"run_id": f"r{i}", "status": "completed",
                                              "created_at": "2026-12-02T10:00:00+00:00", "query": f"question {i}"}
                                             for i in range(n)])
        return httpx.Response(404, json={"detail": "not found"})


def _client(api: FakeAPI, key="k") -> m.SynqClient:
    return m.SynqClient(base_url="http://synq.test", api_key=key, transport=httpx.MockTransport(api))


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, s):
        self.now += s


def test_research_polls_then_returns_the_report():
    api, clock = FakeAPI(statuses=["queued", "running", "completed"]), FakeClock()
    out = m.research(_client(api), "q", wait_seconds=60, sleep=clock.sleep, clock=clock)
    assert out.startswith("SYNQ run r1 (confidence 0.72") and "# Research Report: q" in out
    assert json.loads(api.requests[0].content) == {"query": "q"}
    assert [r.url.path for r in api.requests].count("/research/r1/status") == 3
    assert all(r.headers["x-api-key"] == "k" for r in api.requests)
    assert str(api.requests[0].url).startswith("http://synq.test/")


def test_research_times_out_with_the_run_id():
    api, clock = FakeAPI(statuses=["running"]), FakeClock()
    out = m.research(_client(api), "q", wait_seconds=5, sleep=clock.sleep, clock=clock)
    assert "r1" in out and "still 'running'" in out and "get_report" in out
    assert clock.now <= 5 + m.POLL_SECONDS


def test_research_reports_a_failed_run():
    api, clock = FakeAPI(statuses=["failed"]), FakeClock()
    assert "ended with status 'failed'. Error: boom" in m.research(_client(api), "q", sleep=clock.sleep, clock=clock)


def test_wait_is_capped():
    api, clock = FakeAPI(statuses=["running"]), FakeClock()
    m.research(_client(api), "q", wait_seconds=10**9, sleep=clock.sleep, clock=clock)
    assert clock.now <= m.MAX_WAIT_SECONDS + m.POLL_SECONDS


def test_get_report_of_an_unfinished_run_gives_its_status():
    api = FakeAPI(statuses=["running"], report_code=409)
    assert "no report yet: it is 'running'" in m.get_report(_client(api), "r1")
    assert "No run nope" in m.get_report(_client(FakeAPI()), "nope")


def test_list_runs_is_bounded():
    api = FakeAPI()
    out = m.list_runs(_client(api), limit=500)
    assert api.requests[-1].url.params["limit"] == "100" and out.count("\n") == 100
    m.list_runs(_client(api), limit=0)
    assert api.requests[-1].url.params["limit"] == "1"


def test_bad_key_gives_a_clear_message():
    with pytest.raises(m.SynqAPIError, match="SYNQ_API_KEY"):
        m.list_runs(_client(FakeAPI(), key="wrong"))


def test_unreachable_api_gives_a_clear_message():
    def down(request):
        raise httpx.ConnectError("refused")
    client = m.SynqClient(base_url="http://synq.test", api_key="k", transport=httpx.MockTransport(down))
    with pytest.raises(m.SynqAPIError, match="could not reach the SYNQ API"):
        m.list_runs(client)


def test_config_comes_from_the_environment(monkeypatch):
    monkeypatch.setenv("SYNQ_API_URL", "http://example.test:9000/")
    monkeypatch.setenv("SYNQ_API_KEY", "env-key")
    client = m.SynqClient(transport=httpx.MockTransport(FakeAPI()))
    assert str(client._http.base_url) == "http://example.test:9000"
    assert client._http.headers["x-api-key"] == "env-key"


def test_the_mcp_server_exposes_exactly_three_tools_that_call_the_api():
    api = FakeAPI(statuses=["completed"])
    server = m.build_server(_client(api))

    async def go():
        tools = {t.name: t for t in await server.list_tools()}
        assert set(tools) == {"research", "get_report", "list_runs"}
        assert set(tools["research"].input_schema["properties"]) == {"query", "wait_seconds"}
        result = await server.call_tool("list_runs", {"limit": 2})
        text = " ".join(c.text for c in result.content if hasattr(c, "text"))
        assert "r0 | completed" in text and "r1 | completed" in text
        bad = await server.call_tool("get_report", {"run_id": "r1"})
        return " ".join(c.text for c in bad.content if hasattr(c, "text"))

    assert "# Research Report: q" in asyncio.run(go())


def test_tool_errors_are_returned_as_text_not_raised():
    server = m.build_server(_client(FakeAPI(), key="wrong"))
    result = asyncio.run(server.call_tool("list_runs", {}))
    assert "SYNQ error" in " ".join(c.text for c in result.content if hasattr(c, "text"))


def test_the_mcp_server_never_imports_the_pipeline():
    code = ("import sys, app.mcp_server as m; m.build_server(); "
            "bad = [n for n in sys.modules if n.startswith(('app.core', 'app.agents', 'app.api', 'app.adapters', 'langgraph'))]; "
            "print(bad); sys.exit(1 if bad else 0)")
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_dashboard_explains_how_to_connect_an_mcp_client():
    from app.api.dashboard import DASHBOARD_HTML
    for needle in ("Use SYNQ from an MCP client", "app.mcp_server", "SYNQ_API_KEY", "SYNQ_API_URL"):
        assert needle in DASHBOARD_HTML
