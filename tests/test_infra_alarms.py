"""Phase 4 A3 (review #19): CloudWatch alarms + an AWS Budget, all notifying
one SNS topic with an email subscription. Static checks on infra/main.tf;
that the email actually arrives can only be checked after an apply (Part B)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
TF = (ROOT / "infra" / "main.tf").read_text(encoding="utf-8")


def _block(header: str) -> str:
    start = TF.index(header)
    depth = 0
    for i in range(TF.index("{", start), len(TF)):
        depth += {"{": 1, "}": -1}.get(TF[i], 0)
        if depth == 0:
            return TF[start:i + 1]
    raise AssertionError(header)


def _alarm(name: str) -> str:
    return _block(f'resource "aws_cloudwatch_metric_alarm" "{name}"')


def test_sns_topic_with_email_subscription_from_a_variable():
    _block('resource "aws_sns_topic" "alerts"')
    sub = _block('resource "aws_sns_topic_subscription" "alerts_email"')
    assert 'protocol  = "email"' in sub
    assert "endpoint  = var.alert_email" in sub
    assert "topic_arn = aws_sns_topic.alerts.arn" in sub
    assert "default" not in _block('variable "alert_email"')  # required, no silent default


ALARMS = ["alb_5xx_rate", "alb_unhealthy_targets", "ecs_running_below_desired", "rds_cpu_high",
          "rds_free_storage_low"]


@pytest.mark.parametrize("name", ALARMS)
def test_every_alarm_notifies_the_topic(name):
    alarm = _alarm(name)
    assert re.search(r"alarm_actions\s*=\s*\[aws_sns_topic\.alerts\.arn\]", alarm)
    assert re.search(r"ok_actions\s*=\s*\[aws_sns_topic\.alerts\.arn\]", alarm)


def test_alb_5xx_rate_uses_metric_math_over_request_count():
    alarm = _alarm("alb_5xx_rate")
    for metric in ("HTTPCode_ELB_5XX_Count", "HTTPCode_Target_5XX_Count", "RequestCount"):
        assert f'metric_name = "{metric}"' in alarm
    assert "aws_lb.airw_api.arn_suffix" in alarm
    assert 'comparison_operator = "GreaterThanThreshold"' in alarm


def test_alb_5xx_rate_fires_in_a_total_outage():
    """Self-review: with no healthy target the ALB answers 503 itself and
    RequestCount (only requests that reached a target) is 0. Dividing by
    RequestCount alone made that read as 0%. The ALB's own 5xx must be in
    the denominator, and the rate is capped at 100."""
    expr = re.search(r'id\s*=\s*"rate"\s*\n\s*expression\s*=\s*"([^"]+)"', _alarm("alb_5xx_rate")).group(1)
    assert "FILL(requests, 0) + FILL(elb5xx, 0)" in expr
    assert expr.startswith("MIN([100, ")


def test_unhealthy_target_count_above_zero():
    alarm = _alarm("alb_unhealthy_targets")
    assert 'metric_name         = "UnHealthyHostCount"' in alarm
    assert "threshold           = 0" in alarm
    assert 'comparison_operator = "GreaterThanThreshold"' in alarm
    assert "aws_lb_target_group.airw_api.arn_suffix" in alarm


def test_ecs_running_below_desired_needs_container_insights():
    alarm = _alarm("ecs_running_below_desired")
    assert 'metric_name = "RunningTaskCount"' in alarm and 'metric_name = "DesiredTaskCount"' in alarm
    assert 'namespace   = "ECS/ContainerInsights"' in alarm
    cluster = _block('resource "aws_ecs_cluster" "airw"')
    assert re.search(r'name\s*=\s*"containerInsights"\s*\n\s*value\s*=\s*"enabled"', cluster)


def test_rds_cpu_above_80_percent():
    alarm = _alarm("rds_cpu_high")
    assert 'metric_name         = "CPUUtilization"' in alarm
    assert "threshold           = 80" in alarm
    assert "aws_db_instance.airw_postgres.identifier" in alarm


def test_rds_free_storage_below_2_gb():
    alarm = _alarm("rds_free_storage_low")
    assert 'metric_name         = "FreeStorageSpace"' in alarm
    assert "threshold           = 2147483648" in alarm  # 2 GiB in bytes
    assert 'comparison_operator = "LessThanThreshold"' in alarm


def test_budget_uses_the_variable_and_notifies_the_topic():
    var = _block('variable "monthly_budget_usd"')
    assert re.search(r"default\s*=\s*25\b", var)
    budget = _block('resource "aws_budgets_budget" "monthly"')
    assert 'budget_type  = "COST"' in budget and 'time_unit    = "MONTHLY"' in budget
    assert "limit_amount = var.monthly_budget_usd" in budget
    assert budget.count("subscriber_sns_topic_arns = [aws_sns_topic.alerts.arn]") >= 2
    # AWS Budgets can only publish if the topic policy lets it.
    policy = _block('data "aws_iam_policy_document" "alerts_topic"')
    assert "budgets.amazonaws.com" in policy and "cloudwatch.amazonaws.com" in policy


def test_new_variables_reach_the_ci_plan_and_the_readme():
    wf = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    env = wf["jobs"]["plan"]["env"]
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    # Self-review: the owner's email must not appear in public plan logs, so
    # it is a sensitive variable passed from a secret.
    assert env["TF_VAR_alert_email"] == "${{ secrets.TF_VAR_alert_email }}"
    assert re.search(r"sensitive\s*=\s*true", _block('variable "alert_email"'))
    assert env["TF_VAR_monthly_budget_usd"] == "${{ vars.TF_VAR_monthly_budget_usd }}"
    for name in ("alert_email", "monthly_budget_usd"):
        assert f"`TF_VAR_{name}`" in readme
    assert "| `TF_VAR_alert_email` | secret |" in readme
