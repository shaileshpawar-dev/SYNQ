"""Static checks on infra/main.tf for Phase 1 Terraform changes.

`terraform validate` is the real check (run in CI's terraform job); these
tests pin the specific wiring each review item needs so a later edit
can't silently drop it. They parse the file with python-hcl2 where the
structure is simple and fall back to text checks for jsonencode() bodies.
"""

from __future__ import annotations

import os
import re

import pytest

INFRA = os.path.join(os.path.dirname(os.path.dirname(__file__)), "infra", "main.tf")


@pytest.fixture(scope="module")
def tf_text() -> str:
    with open(INFRA, encoding="utf-8") as f:
        return f.read()


def _block(text: str, header: str) -> str:
    """Returns the body of the first block whose header line matches."""
    start = text.index(header)
    depth, i = 0, text.index("{", start)
    for j in range(i, len(text)):
        if text[j] == "{":
            depth += 1
        elif text[j] == "}":
            depth -= 1
            if depth == 0:
                return text[i:j + 1]
    raise AssertionError(f"unterminated block {header}")


# --- #1: API-key secrets -------------------------------------------------------

@pytest.mark.parametrize("var", ["synq_api_keys", "synq_admin_api_key"])
def test_api_key_variables_are_sensitive_with_no_default(tf_text, var):
    body = _block(tf_text, f'variable "{var}"')
    assert re.search(r"sensitive\s*=\s*true", body)
    assert "default" not in body


@pytest.mark.parametrize("resource", ["synq_api_keys", "synq_admin_api_key"])
def test_api_key_secrets_exist(tf_text, resource):
    assert f'resource "aws_secretsmanager_secret" "{resource}"' in tf_text
    assert f'resource "aws_secretsmanager_secret_version" "{resource}"' in tf_text


@pytest.mark.parametrize("env, resource", [
    ("SYNQ_API_KEYS", "synq_api_keys"),
    ("SYNQ_ADMIN_API_KEY", "synq_admin_api_key"),
])
def test_api_keys_injected_into_task_definition(tf_text, env, resource):
    # Phase 2 (#5) moved the secrets list into locals so the Gemini secret
    # can be appended conditionally; the task definition uses that list.
    task = _block(tf_text, 'resource "aws_ecs_task_definition" "airw_api"')
    assert "secrets = local.task_secrets" in task
    start = tf_text.index("base_task_secrets = [")
    base = tf_text[start:tf_text.index("gemini_task_secrets", start)]
    assert re.search(
        rf'name\s*=\s*"{env}"\s*\n\s*valueFrom\s*=\s*aws_secretsmanager_secret\.{resource}\.arn', base
    ), f"{env} not injected from Secrets Manager"


def test_http_listener_forwards_without_domain_and_redirects_with_one(tf_text):
    """#13: when domain_name is set, port 80 must 301 to HTTPS; when it is
    unset, behaviour is unchanged (forward to the app)."""
    listener = _block(tf_text, 'resource "aws_lb_listener" "airw_api" {')
    actions = re.findall(r'dynamic "default_action" \{\s*for_each\s*=\s*([^\n]+)\n\s*content \{(.*?)\n    \}',
                         listener, re.DOTALL)
    by_condition = {cond.strip(): body for cond, body in actions}
    forward = by_condition['var.domain_name == "" ? [1] : []']
    redirect = by_condition['var.domain_name != "" ? [1] : []']
    assert 'type             = "forward"' in forward
    assert 'type = "redirect"' in redirect
    assert 'protocol    = "HTTPS"' in redirect
    assert 'status_code = "HTTP_301"' in redirect
    assert 'port        = "443"' in redirect


def test_https_listener_forwards_and_is_domain_gated(tf_text):
    https = _block(tf_text, 'resource "aws_lb_listener" "airw_api_https"')
    assert 'count             = var.domain_name != "" ? 1 : 0' in https
    assert 'protocol          = "HTTPS"' in https
    assert 'type             = "forward"' in https


def test_execution_role_can_read_api_key_secrets(tf_text):
    policy = _block(tf_text, 'resource "aws_iam_role_policy" "airw_execution_secrets"')
    assert "Resource = local.readable_secret_arns" in policy
    start = tf_text.index("readable_secret_arns = concat(")
    arns = tf_text[start:tf_text.index("\n  )", start)]
    for resource in ("anthropic_api_key", "synq_api_keys", "synq_admin_api_key"):
        assert f"aws_secretsmanager_secret.{resource}.arn" in arns
    assert "aws_secretsmanager_secret.gemini_api_key[*].arn" in arns


# --- #5: optional Gemini key ------------------------------------------------------

def test_gemini_key_is_optional_sensitive_and_count_gated(tf_text):
    var = _block(tf_text, 'variable "gemini_api_key"')
    assert re.search(r"sensitive\s*=\s*true", var)
    assert re.search(r'default\s*=\s*""', var)
    for res in ('resource "aws_secretsmanager_secret" "gemini_api_key"',
                'resource "aws_secretsmanager_secret_version" "gemini_api_key"'):
        assert "local.gemini_enabled ? 1 : 0" in _block(tf_text, res)
    assert 'gemini_enabled = nonsensitive(var.gemini_api_key != "")' in tf_text


def test_gemini_secret_injected_only_when_created(tf_text):
    assert ('for s in aws_secretsmanager_secret.gemini_api_key : '
            '{ name = "GEMINI_API_KEY", valueFrom = s.arn }') in tf_text
    # Phase 3 (B) appends the optional search-provider secrets after these two.
    assert re.search(r"task_secrets\s*=\s*concat\(local\.base_task_secrets, local\.gemini_task_secrets"
                     r"(, local\.optional_task_secrets)?\)", tf_text)


def test_gemini_model_and_backend_are_variables(tf_text):
    task = _block(tf_text, 'resource "aws_ecs_task_definition" "airw_api"')
    assert '{ name = "GEMINI_MODEL", value = var.gemini_model }' in task
    assert '{ name = "LLM_BACKEND", value = var.llm_backend }' in task
    assert re.search(r'default\s*=\s*"anthropic"', _block(tf_text, 'variable "llm_backend"'))


# --- #6: Postgres DSN secret and store backends; #29: RDS encryption --------------

def test_postgres_dsn_is_a_secret_built_from_rds(tf_text):
    version = _block(tf_text, 'resource "aws_secretsmanager_secret_version" "postgres_dsn"')
    assert "aws_db_instance.airw_postgres.endpoint" in version
    # Phase 4 A2 (#11): the password now comes from a Secrets Manager data source.
    assert "urlencode(data.aws_secretsmanager_secret_version.rds_master_password.secret_string)" in version
    assert "sslmode=require" in version
    start = tf_text.index("base_task_secrets = [")
    base = tf_text[start:tf_text.index("gemini_task_secrets", start)]
    assert re.search(r'name\s*=\s*"POSTGRES_DSN"\s*\n\s*valueFrom\s*=\s*aws_secretsmanager_secret\.postgres_dsn\.arn',
                     base)
    task = _block(tf_text, 'resource "aws_ecs_task_definition" "airw_api"')
    assert 'name = "POSTGRES_DSN", value' not in task  # no longer a plaintext env var


@pytest.mark.parametrize("var, env", [("job_store_backend", "JOB_STORE_BACKEND"),
                                      ("trace_store_backend", "TRACE_STORE_BACKEND")])
def test_store_backends_are_variables_defaulting_to_sqlite(tf_text, var, env):
    assert re.search(r'default\s*=\s*"sqlite"', _block(tf_text, f'variable "{var}"'))
    task = _block(tf_text, 'resource "aws_ecs_task_definition" "airw_api"')
    assert f'{{ name = "{env}", value = var.{var} }}' in task


def test_rds_storage_is_encrypted_with_replacement_warning(tf_text):
    rds = _block(tf_text, 'resource "aws_db_instance" "airw_postgres"')
    assert re.search(r"storage_encrypted\s*=\s*true", rds)
    assert "FORCES A REPLACEMENT" in rds
