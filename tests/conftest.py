"""Shared test helpers — SYNQ Phase 2."""

from __future__ import annotations

import time


def wait_for_completion(client, run_id: str, timeout: float = 20.0) -> dict:
    """Polls GET /research/{run_id}/status until it reaches a terminal
    state (completed/failed) or times out. With Starlette's TestClient,
    BackgroundTasks scheduled during a request run to completion before
    client.post() returns, so this typically resolves on the first
    check — but polling (not assuming that timing) is what a real async
    client against a real server needs to do, so tests exercise the
    actual documented contract rather than an implementation detail."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        resp = client.get(f"/research/{run_id}/status")
        assert resp.status_code == 200, resp.text
        body = resp.json()
        if body["status"] in ("completed", "failed", "cancelled"):
            return body
        time.sleep(0.05)
    raise TimeoutError(f"run {run_id} did not reach a terminal status within {timeout}s")
