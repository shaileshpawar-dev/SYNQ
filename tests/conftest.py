"""Shared test helpers — SYNQ Phase 2.

Also makes the whole suite hermetic (Phase 1, finding N2): no real
provider credentials, no LLM backend that could reach a paid API, and no
outbound network connections. Tests that deliberately exercise a provider
adapter still work — they set fake keys with monkeypatch and mock the
client, which never opens a socket.
"""

from __future__ import annotations

import os
import socket
import time

import pytest

# Credentials and selectors that could make a test reach a real, paid
# provider. Cleared before any test module is imported (pytest_configure)
# and again around the session (the autouse fixture below).
_PROVIDER_ENV_VARS = (
    "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY",
    "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN",
    "AWS_PROFILE", "AWS_DEFAULT_PROFILE", "GITHUB_TOKEN",
)
# Not a real backend name: app.adapters.llm.get_llm() falls through to
# StubLLM for any unknown value when ANTHROPIC_API_KEY is unset.
HERMETIC_LLM_BACKEND = "hermetic-test-stub"

_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0", ""}

# Test-only API keys (Phase 1, #1). Write routes fail closed without
# configured keys, so the suite configures these and existing API tests
# authenticate as admin via AUTH_HEADERS. Auth behaviour itself is
# covered in tests/test_api_auth.py, which changes these per test.
TEST_USER_KEY = "test-user-key"
TEST_ADMIN_KEY = "test-admin-key"
AUTH_HEADERS = {"X-API-Key": TEST_ADMIN_KEY}
USER_HEADERS = {"X-API-Key": TEST_USER_KEY}
_SUITE_DEFAULTS = {
    "SYNQ_API_KEYS": f"tester:{TEST_USER_KEY}",
    "SYNQ_ADMIN_API_KEY": TEST_ADMIN_KEY,
    # Generous limits so tests that create many runs aren't throttled;
    # the rate-limit / concurrency tests set tight values themselves.
    "SYNQ_RATE_LIMIT": "100000/60",
    "MAX_CONCURRENT_JOBS": "100000",
}


def _make_hermetic() -> None:
    for name in _PROVIDER_ENV_VARS:
        os.environ.pop(name, None)
    os.environ.pop("SYNQ_AUTH_DISABLED", None)
    os.environ["LLM_BACKEND"] = HERMETIC_LLM_BACKEND
    os.environ["SYNQ_ENV"] = "test"
    os.environ.update(_SUITE_DEFAULTS)


@pytest.fixture(autouse=True)
def _reset_rate_limiter():
    from app.api.security import run_creation_limiter
    run_creation_limiter.reset()
    yield
    run_creation_limiter.reset()


def pytest_configure(config) -> None:
    config.addinivalue_line("markers", "browser: real-browser smoke test (Playwright); run with -m browser")
    _make_hermetic()
    # #30: CI sets SYNQ_REQUIRE_PGSERVER=1 so a missing pgserver fails the run
    # instead of silently skipping every Postgres adapter test.
    if os.environ.get("SYNQ_REQUIRE_PGSERVER") == "1":
        try:
            import pgserver  # noqa: F401
        except ImportError as e:
            raise pytest.UsageError(
                "SYNQ_REQUIRE_PGSERVER=1 but pgserver is not installed; the Postgres tests would skip"
            ) from e


class NetworkBlockedError(RuntimeError):
    """Raised when a test tries to open a non-local network connection."""


def _host_of(address) -> str:
    if isinstance(address, tuple) and address:
        return str(address[0])
    return ""  # AF_UNIX path (pgserver) or similar — local by definition


@pytest.fixture(autouse=True, scope="session")
def hermetic_environment():
    """Clears provider credentials, pins LLM_BACKEND to the stub, and
    blocks every non-loopback socket connection and DNS lookup for the
    whole session."""
    saved = {name: os.environ.get(name)
             for name in (*_PROVIDER_ENV_VARS, *_SUITE_DEFAULTS, "LLM_BACKEND", "SYNQ_ENV", "SYNQ_AUTH_DISABLED")}
    _make_hermetic()

    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex
    real_getaddrinfo = socket.getaddrinfo

    def guarded_connect(sock, address):
        if _host_of(address) not in _LOCAL_HOSTS:
            raise NetworkBlockedError(f"test tried to connect to {address!r}; the suite is hermetic")
        return real_connect(sock, address)

    def guarded_connect_ex(sock, address):
        if _host_of(address) not in _LOCAL_HOSTS:
            raise NetworkBlockedError(f"test tried to connect to {address!r}; the suite is hermetic")
        return real_connect_ex(sock, address)

    def guarded_getaddrinfo(host, *args, **kwargs):
        if host is not None and str(host) not in _LOCAL_HOSTS:
            raise NetworkBlockedError(f"test tried to resolve {host!r}; the suite is hermetic")
        return real_getaddrinfo(host, *args, **kwargs)

    socket.socket.connect = guarded_connect
    socket.socket.connect_ex = guarded_connect_ex
    socket.getaddrinfo = guarded_getaddrinfo
    try:
        yield
    finally:
        socket.socket.connect = real_connect
        socket.socket.connect_ex = real_connect_ex
        socket.getaddrinfo = real_getaddrinfo
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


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


# Phase 4 A4 (#20): the real-browser smoke test (tests/test_browser_smoke.py)
# needs Playwright + Chromium and a live server, so it runs only when asked
# for with `pytest -m browser` (its own CI job), never in the default suite.
BROWSER_SKIP_REASON = "browser smoke test: runs only with `pytest -m browser` (separate CI job)"


def pytest_collection_modifyitems(config, items) -> None:
    if "browser" in (config.getoption("markexpr") or ""):
        return
    skip = pytest.mark.skip(reason=BROWSER_SKIP_REASON)
    for item in items:
        if "browser" in item.keywords:
            item.add_marker(skip)
