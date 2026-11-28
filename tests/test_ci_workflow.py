"""Review items #4 and #12: the CI workflow triggers on `master`, runs the
tests hermetically, and deploys only a reviewed, saved plan by digest."""

from __future__ import annotations

import os

import pytest

yaml = pytest.importorskip("yaml", reason="PyYAML is a dev-only test dependency")

CI = os.path.join(os.path.dirname(os.path.dirname(__file__)), ".github", "workflows", "ci.yml")


@pytest.fixture(scope="module")
def wf() -> dict:
    with open(CI, encoding="utf-8") as f:
        return yaml.safe_load(f)


@pytest.fixture(scope="module")
def raw() -> str:
    with open(CI, encoding="utf-8") as f:
        return f.read()


def _triggers(wf):
    return wf.get("on", wf.get(True))  # PyYAML reads the bare key `on` as True


@pytest.mark.parametrize("event", ["push", "pull_request"])
def test_triggers_on_master(wf, event):
    assert _triggers(wf)[event]["branches"] == ["master"]


def test_test_job_is_hermetic_and_gets_no_provider_secret(wf):
    steps = wf["jobs"]["test"]["steps"]
    test_step = next(s for s in steps if s.get("name") == "Test")
    env = test_step["env"]
    assert env["LLM_BACKEND"] == "offline-baseline"
    assert env["ANTHROPIC_API_KEY"] == "" and env["GEMINI_API_KEY"] == ""
    job_text = yaml.safe_dump(wf["jobs"]["test"])
    assert "secrets." not in job_text


def test_no_auto_approve_anywhere(raw):
    assert "-auto-approve" not in raw


def test_apply_runs_in_production_environment_on_saved_plan(wf):
    apply = wf["jobs"]["apply"]
    assert apply["environment"] == "production"
    assert apply["needs"] == "plan"
    run = "\n".join(s.get("run", "") for s in apply["steps"])
    assert "terraform apply -input=false tfplan" in run
    assert "terraform plan" not in run


def test_plan_is_uploaded_as_encrypted_short_lived_artifact(wf):
    steps = wf["jobs"]["plan"]["steps"]
    upload = next(s for s in steps if str(s.get("uses", "")).startswith("actions/upload-artifact"))
    assert upload["with"]["path"].endswith("tfplan.gpg")
    assert upload["with"]["retention-days"] == 1
    run = "\n".join(s.get("run", "") for s in steps)
    assert "-out=tfplan" in run and "--symmetric" in run


def test_deploy_uses_image_digest(wf):
    assert wf["jobs"]["plan"]["env"]["TF_VAR_container_image"] == "${{ needs.build-push.outputs.image }}"
    push_run = next(s for s in wf["jobs"]["build-push"]["steps"] if s.get("id") == "push")["run"]
    assert "RepoDigests" in push_run and "@sha256:" in push_run


def test_deploy_is_manual_only(wf):
    cond = wf["jobs"]["build-push"]["if"]
    assert "workflow_dispatch" in cond and "inputs.deploy" in cond


def test_deploy_refuses_to_run_without_a_remote_backend(wf):
    """Self-review: without #10's S3 backend a CI plan starts from empty state."""
    steps = wf["jobs"]["build-push"]["steps"]
    guard = next(s for s in steps if s.get("name") == "Require a remote Terraform backend")
    assert "infra/backend.tf" in guard["run"] and "exit 1" in guard["run"]
    assert steps.index(guard) < next(i for i, s in enumerate(steps) if s.get("id") == "push")


def test_gpg_passphrase_never_on_the_command_line(raw):
    assert '--passphrase "' not in raw
    gpg_lines = [line for line in raw.splitlines() if "| gpg " in line]
    assert len(gpg_lines) == 2  # encrypt + decrypt
    assert all("--passphrase-fd 0" in line for line in gpg_lines)


def test_plan_is_not_copied_to_public_step_summary(raw):
    assert "GITHUB_STEP_SUMMARY" not in raw


def test_ecr_login_uses_the_official_action(wf):
    uses = [s.get("uses", "") for s in wf["jobs"]["build-push"]["steps"]]
    assert "aws-actions/amazon-ecr-login@v2" in uses


def test_new_api_key_secrets_are_passed_to_plan(wf):
    env = wf["jobs"]["plan"]["env"]
    assert env["TF_VAR_synq_api_keys"] == "${{ secrets.TF_VAR_synq_api_keys }}"
    assert env["TF_VAR_synq_admin_api_key"] == "${{ secrets.TF_VAR_synq_admin_api_key }}"


def test_ci_requires_pgserver_so_postgres_tests_cannot_skip(wf):
    """#30: CI installs requirements-dev.txt (which includes pgserver) and
    makes a missing pgserver a hard failure instead of a silent skip."""
    steps = wf["jobs"]["test"]["steps"]
    install = next(s for s in steps if s.get("name") == "Install dependencies")
    assert "requirements-dev.txt" in install["run"]
    test_step = next(s for s in steps if s.get("name") == "Test")
    assert test_step["env"]["SYNQ_REQUIRE_PGSERVER"] == "1"
    with open(os.path.join(os.path.dirname(CI), "..", "..", "requirements-dev.txt"), encoding="utf-8") as f:
        assert "pgserver" in f.read()
