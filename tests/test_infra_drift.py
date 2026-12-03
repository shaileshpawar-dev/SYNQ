"""Phase 4 A2 (review #11): a full `terraform plan` must be drift-free and
must not need `-target`.

The RDS master password used to be a Terraform variable. CI had to pass the
real value on every plan, and a scoped deploy with a placeholder value made
the plan want to change the password (and wrote a DSN with the wrong
password). Now the password is read from an existing Secrets Manager secret
through a data source, and the instance ignores later password changes.
Static checks on the .tf / CI / README text."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAIN_TF = (ROOT / "infra" / "main.tf").read_text(encoding="utf-8")


def _block(header: str) -> str:
    start = MAIN_TF.index(header)
    depth = 0
    for i in range(MAIN_TF.index("{", start), len(MAIN_TF)):
        depth += {"{": 1, "}": -1}.get(MAIN_TF[i], 0)
        if depth == 0:
            return MAIN_TF[start:i + 1]
    raise AssertionError(f"unterminated block {header}")


def test_rds_password_comes_from_a_secrets_manager_data_source():
    data = _block('data "aws_secretsmanager_secret_version" "rds_master_password"')
    assert re.search(r'secret_id\s*=\s*"airw/rds-master-password"', data)
    db = _block('resource "aws_db_instance" "airw_postgres"')
    assert re.search(
        r"password\s*=\s*data\.aws_secretsmanager_secret_version\.rds_master_password\.secret_string", db)


def test_rds_instance_ignores_password_changes():
    db = _block('resource "aws_db_instance" "airw_postgres"')
    lifecycle = db[db.index("lifecycle"):]
    assert re.search(r"ignore_changes\s*=\s*\[[^\]]*\bpassword\b[^\]]*\]", lifecycle)


def test_postgres_dsn_is_built_from_the_same_secret():
    version = _block('resource "aws_secretsmanager_secret_version" "postgres_dsn"')
    assert "urlencode(data.aws_secretsmanager_secret_version.rds_master_password.secret_string)" in version


def test_no_rds_password_variable_or_placeholder_left():
    for rel in ("infra/main.tf", ".github/workflows/ci.yml", "README.md"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        text = text.replace("aws_secretsmanager_secret_version.rds_master_password", "")
        text = text.replace('"aws_secretsmanager_secret_version" "rds_master_password"', "")
        assert "rds_master_password" not in text, rel
    assert "placeholder rds_master_password" not in MAIN_TF
    assert "scoped deploy" not in MAIN_TF


def test_nothing_needs_a_targeted_plan():
    for rel in ("infra/main.tf", "infra/backend.tf", ".github/workflows/ci.yml", "README.md"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert not re.search(r"(?<![\w-])-target\b", text), rel


def test_ecs_service_ignores_the_autoscaled_desired_count():
    """Application Auto Scaling owns desired_count; without this every full
    plan would try to put the service back to 1 task."""
    svc = _block('resource "aws_ecs_service" "airw_api"')
    assert "lifecycle" in svc
    assert re.search(r"ignore_changes\s*=\s*\[[^\]]*\bdesired_count\b[^\]]*\]", svc[svc.index("lifecycle"):])
