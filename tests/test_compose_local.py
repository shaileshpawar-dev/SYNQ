"""Local-run prompt, Mode B: docker-compose.yml runs app + Postgres by
default with every store selectable, neo4j only on request, and the app
waiting for a healthy database. Static checks; the real `docker compose up`
run is recorded in reports/local-run-report.md."""

from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
COMPOSE = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))


def _env(service: str) -> dict[str, str]:
    return dict(item.split("=", 1) for item in COMPOSE["services"][service]["environment"])


def test_default_stack_is_app_and_postgres_with_neo4j_behind_a_profile():
    services = COMPOSE["services"]
    assert "profiles" not in services["app"] and "profiles" not in services["postgres"]
    assert services["neo4j"]["profiles"] == ["graph"]


def test_app_waits_for_a_healthy_postgres():
    assert COMPOSE["services"]["app"]["depends_on"] == {"postgres": {"condition": "service_healthy"}}
    check = COMPOSE["services"]["postgres"]["healthcheck"]["test"]
    assert "pg_isready" in " ".join(check)


def test_every_store_backend_and_the_dsn_pass_through():
    env = _env("app")
    for name, default in (("VECTOR_STORE_BACKEND", "faiss"), ("MEMORY_STORE_BACKEND", "sqlite"),
                          ("JOB_STORE_BACKEND", "sqlite"), ("TRACE_STORE_BACKEND", "sqlite")):
        assert env[name] == f"${{{name}:-{default}}}", name
    assert env["POSTGRES_DSN"].startswith("${POSTGRES_DSN:-postgresql://airw:")
    assert env["POSTGRES_DSN"].endswith("@postgres:5432/airw}")


def test_host_ports_are_configurable():
    assert COMPOSE["services"]["app"]["ports"] == ["${SYNQ_PORT:-8000}:8000"]
    assert COMPOSE["services"]["postgres"]["ports"] == ["${POSTGRES_HOST_PORT:-5432}:5432"]


def test_compose_example_puts_every_store_on_postgres_and_is_tracked():
    text = (ROOT / ".env.compose.example").read_text(encoding="utf-8")
    settings = dict(line.split("=", 1) for line in text.splitlines() if line and not line.startswith("#"))
    assert settings["VECTOR_STORE_BACKEND"] == "pgvector"
    for name in ("MEMORY_STORE_BACKEND", "JOB_STORE_BACKEND", "TRACE_STORE_BACKEND"):
        assert settings[name] == "postgres"
    assert not any(k.endswith("API_KEY") or k.endswith("API_KEYS") for k in settings)  # no secrets here
    ignore = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "!.env.compose.example" in ignore and ".env.*" in ignore  # the real .env.compose stays ignored
