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
    task = _block(tf_text, 'resource "aws_ecs_task_definition" "airw_api"')
    assert re.search(
        rf'name\s*=\s*"{env}"\s*\n\s*valueFrom\s*=\s*aws_secretsmanager_secret\.{resource}\.arn', task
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
    for resource in ("anthropic_api_key", "synq_api_keys", "synq_admin_api_key"):
        assert f"aws_secretsmanager_secret.{resource}.arn" in policy
