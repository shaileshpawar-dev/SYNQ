"""
SYNQ Phase 1 — Tool Registry tests.

Covers: registration, lookup, execution, invalid tools, timeout
handling, Python-sandbox safety, SQL safety, tool failure recording,
tool tracing (ToolCallRecord), and agent -> registry integration (an
agent's evidence-shaping logic driven entirely by a tool's structured
output, with the actual HTTP/search call mocked at the tool boundary).
"""

from __future__ import annotations

import asyncio
import os
import sqlite3
import sys
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import pytest
from pydantic import BaseModel

from app.agents.specialists import GitHubAgent, ResearchAgent
from app.core.hybrid_search import HybridRetriever
from app.core.models import SubTask
from app.tools.base import Tool, ToolError, ToolErrorCategory, ToolSafety
from app.tools.calculator import CalculatorTool
from app.tools.github_search import GitHubSearchTool
from app.tools.python_exec import PythonExecuteTool
from app.tools.registry import ToolRegistry
from app.tools.sql_exec import SQLExecuteTool


@pytest.fixture(autouse=True)
def _isolated_data_dir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    yield


class _SlowTool(Tool):
    """Test double for timeout handling — sleeps longer than its own timeout."""
    name = "slow_tool"
    description = "sleeps for testing timeout enforcement"
    safety = ToolSafety.SAFE
    timeout_s = 0.05

    class Input(BaseModel):
        sleep_s: float = 1.0

    class Output(BaseModel):
        done: bool

    async def _run(self, tool_input: "_SlowTool.Input") -> "_SlowTool.Output":
        await asyncio.sleep(tool_input.sleep_s)
        return _SlowTool.Output(done=True)


# ---------------------------------------------------------------------------
# Registry: register / get / list / execute / invalid tools / tracing
# ---------------------------------------------------------------------------

def test_register_and_get():
    registry = ToolRegistry()
    tool = CalculatorTool()
    registry.register(tool)
    assert registry.get("calculator") is tool


def test_register_duplicate_name_rejected():
    registry = ToolRegistry()
    registry.register(CalculatorTool())
    with pytest.raises(ValueError):
        registry.register(CalculatorTool())


def test_list_returns_typed_schemas():
    registry = ToolRegistry()
    registry.register(CalculatorTool())
    listing = registry.list()
    assert len(listing) == 1
    entry = listing[0]
    assert entry["name"] == "calculator"
    assert "expression" in entry["input_schema"]["properties"]
    assert "value" in entry["output_schema"]["properties"]


def test_get_unknown_tool_raises():
    registry = ToolRegistry()
    with pytest.raises(ToolError) as exc_info:
        registry.get("nonexistent_tool")
    assert exc_info.value.category == ToolErrorCategory.UNKNOWN_TOOL


async def _execute(registry, name, raw_input, **kw):
    kw.setdefault("run_id", "run1")
    kw.setdefault("task_id", "t1")
    kw.setdefault("agent", "test_agent")
    return await registry.execute(name, raw_input, **kw)


def test_execute_unknown_tool_records_failure_in_call_log():
    registry = ToolRegistry()
    with pytest.raises(ToolError):
        asyncio.run(_execute(registry, "nonexistent_tool", {}))
    assert len(registry.call_log) == 1
    assert registry.call_log[0].success is False
    assert registry.call_log[0].error_category == ToolErrorCategory.UNKNOWN_TOOL.value


def test_execute_success_recorded_in_call_log():
    registry = ToolRegistry()
    registry.register(CalculatorTool())
    result = asyncio.run(_execute(registry, "calculator", {"expression": "2 + 2"},
                                   run_id="run42", task_id="t7", agent="math_agent"))
    assert result["value"] == 4.0

    assert len(registry.call_log) == 1
    record = registry.call_log[0]
    assert record.success is True
    assert record.tool_name == "calculator"
    assert record.run_id == "run42" and record.task_id == "t7" and record.agent == "math_agent"
    assert record.latency_ms >= 0


def test_execute_validation_error_is_recorded():
    registry = ToolRegistry()
    registry.register(CalculatorTool())
    with pytest.raises(ToolError) as exc_info:
        asyncio.run(_execute(registry, "calculator", {}))  # missing required 'expression'
    assert exc_info.value.category == ToolErrorCategory.VALIDATION_ERROR
    assert registry.call_log[-1].success is False
    assert registry.call_log[-1].error_category == ToolErrorCategory.VALIDATION_ERROR.value


def test_timeout_is_enforced_and_recorded():
    registry = ToolRegistry()
    registry.register(_SlowTool())
    with pytest.raises(ToolError) as exc_info:
        asyncio.run(_execute(registry, "slow_tool", {"sleep_s": 1.0}))
    assert exc_info.value.category == ToolErrorCategory.TIMEOUT
    assert registry.call_log[-1].error_category == ToolErrorCategory.TIMEOUT.value


def test_call_log_input_summary_redacts_secret_shaped_values():
    registry = ToolRegistry()
    registry.register(CalculatorTool())
    with pytest.raises(ToolError):
        asyncio.run(_execute(registry, "calculator", {"expression": "sk-abcdefghijklmnop123 + 1"}))
    assert "sk-abcdefghijklmnop123" not in registry.call_log[-1].input_summary
    assert "[REDACTED]" in registry.call_log[-1].input_summary


# ---------------------------------------------------------------------------
# Calculator safety
# ---------------------------------------------------------------------------

def test_calculator_computes_real_expression():
    out = asyncio.run(CalculatorTool().run({"expression": "sqrt(16) + 2 ** 3"}))
    assert out.value == 12.0


def test_calculator_rejects_code_injection_attempt():
    with pytest.raises(ToolError) as exc_info:
        asyncio.run(CalculatorTool().run({"expression": "__import__('os').system('echo hi')"}))
    assert exc_info.value.category == ToolErrorCategory.SAFETY_REJECTED


# ---------------------------------------------------------------------------
# Python execution safety
# ---------------------------------------------------------------------------

def test_python_execute_happy_path():
    tool = PythonExecuteTool()
    out = asyncio.run(tool.run({"code": "result = sum(range(10))"}))
    assert out.result == 45


def test_python_execute_rejects_disallowed_import():
    tool = PythonExecuteTool()
    with pytest.raises(ToolError) as exc_info:
        asyncio.run(tool.run({"code": "import os\nresult = os.getcwd()"}))
    assert exc_info.value.category == ToolErrorCategory.SAFETY_REJECTED


def test_python_execute_rejects_dunder_escape():
    tool = PythonExecuteTool()
    with pytest.raises(ToolError) as exc_info:
        asyncio.run(tool.run({"code": "result = ().__class__.__bases__[0].__subclasses__()"}))
    assert exc_info.value.category == ToolErrorCategory.SAFETY_REJECTED


def test_python_execute_timeout_is_enforced():
    tool = PythonExecuteTool()
    tool.timeout_s = 1.0  # override the class default so this test stays fast
    with pytest.raises(ToolError) as exc_info:
        asyncio.run(tool.run({"code": "while True:\n    pass"}))
    assert exc_info.value.category == ToolErrorCategory.TIMEOUT


# ---------------------------------------------------------------------------
# SQL execution safety
# ---------------------------------------------------------------------------

@pytest.fixture
def sample_sqlite_db(tmp_path):
    path = tmp_path / "sample.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE runs (id INTEGER, confidence REAL)")
    conn.executemany("INSERT INTO runs VALUES (?, ?)", [(i, i / 10) for i in range(1, 21)])
    conn.commit()
    conn.close()
    return f"sqlite:///{path}"


def test_sql_execute_select_works(sample_sqlite_db):
    out = asyncio.run(SQLExecuteTool().run({"query": "SELECT * FROM runs WHERE id < 3", "dsn": sample_sqlite_db}))
    assert out.row_count == 2
    assert out.columns == ["id", "confidence"]


def test_sql_execute_rejects_write_by_default(sample_sqlite_db):
    with pytest.raises(ToolError) as exc_info:
        asyncio.run(SQLExecuteTool().run({"query": "DELETE FROM runs", "dsn": sample_sqlite_db}))
    assert exc_info.value.category == ToolErrorCategory.SAFETY_REJECTED


def test_sql_execute_rejects_drop_by_default(sample_sqlite_db):
    with pytest.raises(ToolError) as exc_info:
        asyncio.run(SQLExecuteTool().run({"query": "DROP TABLE runs", "dsn": sample_sqlite_db}))
    assert exc_info.value.category == ToolErrorCategory.SAFETY_REJECTED


def test_sql_execute_allows_write_in_trusted_mode(sample_sqlite_db):
    out = asyncio.run(SQLExecuteTool().run(
        {"query": "DELETE FROM runs WHERE id = 1", "dsn": sample_sqlite_db, "allow_write": True}))
    assert out.backend == "sqlite"


def test_sql_execute_truncates_at_max_rows(sample_sqlite_db):
    out = asyncio.run(SQLExecuteTool().run({"query": "SELECT * FROM runs", "dsn": sample_sqlite_db, "max_rows": 5}))
    assert out.row_count == 5
    assert out.truncated is True


# ---------------------------------------------------------------------------
# Agent -> registry integration
# ---------------------------------------------------------------------------

def test_research_agent_calls_registry_not_direct_search(tmp_path):
    """ResearchAgent must go through registry.execute('vector_search', ...)
    rather than importing/calling HybridRetriever directly — this is the
    core Phase 1 architectural requirement, verified by checking the
    tool call actually lands in the registry's trace."""
    from app.adapters.vector_store import FaissVectorStore
    from app.tools.vector_search import VectorSearchTool

    store = FaissVectorStore(persist_path=str(tmp_path / "vs.pkl"))
    store.add("d1", "Vector databases enable fast similarity search over embeddings.",
              {"title": "Vector DB Doc", "source_type": "paper_summary"})
    retriever = HybridRetriever(store, store.all_docs())

    registry = ToolRegistry()
    registry.register(VectorSearchTool(retriever))

    agent = ResearchAgent()
    result = asyncio.run(agent.run(
        SubTask(id="t1", description="x", assigned_agent="research_agent"),
        "vector databases for similarity search", registry, "run1",
    ))

    assert result.success
    assert any(c.tool_name == "vector_search" and c.agent == "research_agent" for c in registry.call_log)


def test_full_pipeline_populates_tool_calls_on_state():
    from app.core.graph import run_pipeline
    state = run_pipeline("Compare vector databases and knowledge graphs for RAG")
    tool_names = {c.tool_name for c in state.tool_calls}
    assert "vector_search" in tool_names
    assert "documentation_search" in tool_names
    assert "graph_search" in tool_names
    assert all(c.run_id == state.run_id for c in state.tool_calls)


# ---------------------------------------------------------------------------
# GitHubSearchTool / GitHubAgent — release-audit gap fix: ArxivAgent and
# WebSearchAgent both had mocked-response + failure-degradation tests from
# the start; GitHubAgent never did, despite being structurally identical
# (a network tool call wrapped by an agent that degrades gracefully on
# ToolError). Mirrors that existing pattern exactly.
# ---------------------------------------------------------------------------

def _mock_github_response(items):
    class MockResp:
        status_code = 200
        def json(self):
            return {"items": items}
    return MockResp()


def test_github_search_tool_parses_real_response_shape():
    items = [{"full_name": "acme/vectordb", "html_url": "https://github.com/acme/vectordb",
              "stargazers_count": 1200, "description": "A fast vector database"}]
    with patch("requests.get", return_value=_mock_github_response(items)):
        out = asyncio.run(GitHubSearchTool().run({"query": "vector database", "per_page": 4}))
    assert len(out.repos) == 1
    assert out.repos[0].full_name == "acme/vectordb"
    assert out.repos[0].stars == 1200


def test_github_search_tool_raises_tool_error_on_network_failure():
    with patch("requests.get", side_effect=ConnectionError("network unreachable")):
        with pytest.raises(ToolError) as exc_info:
            asyncio.run(GitHubSearchTool().run({"query": "vector database"}))
    assert exc_info.value.category == ToolErrorCategory.EXECUTION_ERROR


def test_github_agent_parses_mocked_response():
    registry = ToolRegistry()
    registry.register(GitHubSearchTool())
    items = [{"full_name": "acme/vectordb", "html_url": "https://github.com/acme/vectordb",
              "stargazers_count": 1200, "description": "A fast vector database"}]

    with patch("requests.get", return_value=_mock_github_response(items)):
        agent = GitHubAgent()
        result = asyncio.run(agent.run(SubTask(id="t1", description="x", assigned_agent="github_agent"),
                                        "vector database", registry, "test_run"))

    assert result.success
    assert len(result.evidence) == 1
    assert "acme/vectordb" in result.evidence[0].claim
    assert result.evidence[0].source == "github_api"
    assert result.evidence[0].confidence == 0.8  # > 500 stars


def test_github_agent_degrades_gracefully_on_tool_failure():
    registry = ToolRegistry()
    registry.register(GitHubSearchTool())

    with patch("requests.get", side_effect=ConnectionError("network unreachable")):
        agent = GitHubAgent()
        result = asyncio.run(agent.run(SubTask(id="t1", description="x", assigned_agent="github_agent"),
                                        "vector database", registry, "test_run"))

    assert result.success  # graceful degrade at the agent level, not a hard failure
    assert result.evidence == []
    assert any(c.tool_name == "github_search" and not c.success for c in registry.call_log)
