"""
Phase 5 tests.

test_websearch_agent_* mock the Anthropic client's response shape for
the server-side web_search tool, since no ANTHROPIC_API_KEY is
configured in this sandbox — these verify the request shape (tools
param) and a defensive parse of the documented block types, not a live
call. See WebSearchAgent's docstring for the same caveat.

test_terraform_hcl_is_syntactically_valid / test_docker_compose_yaml_is_valid
are genuine (if partial) validation: real HCL/YAML parsers actually
running against the real files in this repo, not a description of what
they'd probably do. They catch syntax errors; they do NOT replace
`terraform validate` (needs provider schemas, unreachable here) or
`docker compose config` (needs the Docker CLI, unavailable here).
"""

import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import pytest

from app.agents.specialists import WebSearchAgent
from app.core.models import SubTask
from app.tools.registry import ToolRegistry
from app.tools.web_search import WebSearchTool


def _fake_search_response():
    result_item = SimpleNamespace(title="Multi-agent memory architectures survey", url="https://example.com/survey")
    result_block = SimpleNamespace(type="web_search_tool_result", content=[result_item])
    text_block = SimpleNamespace(type="text", text="Here are some results.")
    return SimpleNamespace(content=[text_block, result_block])


def test_websearch_agent_no_key_degrades_gracefully(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    registry = ToolRegistry()
    registry.register(WebSearchTool())
    agent = WebSearchAgent()
    import asyncio
    result = asyncio.run(agent.run(SubTask(id="t1", description="x", assigned_agent="websearch_agent"),
                                    "agent memory", registry, "test_run"))
    assert result.success
    assert result.evidence == []
    assert "No ANTHROPIC_API_KEY" in result.raw_notes


def test_websearch_agent_parses_mocked_response(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-fake-test-key")
    mock_client = MagicMock()
    mock_client.messages.create.return_value = _fake_search_response()

    with patch("anthropic.Anthropic", return_value=mock_client):
        registry = ToolRegistry()
        registry.register(WebSearchTool())
        agent = WebSearchAgent()
        import asyncio
        result = asyncio.run(agent.run(SubTask(id="t1", description="x", assigned_agent="websearch_agent"),
                                        "agent memory architectures", registry, "test_run"))

    assert result.success
    assert len(result.evidence) == 1
    assert "Multi-agent memory architectures survey" in result.evidence[0].claim
    assert result.evidence[0].source == "web_search_api"
    assert result.evidence[0].source_detail == "https://example.com/survey"

    call_kwargs = mock_client.messages.create.call_args.kwargs
    assert call_kwargs["tools"] == [{"type": "web_search_20250305", "name": "web_search"}]


def test_websearch_agent_degrades_gracefully_on_api_error(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-fake-test-key")
    mock_client = MagicMock()
    mock_client.messages.create.side_effect = ConnectionError("network unreachable")

    with patch("anthropic.Anthropic", return_value=mock_client):
        registry = ToolRegistry()
        registry.register(WebSearchTool())
        agent = WebSearchAgent()
        import asyncio
        result = asyncio.run(agent.run(SubTask(id="t1", description="x", assigned_agent="websearch_agent"),
                                        "agent memory", registry, "test_run"))

    assert result.success
    assert result.evidence == []
    assert "failed" in result.raw_notes.lower()


def test_full_pipeline_includes_websearch_agent():
    from app.core.graph import run_pipeline
    state = run_pipeline("Compare memory architectures for agents")
    agent_names = {r.agent_name for r in state.agent_results}
    assert "websearch_agent" in agent_names


def test_terraform_hcl_is_syntactically_valid():
    hcl2 = pytest.importorskip("hcl2", reason="python-hcl2 is a dev-only test dependency")
    infra_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "infra", "main.tf")
    with open(infra_path) as f:
        data = hcl2.load(f)  # raises on syntax errors
    assert "resource" in data
    assert "variable" in data
    # Spot-check a few Phase 5 additions actually parsed as real blocks
    resource_types = {list(r.keys())[0].strip('"') for r in data["resource"]}
    assert "aws_db_instance" in resource_types
    assert "aws_appautoscaling_policy" in resource_types


def test_docker_compose_yaml_is_valid():
    yaml = pytest.importorskip("yaml", reason="PyYAML is a dev-only test dependency")
    compose_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "docker-compose.yml")
    with open(compose_path) as f:
        data = yaml.safe_load(f)  # raises on syntax errors
    assert "services" in data
    assert {"app", "postgres", "neo4j"} <= set(data["services"].keys())


def test_docker_compose_app_forwards_gemini_env_vars():
    """Regression: docker-compose.yml wired LLM_BACKEND but silently
    dropped GEMINI_API_KEY/GEMINI_MODEL, so a container running with
    LLM_BACKEND=gemini and a real key in the host .env still saw
    'GEMINI configured: False' inside the container — .env having a
    var is not the same as docker-compose.yml's app.environment
    actually forwarding it into the container. Note: BEDROCK_MODEL_ID/
    AWS_REGION/CLAUDE_MODEL have the same kind of gap (present in
    .env.example, absent from docker-compose.yml) but fixing those is
    out of scope for this regression — only Gemini's wiring was
    reported broken and is fixed/tested here."""
    yaml = pytest.importorskip("yaml", reason="PyYAML is a dev-only test dependency")
    compose_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "docker-compose.yml")
    with open(compose_path) as f:
        data = yaml.safe_load(f)

    env_list = data["services"]["app"]["environment"]
    env_vars = {entry.split("=", 1)[0] for entry in env_list}

    assert "LLM_BACKEND" in env_vars
    assert "GEMINI_API_KEY" in env_vars
    assert "GEMINI_MODEL" in env_vars

    env_by_key = dict(entry.split("=", 1) for entry in env_list)
    # Phase 2 (N4): Compose, Terraform and the app all default to anthropic.
    assert env_by_key["LLM_BACKEND"] == "${LLM_BACKEND:-anthropic}"
    assert env_by_key["GEMINI_API_KEY"] == "${GEMINI_API_KEY:-}"
    assert env_by_key["GEMINI_MODEL"] == "${GEMINI_MODEL:-gemini-3.6-flash}"


def test_terraform_validate_when_binary_available():
    """SYNQ Phase 5 — genuine terraform validate (schema-aware against the
    real AWS provider, catching type errors and invalid attribute
    references that pure HCL syntax parsing can't) when a `terraform`
    binary is reachable on PATH. Skips gracefully otherwise — this
    couldn't run at all in the original offline build sandbox (no
    registry.terraform.io reachability there to download the provider);
    it's real when run somewhere with internet access (this repo's CI
    now runs it as a dedicated job via hashicorp/setup-terraform — see
    .github/workflows/ci.yml)."""
    import shutil
    import subprocess

    terraform_bin = shutil.which("terraform")
    if not terraform_bin:
        pytest.skip("terraform binary not on PATH — see .github/workflows/ci.yml for where this runs for real")

    infra_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "infra")
    fmt = subprocess.run([terraform_bin, "fmt", "-check", "-recursive"], cwd=infra_dir,
                          capture_output=True, text=True, timeout=30)
    assert fmt.returncode == 0, f"terraform fmt found unformatted files:\n{fmt.stdout}"

    init = subprocess.run([terraform_bin, "init", "-backend=false"], cwd=infra_dir,
                           capture_output=True, text=True, timeout=120)
    assert init.returncode == 0, f"terraform init failed:\n{init.stdout}\n{init.stderr}"

    validate = subprocess.run([terraform_bin, "validate"], cwd=infra_dir,
                               capture_output=True, text=True, timeout=30)
    assert validate.returncode == 0, f"terraform validate failed:\n{validate.stdout}\n{validate.stderr}"
