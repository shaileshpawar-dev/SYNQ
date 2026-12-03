"""Review items #4 and #12: the CI workflow triggers on `master`, runs the
tests hermetically, and deploys only a reviewed, saved plan by digest."""

from __future__ import annotations

import os
import re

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
    # Phase 2b: only the bare digest crosses jobs. The old output held the
    # whole image reference, which contains the ECR_REPOSITORY secret, and
    # GitHub drops any job output containing a secret: the plan would have
    # received an empty container_image.
    assert wf["jobs"]["build-push"]["outputs"] == {"digest": "${{ steps.push.outputs.digest }}"}
    assert (wf["jobs"]["plan"]["env"]["TF_VAR_container_image"]
            == "${{ secrets.ECR_REPOSITORY }}@${{ needs.build-push.outputs.digest }}")
    push_run = next(s for s in wf["jobs"]["build-push"]["steps"] if s.get("id") == "push")["run"]
    assert "RepoDigests" in push_run and "sha256:" in push_run
    assert 'echo "digest=$digest"' in push_run and "image=$image" not in push_run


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


# --- Phase 2b item 1: a CI deploy must not revert production settings -------------

ROOT = os.path.dirname(os.path.dirname(__file__))


def _read(*parts: str) -> str:
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def _tf_variables() -> dict[str, dict]:
    """Every variable in infra/main.tf -> {"default": str | None, "sensitive": bool}."""
    found = {}
    for name, body in re.findall(r'^variable "(\w+)" \{\n(.*?)^\}', _read("infra", "main.tf"), re.S | re.M):
        default = re.search(r"^  default\s*=\s*(\S+)", body, re.M)
        found[name] = {"default": default.group(1) if default else None,
                       "sensitive": bool(re.search(r"^  sensitive\s*=\s*true", body, re.M))}
    return found


def _plan_tf_vars(wf) -> dict[str, str]:
    return {k.removeprefix("TF_VAR_"): v for k, v in wf["jobs"]["plan"]["env"].items() if k.startswith("TF_VAR_")}


def test_terraform_variable_parser_sees_every_variable():
    """Guards the tests below against a parser that silently finds nothing."""
    variables = _tf_variables()
    assert len(variables) == _read("infra", "main.tf").count('\nvariable "') > 15
    assert variables["container_image"]["default"] is None
    assert variables["gemini_api_key"] == {"default": '""', "sensitive": True}


def test_plan_passes_every_required_or_documented_variable(wf):
    variables = _tf_variables()
    readme = _read("README.md")
    required = {name for name, v in variables.items() if v["default"] is None}
    documented = {name for name in variables if re.search(rf"`[^`\n]*\b{name}\b[^`\n]*`", readme)}
    assert {"gemini_api_key", "llm_backend", "job_store_backend", "domain_name"} <= documented
    assert (required | documented) - set(_plan_tf_vars(wf)) == set()


def test_plan_passes_every_terraform_variable_and_no_unknown_one(wf):
    """Stricter: a setting kept only in a local tfvars file would be reverted too."""
    assert set(_plan_tf_vars(wf)) == set(_tf_variables())


def test_sensitive_variables_come_from_secrets_and_never_from_vars(wf):
    passed = _plan_tf_vars(wf)
    for name, v in _tf_variables().items():
        if v["sensitive"]:
            assert passed[name] == f"${{{{ secrets.TF_VAR_{name} }}}}"


def test_no_fallback_can_silently_replace_a_missing_setting(wf):
    assert not [k for k, v in _plan_tf_vars(wf).items() if "||" in v]


def test_plan_job_can_read_environment_variables_without_waiting_for_approval(wf):
    """Environment-level vars.* only reach a job that names the environment;
    'production' would ask for approval before a plan exists to review."""
    assert any("vars." in v for v in _plan_tf_vars(wf).values())
    assert wf["jobs"]["plan"]["environment"] == "production-plan"


def test_plan_stops_on_missing_settings_before_touching_aws(wf):
    """An unset secrets.X / vars.X is an empty string, and TF_VAR_x="" would
    override the Terraform default. Only optional features may be blank."""
    steps = wf["jobs"]["plan"]["steps"]
    guard = next(s for s in steps if s.get("name") == "Require every production setting")
    assert steps.index(guard) < next(i for i, s in enumerate(steps) if "aws-actions/" in str(s.get("uses")))
    assert "exit 1" in guard["run"]
    required_block = guard["run"][guard["run"].index("for name in"):guard["run"].index("; do")]
    always_required = set(re.findall(r"TF_VAR_(\w+)", required_block))
    # Phase 3 (B) adds the optional search provider settings, all blank by default.
    may_be_blank = {"gemini_api_key", "postgres_dsn", "domain_name", "route53_zone_id",
                    "search_providers", "searxng_url", "github_token", "semantic_scholar_api_key",
                    "ncbi_api_key", "tavily_api_key", "brave_search_api_key"}
    variables = _tf_variables()
    assert all(variables[name]["default"] == '""' for name in may_be_blank)
    assert always_required == set(variables) - may_be_blank
    # A blank key/zone is only allowed while the feature that needs it is off.
    rest = guard["run"][guard["run"].index("; do"):]
    assert {"llm_backend", "gemini_api_key", "domain_name", "route53_zone_id"} <= set(re.findall(r"TF_VAR_(\w+)", rest))
    assert {"search_providers", "tavily_api_key", "brave_search_api_key", "searxng_url"} <= set(
        re.findall(r"TF_VAR_(\w+)", rest))


def test_ci_comment_and_readme_list_every_ci_setting(wf, raw):
    comment = raw[raw.index("# Deploy — manual only"):raw.index("\n  build-push:")]
    readme = _read("README.md")
    section = readme[readme.index("### Deploying from CI"):]
    section = section[:section.index("\n## ")]
    used = set(re.findall(r"(?:secrets|vars)\.(\w+)", yaml.safe_dump(wf["jobs"]["plan"], width=1000)))
    assert len(used) > 15
    for name in used:
        assert re.search(rf"\b{name}\b", comment), f"{name} missing from the ci.yml comment"
        assert f"`{name}`" in section, f"{name} missing from the README"


def test_ruff_is_pinned_so_ci_and_local_lint_agree():
    """Phase 2b item 5: an older Ruff flags I001 in app/api/main.py."""
    assert re.search(r"^ruff==0\.17\.6$", _read("requirements-dev.txt"), re.M)
