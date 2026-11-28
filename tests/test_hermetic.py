"""Phase 1 item A (finding N2): the test suite is hermetic.

Importing app.api.main used to call load_dotenv() at import time, which
pulled the developer's real `.env` (real provider keys) into the test
process, so the suite made live, paid Gemini calls.
"""

from __future__ import annotations

import importlib
import os
import socket

import dotenv.main
import pytest

from app.adapters.llm import get_llm

_FAKE_KEY = "dotenv-file-value-must-not-leak"


@pytest.fixture
def dotenv_file(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text(f"GEMINI_API_KEY={_FAKE_KEY}\nANTHROPIC_API_KEY={_FAKE_KEY}\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    # python-dotenv's load_dotenv() locates the file via find_dotenv();
    # point it at our temporary file so the test doesn't depend on
    # whether the developer has a real .env.
    monkeypatch.setattr(dotenv.main, "find_dotenv", lambda *a, **k: str(env_file))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    yield env_file
    os.environ.pop("GEMINI_API_KEY", None)
    os.environ.pop("ANTHROPIC_API_KEY", None)


def test_importing_main_does_not_load_dotenv(dotenv_file):
    import app.api.main as main
    importlib.reload(main)
    assert "GEMINI_API_KEY" not in os.environ
    assert "ANTHROPIC_API_KEY" not in os.environ


def test_serving_loader_is_skipped_under_tests(dotenv_file):
    import app.api.main as main
    assert main.load_env_for_serving() is False
    assert "GEMINI_API_KEY" not in os.environ


def test_serving_loader_loads_dotenv_outside_tests(dotenv_file, monkeypatch):
    import app.api.main as main
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setenv("SYNQ_ENV", "production")
    assert main.load_env_for_serving() is True
    assert os.environ.get("GEMINI_API_KEY") == _FAKE_KEY


def test_suite_runs_on_the_stub_llm():
    assert get_llm().name == "stub:deterministic"


def test_outbound_network_is_blocked():
    with pytest.raises(RuntimeError, match="hermetic"):
        socket.create_connection(("example.com", 443), timeout=1)
