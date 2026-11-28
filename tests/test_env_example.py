"""Review item #16 and Phase 1 config: .env.example documents valid values
and every new auth/rate-limit variable. Values are parsed, not executed."""

from __future__ import annotations

import os

import pytest

ENV_EXAMPLE = os.path.join(os.path.dirname(os.path.dirname(__file__)), ".env.example")


@pytest.fixture(scope="module")
def example() -> dict[str, str]:
    values = {}
    with open(ENV_EXAMPLE, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip()
    return values


def test_bedrock_model_id_is_the_inference_profile(example):
    assert example["BEDROCK_MODEL_ID"] == "global.anthropic.claude-sonnet-4-6"


@pytest.mark.parametrize("name", ["SYNQ_API_KEYS", "SYNQ_ADMIN_API_KEY", "SYNQ_AUTH_DISABLED",
                                  "SYNQ_RATE_LIMIT", "MAX_CONCURRENT_JOBS"])
def test_new_security_variables_are_documented(example, name):
    assert name in example


def test_example_ships_no_api_key_values(example):
    for name in ("SYNQ_API_KEYS", "SYNQ_ADMIN_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY"):
        assert example[name] == ""
    assert example["SYNQ_AUTH_DISABLED"] == "0"


def test_docker_compose_forwards_auth_and_limit_variables():
    """Compose only passes listed variables into the container; without
    these the stack's write routes would fail closed with 503."""
    yaml = pytest.importorskip("yaml", reason="PyYAML is a dev-only test dependency")
    path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "docker-compose.yml")
    with open(path, encoding="utf-8") as f:
        env_list = yaml.safe_load(f)["services"]["app"]["environment"]
    env = dict(entry.split("=", 1) for entry in env_list)
    assert env["SYNQ_API_KEYS"] == "${SYNQ_API_KEYS:-}"
    assert env["SYNQ_ADMIN_API_KEY"] == "${SYNQ_ADMIN_API_KEY:-}"
    assert env["SYNQ_AUTH_DISABLED"] == "${SYNQ_AUTH_DISABLED:-0}"
    assert env["SYNQ_RATE_LIMIT"] == "${SYNQ_RATE_LIMIT:-5/600}"
    assert env["MAX_CONCURRENT_JOBS"] == "${MAX_CONCURRENT_JOBS:-3}"


def test_rate_limit_example_matches_app_default(example):
    from app.api.security import DEFAULT_MAX_CONCURRENT_JOBS, DEFAULT_RATE_LIMIT
    count, window = example["SYNQ_RATE_LIMIT"].split("/")
    assert (int(count), float(window)) == DEFAULT_RATE_LIMIT
    assert int(example["MAX_CONCURRENT_JOBS"]) == DEFAULT_MAX_CONCURRENT_JOBS
