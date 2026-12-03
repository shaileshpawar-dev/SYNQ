"""Phase 4 A1 (review #10): remote Terraform state in S3 + DynamoDB locking,
created by a separate bootstrap stack. Static checks on the .tf text; the
real bootstrap apply and migration happen in Part B."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

INFRA = Path(__file__).resolve().parent.parent / "infra"


def _text(rel: str) -> str:
    return (INFRA / rel).read_text(encoding="utf-8")


def _backend() -> dict[str, str]:
    block = re.search(r'backend\s+"s3"\s*\{(.*?)\n\s*\}', _text("backend.tf"), re.S).group(1)
    return dict(re.findall(r'(\w+)\s*=\s*"?([^"\n]+?)"?\s*$', block, re.M))


def _default(var: str) -> str:
    m = re.search(r'variable\s+"%s"\s*\{.*?default\s*=\s*"([^"]+)"' % var, _text("bootstrap/main.tf"), re.S)
    return m.group(1)


def test_backend_points_at_the_bootstrap_resources():
    b = _backend()
    assert b["key"] == "synq/terraform.tfstate"
    assert b["region"] == "ap-south-1"
    assert b["encrypt"] == "true"
    assert b["bucket"] == _default("state_bucket_name")
    assert b["dynamodb_table"] == _default("lock_table_name")


def test_state_bucket_is_versioned_encrypted_private_and_tls_only():
    tf = _text("bootstrap/main.tf")
    assert re.search(r'aws_s3_bucket_versioning".*?status\s*=\s*"Enabled"', tf, re.S)
    assert re.search(r'sse_algorithm\s*=\s*"(AES256|aws:kms)"', tf)
    for flag in ("block_public_acls", "block_public_policy", "ignore_public_acls", "restrict_public_buckets"):
        assert re.search(rf"{flag}\s*=\s*true", tf), flag
    assert re.search(r'variable\s*=\s*"aws:SecureTransport".*?values\s*=\s*\["false"\]', tf, re.S)
    assert re.search(r'effect\s*=\s*"Deny"', tf)
    assert "prevent_destroy = true" in tf


def test_lock_table_is_on_demand_with_pitr():
    tf = _text("bootstrap/main.tf")
    table = re.search(r'resource "aws_dynamodb_table" "locks" \{(.*?)\n\}', tf, re.S).group(1)
    assert 'billing_mode = "PAY_PER_REQUEST"' in table
    assert 'hash_key     = "LockID"' in table
    assert re.search(r"point_in_time_recovery\s*\{\s*enabled\s*=\s*true", table)


def test_the_ci_backend_guard_is_now_satisfied():
    assert (INFRA / "backend.tf").is_file()
    assert not (INFRA / "backend.tf.example").exists()  # superseded


def test_ci_validates_the_bootstrap_stack():
    wf = yaml.safe_load((INFRA.parent / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    steps = wf["jobs"]["terraform-validate"]["steps"]
    boot = [s for s in steps if s.get("working-directory") == "infra/bootstrap"]
    assert boot and "terraform validate" in boot[0]["run"] and "-backend=false" in boot[0]["run"]


def test_bootstrap_state_is_git_ignored():
    ignore = (INFRA.parent / ".gitignore").read_text(encoding="utf-8")
    assert "*.tfstate" in ignore and ".terraform/" in ignore
