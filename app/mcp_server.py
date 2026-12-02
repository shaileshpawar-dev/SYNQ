"""
SYNQ MCP server (Phase 3, item G).

Exposes three tools to MCP clients (Claude Desktop, Claude Code, ...) over
stdio:

  research(query, wait_seconds=120)  start a run, wait for it, return the report
                                     (or the run id and status on timeout)
  get_report(run_id)                 the report of a finished run
  list_runs(limit=10)                your recent runs

It is a thin client of the SYNQ HTTP API and never imports the pipeline:
every call goes to SYNQ_API_URL with SYNQ_API_KEY in the X-API-Key header,
so the server's auth, ownership rules, rate limits and concurrency cap all
apply exactly as they do to any other client.

Run it with:  python -m app.mcp_server
"""

from __future__ import annotations

import os
import time
from typing import Callable

import httpx

DEFAULT_API_URL = "http://localhost:8000"
POLL_SECONDS = 2.0
MAX_WAIT_SECONDS = 900
TERMINAL = {"completed", "failed", "cancelled"}


class SynqAPIError(Exception):
    pass


class SynqClient:
    def __init__(self, base_url: str | None = None, api_key: str | None = None,
                 transport: httpx.BaseTransport | None = None, timeout: float = 30.0):
        base_url = (base_url or os.environ.get("SYNQ_API_URL") or DEFAULT_API_URL).rstrip("/")
        api_key = api_key if api_key is not None else os.environ.get("SYNQ_API_KEY", "")
        headers = {"X-API-Key": api_key} if api_key else {}
        self._http = httpx.Client(base_url=base_url, headers=headers, timeout=timeout, transport=transport)

    def _call(self, method: str, path: str, **kw) -> httpx.Response:
        try:
            resp = self._http.request(method, path, **kw)
        except httpx.HTTPError as e:
            raise SynqAPIError(f"could not reach the SYNQ API at {self._http.base_url}: {type(e).__name__}") from e
        if resp.status_code in (401, 403):
            raise SynqAPIError("the SYNQ API rejected the request: set SYNQ_API_KEY to a valid API key")
        return resp

    @staticmethod
    def _detail(resp: httpx.Response) -> str:
        try:
            detail = resp.json().get("detail")
        except ValueError:
            detail = None
        return str(detail or resp.text[:200] or f"HTTP {resp.status_code}")

    def start(self, query: str) -> dict:
        resp = self._call("POST", "/research", json={"query": query})
        if resp.status_code != 202:
            raise SynqAPIError(f"could not start research (HTTP {resp.status_code}): {self._detail(resp)}")
        return resp.json()

    def status(self, run_id: str) -> dict:
        resp = self._call("GET", f"/research/{run_id}/status")
        if resp.status_code != 200:
            raise SynqAPIError(f"no status for run {run_id} (HTTP {resp.status_code}): {self._detail(resp)}")
        return resp.json()

    def report(self, run_id: str) -> httpx.Response:
        return self._call("GET", f"/research/{run_id}/report")

    def runs(self, limit: int) -> list[dict]:
        resp = self._call("GET", "/runs", params={"limit": limit})
        if resp.status_code != 200:
            raise SynqAPIError(f"could not list runs (HTTP {resp.status_code}): {self._detail(resp)}")
        return resp.json()


# --- tool logic (plain functions, so they can be tested without a transport) --------------

def _format_report(run_id: str, body: dict) -> str:
    return (f"SYNQ run {run_id} (confidence {body.get('confidence', 0):.2f}, "
            f"model: {body.get('reasoning_model_used') or 'unknown'})\n\n{body.get('final_report_markdown', '')}")


def get_report(client: SynqClient, run_id: str) -> str:
    resp = client.report(run_id)
    if resp.status_code == 200:
        return _format_report(run_id, resp.json())
    if resp.status_code == 404:
        return f"No run {run_id} was found for this API key."
    if resp.status_code == 409:
        status = client.status(run_id)
        error = f" Error: {status['error']}" if status.get("error") else ""
        return f"Run {run_id} has no report yet: it is '{status['status']}'.{error}"
    raise SynqAPIError(f"could not get the report (HTTP {resp.status_code}): {client._detail(resp)}")


def research(client: SynqClient, query: str, wait_seconds: float = 120,
             sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic) -> str:
    job = client.start(query)
    run_id = job["run_id"]
    deadline = clock() + max(0.0, min(float(wait_seconds), MAX_WAIT_SECONDS))
    status = job
    while True:
        status = client.status(run_id)
        if status["status"] in TERMINAL or clock() >= deadline:
            break
        sleep(POLL_SECONDS)
    if status["status"] == "completed":
        return get_report(client, run_id)
    if status["status"] in TERMINAL:
        return f"Run {run_id} ended with status '{status['status']}'. Error: {status.get('error') or 'none given'}"
    return (f"Run {run_id} is still '{status['status']}' (progress {status.get('progress', 0):.0%}) after "
            f"{wait_seconds:g}s. Call get_report with run_id '{run_id}' later.")


def list_runs(client: SynqClient, limit: int = 10) -> str:
    runs = client.runs(max(1, min(int(limit), 100)))
    if not runs:
        return "No research runs yet."
    lines = [f"{r['run_id']} | {r['status']} | {r['created_at'][:19]} | {r['query'][:100]}" for r in runs]
    return "run_id | status | created_at (UTC) | query\n" + "\n".join(lines)


# --- MCP wiring ------------------------------------------------------------------------------

def build_server(client: SynqClient | None = None):
    from mcp.server.mcpserver import MCPServer

    server = MCPServer(name="synq", instructions=(
        "SYNQ is a multi-agent research engine. Use `research` for a cited report on a question; "
        "a run can take a few minutes. If it times out, use `get_report` with the run id later."))
    shared: dict[str, SynqClient] = {}

    def api() -> SynqClient:
        if client is not None:
            return client
        if "c" not in shared:
            shared["c"] = SynqClient()
        return shared["c"]

    def guard(fn: Callable[[], str]) -> str:
        try:
            return fn()
        except SynqAPIError as e:
            return f"SYNQ error: {e}"

    # The Python names carry a _tool suffix only so they don't shadow the
    # module-level functions; MCP clients see research / get_report / list_runs.
    @server.tool(name="research", description="Research a question with SYNQ and return the cited report. Waits up to "
                             "wait_seconds (default 120, max 900); on timeout returns the run id and status.")
    def research_tool(query: str, wait_seconds: int = 120) -> str:
        return guard(lambda: research(api(), query, wait_seconds))

    @server.tool(name="get_report", description="Return the report of a SYNQ research run, or its status if it isn't finished.")
    def get_report_tool(run_id: str) -> str:
        return guard(lambda: get_report(api(), run_id))

    @server.tool(name="list_runs", description="List your most recent SYNQ research runs (default 10, max 100).")
    def list_runs_tool(limit: int = 10) -> str:
        return guard(lambda: list_runs(api(), limit))

    return server


def main() -> None:
    build_server().run("stdio")


if __name__ == "__main__":
    main()
